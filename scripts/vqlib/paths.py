# -*- coding: utf-8 -*-
"""定位本技能自身的安装目录。

为什么需要：不同 AI 工具调用技能时的工作目录（cwd）各不相同 ——
Claude Code 在项目根、WorkBuddy 在工作区、Codex 在 shell 当前目录。
SKILL.md 里如果写 `python scripts/vq.py`，在 cwd 不是技能目录时会直接找不到文件。

本模块提供 `vq` 命令的绝对路径，供 SKILL.md 与各工具适配文件引用：
    python "<技能目录>/scripts/vq.py" ...
"""
from __future__ import annotations

import os
import sys

# scripts/vqlib/paths.py -> scripts/vqlib -> scripts -> <技能根>
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")
VQ_PY = os.path.join(SCRIPTS_DIR, "vq.py")
REFERENCES_DIR = os.path.join(SKILL_DIR, "references")


def vq_cmd() -> str:
    """返回调用 vq.py 的完整命令前缀（含解释器与绝对路径）。

    路径含空格或中文时自动加引号，适配 Windows / macOS / Linux 的 shell。
    """
    py = sys.executable or "python"
    return '%s "%s"' % (py, VQ_PY)


def skill_path(*parts: str) -> str:
    """拼出技能内任意资源的绝对路径。"""
    return os.path.join(SKILL_DIR, *parts)


if __name__ == "__main__":
    # 供其他工具在 shell 里查询：python paths.py
    print(VQ_PY)
