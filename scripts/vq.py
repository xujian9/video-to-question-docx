# -*- coding: utf-8 -*-
"""命令行入口：一套子命令覆盖全流程，支持断点续跑。

设计原则：
  * 每个阶段产物落盘，可单独重跑，不需从头再来；
  * 状态记录在 <work>/state.json，进度与参数可追溯；
  * 所有路径用绝对路径，中文与空格路径安全；
  * 失败时给出可执行的下一步，而不是一句 traceback。

子命令：
    doctor     环境自检与依赖自举
    probe      版式探测（自动定位题号行与正文区）
    segment    切题：建立 题号 -> 时间 映射
    extract    导出题目裁切图
    transcribe OCR 转写为结构化题目
    merge      融合视觉模型复核结果
    qc         质检
    render     渲染 Word
    run        一键全流程
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Dict, List, Optional

# 允许 `python vq.py ...` 直接运行
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from vqlib import env as env_mod          # noqa: E402
from vqlib import model as M              # noqa: E402
from vqlib import qc as qc_mod            # noqa: E402
from vqlib import render as render_mod    # noqa: E402
from vqlib import video as video_mod      # noqa: E402


# ---------------- 基础设施 ----------------

class Ctx:
    """工作区上下文：统一管理路径与状态。"""

    def __init__(self, work: str):
        self.work = os.path.abspath(work)
        os.makedirs(self.work, exist_ok=True)
        self.state_path = os.path.join(self.work, "state.json")
        self.state: Dict = self._load()

    def _load(self) -> Dict:
        if os.path.exists(self.state_path):
            try:
                with open(self.state_path, encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return {}
        return {}

    def save(self, **kw) -> None:
        self.state.update(kw)
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=2)

    # 常用路径
    @property
    def layout_path(self) -> str:
        return os.path.join(self.work, "layout.json")

    @property
    def segment_path(self) -> str:
        return os.path.join(self.work, "segment.json")

    @property
    def q_dir(self) -> str:
        return os.path.join(self.work, "q")

    @property
    def questions_path(self) -> str:
        return os.path.join(self.work, "questions.jsonl")

    @property
    def qc_path(self) -> str:
        return os.path.join(self.work, "qc.json")


def _log(msg: str) -> None:
    print(msg, flush=True)


def _desktop_dir() -> str:
    """定位桌面目录，跨平台。

    Windows/macOS 一般是 ~/Desktop；Linux 桌面环境可能是 ~/桌面（中文 locale）
    或由 XDG 配置指定。找不到时返回空串，由调用方退回工作目录。
    """
    home = os.path.expanduser("~")
    for name in ("Desktop", "桌面"):
        p = os.path.join(home, name)
        if os.path.isdir(p):
            return p
    # XDG 用户目录配置（Linux）
    cfg = os.path.join(home, ".config", "user-dirs.dirs")
    if os.path.exists(cfg):
        try:
            with open(cfg, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.startswith("XDG_DESKTOP_DIR"):
                        val = line.split("=", 1)[1].strip().strip('"')
                        p = val.replace("$HOME", home)
                        if os.path.isdir(p):
                            return p
        except Exception:
            pass
    return ""


def _need_ocr():
    from vqlib.ocr import OCREngine

    e = OCREngine()
    if not e.available():
        raise SystemExit(
            "未检测到 OCR 引擎。请先执行：\n"
            "    python -m pip install rapidocr-onnxruntime\n"
            "或运行 `python vq.py doctor --install` 自动安装。"
        )
    return e


# ---------------- 子命令 ----------------

def cmd_doctor(a) -> int:
    if a.install:
        ok = env_mod.bootstrap(include_optional=True, log=_log)
        _log("环境就绪" if ok else "仍有必需依赖缺失，见上方输出")
        return 0 if ok else 1
    rep = env_mod.check_env()
    _log(rep.render())
    _log("OCR 引擎: %s" % rep.ocr_engine)
    if not rep.ok:
        _log("\n修复建议：")
        for r in rep.results:
            if not r.ok:
                _log("  %s -> %s" % (r.name, r.fix))
        return 1
    _log("\n环境检查通过。")
    return 0


def cmd_probe(a) -> int:
    from vqlib import detect as detect_mod

    ctx = Ctx(a.work)
    meta = video_mod.probe(a.video)
    _log("视频: %dx%d, %.2f fps, %.1f 秒" % (meta.width, meta.height, meta.fps, meta.duration))

    if a.no_box or a.body_box:
        layout = detect_mod.from_manual(a.video, a.no_box, a.body_box, a.total)
        _log("使用手工指定版式")
    else:
        engine = _need_ocr()
        layout = detect_mod.detect(a.video, a.work, n_samples=a.samples, engine=engine)
        if a.total:
            layout.total = a.total

    layout.save(ctx.layout_path)
    ctx.save(video=os.path.abspath(a.video), meta=meta.to_dict(), stage="probe")
    _log("题号行: %s" % (layout.no_box,))
    _log("正文区: %s" % (layout.body_box,))
    _log("总题数: %s  题型: %s  置信度: %.2f" % (
        layout.total or "未知", "、".join(layout.qtype_seen) or "未知", layout.confidence))
    _log("采样帧: %s  （建议用 ViewImage 复核版式）" % os.path.join(a.work, "probe"))
    _log("-> %s" % ctx.layout_path)
    return 0


def cmd_segment(a) -> int:
    from vqlib import segment as seg_mod
    from vqlib.detect import Layout

    ctx = Ctx(a.work)
    if not os.path.exists(ctx.layout_path):
        raise SystemExit("缺少 layout.json，请先运行 probe")
    layout = Layout.load(ctx.layout_path)
    engine = _need_ocr()

    samples = seg_mod.scan_numbers(a.video, layout, a.work, fps=a.fps,
                                   scale=a.scale, engine=engine, log=_log)
    segs, missing = seg_mod.build_segments(samples, total=layout.total or a.total,
                                           log=_log)
    if missing and a.rescue:
        rescued = seg_mod.rescue_missing(a.video, layout, missing, a.work,
                                         engine=engine, log=_log)
        if rescued:
            segs = sorted(segs + rescued, key=lambda s: s.no)
            got = {s.no for s in segs}
            missing = [n for n in missing if n not in got]
    if a.verify:
        seg_mod.verify_by_scene_change(a.video, layout, segs, a.work, log=_log)

    total = layout.total or a.total or (max((s.no for s in segs), default=0))
    seg_mod.save_segments(ctx.segment_path, segs, missing, total, samples)
    ctx.save(stage="segment", total=total, missing=missing)
    _log("-> %s" % ctx.segment_path)
    if missing:
        _log("缺号：%s（可用 --rescue 重扫，或人工确认视频里确实没停留）" % missing)
    return 0


def cmd_extract(a) -> int:
    from vqlib import extract as extract_mod
    from vqlib import segment as seg_mod
    from vqlib.detect import Layout

    ctx = Ctx(a.work)
    layout = Layout.load(ctx.layout_path)
    segs, missing, total = seg_mod.load_segments(ctx.segment_path)

    if a.at:
        for item in a.at.split(","):
            no, t = item.split(":")
            p = extract_mod.export_one_at(a.video, layout, int(no), float(t),
                                          ctx.q_dir, a.scale)
            _log("重抽第 %s 题 @ %ss -> %s" % (no, t, p or "失败"))
        return 0

    only = [int(x) for x in a.only.split(",")] if a.only else None
    extract_mod.export_all(a.video, layout, segs, ctx.q_dir, scale=a.scale,
                           candidates=a.candidates, log=_log, only=only)
    ctx.save(stage="extract")
    return 0


def cmd_transcribe(a) -> int:
    from vqlib import segment as seg_mod
    from vqlib import transcribe as tr_mod

    ctx = Ctx(a.work)
    engine = _need_ocr()
    segs = []
    if os.path.exists(ctx.segment_path):
        segs, _, _ = seg_mod.load_segments(ctx.segment_path)

    qs = tr_mod.transcribe_dir(ctx.q_dir, engine=engine, segs=segs, log=_log)

    # 与已有结果融合（支持只重跑部分题）
    old = M.load_questions(ctx.questions_path) if os.path.exists(ctx.questions_path) else []
    if a.keep_old:
        new_nos = {q.no for q in qs}
        old = [q for q in old if q.no not in new_nos]
    merged = M.merge_questions(old, qs)
    M.save_questions(ctx.questions_path, merged)
    ctx.save(stage="transcribe", count=len(merged))
    _log("题目数据 -> %s （%d 题）" % (ctx.questions_path, len(merged)))
    flagged = [q.no for q in merged if q.flags]
    if flagged:
        _log("存疑 %d 题：%s" % (len(flagged), flagged[:40]))
        _log("建议对这些题做视觉复核，见 references/vision-review.md")
    return 0


def cmd_merge(a) -> int:
    from vqlib import transcribe as tr_mod

    ctx = Ctx(a.work)
    base = M.load_questions(ctx.questions_path)
    nos = [int(x) for x in a.only.split(",")] if a.only else []
    extra = tr_mod.transcribe_with_vision(ctx.q_dir, nos, a.work, log=_log)
    if not extra:
        _log("未找到 vision.jsonl 或无匹配题号")
        return 0
    merged = M.merge_questions(base, extra)
    M.save_questions(ctx.questions_path, merged)
    _log("融合后 %d 题 -> %s" % (len(merged), ctx.questions_path))
    return 0


def cmd_qc(a) -> int:
    ctx = Ctx(a.work)
    qs = M.load_questions(ctx.questions_path)
    if not qs:
        raise SystemExit("没有题目数据，请先运行 transcribe")
    total = int(ctx.state.get("total") or 0) or a.total
    rep = qc_mod.run_qc(qs, total_declared=total, low_conf_threshold=a.low_conf)
    qc_mod.save_qc(ctx.qc_path, rep)
    qc_mod.print_qc(rep, log=_log)
    return 0 if rep["passed"] else 2


def cmd_render(a) -> int:
    ctx = Ctx(a.work)
    qs = M.load_questions(ctx.questions_path)
    if not qs:
        raise SystemExit("没有题目数据，请先运行 transcribe")
    qc = None
    if os.path.exists(ctx.qc_path):
        with open(ctx.qc_path, encoding="utf-8") as f:
            qc = json.load(f)
    # render 子命令不带 video 参数，state 里没有时用 getattr 兜底
    video_name = os.path.basename(
        ctx.state.get("video", "") or getattr(a, "video", "") or "")
    note = a.note
    if not note and not any(q.answer for q in qs):
        note = "本卷仅含题目，视频中未出现答案。"
    out = render_mod.build_docx(
        qs, a.out, title=a.title, subtitle=a.subtitle, video_name=video_name,
        with_answer_sheet=not a.no_answer_sheet,
        with_answer_section=not a.no_answer_section,
        show_answer_inline=a.inline_answer, qc=qc, note=note,
    )
    _log("Word 已生成 -> %s" % out)
    return 0


def cmd_run(a) -> int:
    """一键全流程：probe -> segment -> extract -> transcribe -> qc -> render。"""
    t0 = time.time()
    ctx = Ctx(a.work)
    video = os.path.abspath(a.video)
    _log("视频: %s" % video)

    rep = env_mod.check_env()
    if not rep.ok:
        _log("环境不完整，自动补齐…")
        env_mod.bootstrap(include_optional=True, log=_log)

    steps = [
        ("probe", lambda: cmd_probe(argparse.Namespace(
            video=video, work=a.work, samples=a.samples,
            no_box=a.no_box, body_box=a.body_box, total=a.total))),
        ("segment", lambda: cmd_segment(argparse.Namespace(
            video=video, work=a.work, fps=a.fps, scale=a.strip_scale,
            total=a.total, rescue=True, verify=not a.no_verify))),
        ("extract", lambda: cmd_extract(argparse.Namespace(
            video=video, work=a.work, scale=a.scale, candidates=a.candidates,
            only="", at=""))),
        ("transcribe", lambda: cmd_transcribe(argparse.Namespace(
            video=video, work=a.work, keep_old=False))),
        ("qc", lambda: cmd_qc(argparse.Namespace(
            video=video, work=a.work, total=a.total, low_conf=a.low_conf))),
    ]
    for name, fn in steps:
        _log("\n=== [%s] ===" % name)
        rc = fn()
        if name == "qc" and rc != 0 and not a.force:
            _log("质检未通过，仍继续渲染（存疑项会写进文档附录）")

    _log("\n=== [render] ===")
    out = a.out
    if not out:
        base = os.path.splitext(os.path.basename(video))[0]
        desktop = _desktop_dir()
        out = os.path.join(desktop if desktop else a.work,
                           "%s-题库.docx" % base)
    cmd_render(argparse.Namespace(
        video=video, work=a.work, out=out, title=a.title, subtitle=a.subtitle,
        note=a.note, no_answer_sheet=a.no_answer_sheet,
        no_answer_section=a.no_answer_section, inline_answer=a.inline_answer))
    _log("\n全流程完成，用时 %.1f 秒" % (time.time() - t0))
    return 0


# ---------------- 参数 ----------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vq",
        description="视频题库提取：把录屏/拍屏视频转成结构化 Word 题库",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp, need_video=True):
        if need_video:
            sp.add_argument("video", help="视频文件路径")
        sp.add_argument("--work", default="vq_work", help="工作目录（默认 vq_work）")

    sp = sub.add_parser("doctor", help="环境自检")
    sp.add_argument("--install", action="store_true", help="自动安装缺失依赖")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("probe", help="版式探测")
    add_common(sp)
    sp.add_argument("--samples", type=int, default=14, help="采样帧数")
    sp.add_argument("--no-box", default="", help="手工指定题号行 x0,y0,x1,y1")
    sp.add_argument("--body-box", default="", help="手工指定正文区 x0,y0,x1,y1")
    sp.add_argument("--total", type=int, default=0, help="总题数（画面未写时手工指定）")
    sp.set_defaults(func=cmd_probe)

    sp = sub.add_parser("segment", help="切题：建立题号->时间映射")
    add_common(sp)
    sp.add_argument("--fps", type=float, default=2.5, help="题号行采样帧率")
    sp.add_argument("--scale", type=float, default=3.0, help="题号行放大倍数")
    sp.add_argument("--total", type=int, default=0)
    sp.add_argument("--rescue", action="store_true", help="缺号时提高采样率重扫")
    sp.add_argument("--verify", action="store_true", help="场景切换交叉校验")
    sp.set_defaults(func=cmd_segment)

    sp = sub.add_parser("extract", help="导出题目裁切图")
    add_common(sp)
    sp.add_argument("--scale", type=float, default=1.9, help="导出放大倍数")
    sp.add_argument("--candidates", type=int, default=5, help="每题候选帧数")
    sp.add_argument("--only", default="", help="只导出指定题号，逗号分隔")
    sp.add_argument("--at", default="", help="重抽指定题：N:秒，逗号分隔")
    sp.set_defaults(func=cmd_extract)

    sp = sub.add_parser("transcribe", help="OCR 转写为结构化题目")
    add_common(sp, need_video=False)
    sp.add_argument("--keep-old", action="store_true", help="保留未重跑的旧结果")
    sp.set_defaults(func=cmd_transcribe)

    sp = sub.add_parser("merge", help="融合视觉模型复核结果")
    add_common(sp, need_video=False)
    sp.add_argument("--only", default="", help="只融合指定题号")
    sp.set_defaults(func=cmd_merge)

    sp = sub.add_parser("qc", help="质检")
    add_common(sp, need_video=False)
    sp.add_argument("--total", type=int, default=0)
    sp.add_argument("--low-conf", type=float, default=0.70)
    sp.set_defaults(func=cmd_qc)

    sp = sub.add_parser("render", help="渲染 Word")
    add_common(sp, need_video=False)
    sp.add_argument("--out", required=True, help="输出 .docx 路径")
    sp.add_argument("--title", default="题库")
    sp.add_argument("--subtitle", default="")
    sp.add_argument("--note", default="")
    sp.add_argument("--no-answer-sheet", action="store_true")
    sp.add_argument("--no-answer-section", action="store_true")
    sp.add_argument("--inline-answer", action="store_true", help="每题后直接显示答案")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("run", help="一键全流程")
    add_common(sp)
    sp.add_argument("--out", default="", help="输出 .docx（默认桌面）")
    sp.add_argument("--title", default="")
    sp.add_argument("--subtitle", default="")
    sp.add_argument("--note", default="")
    sp.add_argument("--samples", type=int, default=14)
    sp.add_argument("--fps", type=float, default=2.5)
    sp.add_argument("--strip-scale", type=float, default=3.0)
    sp.add_argument("--scale", type=float, default=1.9)
    sp.add_argument("--candidates", type=int, default=5)
    sp.add_argument("--total", type=int, default=0)
    sp.add_argument("--low-conf", type=float, default=0.70)
    sp.add_argument("--no-box", default="")
    sp.add_argument("--body-box", default="")
    sp.add_argument("--no-verify", action="store_true")
    sp.add_argument("--no-answer-sheet", action="store_true")
    sp.add_argument("--no-answer-section", action="store_true")
    sp.add_argument("--inline-answer", action="store_true")
    sp.add_argument("--force", action="store_true", help="质检不通过也继续")
    sp.set_defaults(func=cmd_run)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "video", None) and not os.path.exists(args.video):
        _log("视频不存在: %s" % args.video)
        return 1
    try:
        return args.func(args)
    except KeyboardInterrupt:
        _log("\n已中断。已完成阶段可从工作目录续跑。")
        return 130
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        _log("执行失败: %s" % exc)
        if os.environ.get("VQ_DEBUG"):
            import traceback

            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
