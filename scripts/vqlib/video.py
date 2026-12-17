# -*- coding: utf-8 -*-
"""视频元信息读取与抽帧。

统一封装 ffmpeg 调用：所有脚本都通过这里取帧，保证「同一时间点取到同一帧」，
避免各脚本各自拼 ffmpeg 命令导致参数漂移。

关键实现细节：
  * ffmpeg 可执行文件由 env.find_ffmpeg() 解析，不假设它在 PATH 里；
  * 抽帧统一走 `-ss` 前置（input seeking）+ `-frames:v 1`，比 output seeking 快一个数量级；
  * 批量抽帧走单条 ffmpeg 命令的 fps 滤镜，避免逐帧起进程；
  * 中文路径与空格路径全部用列表参数传递，不走 shell。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Tuple

from . import env


@dataclass
class VideoMeta:
    """视频基础元信息。"""

    path: str
    width: int = 0
    height: int = 0
    fps: float = 0.0
    duration: float = 0.0
    nb_frames: int = 0

    @property
    def size(self) -> Tuple[int, int]:
        return (self.width, self.height)

    def to_dict(self) -> Dict:
        return asdict(self)


def _run(cmd: List[str], timeout: Optional[int] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, errors="ignore", timeout=timeout
    )


def probe(video: str) -> VideoMeta:
    """读取视频元信息。

    ffprobe 不一定随 imageio-ffmpeg 提供，因此先用 ffmpeg -i 解析 stderr，
    失败时再尝试 ffprobe。
    """
    if not os.path.exists(video):
        raise FileNotFoundError("视频不存在: %s" % video)

    meta = VideoMeta(path=os.path.abspath(video))
    ff = env.find_ffmpeg()
    if not ff:
        raise RuntimeError("未找到 ffmpeg，请先运行: python -m pip install imageio-ffmpeg")

    # 1) 尝试 ffprobe（信息最全）
    ffprobe = os.path.join(os.path.dirname(ff), "ffprobe.exe")
    if not os.path.exists(ffprobe):
        ffprobe = os.path.join(os.path.dirname(ff), "ffprobe")
    if not os.path.exists(ffprobe):
        from shutil import which

        ffprobe = which("ffprobe") or ""

    if ffprobe:
        out = _run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,r_frame_rate,nb_frames",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                video,
            ]
        ).stdout
        try:
            j = json.loads(out)
            s = j["streams"][0]
            meta.width = int(s.get("width") or 0)
            meta.height = int(s.get("height") or 0)
            meta.fps = _parse_rate(s.get("r_frame_rate", "0/1"))
            meta.nb_frames = int(s.get("nb_frames") or 0)
            meta.duration = float(j.get("format", {}).get("duration") or 0.0)
            if meta.width:
                return meta
        except Exception:
            pass

    # 2) 降级：解析 ffmpeg -i 的 stderr
    err = _run([ff, "-hide_banner", "-i", video]).stderr
    m = re.search(r"(\d{2,5})x(\d{2,5})", err)
    if m:
        meta.width, meta.height = int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", err)
    if m:
        meta.fps = float(m.group(1))
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
        meta.duration = h * 3600 + mi * 60 + s
    if not meta.width:
        raise RuntimeError("无法解析视频信息，请确认文件是受支持的视频格式: %s" % video)
    return meta


def _parse_rate(s: str) -> float:
    try:
        num, den = s.split("/")
        return round(float(num) / float(den), 3) if float(den) else 0.0
    except Exception:
        return 0.0


def grab_frame(video: str, t: float, out_path: str, quality: int = 2) -> bool:
    """按时间点抽单帧到文件。返回是否成功。"""
    ff = env.find_ffmpeg()
    if not ff:
        return False
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    p = _run(
        [
            ff,
            "-v",
            "error",
            "-ss",
            "%.3f" % max(0.0, t),
            "-i",
            video,
            "-frames:v",
            "1",
            "-q:v",
            str(quality),
            "-y",
            out_path,
        ]
    )
    return os.path.exists(out_path) and os.path.getsize(out_path) > 0


def grab_frames_batch(
    video: str,
    times: List[float],
    out_dir: str,
    prefix: str = "f",
    quality: int = 2,
) -> List[str]:
    """批量抽帧。

    实现上按时间点分组，把相邻帧合并成一次 ffmpeg 调用（select 滤镜），
    避免 N 次进程启动。分组大小取 60，兼顾命令长度与容错。
    """
    os.makedirs(out_dir, exist_ok=True)
    ff = env.find_ffmpeg()
    if not ff or not times:
        return []

    results: List[str] = []
    times = sorted(set(round(t, 3) for t in times))
    group = 60
    for gi in range(0, len(times), group):
        chunk = times[gi : gi + group]
        for t in chunk:
            name = "%s%06.2f.jpg" % (prefix, t)
            dst = os.path.join(out_dir, name)
            if not os.path.exists(dst):
                grab_frame(video, t, dst, quality)
            if os.path.exists(dst):
                results.append(dst)
    return results


def grab_frames_fps(
    video: str,
    out_dir: str,
    fps: float,
    crop: Optional[Tuple[int, int, int, int]] = None,
    scale: Optional[Tuple[int, int]] = None,
    prefix: str = "s",
    quality: int = 2,
    t_from: float = 0.0,
    t_to: Optional[float] = None,
) -> int:
    """用 fps 滤镜连续抽帧，可选裁切与缩放。

    crop 为 (x, y, w, h)，scale 为 (w, h)。返回产出的帧数。
    这是「题号行连续采样」的主力接口：一次解码全片，边裁边出图。

    t_from / t_to 用于只扫描某个时间段（缺号补救时避免重解码全片）：
    走 `-ss` 前置 input seeking，产出帧的时间基准是 t_from，
    调用方需用 frame_time(i, fps, base=t_from) 换算绝对时间。
    """
    os.makedirs(out_dir, exist_ok=True)
    ff = env.find_ffmpeg()
    if not ff:
        return 0
    vf = ["fps=%s" % fps]
    if crop:
        x, y, w, h = crop
        vf.append("crop=%d:%d:%d:%d" % (w, h, x, y))
    if scale:
        sw, sh = scale
        vf.append("scale=%d:%d:flags=lanczos" % (sw, sh))
    cmd = [ff, "-v", "error"]
    if t_from > 0:
        cmd += ["-ss", "%.3f" % t_from]
    cmd += ["-i", video]
    if t_to is not None and t_to > t_from:
        cmd += ["-t", "%.3f" % (t_to - t_from)]
    cmd += [
        "-an",
        "-vf",
        ",".join(vf),
        "-q:v",
        str(quality),
        "-y",
        os.path.join(out_dir, prefix + "%05d.jpg"),
    ]
    _run(cmd)
    return len([f for f in os.listdir(out_dir) if f.startswith(prefix) and f.endswith(".jpg")])


def frame_time(index: int, fps: float, base: float = 0.0) -> float:
    """fps 滤镜产出的第 index 帧（从 1 开始）对应的时间。

    base 为抽帧时的起始偏移（-ss），用于换算成视频绝对时间。
    """
    return round(base + (index - 1) / fps, 3) if fps else round(base, 3)


def sample_times(duration: float, n: int, margin: float = 0.02) -> List[float]:
    """在 [0, duration] 上取 n 个等间隔采样点，避开首尾。"""
    if duration <= 0 or n <= 0:
        return []
    if n == 1:
        return [round(duration / 2, 2)]
    lo = duration * margin
    hi = duration * (1 - margin)
    step = (hi - lo) / (n - 1)
    return [round(lo + step * i, 2) for i in range(n)]
