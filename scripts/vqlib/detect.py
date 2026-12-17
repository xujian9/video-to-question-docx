# -*- coding: utf-8 -*-
"""版式探测：自动定位「题号行」与「正文区」。

旧做法要求人工看采样帧、目测题号行坐标，误差大且换版式就得重测。
本模块用 OCR 在若干采样帧里找出题号行，取其包围盒的中位数作为稳定坐标，
并据此推导正文区（题号行以下、导航栏右侧、画面右边缘）。

探测结果落盘为 layout.json，后续所有阶段共用；人工可用 --box 覆盖。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Tuple

from . import ocr as ocr_mod
from . import video as video_mod


@dataclass
class Layout:
    """版式坐标（源视频像素）。"""

    width: int = 0
    height: int = 0
    # 题号行区域，用于连续采样读题号
    no_box: Tuple[int, int, int, int] = (0, 0, 0, 0)      # x0, y0, x1, y1
    # 正文区，用于导出题目裁切图
    body_box: Tuple[int, int, int, int] = (0, 0, 0, 0)
    total: int = 0                # 总题数（画面写的 N/M）
    no_style: str = ""            # 识别到的题号样式
    qtype_seen: List[str] = None  # 采样中见到的题型
    confidence: float = 0.0       # 探测置信度 0~1
    source: str = "auto"          # auto / manual

    def __post_init__(self):
        if self.qtype_seen is None:
            self.qtype_seen = []

    def to_dict(self) -> Dict:
        d = asdict(self)
        d["no_box"] = list(self.no_box)
        d["body_box"] = list(self.body_box)
        return d

    @classmethod
    def load(cls, path: str) -> "Layout":
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        d["no_box"] = tuple(d.get("no_box", (0, 0, 0, 0)))
        d["body_box"] = tuple(d.get("body_box", (0, 0, 0, 0)))
        return cls(**d)

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)


def detect(video: str, work_dir: str, n_samples: int = 14,
           engine: Optional[ocr_mod.OCREngine] = None) -> Layout:
    """自动探测版式。

    步骤：
      1. 等间隔抽 n_samples 帧；
      2. 逐帧 OCR，找含题号的行；
      3. 对题号行包围盒取中位数（抗地址栏显隐造成的整体位移）；
      4. 正文区 = 题号行顶边略上 ~ 画面底（留白可配），左起导航栏右缘，右到画面边缘。
    """
    meta = video_mod.probe(video)
    engine = engine or ocr_mod.OCREngine()
    if not engine.available():
        raise RuntimeError("版式自动探测需要 OCR 引擎；请安装 rapidocr-onnxruntime 或手工指定 --box")

    probe_dir = os.path.join(work_dir, "probe")
    os.makedirs(probe_dir, exist_ok=True)
    times = video_mod.sample_times(meta.duration, n_samples)
    frames = video_mod.grab_frames_batch(video, times, probe_dir, prefix="p")

    no_boxes: List[Tuple[int, int, int, int]] = []
    totals: List[int] = []
    qtypes: List[str] = []
    left_edges: List[int] = []
    styles: Dict[str, int] = {}
    hits = 0

    for fp in frames:
        try:
            lines = engine.read(fp)
        except Exception:
            continue
        found = False
        for ln in lines:
            no, total = ocr_mod.parse_question_no(ln.text)
            if no is None:
                continue
            # 排除正文里的序号：题号行通常靠上且短
            if len(ln.text) > 40:
                continue
            found = True
            no_boxes.append(ln.box)
            if total:
                totals.append(total)
            qt = ocr_mod.parse_qtype(ln.text)
            if qt and qt not in qtypes:
                qtypes.append(qt)
            styles[ln.text[:12]] = styles.get(ln.text[:12], 0) + 1
            break
        if found:
            hits += 1
        # 正文左缘：取所有文本块最左 x 的较小分位，避开导航栏
        xs = sorted(l.box[0] for l in lines if l.text.strip())
        if xs:
            left_edges.append(xs[max(0, len(xs) // 6)])

    if not no_boxes:
        raise RuntimeError(
            "未能在采样帧中识别到题号行。\n"
            "请用 ViewImage 查看 %s 下的采样帧，确认题号样式后手工指定：\n"
            "  --no-box x0,y0,x1,y1 （题号行）  --body-box x0,y0,x1,y1 （正文区）" % probe_dir
        )

    # 中位数聚合，抗抖动
    def med(vals: List[int]) -> int:
        s = sorted(vals)
        return int(s[len(s) // 2])

    x0 = med([b[0] for b in no_boxes])
    y0 = med([b[1] for b in no_boxes])
    x1 = med([b[2] for b in no_boxes])
    y1 = med([b[3] for b in no_boxes])
    # 题号行上下各扩一点，覆盖地址栏显隐两种版式
    h = max(8, y1 - y0)
    no_box = (max(0, x0 - h), max(0, y0 - h), min(meta.width, x1 + h * 2),
              min(meta.height, y1 + h))

    body_left = min(left_edges) if left_edges else 0
    body_left = max(0, min(body_left, x0) - h)
    body_box = (body_left, max(0, y0 - h), meta.width, meta.height)

    total = max(totals) if totals else 0
    style = max(styles.items(), key=lambda kv: kv[1])[0] if styles else ""

    return Layout(
        width=meta.width,
        height=meta.height,
        no_box=no_box,
        body_box=body_box,
        total=total,
        no_style=style,
        qtype_seen=qtypes,
        confidence=round(hits / max(1, len(frames)), 3),
        source="auto",
    )


def from_manual(video: str, no_box: Optional[str], body_box: Optional[str],
                total: int = 0) -> Layout:
    """由人工指定坐标构造版式。box 形如 x0,y0,x1,y1。"""
    meta = video_mod.probe(video)

    def parse(s: Optional[str], default):
        if not s:
            return default
        v = [int(x) for x in s.replace("，", ",").split(",")]
        if len(v) != 4:
            raise ValueError("box 需要 4 个整数: x0,y0,x1,y1")
        return (v[0], v[1], v[2], v[3])

    return Layout(
        width=meta.width,
        height=meta.height,
        no_box=parse(no_box, (0, 0, meta.width, max(40, meta.height // 8))),
        body_box=parse(body_box, (0, 0, meta.width, meta.height)),
        total=total,
        source="manual",
        confidence=1.0,
    )
