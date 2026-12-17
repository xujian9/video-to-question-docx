# -*- coding: utf-8 -*-
"""导出题目裁切图。

裁切硬规则（继承自实战踩坑，违反会导致整批作废）：
  * 右侧一直取到视频右边缘 —— 题目长行会被裁掉尾字（实测丢 1~3 字/行）；
  * 左侧从导航栏右边界开始 —— 再往右会切掉题号和 A/B/C/D 字母；
  * 不要用「文字包围盒 + padding」自动裁切 —— 包围盒常落在正文左缘右侧，
    把题号和选项字母整体切掉；
  * 导出时放大 1.8~2.0 倍 —— 960p 录屏原尺寸下中文笔画糊，放大后识别率明显改善。

额外增强：
  * 自动剔除代表帧落在翻页过渡帧的情况：取代表帧前后若干候选帧，
    选「最清晰 + 与中位帧最接近」的一帧（拉普拉斯方差评清晰度，纯 PIL 实现）。
"""
from __future__ import annotations

import os
from typing import List, Optional, Tuple

from . import video as video_mod
from .detect import Layout
from .segment import Segment


def _laplacian_var(img) -> float:
    """用拉普拉斯算子的方差衡量清晰度。纯 PIL/numpy，无需 OpenCV。"""
    import numpy as np
    from PIL import Image, ImageFilter

    g = img.convert("L").filter(ImageFilter.FIND_EDGES)
    a = np.asarray(g, dtype=np.float32)
    return float(a.var())


def pick_best_frame(video: str, seg: Segment, out_path: str,
                    box: Tuple[int, int, int, int], scale: float = 1.9,
                    candidates: int = 5) -> bool:
    """在代表帧附近挑一帧最清晰的导出。

    候选点均匀分布在 [t_rep - dwell/4, t_rep + dwell/4] 内，
    这样既能避开换题边界，又能躲开滚动/翻页造成的运动模糊。
    """
    from PIL import Image

    span = min(0.8, max(0.2, seg.dwell / 4))
    ts: List[float] = []
    if candidates <= 1:
        ts = [seg.t_rep]
    else:
        for i in range(candidates):
            ts.append(max(0.0, seg.t_rep - span + (2 * span) * i / (candidates - 1)))

    tmp_dir = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(tmp_dir, exist_ok=True)
    # 候选帧放独立临时目录，绝不与正式产物混放 —— 否则残留文件会被
    # transcribe 当成题目图解析（文件名以 _cand_ 开头不会被正则命中，
    # 但会污染目录并误导人工复核）
    cand_dir = os.path.join(tmp_dir, "_cand")
    os.makedirs(cand_dir, exist_ok=True)
    best = None
    best_score = -1.0
    for t in ts:
        # 必须用 jpg：裁剪版 ffmpeg 常常不带 PNG 编码器，写 .png 会静默失败
        tmp = os.path.join(cand_dir, "%03d_%.2f.jpg" % (seg.no, t))
        if not video_mod.grab_frame(video, t, tmp, quality=1):
            continue
        try:
            im = Image.open(tmp).convert("RGB").crop(box)
            score = _laplacian_var(im)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            continue
        # 轻微偏向代表帧，避免选到内容已经切换的帧
        score *= 1.0 - min(0.3, abs(t - seg.t_rep) / max(0.5, span) * 0.3)
        if score > best_score:
            best_score = score
            best = (t, im, tmp)
        else:
            try:
                os.remove(tmp)
            except OSError:
                pass

    if best is None:
        _cleanup_cand(cand_dir)
        return False
    t, im, tmp = best
    if scale != 1.0:
        im = im.resize((int(im.width * scale), int(im.height * scale)),
                       Image.LANCZOS)
    im.save(out_path, quality=93)
    _cleanup_cand(cand_dir)
    seg.t_rep = round(t, 3)
    return True


def _cleanup_cand(cand_dir: str) -> None:
    """清空候选帧临时目录。"""
    if not os.path.isdir(cand_dir):
        return
    for fn in os.listdir(cand_dir):
        try:
            os.remove(os.path.join(cand_dir, fn))
        except OSError:
            pass
    try:
        os.rmdir(cand_dir)
    except OSError:
        pass


def export_all(video: str, layout: Layout, segs: List[Segment], out_dir: str,
               scale: float = 1.9, candidates: int = 5, log=print,
               only: Optional[List[int]] = None) -> List[str]:
    """批量导出题目裁切图，返回成功导出的文件路径。"""
    os.makedirs(out_dir, exist_ok=True)
    done: List[str] = []
    for seg in segs:
        if only and seg.no not in only:
            continue
        dst = os.path.join(out_dir, "%03d.jpg" % seg.no)
        if os.path.exists(dst) and os.path.getsize(dst) > 0:
            done.append(dst)
            continue
        ok = pick_best_frame(video, seg, dst, layout.body_box, scale, candidates)
        if ok:
            done.append(dst)
        else:
            log("警告: 第 %d 题抽帧失败" % seg.no)
    log("导出题目图 %d 张 -> %s" % (len(done), out_dir))
    return done


def export_one_at(video: str, layout: Layout, no: int, t: float, out_dir: str,
                  scale: float = 1.9) -> Optional[str]:
    """按指定时间点导出单题（用于人工微调对齐）。"""
    from PIL import Image

    os.makedirs(out_dir, exist_ok=True)
    tmp = os.path.join(out_dir, "_tmp_%03d.jpg" % no)
    if not video_mod.grab_frame(video, t, tmp, quality=1):
        return None
    dst = os.path.join(out_dir, "%03d.jpg" % no)
    im = Image.open(tmp).convert("RGB").crop(layout.body_box)
    if scale != 1.0:
        im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
    im.save(dst, quality=93)
    try:
        os.remove(tmp)
    except OSError:
        pass
    return dst
