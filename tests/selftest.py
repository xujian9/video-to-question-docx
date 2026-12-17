# -*- coding: utf-8 -*-
"""端到端自测：合成一段「考试录屏」视频，跑完整流水线并断言结果。

为什么需要它：
  技能的真实输入是用户的视频，测试时没有素材。本脚本用 PIL 画出仿考试页面
  （题号行 + 题干 + 选项），用 ffmpeg 合成视频，再跑 probe -> segment ->
  extract -> transcribe -> qc -> render，断言题数、题号连续性、Word 可打开。

用法：
    python tests/selftest.py [--clean] [--work DIR]

    --clean  通过后删除工作目录（默认保留，便于查看产物与排查）
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from vqlib import env as env_mod  # noqa: E402

# 测试题库：覆盖单选 / 多选 / 判断 / 填空
QUESTIONS = [
    ("单选", "以下哪一项是 TCP 协议的特性？",
     ["面向连接", "无连接", "不可靠传输", "广播通信"], "A"),
    ("单选", "HTTP 默认端口号是多少？",
     ["21", "22", "80", "443"], "C"),
    ("多选", "以下哪些属于关系型数据库？",
     ["MySQL", "PostgreSQL", "Redis", "Oracle"], "ABD"),
    ("判断", "栈是一种先进先出的数据结构。", ["正确", "错误"], "B"),
    ("单选", "在 Python 中，用于创建虚拟环境的命令是？",
     ["python -m venv venv", "pip install venv", "python venv", "virtualenv -p"], "A"),
    ("填空", "二分查找的时间复杂度是 ______ 。", [], ""),
]


def _font(size: int):
    from PIL import ImageFont

    path = env_mod.find_cjk_font()
    if path:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    return ImageFont.load_default()


def draw_page(qtype: str, stem: str, options, no: int, total: int,
              width: int = 1280, height: int = 720):
    """画一帧仿考试页面。左侧留导航栏，顶部是题号行。"""
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (width, height), (255, 255, 255))
    d = ImageDraw.Draw(im)
    # 左侧导航栏
    d.rectangle([0, 0, 170, height], fill=(240, 244, 248))
    d.text((20, 20), "考试系统", font=_font(18), fill=(60, 70, 80))
    for i in range(1, 9):
        y = 70 + i * 46
        d.rectangle([20, y, 150, y + 34], outline=(200, 208, 216), fill=(255, 255, 255))
        d.text((62, y + 6), str(i), font=_font(18), fill=(90, 100, 110))
    # 顶部状态栏
    d.rectangle([170, 0, width, 56], fill=(250, 251, 253))
    d.line([170, 56, width, 56], fill=(225, 230, 236), width=2)
    d.text((196, 16), "%s题    第%d/%d题" % (qtype, no, total),
           font=_font(24), fill=(30, 40, 50))
    d.text((width - 220, 20), "已答 0/%d" % total, font=_font(18), fill=(120, 130, 140))
    # 题干
    y = 92
    d.text((196, y), stem, font=_font(26), fill=(20, 20, 20))
    y += 62
    # 选项
    for i, opt in enumerate(options):
        label = "ABCD"[i] if i < 4 else chr(ord("A") + i)
        d.text((220, y), "%s. %s" % (label, opt), font=_font(24), fill=(40, 40, 40))
        y += 50
    if not options:
        d.text((220, y), "请在答题区填写答案", font=_font(22), fill=(140, 140, 140))
    return im


def _pick_encoder(ff: str):
    """挑一个可用的视频编码器。

    不同 ffmpeg 构建支持的编码器差别很大（裁剪版常缺 libx264），
    这里按 libx264 > h264_mf > mpeg4 > msmpeg4v2 依次探测。
    """
    out = subprocess.run([ff, "-hide_banner", "-encoders"],
                         capture_output=True, text=True, errors="ignore").stdout
    for enc in ("libx264", "h264_mf", "mpeg4", "msmpeg4v2"):
        if enc in out:
            return enc
    return None


def build_video(out_path: str, dwell: float = 2.4, fps: int = 12) -> str:
    """把每题渲染成若干帧，合成 mp4。

    帧数据通过 stdin 以 rawvideo 管道送入 ffmpeg，不落盘成图片序列 ——
    裁剪版 ffmpeg 常常连 PNG 解码器都没有，管道方式对任何构建都成立。
    """
    from vqlib import env as env_mod

    ff = env_mod.find_ffmpeg()
    if not ff:
        raise RuntimeError("需要 ffmpeg 才能合成测试视频")
    enc = _pick_encoder(ff)
    if not enc:
        raise RuntimeError("当前 ffmpeg 没有可用的视频编码器")

    total = len(QUESTIONS)
    n_per = int(dwell * fps)
    width, height = 1280, 720

    cmd = [ff, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", "%dx%d" % (width, height), "-framerate", str(fps),
           "-i", "pipe:0", "-c:v", enc]
    if enc == "libx264":
        cmd += ["-pix_fmt", "yuv420p", "-crf", "20"]
    elif enc == "h264_mf":
        cmd += ["-pix_fmt", "yuv420p"]
    else:
        cmd += ["-q:v", "3"]
    cmd += ["-y", out_path]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i, (qtype, stem, options, _ans) in enumerate(QUESTIONS, start=1):
        im = draw_page(qtype, stem, options, i, total, width, height)
        raw = im.tobytes()
        for _ in range(n_per):
            proc.stdin.write(raw)
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg 合成视频失败")
    return out_path


def run_pipeline(video: str, work: str, out_docx: str) -> int:
    import vq

    return vq.main(["run", video, "--work", work, "--out", out_docx,
                    "--title", "自测题库", "--fps", "2.5"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default=os.path.join(ROOT, "_selftest"))
    ap.add_argument("--clean", action="store_true",
                    help="通过后删除工作目录（默认保留，便于查看产物）")
    a = ap.parse_args()

    rep = env_mod.check_env()
    print(rep.render())
    if not rep.ok or rep.ocr_engine == "none":
        print("\n自测需要 OCR 引擎与 ffmpeg，正在自动安装…")
        env_mod.bootstrap(include_optional=True)
        rep = env_mod.check_env()
        if not rep.ok or rep.ocr_engine == "none":
            print("依赖不齐，无法自测。请手工执行：")
            print("  python -m pip install pillow numpy python-docx imageio-ffmpeg rapidocr-onnxruntime")
            return 1

    work = os.path.abspath(a.work)
    if os.path.isdir(work):
        shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)

    video = os.path.join(work, "selftest.mp4")
    print("\n[1/3] 合成测试视频 …")
    build_video(video)
    print("      -> %s" % video)

    print("\n[2/3] 跑完整流水线 …")
    out_docx = os.path.join(work, "selftest.docx")
    rc = run_pipeline(video, os.path.join(work, "vq_work"), out_docx)

    print("\n[3/3] 校验产物 …")
    ok = rc == 0 and os.path.exists(out_docx)
    if ok:
        from docx import Document

        from vqlib import model as M

        qs = M.load_questions(os.path.join(work, "vq_work", "questions.jsonl"))
        nos = sorted(q.no for q in qs)
        print("      识别题数 %d，题号 %s" % (len(qs), nos))
        doc = Document(out_docx)
        text = "\n".join(p.text for p in doc.paragraphs)
        for kw in ("答题卡", "参考答案", "自测题库"):
            if kw not in text:
                print("      ✗ Word 缺少章节: %s" % kw)
                ok = False
        if len(qs) < len(QUESTIONS):
            print("      ✗ 题数不足：期望 %d，实际 %d" % (len(QUESTIONS), len(qs)))
            ok = False
        else:
            print("      ✓ 题数达标")
        # 题干命中：OCR 会吃掉空格（如 "TCP 协议" -> "TCP协议"），
        # 所以先归一化再比对，取题干前 8 个非空白字符作为指纹
        def norm(s):
            return "".join(s.split())

        flat = norm(text)
        hits = 0
        for (qt, stem, opts, ans) in QUESTIONS:
            fp = norm(stem)[:8]
            if fp and fp in flat:
                hits += 1
            else:
                print("      ✗ 题干未命中: %s" % stem[:24])
        print("      题干命中 %d/%d" % (hits, len(QUESTIONS)))
        if hits < len(QUESTIONS):
            ok = False
        else:
            print("      ✓ 题干全部命中")
        # 关键结构校验
        for q in qs:
            if not q.stem.strip():
                print("      ✗ 第 %d 题题干为空" % q.no)
                ok = False
            if q.qtype in (M.SINGLE, M.MULTI) and len(q.options) < 2:
                print("      ✗ 第 %d 题选项不足" % q.no)
                ok = False
        # 页面引导语不应混入题干
        for q in qs:
            if "请在答题区" in q.stem:
                print("      ✗ 第 %d 题题干混入页面提示语" % q.no)
                ok = False
        if nos != list(range(1, len(QUESTIONS) + 1)):
            print("      ✗ 题号不连续: %s" % nos)
            ok = False
        else:
            print("      ✓ 题号连续")
    else:
        print("      ✗ 流水线返回码 %s，产物不存在" % rc)

    if ok:
        print("\n自测通过 ✓  产物: %s" % out_docx)
        if a.clean:
            shutil.rmtree(work, ignore_errors=True)
            print("工作目录已清理")
        else:
            print("工作目录保留（加 --clean 可自动清理；目录已在 .gitignore 中）")
    else:
        print("\n自测未通过 ✗  工作目录保留供排查: %s" % work)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
