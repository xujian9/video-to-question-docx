# -*- coding: utf-8 -*-
"""交付前质检。

质检不是「看一眼觉得没问题」，而是可重复执行的检查项 + 可量化阈值。
输出 qc.json（机器可读）与 summary_lines（进 Word 附录）。

检查项：
    1. 题号连续性      —— 缺号、断号、重复
    2. 结构完整性      —— 题干空、选项缺失、选项字母异常
    3. 答案合法性      —— 答案指向不存在的选项、单选题多答案
    4. 重复题干        —— 同一题干多次出现（可能是识别错，也可能是样题本身重复）
    5. OCR 置信度      —— 低于阈值的题清单
    6. 内容异常        —— 题干过短、含乱码、含残留题号
    7. 覆盖率          —— 实际题数 / 视频里声明的总题数
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from typing import Dict, List, Optional

from . import model as M

_GARBAGE_RE = re.compile(r"[\uFFFD\u25A1]{2,}|[\x00-\x08\x0b\x0c\x0e-\x1f]")
_LEFTOVER_NO_RE = re.compile(r"^\s*\d{1,4}\s*[.．、)）]\s*\d")


def run_qc(questions: List[M.Question], total_declared: int = 0,
           low_conf_threshold: float = 0.70) -> Dict:
    """执行全量质检，返回报告字典。"""
    qs = sorted(questions, key=lambda x: x.no)
    issues: List[Dict] = []
    detail: List[str] = []

    nos = [q.no for q in qs]
    dup_nos = [n for n, c in Counter(nos).items() if c > 1]
    max_no = max(nos) if nos else 0
    total = total_declared or max_no
    missing = [n for n in range(1, total + 1) if n not in set(nos)]

    if missing:
        issues.append({"type": "missing", "count": len(missing), "nos": missing[:200]})
        detail.append("缺号 %d 个：%s%s" % (
            len(missing), _fmt_range(missing),
            " …" if len(missing) > 40 else ""))
    if dup_nos:
        issues.append({"type": "duplicate_no", "count": len(dup_nos), "nos": dup_nos})
        detail.append("重复题号：%s" % _fmt_range(dup_nos))

    # 结构与内容
    for q in qs:
        probs = M.validate(q)
        for p in probs:
            issues.append({"type": "structure", "no": q.no, "msg": p})
            detail.append("第 %d 题：%s" % (q.no, p))
        if q.conf < low_conf_threshold:
            issues.append({"type": "low_conf", "no": q.no, "conf": q.conf})
            detail.append("第 %d 题：OCR 置信度 %.2f 偏低，建议人工/视觉复核" % (q.no, q.conf))
        if len(q.stem.strip()) < 4:
            issues.append({"type": "short_stem", "no": q.no})
            detail.append("第 %d 题：题干过短（%r），疑似漏识别" % (q.no, q.stem[:20]))
        if _GARBAGE_RE.search(q.stem) or any(_GARBAGE_RE.search(o.text) for o in q.options):
            issues.append({"type": "garbage", "no": q.no})
            detail.append("第 %d 题：含乱码字符" % q.no)
        if _LEFTOVER_NO_RE.search(q.stem):
            issues.append({"type": "leftover_no", "no": q.no})
            detail.append("第 %d 题：题干疑似残留题号前缀" % q.no)
        for f in q.flags:
            if f in ("retake", "no_mismatch", "few_samples"):
                issues.append({"type": f, "no": q.no})
                detail.append("第 %d 题：%s" % (q.no, _flag_text(f)))

    # 重复题干
    stem_counter = Counter(_norm(q.stem) for q in qs if q.stem.strip())
    dups = [s for s, c in stem_counter.items() if c > 1]
    for s in dups:
        nos_of = [q.no for q in qs if _norm(q.stem) == s]
        issues.append({"type": "duplicate_stem", "nos": nos_of, "stem": s[:40]})
        detail.append("重复题干（题号 %s）：%s…" % (
            "、".join(str(n) for n in nos_of), s[:30]))

    # 答案统计
    with_ans = [q for q in qs if q.answer]
    bad_ans = [q.no for q in with_ans if any(
        p.startswith("答案") for p in M.validate(q))]

    coverage = round(len(qs) / total, 4) if total else 1.0
    qtype_count = Counter(q.qtype for q in qs)

    summary_lines = [
        "题目总数：%d（视频声明 %d，覆盖率 %.1f%%）" % (len(qs), total, coverage * 100),
        "题型分布：%s" % ("　".join("%s %d" % (k, v) for k, v in
                                   sorted(qtype_count.items(),
                                          key=lambda kv: M.QTYPE_ORDER.index(kv[0])
                                          if kv[0] in M.QTYPE_ORDER else 99)) or "—"),
        "含答案题目：%d%s" % (len(with_ans),
                             "（答案异常 %d 题）" % len(bad_ans) if bad_ans else ""),
        "缺号：%s" % (_fmt_range(missing) if missing else "无"),
        "重复题号：%s" % (_fmt_range(dup_nos) if dup_nos else "无"),
        "重复题干：%d 组%s" % (len(dups), "（需人工判定是否为样题本身重复）" if dups else ""),
        "低置信度题目：%d 题" % len([q for q in qs if q.conf < low_conf_threshold]),
        "存疑待复核：%d 题" % len([q for q in qs if q.flags]),
    ]

    passed = (not missing) and (not dup_nos) and (not bad_ans) and coverage >= 0.98
    return {
        "passed": passed,
        "total": len(qs),
        "total_declared": total,
        "coverage": coverage,
        "missing": missing,
        "duplicate_no": dup_nos,
        "duplicate_stem": [{"nos": i["nos"], "stem": i["stem"]}
                           for i in issues if i["type"] == "duplicate_stem"],
        "with_answer": len(with_ans),
        "bad_answer": bad_ans,
        "low_conf": [q.no for q in qs if q.conf < low_conf_threshold],
        "flagged": [q.no for q in qs if q.flags],
        "qtype_count": dict(qtype_count),
        "issues": issues,
        "summary_lines": summary_lines,
        "detail": detail,
    }


def _norm(s: str) -> str:
    return re.sub(r"[\s　]+", "", s or "")


def _fmt_range(nums: List[int]) -> str:
    """把题号列表压成区间形式：1-5, 9, 12-14。"""
    if not nums:
        return "无"
    nums = sorted(set(nums))
    parts: List[str] = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
            continue
        parts.append(str(start) if start == prev else "%d-%d" % (start, prev))
        start = prev = n
    parts.append(str(start) if start == prev else "%d-%d" % (start, prev))
    return ", ".join(parts)


def _flag_text(flag: str) -> str:
    return {
        "retake": "代表帧可能落在翻页过渡区，建议重抽",
        "no_mismatch": "画面题号与文件名不一致，需回看原帧确认",
        "few_samples": "采样命中次数少，题号识别可能不稳",
        "low_conf": "OCR 置信度偏低",
        "option_labels_fixed": "选项字母已自动重排",
        "empty_stem": "题干为空",
        "no_options": "未识别到选项",
    }.get(flag, flag)


def save_qc(path: str, qc: Dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(qc, f, ensure_ascii=False, indent=2)


def print_qc(qc: Dict, log=print) -> None:
    log("=" * 56)
    log("质检结果：%s" % ("通过" if qc["passed"] else "存在待处理项"))
    for ln in qc["summary_lines"]:
        log("  " + ln)
    if qc["detail"]:
        log("-" * 56)
        for d in qc["detail"][:40]:
            log("  · " + d)
        if len(qc["detail"]) > 40:
            log("  … 其余 %d 条见 qc.json" % (len(qc["detail"]) - 40))
    log("=" * 56)
