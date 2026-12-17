# -*- coding: utf-8 -*-
"""把技能安装到各 AI 工具的技能/规则目录。

设计目标：一份技能源码，一条命令装到所有主流 AI 工具。

支持的目标（--target）：
    workbuddy    ~/.workbuddy/skills/<name>/            （Agent Skills 规范）
    claude       ~/.claude/skills/<name>/               （Agent Skills 规范）
    codex        ~/.codex/skills/<name>/ + AGENTS.md 注入
    cursor       <项目>/.cursor/rules/video-question-docx.mdc
    windsurf     <项目>/.windsurf/rules/video-question-docx.md
    cline        <项目>/.clinerules/video-question-docx.md
    gemini       <项目>/GEMINI.md 追加引用段
    copilot      <项目>/.github/copilot-instructions.md 追加引用段
    all          全部可自动安装的（需 --project 指定项目目录）

用法：
    python adapters/install.py --target all --project /path/to/repo
    python adapters/install.py --target claude
    python adapters/install.py --target cursor --project .
    python adapters/install.py --list
    python adapters/install.py --uninstall --target all --project /path/to/repo
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys

SKILL_NAME = "video-to-question-docx"
HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)

# 安装时跳过的目录/文件：只装技能运行必需的部分，仓库工程文件不必带过去。
# LICENSE 必须保留 —— MIT 要求再分发时附带许可声明。
_SKIP = {
    "__pycache__", ".git", ".DS_Store", "adapters", "_selftest", "_e2e",
    "vq_work", ".workbuddy",
    ".github", ".gitignore", ".gitattributes", "CONTRIBUTING.md", "requirements.txt",
}

# 引用段标记：用于幂等追加/移除，避免重复写入
_BEGIN = "<!-- BEGIN video-to-question-docx -->"
_END = "<!-- END video-to-question-docx -->"


def _log(msg: str) -> None:
    print(msg, flush=True)


def _copy_skill(dst: str) -> str:
    """把技能主体复制到目标目录（跳过 adapters 与缓存）。"""
    if os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    shutil.copytree(
        SKILL_DIR, dst,
        ignore=lambda d, names: [n for n in names if n in _SKIP],
    )
    return dst


def _rel_to(project: str) -> str:
    """算出技能相对项目的路径。

    Windows 下技能与项目可能在不同盘符（如 D: 装技能、C: 是项目），
    此时 os.path.relpath 会抛 ValueError。跨盘时退化为绝对路径（正斜杠），
    绝对路径对所有工具的规则文件同样有效。
    """
    try:
        rel = os.path.relpath(SKILL_DIR, project)
        if not rel.startswith(".."):
            return rel.replace("\\", "/")
        # 相对路径要跳好几层时，绝对路径更清晰
        return SKILL_DIR.replace("\\", "/")
    except ValueError:
        return SKILL_DIR.replace("\\", "/")


def _ref_block(rel_path: str) -> str:
    """生成注入到项目规则文件的引用段。"""
    return (
        "%s\n"
        "## 视频题库提取技能（video-to-question-docx）\n\n"
        "当用户给出录了题目的视频，要求导出题目 / 生成题库 / 转成 Word 试卷时，\n"
        "读取并严格遵循 `%s` 中的说明执行。\n\n"
        "要点：先解析 `scripts/vq.py` 的绝对路径再调用；\n"
        "首次运行 `doctor --install`；视频里没有答案就留空，不要编造。\n"
        "%s\n"
        % (_BEGIN, rel_path, _END)
    )


def _upsert_block(path: str, block: str) -> None:
    """向规则文件幂等写入引用段：已存在则替换，不存在则追加。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    old = ""
    if os.path.exists(path):
        old = open(path, encoding="utf-8", errors="ignore").read()
    if _BEGIN in old and _END in old:
        head = old.split(_BEGIN)[0]
        tail = old.split(_END, 1)[1]
        new = head + block + tail
    else:
        sep = "" if (not old or old.endswith("\n")) else "\n"
        new = old + sep + "\n" + block
    open(path, "w", encoding="utf-8").write(new)


def _remove_block(path: str) -> bool:
    if not os.path.exists(path):
        return False
    old = open(path, encoding="utf-8", errors="ignore").read()
    if _BEGIN not in old:
        return False
    head = old.split(_BEGIN)[0]
    tail = old.split(_END, 1)[1] if _END in old else ""
    new = (head + tail).strip()
    if not new:
        # 引用段是文件唯一内容：直接删掉空壳文件，不留垃圾
        try:
            os.remove(path)
        except OSError:
            pass
        return True
    open(path, "w", encoding="utf-8").write(new + "\n")
    return True


# ---------------- 各工具安装 ----------------

def install_skillspec(base: str, label: str) -> None:
    """安装到遵循 Agent Skills 规范的目录（WorkBuddy / Claude Code / Codex）。"""
    dst = os.path.join(base, SKILL_NAME)
    _copy_skill(dst)
    _log("[%s] 已安装 -> %s" % (label, dst))


def _rewrite_paths(body: str, project: str) -> str:
    """把规则文件里的路径占位符替换成技能的实际安装位置。

    目标工具的工作目录不一定是技能目录，必须给出确定可用的路径。

    注意替换顺序：必须先处理「整行占位符」，再处理裸相对路径。
    反过来会导致同一路径被拼接两次。
    """
    rel = _rel_to(project)
    vq = rel + "/scripts/vq.py"
    out = body

    # 1) 先替换整行占位符（含 os.getcwd() 的示例命令、VQ="<占位>"）
    out = re.sub(
        r'python -c "import os;print\(os\.path\.join\(os\.getcwd\(\),'
        r"'scripts','vq\.py'\)\)\"",
        'VQ="%s"' % vq,
        out,
    )
    out = re.sub(r'VQ="<[^"]*>"', 'VQ="%s"' % vq, out)

    # 2) 用一次性替换处理裸相对路径，避免重复拼接
    def _sub(m: re.Match) -> str:
        return vq

    out = re.sub(r"(?<![\w/.\-])scripts/vq\.py", _sub, out)
    out = re.sub(r"(?<![\w/.\-])references/", rel + "/references/", out)
    out = re.sub(r"(?<![\w/.\-])adapters/INSTALL\.md",
                 rel + "/adapters/INSTALL.md", out)
    return out


def install_cursor(project: str) -> None:
    """Cursor：.cursor/rules/*.mdc（必须 .mdc 扩展名，否则被忽略）。"""
    dst = os.path.join(project, ".cursor", "rules", SKILL_NAME + ".mdc")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    body = open(os.path.join(SKILL_DIR, "AGENTS.md"), encoding="utf-8").read()
    # Agent Requested 模式：由 Agent 依据 description 自行拉取，避免每轮都占上下文
    head = (
        "---\n"
        "description: 视频题库提取。当用户给出录了题目的视频（考试录屏、刷题回放、"
        "手机拍屏），要求导出题目、生成题库、转成 Word 试卷时使用。\n"
        "alwaysApply: false\n"
        "---\n\n"
    )
    open(dst, "w", encoding="utf-8").write(head + _rewrite_paths(body, project))
    _log("[cursor] 已安装 -> %s" % dst)


def install_windsurf(project: str) -> None:
    """Windsurf：.windsurf/rules/*.md"""
    dst = os.path.join(project, ".windsurf", "rules", SKILL_NAME + ".md")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    body = open(os.path.join(SKILL_DIR, "AGENTS.md"), encoding="utf-8").read()
    open(dst, "w", encoding="utf-8").write(_rewrite_paths(body, project))
    _log("[windsurf] 已安装 -> %s" % dst)


def install_cline(project: str) -> None:
    """Cline：.clinerules/*.md"""
    dst = os.path.join(project, ".clinerules", SKILL_NAME + ".md")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    body = open(os.path.join(SKILL_DIR, "AGENTS.md"), encoding="utf-8").read()
    open(dst, "w", encoding="utf-8").write(_rewrite_paths(body, project))
    _log("[cline] 已安装 -> %s" % dst)


def install_gemini(project: str) -> None:
    """Gemini CLI：GEMINI.md 追加引用段"""
    rel = _rel_to(project)
    dst = os.path.join(project, "GEMINI.md")
    _upsert_block(dst, _ref_block(rel + "/AGENTS.md"))
    _log("[gemini] 已注入 -> %s" % dst)


def install_copilot(project: str) -> None:
    """GitHub Copilot：.github/copilot-instructions.md 追加引用段"""
    rel = _rel_to(project)
    dst = os.path.join(project, ".github", "copilot-instructions.md")
    _upsert_block(dst, _ref_block(rel + "/AGENTS.md"))
    _log("[copilot] 已注入 -> %s" % dst)


def install_project_agents(project: str) -> None:
    """项目根 AGENTS.md 追加引用段（Codex / Cursor / Windsurf / Cline 均原生读取）。"""
    rel = _rel_to(project)
    dst = os.path.join(project, "AGENTS.md")
    _upsert_block(dst, _ref_block(rel + "/AGENTS.md"))
    _log("[agents.md] 已注入 -> %s" % dst)


TARGETS = ["workbuddy", "claude", "codex", "agents", "cursor", "windsurf",
           "cline", "gemini", "copilot"]

# 需要项目目录的目标
_PROJECT_TARGETS = {"agents", "cursor", "windsurf", "cline", "gemini", "copilot"}


def do_install(target: str, project: str) -> int:
    home = os.path.expanduser("~")
    if target in ("workbuddy", "all"):
        install_skillspec(os.path.join(home, ".workbuddy", "skills"), "workbuddy")
    if target in ("claude", "all"):
        install_skillspec(os.path.join(home, ".claude", "skills"), "claude")
    if target in ("codex", "all"):
        install_skillspec(os.path.join(home, ".codex", "skills"), "codex")
    if target in _PROJECT_TARGETS or target == "all":
        if not project:
            if target == "all":
                _log("\n跳过项目级目标（cursor/windsurf/cline/gemini/copilot/agents）"
                     "：未指定 --project")
                return 0
            _log("错误：目标 %s 需要 --project 指定项目目录" % target)
            return 1
        project = os.path.abspath(project)
        if target in ("agents", "all"):
            install_project_agents(project)
        if target in ("cursor", "all"):
            install_cursor(project)
        if target in ("windsurf", "all"):
            install_windsurf(project)
        if target in ("cline", "all"):
            install_cline(project)
        if target in ("gemini", "all"):
            install_gemini(project)
        if target in ("copilot", "all"):
            install_copilot(project)
    return 0


def do_uninstall(target: str, project: str) -> int:
    home = os.path.expanduser("~")
    dirs = {
        "workbuddy": os.path.join(home, ".workbuddy", "skills", SKILL_NAME),
        "claude": os.path.join(home, ".claude", "skills", SKILL_NAME),
        "codex": os.path.join(home, ".codex", "skills", SKILL_NAME),
    }
    for key, d in dirs.items():
        if target in (key, "all") and os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
            _log("[%s] 已移除 %s" % (key, d))

    if project:
        project = os.path.abspath(project)
        files = {
            "cursor": os.path.join(project, ".cursor", "rules", SKILL_NAME + ".mdc"),
            "windsurf": os.path.join(project, ".windsurf", "rules", SKILL_NAME + ".md"),
            "cline": os.path.join(project, ".clinerules", SKILL_NAME + ".md"),
        }
        for key, f in files.items():
            if target in (key, "all") and os.path.exists(f):
                os.remove(f)
                _log("[%s] 已移除 %s" % (key, f))
        for key, f in (("gemini", os.path.join(project, "GEMINI.md")),
                       ("copilot", os.path.join(project, ".github",
                                                "copilot-instructions.md")),
                       ("agents", os.path.join(project, "AGENTS.md"))):
            if target in (key, "all") and _remove_block(f):
                _log("[%s] 已清理引用段 %s" % (key, f))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="把技能安装到各 AI 工具")
    ap.add_argument("--target", default="all", choices=TARGETS + ["all"])
    ap.add_argument("--project", default="", help="项目目录（项目级目标必需）")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--list", action="store_true", help="列出支持的目标")
    a = ap.parse_args()

    if a.list:
        _log("支持的目标：")
        for t in TARGETS:
            scope = "用户级" if t in ("workbuddy", "claude", "codex") else "项目级"
            _log("  %-10s %s" % (t, scope))
        return 0

    if a.uninstall:
        return do_uninstall(a.target, a.project)
    return do_install(a.target, a.project)


if __name__ == "__main__":
    sys.exit(main())
