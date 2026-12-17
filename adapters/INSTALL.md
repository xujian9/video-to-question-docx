# 在其他 AI 工具中安装

本技能遵循 [Agent Skills 开放规范](https://agentskills.io)，并额外提供跨工具适配。
**同一份源码，一条命令装到所有主流 AI 工具。**

## 一键安装

```bash
# 装到所有用户级工具（WorkBuddy / Claude Code / Codex）
python adapters/install.py --target all

# 装到某个具体项目的所有工具
python adapters/install.py --target all --project /path/to/repo

# 只装某一个
python adapters/install.py --target claude
python adapters/install.py --target cursor --project .

# 查看支持的目标
python adapters/install.py --list

# 卸载
python adapters/install.py --uninstall --target all --project /path/to/repo
```

## 支持的工具

| 工具 | 目标名 | 安装位置 | 范围 |
|---|---|---|---|
| WorkBuddy | `workbuddy` | `~/.workbuddy/skills/video-to-question-docx/` | 用户级 |
| Claude Code | `claude` | `~/.claude/skills/video-to-question-docx/` | 用户级 |
| OpenAI Codex | `codex` | `~/.codex/skills/video-to-question-docx/` | 用户级 |
| 通用（推荐） | `agents` | `<项目>/AGENTS.md` 注入引用段 | 项目级 |
| Cursor | `cursor` | `<项目>/.cursor/rules/video-question-docx.mdc` | 项目级 |
| Windsurf | `windsurf` | `<项目>/.windsurf/rules/video-question-docx.md` | 项目级 |
| Cline | `cline` | `<项目>/.clinerules/video-question-docx.md` | 项目级 |
| Gemini CLI | `gemini` | `<项目>/GEMINI.md` 注入引用段 | 项目级 |
| GitHub Copilot | `copilot` | `<项目>/.github/copilot-instructions.md` 注入引用段 | 项目级 |

## 为什么分两种装法

**用户级（Agent Skills 规范）** —— WorkBuddy、Claude Code、Codex 都用同一套
`SKILL.md` + `scripts/` + `references/` 目录结构，装进去就能被自动识别，
按 description 匹配触发。这是首选。

**项目级（规则文件）** —— Cursor、Windsurf、Cline、Gemini、Copilot 各有各的
规则文件格式。脚本会：

- Cursor 生成 `.mdc`（**必须**是这个扩展名，`.md` 会被忽略），
  用 Agent Requested 模式（`alwaysApply: false` + `description`），
  避免每轮对话都占用上下文；
- Windsurf / Cline 直接生成 `.md` 规则文件；
- Gemini / Copilot / 通用 AGENTS.md 用**带标记的引用段**注入，
  重复执行不会重复写入，卸载时能干净移除。

## 手动安装

不想跑脚本时，手工复制即可：

```bash
# Claude Code
cp -r video-to-question-docx ~/.claude/skills/

# Codex
cp -r video-to-question-docx ~/.codex/skills/

# 任意支持 AGENTS.md 的工具：在项目根放一行引用
echo '当用户要提取视频题目时，遵循 ./video-to-question-docx/AGENTS.md' >> AGENTS.md
```

## 团队共享

把技能目录放进仓库，规则文件随仓库提交：

```bash
cp -r video-to-question-docx <repo>/tools/
python <repo>/tools/video-to-question-docx/adapters/install.py \
    --target all --project <repo>
git add <repo>/AGENTS.md <repo>/.cursor/rules/ <repo>/tools/
```

## 验证安装

```bash
# 在目标工具里问一句
"我有个录屏视频，帮我把里面的题提取成 Word"

# 或直接验证脚本可用
python scripts/vq.py doctor
```

## 跨平台说明

| 平台 | 桌面目录 | ffmpeg 探测 |
|---|---|---|
| Windows | `~/Desktop` 或 `~/桌面` | PATH → imageio-ffmpeg → 扫描 `Program Files` 等 |
| macOS | `~/Desktop` | PATH → imageio-ffmpeg → Homebrew（`/opt/homebrew/bin`、`/usr/local/bin`） |
| Linux | `~/Desktop`、`~/桌面` 或 XDG 配置 | PATH → imageio-ffmpeg → `/usr/bin`、`/snap/bin`、`~/.local/bin` |

找不到 ffmpeg 时可显式指定：

```bash
export VQ_FFMPEG=/path/to/ffmpeg    # Linux / macOS
set VQ_FFMPEG=C:\path\to\ffmpeg.exe  # Windows CMD
```

## 常见问题

**Cursor 规则没生效？** 确认文件扩展名是 `.mdc` 而不是 `.md`。
Cursor 的 Agents Window 会忽略 `.cursor/rules/` 下的 `.md` 文件。

**Claude Code 没自动触发？** 检查 `~/.claude/skills/video-to-question-docx/SKILL.md`
是否存在，且 frontmatter 里的 `name` 与目录名一致。也可手动 `/video-to-question-docx`。

**路径含空格或中文？** 所有脚本调用都应使用引号包裹的绝对路径，
`SKILL.md` 与 `AGENTS.md` 已按此编写。

**pip 下载慢？** 加镜像源：
```bash
python -m pip install -i https://mirrors.aliyun.com/pypi/simple/ rapidocr-onnxruntime
```
