# AGENTS.md — 视频题库提取技能

> 本文件是跨 AI 工具的**统一入口**。Codex、Cursor、Windsurf、Cline、Copilot、
> Gemini CLI、Claude Code 均原生读取 AGENTS.md，因此放在技能根目录即可被识别。
>
> 完整技能说明见同目录 `SKILL.md`（Agent Skills 开放规范）。

## 这个技能做什么

把录了题目的视频（考试录屏、刷题回放、手机拍屏）自动提取成结构化 Word 题库：
题干 + 选项 + 题型 + 答题卡 + 答案区 + 质检附录。

## 何时该用它

用户给出视频并要求：导出题目、做题库、生成试卷 Word、"把这段视频里的 N 道题提取出来"。

不适用：题目纯靠口述、画面无文字的场景。

## 怎么用

### 第一步：定位脚本绝对路径（必做）

不同工具的工作目录不同，**不要用相对路径**。先解析：

```bash
python -c "import os;print(os.path.join(os.getcwd(),'scripts','vq.py'))"
```

如果技能不在当前目录，用技能的实际安装路径替代 `os.getcwd()`。
下文 `$VQ` 均指这个绝对路径。

> 注：经 `adapters/install.py` 安装的项目级规则文件（Cursor / Windsurf / Cline）
> 已自动把上述命令替换为技能的实际路径，无需手工解析。

### 第二步：环境自检（首次）

```bash
python "$VQ" doctor --install
```

### 第三步：一键跑通

```bash
python "$VQ" run "<视频绝对路径>" --work vq_work --title "试卷标题"
```

输出默认写到桌面。跑完把完整路径告诉用户。

### 需要调参时分阶段执行

```bash
python "$VQ" probe      "<视频>" --work vq_work
python "$VQ" segment    "<视频>" --work vq_work --fps 2.5 --rescue --verify
python "$VQ" extract    "<视频>" --work vq_work --scale 1.9
python "$VQ" transcribe --work vq_work
python "$VQ" qc         --work vq_work
python "$VQ" render     --work vq_work --out "<输出路径>.docx" --title "标题"
```

## 硬性约束

- **视频里没有答案就不要编答案。** 页面显示「已答 0/N」说明一题未做，交付时明确说明「只有题目」。
- **缺号如实报告。** 视频里没停留的题在文档保留空位并说明，不要用相邻题内容顶替。
- **不要用「文字包围盒自动裁切」正文区**，会把题号和选项字母整体切掉。
- **低置信度题目不擅自改写**，标记出来交复核或如实告知用户。
- 输出默认放桌面，并在回复里给出完整绝对路径。

## 常见问题

| 现象 | 处理 |
|---|---|
| probe 报「未识别到题号行」 | 看 `vq_work/probe/` 采样帧，手工 `--no-box` / `--body-box` |
| 大量缺号 | 扩大 `no_box` 上下边界后重跑 segment，或 `--rescue` |
| 某题内容是相邻题 | `extract --at N:秒` 微调后 `transcribe --keep-old` |
| 题干被截尾 | `body_box` 的 x1 设为视频宽度 |
| 找不到 ffmpeg | 设环境变量 `VQ_FFMPEG` 指向 ffmpeg 可执行文件 |

详细排障见 `references/troubleshooting.md`。

## 依赖

必需：`pillow`、`numpy`、`python-docx`、`ffmpeg`（自动探测或 `imageio-ffmpeg`）。
强烈建议：`rapidocr-onnxruntime`（本地 OCR；缺失时只能靠视觉模型逐题转写）。

## 更多

- `SKILL.md` —— 完整技能说明（Agent Skills 规范）
- `references/vision-review.md` —— 视觉模型复核指南
- `references/troubleshooting.md` —— 排障手册
- `adapters/INSTALL.md` —— 各工具安装方式
