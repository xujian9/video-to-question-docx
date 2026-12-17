# -*- coding: utf-8 -*-
"""OCR 引擎封装。

引擎优先级：
    1. RapidOCR（onnxruntime）—— 离线、免费、中文印刷体强，带逐行置信度；
    2. 无引擎 —— 降级为「外部转写」模式：只负责出图，由视觉模型子代理读图。

统一输出 OCRLine：文本 + 置信度 + 包围盒。包围盒是后续「按行切题干/选项」
和「题号行定位」的基础，不能丢。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np


@dataclass
class OCRLine:
    """一行 OCR 结果。"""

    text: str
    conf: float = 1.0
    box: Tuple[int, int, int, int] = (0, 0, 0, 0)  # x0, y0, x1, y1（像素）

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2

    @property
    def height(self) -> int:
        return max(1, self.box[3] - self.box[1])


class OCREngine:
    """OCR 引擎门面。构造时惰性加载模型，避免无谓的冷启动开销。"""

    def __init__(self, prefer: str = "auto"):
        self._engine = None
        self._name = "none"
        self._prefer = prefer

    # ---------- 生命周期 ----------
    @property
    def name(self) -> str:
        if self._engine is None:
            self._load()
        return self._name

    def available(self) -> bool:
        try:
            return self.name != "none"
        except Exception:
            return False

    def _load(self) -> None:
        if self._prefer in ("auto", "rapidocr"):
            try:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore

                self._engine = RapidOCR()
                self._name = "rapidocr"
                return
            except Exception:
                pass
            try:
                from rapidocr import RapidOCR  # type: ignore

                self._engine = RapidOCR()
                self._name = "rapidocr"
                return
            except Exception:
                pass
        self._engine = None
        self._name = "none"

    # ---------- 识别 ----------
    def read(self, image_path: str) -> List[OCRLine]:
        """识别一张图片，返回按阅读顺序（自上而下、自左而右）排序的行。"""
        if self._engine is None:
            self._load()
        if self._engine is None:
            raise RuntimeError(
                "未安装 OCR 引擎。请执行: python -m pip install rapidocr-onnxruntime"
            )

        result = self._engine(image_path)
        # RapidOCR 返回 (result, elapse)；不同版本 result 可能为 None
        if isinstance(result, tuple):
            result = result[0]
        if not result:
            return []

        lines: List[OCRLine] = []
        for item in result:
            try:
                box, text, conf = item[0], item[1], item[2]
            except Exception:
                continue
            text = (text or "").strip()
            if not text:
                continue
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            lines.append(
                OCRLine(
                    text=text,
                    conf=float(conf) if conf is not None else 1.0,
                    box=(int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))),
                )
            )
        return sort_reading_order(lines)

    def read_text(self, image_path: str, sep: str = "\n") -> str:
        return sep.join(l.text for l in self.read(image_path))


def sort_reading_order(lines: List[OCRLine], line_tol: float = 0.5) -> List[OCRLine]:
    """按阅读顺序排序。

    先按 y 分行（同一行的 y 差值小于行高的一半视为同行），行内按 x 排序。
    单纯按 y 排序会把同一行的多个文本块打散。
    """
    if not lines:
        return []
    lines = sorted(lines, key=lambda l: (l.box[1], l.box[0]))
    rows: List[List[OCRLine]] = []
    for ln in lines:
        placed = False
        for row in rows:
            ref = row[0]
            tol = max(ref.height, ln.height) * line_tol
            if abs(ln.cy - ref.cy) <= tol:
                row.append(ln)
                placed = True
                break
        if not placed:
            rows.append([ln])
    for row in rows:
        row.sort(key=lambda l: l.box[0])
    rows.sort(key=lambda r: min(l.box[1] for l in r))
    return [l for r in rows for l in r]


def merge_same_row(lines: List[OCRLine], gap_ratio: float = 1.6) -> List[OCRLine]:
    """把同一视觉行上的多个文本块合并成一行。

    OCR 常把 "A. 选项文字" 拆成 "A." 和 "选项文字" 两块，不合并会导致
    选项解析失败。gap_ratio 为块间距相对行高的倍数阈值。
    """
    ordered = sort_reading_order(lines)
    if not ordered:
        return []
    merged: List[OCRLine] = [ordered[0]]
    for ln in ordered[1:]:
        prev = merged[-1]
        same_row = abs(ln.cy - prev.cy) <= max(prev.height, ln.height) * 0.5
        gap = ln.box[0] - prev.box[2]
        if same_row and gap <= max(prev.height, ln.height) * gap_ratio:
            text = prev.text + (" " if gap > prev.height * 0.3 else "") + ln.text
            merged[-1] = OCRLine(
                text=text,
                conf=min(prev.conf, ln.conf),
                box=(
                    min(prev.box[0], ln.box[0]),
                    min(prev.box[1], ln.box[1]),
                    max(prev.box[2], ln.box[2]),
                    max(prev.box[3], ln.box[3]),
                ),
            )
        else:
            merged.append(ln)
    return merged


# ---------------- 题号解析 ----------------

# 常见题号样式：第43/90题、第 43 题、43/90、43.、43、(43)、Question 43
_NO_PATTERNS = [
    re.compile(r"第\s*(\d{1,4})\s*/\s*(\d{1,4})\s*题"),
    re.compile(r"第\s*(\d{1,4})\s*题"),
    re.compile(r"(?:题号|题目)\s*[:：]?\s*(\d{1,4})"),
    re.compile(r"^\s*(\d{1,4})\s*/\s*(\d{1,4})\s*$"),
    re.compile(r"^\s*(\d{1,4})\s*[.、．)）]\s*"),
    re.compile(r"^\s*[\(（]\s*(\d{1,4})\s*[\)）]"),
    re.compile(r"(?:Q|Question)\s*\.?\s*(\d{1,4})", re.I),
]

# 题型关键词
_TYPE_PATTERNS = [
    (re.compile(r"单\s*选"), "单选"),
    (re.compile(r"多\s*选"), "多选"),
    (re.compile(r"判\s*断"), "判断"),
    (re.compile(r"填\s*空"), "填空"),
    (re.compile(r"简\s*答"), "简答"),
    (re.compile(r"不定项"), "多选"),
]


def parse_question_no(text: str) -> Tuple[Optional[int], Optional[int]]:
    """从一行文本里解析 (题号, 总题数)。解析不出返回 (None, None)。"""
    t = text.strip()
    for i, pat in enumerate(_NO_PATTERNS):
        m = pat.search(t)
        if not m:
            continue
        no = int(m.group(1))
        total = int(m.group(2)) if (i in (0, 3) and m.lastindex and m.lastindex >= 2) else None
        return no, total
    return None, None


def parse_qtype(text: str) -> Optional[str]:
    for pat, name in _TYPE_PATTERNS:
        if pat.search(text):
            return name
    return None


def is_no_line(text: str) -> bool:
    """判断一行是否是题号行（题号 + 题型 的组合行）。"""
    no, _ = parse_question_no(text)
    return no is not None
