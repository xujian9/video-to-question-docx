# -*- coding: utf-8 -*-
"""题目数据模型与校验。

全流程以 Question 为唯一中间表示（IR）：探测、切题、转写、渲染、质检都围绕它。
落盘格式为 JSON Lines（每题一行），便于增量重跑与人工修补。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional

# 题型枚举
SINGLE = "单选"
MULTI = "多选"
JUDGE = "判断"
FILL = "填空"
SHORT = "简答"
UNKNOWN = "未知"

QTYPE_ORDER = [SINGLE, MULTI, JUDGE, FILL, SHORT, UNKNOWN]

OPTION_LABELS = "ABCDEFGH"

# 答案分隔符，用于把答案字符串拆成选项字母
_ANS_SPLIT = re.compile(r"[\s,，、;；/]+")


@dataclass
class Option:
    """单个选项。"""

    label: str = ""
    text: str = ""

    def to_dict(self) -> Dict:
        return asdict(self)


@dataclass
class Question:
    """一道题目的完整结构。"""

    no: int = 0                      # 题号（以画面为准）
    qtype: str = UNKNOWN             # 题型
    stem: str = ""                   # 题干
    options: List[Option] = field(default_factory=list)
    answer: str = ""                 # 答案，如 "B" / "ABC" / "正确"；视频无答案时留空
    analysis: str = ""               # 解析，视频里有才填
    t: float = 0.0                   # 代表帧时间点（秒）
    image: str = ""                  # 题目裁切图相对路径
    conf: float = 1.0                # OCR 平均置信度
    flags: List[str] = field(default_factory=list)  # 质检标记
    raw: str = ""                    # OCR 原始文本，便于回溯

    # ---------- 便捷属性 ----------
    @property
    def option_texts(self) -> List[str]:
        return [o.text for o in self.options]

    @property
    def answer_letters(self) -> List[str]:
        """把答案规范成选项字母列表。"""
        a = (self.answer or "").strip()
        if not a:
            return []
        if self.qtype == JUDGE:
            return []
        parts = [p for p in _ANS_SPLIT.split(a) if p]
        letters: List[str] = []
        for p in parts:
            p = p.strip().upper().strip(".")
            if len(p) == 1 and p in OPTION_LABELS:
                letters.append(p)
            elif len(p) > 1 and all(c in OPTION_LABELS for c in p):
                letters.extend(list(p))
        # 去重且保持字母序
        return sorted(set(letters))

    @property
    def is_judge(self) -> bool:
        return self.qtype == JUDGE

    def add_flag(self, f: str) -> None:
        if f not in self.flags:
            self.flags.append(f)

    # ---------- 序列化 ----------
    def to_dict(self) -> Dict:
        d = asdict(self)
        d["options"] = [o.to_dict() for o in self.options]
        return d

    @classmethod
    def from_dict(cls, d: Dict) -> "Question":
        opts = [Option(**o) if isinstance(o, dict) else Option(label="", text=str(o))
                for o in d.get("options", [])]
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        payload = {k: v for k, v in d.items() if k in known and k != "options"}
        q = cls(**payload)
        q.options = opts
        return q


# ---------------- 校验 ----------------

def validate(q: Question) -> List[str]:
    """对单题做结构校验，返回问题描述列表（空表示通过）。"""
    problems: List[str] = []
    if not q.stem.strip():
        problems.append("题干为空")
    if q.qtype in (SINGLE, MULTI):
        if len(q.options) < 2:
            problems.append("选择题选项不足 2 个")
        labels = [o.label for o in q.options]
        if len(set(labels)) != len(labels):
            problems.append("选项字母重复")
        if labels and labels != sorted(labels):
            problems.append("选项字母未按序")
        empty = [o.label for o in q.options if not o.text.strip()]
        if empty:
            problems.append("选项内容为空: %s" % "".join(empty))
    if q.qtype == JUDGE:
        texts = [o.text.strip() for o in q.options]
        if texts and not any(t in ("正确", "错误", "对", "错", "√", "×") for t in texts):
            problems.append("判断题选项不是 正确/错误")
    if q.answer and q.qtype in (SINGLE, MULTI):
        letters = q.answer_letters
        valid = {o.label for o in q.options}
        bad = [c for c in letters if c not in valid]
        if not letters:
            problems.append("答案无法解析为选项字母: %s" % q.answer)
        elif bad:
            problems.append("答案含不存在的选项: %s" % "".join(bad))
        if q.qtype == SINGLE and len(letters) > 1:
            problems.append("单选题答案超过 1 个")
    return problems


def load_questions(path: str) -> List[Question]:
    """从 JSONL 或 JSON 数组读取题目。"""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        text = f.read().strip()
    if not text:
        return []
    if text.startswith("["):
        return [Question.from_dict(d) for d in json.loads(text)]
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            out.append(Question.from_dict(json.loads(line)))
    return out


def save_questions(path: str, questions: List[Question]) -> None:
    """写出 JSONL（每题一行）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for q in sorted(questions, key=lambda x: x.no):
            f.write(json.dumps(q.to_dict(), ensure_ascii=False) + "\n")


def merge_questions(a: List[Question], b: List[Question]) -> List[Question]:
    """按题号合并两份结果，同题号取质量更高者。

    质量评分 = OCR 置信度 * 有效字数权重 - 缺项惩罚。
    用于「本地 OCR 结果」与「视觉模型复核结果」的融合。
    """
    def score(q: Question) -> float:
        s = q.conf * 100.0
        s += min(len(q.stem), 200) * 0.1
        s += len(q.options) * 3.0
        s -= len(validate(q)) * 15.0
        if q.answer:
            s += 5.0
        return s

    best: Dict[int, Question] = {}
    for q in list(a) + list(b):
        if q.no <= 0:
            continue
        cur = best.get(q.no)
        if cur is None or score(q) > score(cur):
            best[q.no] = q
    return [best[k] for k in sorted(best)]


def infer_qtype(text: str, options: List[Option]) -> str:
    """根据 OCR 文本与选项推断题型。"""
    head = text[:60]
    for key, val in (("单选题", SINGLE), ("多选题", MULTI), ("判断题", JUDGE),
                     ("填空题", FILL), ("简答题", SHORT),
                     ("单选", SINGLE), ("多选", MULTI), ("判断", JUDGE),
                     ("填空", FILL), ("简答", SHORT)):
        if key in head:
            return val
    texts = [o.text.strip() for o in options]
    if len(texts) == 2 and set(texts) <= {"正确", "错误", "对", "错", "√", "×"}:
        return JUDGE
    if len(options) >= 2:
        return SINGLE
    if not options:
        return FILL if "____" in text or "___" in text else SHORT
    return UNKNOWN
