# -*- coding: utf-8 -*-
"""切题：建立「题号 -> 时间点」映射。

核心思路（继承旧技能并升级）：
  * 锚点仍然是画面上的题号，而不是像素相似度 —— 手拍抖动会让相似度失效；
  * 旧做法把题号行拼成对照表交给子代理读，慢且消耗额度；
    本实现直接用本地 OCR 批量读题号行，全自动、零额度、可复现；
  * 每个题号取其所有采样时间的**中位数**作为代表帧 —— 离换题边界最远，
    最不容易抽到翻页/滑动过渡帧；
  * 同时用「场景切换检测」交叉校验：OCR 读出的题号跳变点应当与画面突变点吻合，
    不吻合的进 flags 交由质检复核。

产出 segment.json：
    {"map": {"1": 12.4, ...}, "total": 90, "missing": [...], "segments": [...]}
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import ocr as ocr_mod
from . import video as video_mod
from .detect import Layout


@dataclass
class Segment:
    """一题在视频中的时间区间。"""

    no: int
    t_start: float
    t_end: float
    t_rep: float           # 代表帧时间（中位数）
    samples: int = 0       # 采样命中数
    conf: float = 1.0      # 该题号 OCR 平均置信度
    qtype: str = ""
    flags: List[str] = field(default_factory=list)

    @property
    def dwell(self) -> float:
        return max(0.0, self.t_end - self.t_start)

    def to_dict(self) -> Dict:
        return {
            "no": self.no,
            "t_start": round(self.t_start, 3),
            "t_end": round(self.t_end, 3),
            "t_rep": round(self.t_rep, 3),
            "samples": self.samples,
            "conf": round(self.conf, 3),
            "qtype": self.qtype,
            "flags": self.flags,
        }


def scan_numbers(
    video: str,
    layout: Layout,
    work_dir: str,
    fps: float = 2.5,
    scale: float = 3.0,
    engine: Optional[ocr_mod.OCREngine] = None,
    t_from: float = 0.0,
    t_to: Optional[float] = None,
    log=print,
) -> List[Dict]:
    """连续采样题号行并 OCR，返回 [{t, no, total, qtype, conf}]。

    只裁题号行这一小条再放大识别，比整帧 OCR 快一个数量级。
    t_from / t_to 限定扫描区间：缺号补救时只重扫局部，不重解码全片。
    """
    engine = engine or ocr_mod.OCREngine()
    if not engine.available():
        raise RuntimeError("建立题号映射需要 OCR 引擎")

    x0, y0, x1, y1 = layout.no_box
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    strip_dir = os.path.join(work_dir, "strips")
    os.makedirs(strip_dir, exist_ok=True)
    for f in os.listdir(strip_dir):
        if f.endswith(".jpg"):
            os.remove(os.path.join(strip_dir, f))

    # ffmpeg 的 fps 滤镜从 0 开始编号；裁切与放大一次完成
    sw, sh = int(w * scale), int(h * scale)
    n = video_mod.grab_frames_fps(
        video, strip_dir, fps=fps, crop=(x0, y0, w, h), scale=(sw, sh),
        prefix="s", t_from=t_from, t_to=t_to,
    )
    if not n:
        raise RuntimeError("题号行抽帧失败，请检查视频与 ffmpeg")
    log("题号行采样 %d 帧 (fps=%s%s)" % (
        n, fps, "，区间 %.1f~%s 秒" % (t_from, t_to) if (t_from or t_to) else ""))

    samples: List[Dict] = []
    files = sorted(f for f in os.listdir(strip_dir) if f.endswith(".jpg"))
    for i, fn in enumerate(files, start=1):
        t = video_mod.frame_time(i, fps, base=t_from)
        if t_to is not None and t > t_to:
            continue
        fp = os.path.join(strip_dir, fn)
        try:
            lines = engine.read(fp)
        except Exception:
            continue
        if not lines:
            continue
        # 题号行可能被切成多块，合并后再解析
        merged = ocr_mod.merge_same_row(lines)
        text = " ".join(l.text for l in merged)
        no, total = ocr_mod.parse_question_no(text)
        if no is None:
            continue
        samples.append(
            {
                "t": round(t, 3),
                "no": no,
                "total": total or 0,
                "qtype": ocr_mod.parse_qtype(text) or "",
                "conf": round(min(l.conf for l in merged), 3),
            }
        )
    log("识别到题号采样点 %d 个" % len(samples))
    return samples


def build_segments(samples: List[Dict], total: int = 0,
                   min_samples: int = 1, log=print) -> Tuple[List[Segment], List[int]]:
    """由采样点聚合成题目区间。

    规则：
      * 同一题号的采样点聚成一簇，取时间中位数为代表帧；
      * 区间边界取相邻题号切换点的中点；
      * 只出现 1 次且置信度低的题号标记 suspicious，交质检复核。
    """
    by_no: Dict[int, List[Dict]] = defaultdict(list)
    for s in samples:
        by_no[s["no"]].append(s)

    if not by_no:
        return [], list(range(1, total + 1)) if total else []

    nos = sorted(by_no)
    total = total or max(nos)

    # 切换点：相邻题号之间的分界
    cuts: List[Tuple[int, int, float]] = []  # (前题号, 后题号, 分界时间)
    for a, b in zip(nos, nos[1:]):
        ta = max(s["t"] for s in by_no[a])
        tb = min(s["t"] for s in by_no[b])
        cuts.append((a, b, (ta + tb) / 2))

    segs: List[Segment] = []
    for idx, no in enumerate(nos):
        pts = sorted(by_no[no], key=lambda s: s["t"])
        ts = [p["t"] for p in pts]
        t_rep = ts[len(ts) // 2]
        t_start = cuts[idx - 1][2] if idx > 0 else max(0.0, ts[0] - 0.5)
        t_end = cuts[idx][2] if idx < len(cuts) else ts[-1] + 0.5
        conf = sum(p["conf"] for p in pts) / len(pts)
        qtype = next((p["qtype"] for p in pts if p["qtype"]), "")
        seg = Segment(no=no, t_start=t_start, t_end=t_end, t_rep=t_rep,
                      samples=len(pts), conf=conf, qtype=qtype)
        if len(pts) < min_samples:
            seg.flags.append("few_samples")
        if conf < 0.70:
            seg.flags.append("low_conf")
        segs.append(seg)

    missing = [n for n in range(1, total + 1) if n not in by_no]
    log("覆盖 %d/%d 题，缺号 %d 个" % (len(segs), total, len(missing)))
    return segs, missing


def verify_by_scene_change(video: str, layout: Layout, segs: List[Segment],
                           work_dir: str, log=print) -> None:
    """用画面突变检测交叉校验切题结果。

    在每个代表帧前后各取一帧，若两帧内容几乎一致，说明代表帧落在稳定区间；
    若差异很大，说明可能取到了翻页过渡帧，标记 retake。
    纯 PIL 实现，不依赖 OpenCV。
    """
    from PIL import Image, ImageChops, ImageStat

    chk_dir = os.path.join(work_dir, "verify")
    os.makedirs(chk_dir, exist_ok=True)
    bad = 0
    for seg in segs:
        if seg.dwell < 1.2:
            continue
        dt = min(0.45, seg.dwell / 4)
        ta, tb = max(0.0, seg.t_rep - dt), seg.t_rep + dt
        pa = os.path.join(chk_dir, "n%03d_a.jpg" % seg.no)
        pb = os.path.join(chk_dir, "n%03d_b.jpg" % seg.no)
        if not (video_mod.grab_frame(video, ta, pa) and video_mod.grab_frame(video, tb, pb)):
            continue
        try:
            ia = Image.open(pa).convert("L").crop(layout.body_box)
            ib = Image.open(pb).convert("L").crop(layout.body_box)
            if ia.size != ib.size:
                continue
            diff = ImageChops.difference(ia, ib)
            mean = sum(ImageStat.Stat(diff).mean) / len(ImageStat.Stat(diff).mean)
        except Exception:
            continue
        # 正文区平均灰度差 > 12 视为内容变化（翻页/滚动）
        if mean > 12.0:
            seg.flags.append("retake")
            bad += 1
        for p in (pa, pb):
            try:
                os.remove(p)
            except OSError:
                pass
    if bad:
        log("场景校验发现 %d 题代表帧可能落在过渡区，已标记 retake" % bad)
    else:
        log("场景校验通过：代表帧均落在稳定区间")


def save_segments(path: str, segs: List[Segment], missing: List[int],
                  total: int, samples: Optional[List[Dict]] = None) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    payload = {
        "total": total,
        "count": len(segs),
        "missing": missing,
        "map": {str(s.no): round(s.t_rep, 3) for s in segs},
        "segments": [s.to_dict() for s in segs],
    }
    if samples is not None:
        payload["samples"] = samples
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)


def load_segments(path: str) -> Tuple[List[Segment], List[int], int]:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    segs = [
        Segment(
            no=s["no"], t_start=s["t_start"], t_end=s["t_end"], t_rep=s["t_rep"],
            samples=s.get("samples", 0), conf=s.get("conf", 1.0),
            qtype=s.get("qtype", ""), flags=list(s.get("flags", [])),
        )
        for s in d.get("segments", [])
    ]
    return segs, list(d.get("missing", [])), int(d.get("total", 0))


def rescue_missing(video: str, layout: Layout, missing: List[int],
                   work_dir: str, engine: Optional[ocr_mod.OCREngine] = None,
                   fps: float = 5.0, log=print) -> List[Segment]:
    """缺号补救：提高采样率重扫，找回一闪而过的题。

    常见成因是题目停留太短（<0.5s）或题号行坐标漂移。提高 fps 后
    大概率能命中；若仍找不到，则判定为「视频里确实没停留」，不臆造内容。
    """
    if not missing:
        return []
    engine = engine or ocr_mod.OCREngine()
    log("缺号补救：%s，提高采样率到 %s fps 重扫" % (missing, fps))
    samples = scan_numbers(video, layout, work_dir, fps=fps, engine=engine, log=log)
    segs, still = build_segments(samples, total=0, log=log)
    got = {s.no for s in segs}
    rescued = [s for s in segs if s.no in set(missing)]
    log("补救成功 %d 题，仍缺 %s" % (len(rescued), still))
    return rescued
