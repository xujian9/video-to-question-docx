# -*- coding: utf-8 -*-
"""OCR 转写并解析为结构化题目。

解析难点与对策：
  1. OCR 会把一行切成多个文本块 —— 先按视觉行合并（merge_same_row）；
  2. 选项字母与内容常被拆开（"A." + "选项文字"）—— 同行合并已覆盖；
  3. 选项跨行（长选项折行）—— 续行并入上一个选项；
  4. 题干里也有 "1." "（2）" 这类序号 —— 只把 A~H 形式的标记当选项，
     且要求标记出现在行首；
  5. 画面顶部有题号行与题型行 —— 先剥离再解析正文；
  6. 视频里若有答案/解析，单独抽取；没有就留空，绝不臆造。

低置信度行写入 flags，交由视觉模型复核（见 references/vision-review.md）。
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple

from . import model as M
from . import ocr as ocr_mod

# 选项标记：A. / A、/ A: / （A）/ A) / A．/ A 空格
_OPT_RE = re.compile(r"^\s*[\(（\[]?\s*([A-H])\s*[\)）\]]?\s*[.．、:：]?\s+(.*)$")
_OPT_TIGHT_RE = re.compile(r"^\s*[\(（\[]?\s*([A-H])\s*[\)）\]]\s*(.+)$")
_OPT_COLON_RE = re.compile(r"^\s*([A-H])\s*[.．、:：]\s*(.+)$")

# 答案 / 解析行
_ANS_RE = re.compile(r"^\s*(?:正确)?答案\s*[:：]?\s*(.*)$")
_ANA_RE = re.compile(r"^\s*(?:答案)?解析\s*[:：]?\s*(.*)$")

# 页面噪声：导航、按钮、进度提示、答题区引导语
_NOISE_PATTERNS = [
    re.compile(r"^\s*(?:上一题|下一题|提交|交卷|返回|收藏|标记|纠错)\s*$"),
    re.compile(r"^\s*已答\s*\d+\s*/\s*\d+"),
    re.compile(r"^\s*剩余时间"),
    re.compile(r"^\s*\d+\s*:\s*\d+\s*$"),
    re.compile(r"^\s*(?:单选|多选|判断|填空|简答)题?\s*$"),
    # 答题区引导语：页面固定文案，不属于题目内容，必须剔除
    re.compile(r"^\s*请在答题区填写答案\s*$"),
    re.compile(r"^\s*请(?:在|将).{0,12}(?:答题|作答|填写|选择).{0,8}$"),
    re.compile(r"^\s*(?:答题区|作答区|输入答案|在此输入)\s*$"),
]


def _is_noise(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if len(t) <= 1 and not t.isdigit():
        return True
    return any(p.search(t) for p in _NOISE_PATTERNS)


def _match_option(text: str) -> Optional[Tuple[str, str]]:
    """尝试把一行解析成 (选项字母, 内容)。"""
    for rx in (_OPT_COLON_RE, _OPT_TIGHT_RE, _OPT_RE):
        m = rx.match(text)
        if m:
            label, body = m.group(1), m.group(2).strip()
            if body:
                return label, body
    return None


def parse_lines(lines: List[ocr_mod.OCRLine]) -> Dict:
    """把 OCR 行解析成题目结构。

    返回 dict：stem / options / answer / analysis / qtype / no / conf / flags
    """
    merged = ocr_mod.merge_same_row(lines)
    texts = [l.text.strip() for l in merged if l.text.strip()]

    no: Optional[int] = None
    total: Optional[int] = None
    qtype: Optional[str] = None
    answer = ""
    analysis = ""
    stem_parts: List[str] = []
    options: List[M.Option] = []
    flags: List[str] = []

    in_analysis = False
    seen_option = False

    for idx, t in enumerate(texts):
        if _is_noise(t):
            continue

        # 答案 / 解析优先剥离，避免污染选项。
        # 判定条件：还没出现选项，或答案内容很短（长文本更可能是题干里的「答案」二字）。
        m = _ANS_RE.match(t)
        if m and (not seen_option or len(m.group(1)) <= 12):
            val = m.group(1).strip()
            if val:
                answer = val
            continue
        m = _ANA_RE.match(t)
        if m:
            in_analysis = True
            if m.group(1).strip():
                analysis = m.group(1).strip()
            continue
        if in_analysis:
            analysis += t
            continue

        # 题号行 / 题型行
        if idx < 3:
            n, tot = ocr_mod.parse_question_no(t)
            if n is not None and len(t) <= 40:
                no = n
                total = tot
                qt = ocr_mod.parse_qtype(t)
                if qt:
                    qtype = qt
                continue
            qt = ocr_mod.parse_qtype(t)
            if qt and len(t) <= 16:
                qtype = qt
                continue

        opt = _match_option(t)
        if opt:
            seen_option = True
            options.append(M.Option(label=opt[0], text=opt[1]))
            continue

        if options:
            # 选项折行：并入上一个选项
            options[-1].text = (options[-1].text + t).strip()
        else:
            stem_parts.append(t)

    stem = "".join(stem_parts).strip()
    # 题干里残留的题号前缀（如 "43. "）去掉
    stem = re.sub(r"^\s*\d{1,4}\s*[.．、)）]\s*", "", stem)

    # 题型以画面题号行为准；读不到时按正文与选项推断
    final_qtype = qtype or M.infer_qtype("".join(texts), options)

    if options:
        # 选项字母缺失/重复修正：按出现顺序重排 A、B、C…
        labels = [o.label for o in options]
        if labels != sorted(labels) or len(set(labels)) != len(labels):
            flags.append("option_labels_fixed")
            for i, o in enumerate(options):
                o.label = M.OPTION_LABELS[i] if i < len(M.OPTION_LABELS) else o.label
    elif final_qtype == M.JUDGE:
        # 判断题页面常只有「正确 / 错误」两个按钮，没有 A/B 标记。
        # 统一补成标准选项，答题卡与答案区才能正常渲染。
        # 这是确定性归一化而非存疑信号，因此不打 flag，避免污染质检的「存疑」计数。
        options = [M.Option(label="A", text="正确"), M.Option(label="B", text="错误")]

    confs = [l.conf for l in merged if l.text.strip()]
    conf = sum(confs) / len(confs) if confs else 0.0

    if not stem:
        flags.append("empty_stem")
    if not options and final_qtype in (M.SINGLE, M.MULTI, M.JUDGE):
        flags.append("no_options")
    if conf < 0.70:
        flags.append("low_conf")

    return {
        "no": no,
        "total": total,
        "qtype": final_qtype,
        "stem": stem,
        "options": options,
        "answer": answer,
        "analysis": analysis,
        "conf": round(conf, 3),
        "flags": flags,
        "raw": "\n".join(texts),
    }


def transcribe_dir(q_dir: str, engine: Optional[ocr_mod.OCREngine] = None,
                   segs: Optional[List] = None, log=print) -> List[M.Question]:
    """批量转写题目图目录，返回 Question 列表。"""
    engine = engine or ocr_mod.OCREngine()
    if not engine.available():
        raise RuntimeError("转写需要 OCR 引擎")

    seg_by_no = {s.no: s for s in (segs or [])}
    out: List[M.Question] = []
    files = sorted(f for f in os.listdir(q_dir) if f.lower().endswith((".jpg", ".png")))
    for fn in files:
        m = re.match(r"^(\d+)", fn)
        if not m:
            continue
        file_no = int(m.group(1))
        fp = os.path.join(q_dir, fn)
        try:
            lines = engine.read(fp)
        except Exception as exc:  # noqa: BLE001
            log("第 %d 题识别失败: %s" % (file_no, exc))
            continue
        d = parse_lines(lines)
        # 题号以画面为准；画面读不到时退回文件名
        no = d["no"] or file_no
        seg = seg_by_no.get(file_no)
        q = M.Question(
            no=no,
            qtype=d["qtype"],
            stem=d["stem"],
            options=d["options"],
            answer=d["answer"],
            analysis=d["analysis"],
            t=seg.t_rep if seg else 0.0,
            image=os.path.join("q", fn),
            conf=d["conf"],
            flags=list(d["flags"]),
            raw=d["raw"],
        )
        if no != file_no:
            q.add_flag("no_mismatch")   # 画面题号与文件名不符，需复核
        if seg:
            for f in seg.flags:
                q.add_flag(f)
        for p in M.validate(q):
            q.add_flag("invalid:" + p)
        out.append(q)
    log("转写完成 %d 题" % len(out))
    return out


def transcribe_with_vision(q_dir: str, no_list: List[int], work_dir: str,
                           log=print) -> List[M.Question]:
    """外部转写结果导入。

    视觉模型子代理把结果写成 JSONL（格式见 references/vision-review.md），
    本函数负责读取并与 OCR 结果融合。不直接调用模型，保持技能离线可跑。
    """
    path = os.path.join(work_dir, "vision.jsonl")
    if not os.path.exists(path):
        return []
    qs: List[M.Question] = []
    import json

    with open(path, encoding="utf-8") as f:
        raw_lines = f.readlines()
    for line in raw_lines:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if no_list and d.get("no") not in no_list:
            continue
        q = M.Question.from_dict(d)
        q.add_flag("vision")
        qs.append(q)
    log("导入视觉复核结果 %d 题" % len(qs))
    return qs
