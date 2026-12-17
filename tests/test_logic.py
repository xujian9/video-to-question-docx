# -*- coding: utf-8 -*-
"""纯逻辑单元测试：不依赖 OCR 引擎、ffmpeg 与真实视频，CI 里秒级跑完。

覆盖最容易出错、也最影响交付质量的解析规则：
  * 题号 / 题型解析（多种版式）
  * 选项标记解析（不能误伤题干里的序号）
  * 页面噪声过滤（引导语不能混进题干）
  * 视觉行合并（OCR 把 "A." 和 "选项文字" 拆成两块）
  * 题目模型校验、答案规范化、多来源融合
  * 质检的缺号 / 重复 / 区间压缩
  * Word 渲染冒烟（能生成、章节齐全）

用法：
    python tests/test_logic.py            # 直接运行
    python -m unittest discover -s tests  # 或用 unittest 发现
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from vqlib import model as M          # noqa: E402
from vqlib import ocr as ocr_mod      # noqa: E402
from vqlib import qc as qc_mod        # noqa: E402
from vqlib import transcribe as tr    # noqa: E402


def line(text: str, x0: int = 0, y0: int = 0, x1: int = 100, y1: int = 20,
         conf: float = 0.95) -> ocr_mod.OCRLine:
    """构造一行 OCR 结果，y 决定视觉行归属。"""
    return ocr_mod.OCRLine(text=text, conf=conf, box=(x0, y0, x1, y1))


class TestQuestionNo(unittest.TestCase):
    def test_common_styles(self):
        cases = [
            ("单选题    第43/90题", (43, 90)),
            ("第 12 题", (12, None)),
            ("35/120", (35, 120)),
            ("7. 以下说法正确的是", (7, None)),
            ("（8）", (8, None)),
            ("Question 15", (15, None)),
            ("题号：23", (23, None)),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(ocr_mod.parse_question_no(text), expected)

    def test_no_false_positive(self):
        for text in ("以下哪一项是 TCP 协议的特性？", "已答 0/90", "面向连接"):
            with self.subTest(text=text):
                self.assertIsNone(ocr_mod.parse_question_no(text)[0])

    def test_qtype(self):
        self.assertEqual(ocr_mod.parse_qtype("多选题 第3/10题"), "多选")
        self.assertEqual(ocr_mod.parse_qtype("判断题"), "判断")
        self.assertEqual(ocr_mod.parse_qtype("不定项选择"), "多选")
        self.assertIsNone(ocr_mod.parse_qtype("第3题"))


class TestReadingOrder(unittest.TestCase):
    def test_same_row_sorted_by_x(self):
        lines = [line("B", x0=200, y0=10), line("A", x0=10, y0=12),
                 line("C", x0=10, y0=100)]
        ordered = ocr_mod.sort_reading_order(lines)
        self.assertEqual([l.text for l in ordered], ["A", "B", "C"])

    def test_merge_split_option(self):
        """OCR 常把 "A." 与 "选项文字" 拆成两块，必须合并回一行。"""
        lines = [line("A.", x0=10, y0=10, x1=40), line("面向连接", x0=48, y0=11, x1=160)]
        merged = ocr_mod.merge_same_row(lines)
        self.assertEqual(len(merged), 1)
        self.assertIn("A.", merged[0].text)
        self.assertIn("面向连接", merged[0].text)

    def test_merge_keeps_separate_rows(self):
        lines = [line("第一行", y0=10), line("第二行", y0=90)]
        self.assertEqual(len(ocr_mod.merge_same_row(lines)), 2)


class TestOptionMatch(unittest.TestCase):
    def test_supported_markers(self):
        cases = [
            ("A. 面向连接", ("A", "面向连接")),
            ("B、选项二", ("B", "选项二")),
            ("C: 文本", ("C", "文本")),
            ("（D）文本", ("D", "文本")),
            ("A) 文本", ("A", "文本")),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(tr._match_option(text), expected)

    def test_stem_serial_not_option(self):
        """题干里的 "1." "（2）" 不能被当成选项。"""
        self.assertIsNone(tr._match_option("1. 题干里的序号"))
        self.assertIsNone(tr._match_option("（2）题干里的序号"))


class TestNoise(unittest.TestCase):
    def test_page_chrome_filtered(self):
        for text in ("上一题", "下一题", "提交", "已答 0/90", "剩余时间 12:30",
                     "请在答题区填写答案", "答题区", "单选题"):
            with self.subTest(text=text):
                self.assertTrue(tr._is_noise(text), "应被判为噪声")

    def test_real_content_kept(self):
        for text in ("以下哪一项是 TCP 协议的特性？", "A. 面向连接", "栈是一种先进先出的数据结构。"):
            with self.subTest(text=text):
                self.assertFalse(tr._is_noise(text))


class TestParseLines(unittest.TestCase):
    def _single_choice(self):
        return [
            line("单选题    第1/6题", y0=0),
            line("以下哪一项是 TCP 协议的特性？", y0=40),
            line("A. 面向连接", y0=80),
            line("B. 无连接", y0=110),
            line("C. 不可靠传输", y0=140),
            line("D. 广播通信", y0=170),
        ]

    def test_single_choice(self):
        d = tr.parse_lines(self._single_choice())
        self.assertEqual(d["no"], 1)
        self.assertEqual(d["total"], 6)
        self.assertEqual(d["qtype"], M.SINGLE)
        self.assertEqual(d["stem"], "以下哪一项是 TCP 协议的特性？")
        self.assertEqual([o.label for o in d["options"]], ["A", "B", "C", "D"])
        self.assertEqual(d["options"][0].text, "面向连接")

    def test_prompt_not_in_stem(self):
        """页面引导语不能混进题干 —— 这是实际踩过的坑。"""
        lines = [
            line("填空题    第6/6题", y0=0),
            line("二分查找的时间复杂度是 ______ 。", y0=40),
            line("请在答题区填写答案", y0=90),
        ]
        d = tr.parse_lines(lines)
        self.assertNotIn("请在答题区", d["stem"])
        self.assertEqual(d["stem"], "二分查找的时间复杂度是 ______ 。")

    def test_answer_and_analysis(self):
        lines = self._single_choice() + [
            line("答案：A", y0=210),
            line("解析：TCP 是面向连接的可靠传输协议。", y0=240),
        ]
        d = tr.parse_lines(lines)
        self.assertEqual(d["answer"], "A")
        self.assertIn("TCP", d["analysis"])
        # 答案/解析不能污染选项
        self.assertEqual(len(d["options"]), 4)

    def test_option_continuation_line(self):
        """长选项折行：续行应并入上一个选项，而不是变成新题干。"""
        lines = [
            line("单选题    第2/6题", y0=0),
            line("下列关于索引的说法正确的是？", y0=40),
            line("A. 索引可以显著提升查询性能", y0=80),
            line("但会降低写入性能", y0=105),
            line("B. 索引越多越好", y0=140),
        ]
        d = tr.parse_lines(lines)
        self.assertEqual(len(d["options"]), 2)
        self.assertIn("但会降低写入性能", d["options"][0].text)

    def test_judge_options_filled(self):
        """判断题页面只有正确/错误按钮时，自动补标准选项。"""
        lines = [
            line("判断题    第4/6题", y0=0),
            line("栈是一种先进先出的数据结构。", y0=40),
        ]
        d = tr.parse_lines(lines)
        self.assertEqual(d["qtype"], M.JUDGE)
        self.assertEqual([(o.label, o.text) for o in d["options"]],
                         [("A", "正确"), ("B", "错误")])

    def test_option_labels_reordered(self):
        """OCR 漏读字母导致乱序时，按出现顺序重排并打标记。"""
        lines = [
            line("单选题    第3/6题", y0=0),
            line("题干", y0=40),
            line("C. 第三项", y0=80),
            line("A. 第一项", y0=110),
        ]
        d = tr.parse_lines(lines)
        self.assertEqual([o.label for o in d["options"]], ["A", "B"])
        self.assertIn("option_labels_fixed", d["flags"])

    def test_low_conf_flagged(self):
        lines = [line("单选题    第1/6题", y0=0, conf=0.4),
                 line("题干", y0=40, conf=0.4)]
        d = tr.parse_lines(lines)
        self.assertIn("low_conf", d["flags"])


class TestModel(unittest.TestCase):
    def test_answer_letters(self):
        q = M.Question(no=1, qtype=M.MULTI, stem="x", answer="A, C")
        self.assertEqual(q.answer_letters, ["A", "C"])
        q2 = M.Question(no=2, qtype=M.SINGLE, stem="x", answer="ab")
        self.assertEqual(q2.answer_letters, ["A", "B"])

    def test_judge_answer_has_no_letters(self):
        q = M.Question(no=3, qtype=M.JUDGE, stem="x", answer="正确")
        self.assertEqual(q.answer_letters, [])

    def test_validate_ok(self):
        q = M.Question(no=1, qtype=M.SINGLE, stem="题干",
                       options=[M.Option("A", "a"), M.Option("B", "b")], answer="A")
        self.assertEqual(M.validate(q), [])

    def test_validate_problems(self):
        empty = M.Question(no=1, qtype=M.SINGLE, stem="")
        self.assertIn("题干为空", M.validate(empty))

        few = M.Question(no=2, qtype=M.SINGLE, stem="题干", options=[M.Option("A", "a")])
        self.assertTrue(any("选项不足" in p for p in M.validate(few)))

        bad_ans = M.Question(no=3, qtype=M.SINGLE, stem="题干",
                             options=[M.Option("A", "a"), M.Option("B", "b")], answer="D")
        self.assertTrue(any("不存在的选项" in p for p in M.validate(bad_ans)))

        multi_single = M.Question(no=4, qtype=M.SINGLE, stem="题干",
                                  options=[M.Option("A", "a"), M.Option("B", "b")],
                                  answer="AB")
        self.assertTrue(any("超过 1 个" in p for p in M.validate(multi_single)))

    def test_roundtrip(self):
        qs = [M.Question(no=1, qtype=M.SINGLE, stem="题干",
                         options=[M.Option("A", "a"), M.Option("B", "b")], answer="A")]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "q.jsonl")
            M.save_questions(p, qs)
            back = M.load_questions(p)
        self.assertEqual(len(back), 1)
        self.assertEqual(back[0].stem, "题干")
        self.assertEqual([o.label for o in back[0].options], ["A", "B"])

    def test_merge_prefers_better(self):
        """同题号两份结果，取质量更高者（视觉复核应覆盖低置信 OCR）。"""
        ocr_q = M.Question(no=1, qtype=M.SINGLE, stem="题干", conf=0.55,
                           options=[M.Option("A", "a")])
        vision_q = M.Question(no=1, qtype=M.SINGLE, stem="题干完整版", conf=0.98,
                              options=[M.Option("A", "a"), M.Option("B", "b")], answer="A")
        merged = M.merge_questions([ocr_q], [vision_q])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].stem, "题干完整版")

    def test_infer_qtype(self):
        self.assertEqual(M.infer_qtype("单选题 第1题", []), M.SINGLE)
        self.assertEqual(M.infer_qtype("题干", [M.Option("A", "正确"), M.Option("B", "错误")]),
                         M.JUDGE)
        self.assertEqual(M.infer_qtype("题干 ____", []), M.FILL)


class TestQC(unittest.TestCase):
    def test_fmt_range(self):
        self.assertEqual(qc_mod._fmt_range([1, 2, 3, 5, 9, 10, 11]), "1-3, 5, 9-11")
        self.assertEqual(qc_mod._fmt_range([]), "无")
        self.assertEqual(qc_mod._fmt_range([7]), "7")

    def test_missing_detected(self):
        qs = [M.Question(no=n, qtype=M.SINGLE, stem="题干%d" % n,
                         options=[M.Option("A", "a"), M.Option("B", "b")], conf=0.95)
              for n in (1, 2, 4)]
        rep = qc_mod.run_qc(qs, total_declared=4)
        self.assertEqual(rep["missing"], [3])
        self.assertFalse(rep["passed"])

    def test_clean_pass(self):
        qs = [M.Question(no=n, qtype=M.SINGLE, stem="题干%d" % n,
                         options=[M.Option("A", "a"), M.Option("B", "b")], conf=0.95)
              for n in (1, 2, 3)]
        rep = qc_mod.run_qc(qs, total_declared=3)
        self.assertTrue(rep["passed"])
        self.assertEqual(rep["missing"], [])

    def test_duplicate_stem_reported(self):
        qs = [M.Question(no=n, qtype=M.SINGLE, stem="同一题干",
                         options=[M.Option("A", "a"), M.Option("B", "b")], conf=0.95)
              for n in (1, 2)]
        rep = qc_mod.run_qc(qs, total_declared=2)
        self.assertEqual(len(rep["duplicate_stem"]), 1)

    def test_low_conf_listed(self):
        qs = [M.Question(no=1, qtype=M.SINGLE, stem="题干",
                         options=[M.Option("A", "a"), M.Option("B", "b")], conf=0.4)]
        rep = qc_mod.run_qc(qs, total_declared=1)
        self.assertEqual(rep["low_conf"], [1])


class TestRender(unittest.TestCase):
    """渲染冒烟：能生成 docx 且章节齐全。"""

    def _questions(self):
        return [
            M.Question(no=1, qtype=M.SINGLE, stem="以下哪一项是 TCP 协议的特性？",
                       options=[M.Option("A", "面向连接"), M.Option("B", "无连接")],
                       answer="A", conf=0.97),
            M.Question(no=2, qtype=M.JUDGE, stem="栈是一种先进先出的数据结构。",
                       options=[M.Option("A", "正确"), M.Option("B", "错误")],
                       answer="B", conf=0.95),
        ]

    def test_build_docx(self):
        from docx import Document

        from vqlib import render as R

        qs = self._questions()
        rep = qc_mod.run_qc(qs, total_declared=2)
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out.docx")
            path = R.build_docx(qs, out, title="单测题库", video_name="t.mp4", qc=rep)
            self.assertTrue(os.path.exists(path))
            self.assertGreater(os.path.getsize(path), 5000)
            doc = Document(path)
            text = "\n".join(p.text for p in doc.paragraphs)
            for kw in ("单测题库", "答题卡", "参考答案", "质检附录", "TCP"):
                self.assertIn(kw, text)
            # 封面 / 答题卡 / 答案区 三张表
            self.assertGreaterEqual(len(doc.tables), 3)

    def test_no_answer_note(self):
        """视频无答案时必须如实注明，不能留空装完整。"""
        from docx import Document

        from vqlib import render as R

        qs = [M.Question(no=1, qtype=M.SINGLE, stem="题干",
                         options=[M.Option("A", "a"), M.Option("B", "b")], conf=0.95)]
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out.docx")
            R.build_docx(qs, out, title="无答案卷", note="本卷仅含题目，视频中未出现答案。")
            text = "\n".join(p.text for p in Document(out).paragraphs)
        self.assertIn("视频中未出现答案", text)


class TestPaths(unittest.TestCase):
    def test_self_locate(self):
        from vqlib import paths

        self.assertTrue(os.path.isfile(paths.VQ_PY))
        self.assertTrue(os.path.isdir(paths.REFERENCES_DIR))
        self.assertIn("vq.py", paths.vq_cmd())


if __name__ == "__main__":
    unittest.main(verbosity=2)
