# -*- coding: utf-8 -*-
"""运行环境自检与依赖自举。

设计目标：技能第一次在陌生机器上运行时，不依赖人工预装任何东西。
所有外部能力都通过本模块探测，缺失时给出可执行的修复动作。

探测项：
    ffmpeg   抽帧必需。优先用系统 PATH，其次用 imageio-ffmpeg 自带的静态二进制。
    ocr      文字识别引擎。RapidOCR（onnxruntime）离线可用，缺失时降级为外部转写。
    docx     Word 渲染，python-docx。
    pillow   图像裁切与拼图。
    numpy    OCR 输入张量。
    font     中文字体，渲染答题卡与封面时需要。
"""
from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Callable, List, Optional

# 依赖清单：模块名 -> (pip 包名, 是否必需)
# 注意：不要在这里声明代码里没有 import 的包，否则 doctor --install 会白装一遍。
_PIP_DEPS = {
    "PIL": ("pillow", True),
    "numpy": ("numpy", True),
    "docx": ("python-docx", True),
    "rapidocr_onnxruntime": ("rapidocr-onnxruntime", False),
}

# 常见第三方软件自带的 ffmpeg（录屏软件、剪辑软件、播放器常内置）
# 扫描这些位置可以避免为了一个 ffmpeg 去下载 40MB 的 pip 包。
_FFMPEG_SCAN_DIRS = [
    # Windows：第三方软件内置
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    os.path.join(os.path.expanduser("~"), "AppData", "Local", "Programs"),
    # macOS：Homebrew（Intel / Apple Silicon）与 Applications 内置
    "/usr/local/bin",
    "/opt/homebrew/bin",
    "/Applications",
    os.path.expanduser("~/Applications"),
    # Linux：系统与常见软件源
    "/usr/bin",
    "/usr/local/bin",
    "/snap/bin",
    os.path.expanduser("~/.local/bin"),
]

# 扫描深度：太深会遍历整个 Program Files 拖慢自检
_FFMPEG_SCAN_DEPTH = 4

# 中文字体候选（Windows / macOS / Linux 常见路径）
_CJK_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
]


@dataclass
class CheckResult:
    """单项探测结果。"""

    name: str
    ok: bool
    detail: str = ""
    fix: str = ""
    required: bool = True

    def line(self) -> str:
        mark = "OK  " if self.ok else ("FAIL" if self.required else "WARN")
        return "[%s] %-8s %s" % (mark, self.name, self.detail)


@dataclass
class EnvReport:
    """整体环境报告。"""

    results: List[CheckResult] = field(default_factory=list)
    ffmpeg_path: Optional[str] = None
    ocr_engine: str = "none"

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results if r.required)

    def add(self, r: CheckResult) -> None:
        self.results.append(r)

    def render(self) -> str:
        return "\n".join(r.line() for r in self.results)


def _module_available(mod: str) -> bool:
    try:
        importlib.import_module(mod)
        return True
    except Exception:
        return False


def _ffmpeg_capable(exe: str) -> bool:
    """检查 ffmpeg 是否具备本技能必需的能力。

    必需：能输出 JPEG（抽帧全靠它）。裁剪版 ffmpeg 可能连 mjpeg 编码器都没有，
    这种构建直接排除，避免抽帧阶段静默失败。
    """
    try:
        out = subprocess.run([exe, "-hide_banner", "-encoders"],
                             capture_output=True, text=True,
                             errors="ignore", timeout=30).stdout
        return "mjpeg" in out
    except Exception:
        return False


def _scan_ffmpeg() -> Optional[str]:
    """在常见安装目录里找第三方软件自带的 ffmpeg。

    很多录屏/剪辑软件（EVCapture、OBS、剪映等）会内置 ffmpeg.exe，
    直接复用比下载 pip 包快得多。找到后缓存在模块级变量里，避免重复扫描。
    优先返回功能完整的构建。
    """
    global _FFMPEG_CACHE
    if _FFMPEG_CACHE is not None:
        return _FFMPEG_CACHE or None

    cands: List[str] = []
    for root_dir in _FFMPEG_SCAN_DIRS:
        if not os.path.isdir(root_dir):
            continue
        root_depth = root_dir.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root_dir):
            if dirpath.count(os.sep) - root_depth > _FFMPEG_SCAN_DEPTH:
                dirnames[:] = []
                continue
            for fn in filenames:
                if fn.lower() in ("ffmpeg.exe", "ffmpeg"):
                    cand = os.path.join(dirpath, fn)
                    try:
                        if os.path.getsize(cand) > 1024 * 1024:  # 排除占位文件
                            cands.append(cand)
                    except OSError:
                        continue

    found = ""
    # 先挑能力完整的，其次任意可用
    for cand in cands:
        if _ffmpeg_capable(cand):
            found = cand
            break
    if not found and cands:
        found = cands[0]
    _FFMPEG_CACHE = found
    return found or None


_FFMPEG_CACHE: Optional[str] = None


def find_ffmpeg() -> Optional[str]:
    """定位可用的 ffmpeg 可执行文件。

    顺序：系统 PATH > imageio-ffmpeg 静态二进制 > 常见目录扫描。
    """
    exe = os.environ.get("VQ_FFMPEG") or shutil.which("ffmpeg")
    if exe and os.path.exists(exe):
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    return _scan_ffmpeg()


def find_cjk_font() -> Optional[str]:
    for p in _CJK_FONT_CANDIDATES:
        if os.path.exists(p):
            return p
    # Linux 发行版字体目录较杂，做一次浅层扫描兜底
    for root_dir in ("/usr/share/fonts", "/usr/local/share/fonts",
                    os.path.expanduser("~/.fonts"),
                    os.path.expanduser("~/Library/Fonts"),
                    "/Library/Fonts"):
        if not os.path.isdir(root_dir):
            continue
        try:
            for dirpath, _dirs, files in os.walk(root_dir):
                for fn in files:
                    low = fn.lower()
                    if any(k in low for k in ("noto", "cjk", "wqy", "pingfang",
                                              "simhei", "msyh", "simsun",
                                              "sourcehansans", "hei")):
                        if low.endswith((".ttf", ".ttc", ".otf")):
                            return os.path.join(dirpath, fn)
        except Exception:
            continue
    return None


def check_env() -> EnvReport:
    """执行全量环境探测，不做任何安装动作。"""
    rep = EnvReport()

    rep.add(
        CheckResult(
            "python",
            sys.version_info >= (3, 8),
            "Python %d.%d.%d" % sys.version_info[:3],
            "需要 Python >= 3.8",
        )
    )

    for mod, (pkg, required) in _PIP_DEPS.items():
        ok = _module_available(mod)
        rep.add(
            CheckResult(
                mod,
                ok,
                "已安装" if ok else "未安装",
                "python -m pip install %s" % pkg,
                required=required,
            )
        )

    ff = find_ffmpeg()
    rep.ffmpeg_path = ff
    if ff:
        ver = ""
        try:
            out = subprocess.run(
                [ff, "-version"], capture_output=True, text=True, errors="ignore"
            ).stdout
            ver = out.splitlines()[0][:60] if out else ""
        except Exception:
            ver = "无法读取版本"
        rep.add(CheckResult("ffmpeg", True, "%s (%s)" % (ver, ff)))
    else:
        rep.add(
            CheckResult(
                "ffmpeg",
                False,
                "未找到",
                "python -m pip install imageio-ffmpeg",
            )
        )

    font = find_cjk_font()
    rep.add(
        CheckResult(
            "font",
            bool(font),
            font or "未找到中文字体",
            "安装任意中文字体（如微软雅黑 / Noto Sans CJK）",
            required=False,
        )
    )

    # OCR 引擎判定：RapidOCR 可用即为主引擎
    if _module_available("rapidocr_onnxruntime"):
        rep.ocr_engine = "rapidocr"
    elif _module_available("rapidocr"):
        rep.ocr_engine = "rapidocr"
    else:
        rep.ocr_engine = "none"
    rep.add(
        CheckResult(
            "ocr",
            rep.ocr_engine != "none",
            "RapidOCR" if rep.ocr_engine != "none" else "缺失，将降级为视觉模型转写",
            "python -m pip install rapidocr-onnxruntime",
            required=False,
        )
    )
    return rep


def bootstrap(include_optional: bool = True, log: Callable[[str], None] = print) -> bool:
    """自动安装缺失依赖。

    返回 True 表示必需依赖齐备。安装失败不会抛异常，而是把失败项写进日志，
    交由调用方决定是否降级。
    """
    missing_required = []
    missing_optional = []
    for mod, (pkg, required) in _PIP_DEPS.items():
        if _module_available(mod):
            continue
        if required:
            missing_required.append(pkg)
        elif include_optional:
            missing_optional.append(pkg)

    if missing_required:
        log("安装必需依赖: %s" % ", ".join(missing_required))
        _pip_install(missing_required, log)
    if missing_optional:
        log("安装可选依赖: %s" % ", ".join(missing_optional))
        _pip_install(missing_optional, log)

    # ffmpeg 通过 pip 补齐，避免要求用户手工装二进制
    if not find_ffmpeg():
        log("安装 ffmpeg 静态二进制: imageio-ffmpeg")
        _pip_install(["imageio-ffmpeg"], log)
        # pip 装完仍找不到时，明确告知手工方案
        if not find_ffmpeg():
            log("提示: 仍找不到 ffmpeg。可手工安装并加入 PATH，"
                "或把已有的 ffmpeg.exe 路径设为环境变量 VQ_FFMPEG")

    rep = check_env()
    log(rep.render())
    return rep.ok


def _pip_install(pkgs: List[str], log: Callable[[str], None]) -> bool:
    cmd = [sys.executable, "-m", "pip", "install", "--quiet"] + pkgs
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="ignore")
        if p.returncode != 0:
            log("安装失败 %s: %s" % (pkgs, (p.stderr or "").strip()[-400:]))
            return False
        return True
    except Exception as exc:  # noqa: BLE001
        log("安装异常 %s: %s" % (pkgs, exc))
        return False


def ensure_or_die(log: Callable[[str], None] = print) -> EnvReport:
    """确保必需依赖可用；不可用时抛出带修复指引的异常。"""
    rep = check_env()
    if rep.ok:
        return rep
    log("环境不完整，尝试自动补齐…")
    if bootstrap(include_optional=False, log=log):
        return check_env()
    bad = [r for r in rep.results if not r.ok and r.required]
    raise RuntimeError(
        "运行环境缺失必需依赖:\n"
        + "\n".join("  - %s: %s\n    修复: %s" % (r.name, r.detail, r.fix) for r in bad)
    )
