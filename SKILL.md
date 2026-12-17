---
name: video-to-question-docx
description: 把录了题目的视频（考试录屏、刷题回放、手机拍屏）自动提取成结构化 Word 题库文档，含题干、选项、题型、答题卡、答案区与质检附录。适用于"把这段视频里的题提取出来""视频转题库""录屏整理成试卷 Word""提取 N 道题生成文档"这类需求。全程本地 OCR 离线处理，低置信度题目交视觉模型复核。
agent_created: true
---

# 视频题库提取（video-to-question-docx）

把「考试录屏 / 刷题视频 / 手机拍屏」转成可直接打印或导入题库系统的 Word 文档：
题干 + 选项 + 题型 + 答题卡 + 答案区 + 质检附录。

## 何时使用

- 用户给出一个视频，要求导出里面的题目、做成题库/试卷/Word
- 要求「提取 N 道题」「视频转题库」「录屏整理成文档」
- 需要题号连续、含选项、可打印或可导入刷题程序

不适用：题目纯靠口述、画面无文字的场景。

## 核心思路

**锚点用画面上的题号，不用像素相似度。** 手拍视频的抖动会让帧相似度彻底失效
（实测 150 题素材只切出 58 段）。题号（`第N/M题`）是画面上印死的可靠锚点。

全流程本地 OCR 驱动，不消耗模型额度；只有低置信度题目才需要视觉模型复核。

```
doctor      环境自检 + 依赖自举（ffmpeg / RapidOCR / python-docx）
   ↓
probe       采样帧 → OCR 定位题号行与正文区 → layout.json
   ↓
segment     连续采样题号行 → OCR 读题号 → 题号→时间映射 → segment.json
   ↓        （取中位时间做代表帧，避开换题边界；场景切换交叉校验）
extract     每题挑最清晰帧 → 裁切放大 → q/001.jpg …
   ↓
transcribe  OCR 转写 → 解析题干/选项/题型/答案 → questions.jsonl
   ↓        （低置信度题目进 flags）
qc          缺号 / 重复 / 结构 / 答案合法性 / 置信度 → qc.json
   ↓
render      封面 + 分题型正文 + 答题卡 + 答案区 + 质检附录 → .docx
```

## 执行步骤

### 0. 定位技能目录（每次必做）

不同 AI 工具的当前工作目录不同（项目根 / 工作区 / shell 目录），
直接写相对路径 `scripts/vq.py` 会找不到文件。先解析出绝对路径：

```bash
python -c "import os,sys; print(os.path.join(os.path.dirname(os.path.abspath('<本 SKILL.md 所在目录>')),'scripts','vq.py'))"
```

下文所有命令里的 `$VQ` 都指这个绝对路径。即：

```bash
VQ="<上一步输出的绝对路径>"
```

### 1. 环境自检（首次必跑）

```bash
python "$VQ" doctor --install
```

自动补齐 `pillow`、`numpy`、`python-docx`、`imageio-ffmpeg`（自带 ffmpeg 静态二进制，
不要求系统装 ffmpeg）、`rapidocr-onnxruntime`。

跨平台说明：ffmpeg 探测顺序为 环境变量 `VQ_FFMPEG` → 系统 PATH → imageio-ffmpeg →
扫描常见安装目录（Windows 第三方软件内置 / macOS Homebrew / Linux 系统路径）。
中文 Windows 找不到 ffmpeg 时可加镜像源：
`python -m pip install -i https://mirrors.aliyun.com/pypi/simple/ imageio-ffmpeg`

### 2. 一键跑通（推荐）

```bash
python "$VQ" run "<视频路径>" --work vq_work --title "试卷标题"
```

输出默认写到桌面 `<视频名>-题库.docx`（Windows/macOS/Linux 桌面目录均自动识别，
识别不到则退回工作目录）。跑完把完整路径告诉用户。

### 3. 分阶段执行（需要调参或排障时）

```bash
python "$VQ" probe      "<视频>" --work vq_work
python "$VQ" segment    "<视频>" --work vq_work --fps 2.5 --rescue --verify
python "$VQ" extract    "<视频>" --work vq_work --scale 1.9
python "$VQ" transcribe --work vq_work
python "$VQ" qc         --work vq_work
python "$VQ" render     --work vq_work --out "<输出目录>/题库.docx" --title "标题"
```

每个阶段产物落盘，可单独重跑。工作目录结构：

```
vq_work/
├── layout.json      版式坐标（题号行 / 正文区 / 总题数）
├── segment.json     题号→时间映射、缺号清单、采样明细
├── q/001.jpg …      题目裁切图
├── questions.jsonl  结构化题目（唯一中间表示，可人工编辑）
├── qc.json          质检报告
└── probe/           采样帧，供人工复核版式
```

### 4. 版式确认（probe 之后必做）

用 ViewImage 查看 `vq_work/probe/` 里的采样帧，确认两件事：

- 题号行是否被正确框住（`layout.json` 的 `no_box`）
- 正文区是否完整覆盖「题型行 + 题干 + 全部选项」（`body_box`）

不理想时手工覆盖坐标重跑：

```bash
python "$VQ" probe "<视频>" --work vq_work \
    --no-box 165,0,400,60 --body-box 146,0,1280,720 --total 90
```

坐标是 `x0,y0,x1,y1` 源视频像素。**右侧必须取到视频宽度**，否则长行尾字被裁掉。

### 5. 视觉模型复核（仅低置信度题目）

`transcribe` 会打印存疑题号清单。把这些题的裁切图交给子代理看图转写，
结果写入 `vq_work/vision.jsonl`，再融合：

```bash
python "$VQ" merge --work vq_work --only 12,37,58
```

提示词模板与 JSONL 格式见 `references/vision-review.md`。

### 6. 单题对齐微调

某题导出成了相邻题（切题时间偏了）：

```bash
python "$VQ" extract "<视频>" --work vq_work --at 123:205.9
python "$VQ" transcribe --work vq_work --keep-old
```

## 硬性约束

- **视频里没有答案就不要编答案。** 页面显示「已答 0/N」说明一题未做，交付时明确说明「只有题目」。
- **同一题干出现两次不等于识别错。** 样题本身可能重复出题，回看两帧题号行再判定，不要直接删。
- **缺号如实报告。** 视频里确实没停留的题，在文档保留空位并说明，不要用相邻题内容顶替。
- **不要用「文字包围盒自动裁切」正文区。** 包围盒常落在正文左缘右侧，会把题号和选项字母整体切掉。
- **右侧被录屏边界裁掉的字无法恢复**，不要用相邻题内容或常识补字。
- **低置信度题目不擅自改写**，标记出来交复核或如实告知用户。
- 输出默认放桌面，并在回复里给出完整绝对路径。

## 常见问题速查

| 现象 | 原因 | 处理 |
|---|---|---|
| probe 报「未识别到题号行」 | 题号样式特殊 | 看采样帧，手工 `--no-box` / `--body-box` |
| 大量缺号 | 题号行坐标漂移（地址栏显隐） | 扩大 `no_box` 上下边界后重跑 segment |
| 某题内容是相邻题 | 代表帧取到过渡区 | `extract --at N:秒` 微调 |
| 题干被截尾 | 正文区右侧没到画面边缘 | `body_box` 的 x1 设为视频宽度 |
| 选项字母丢失 | 正文区左侧切太靠右 | `body_box` 的 x0 左移到导航栏右缘 |
| 判断题选项为空 | 页面只有「正确/错误」按钮 | 正常，会自动补 A:正确 / B:错误 |

更多排障细节见 `references/troubleshooting.md`。

## 依赖

必需：`pillow`、`numpy`、`python-docx`、`imageio-ffmpeg`（提供 ffmpeg）。
强烈建议：`rapidocr-onnxruntime`（本地 OCR；缺失时只能靠视觉模型逐题转写）。

全部由 `python "$VQ" doctor --install` 自动安装，无需手工准备。

## 跨工具使用

本技能遵循 Agent Skills 开放规范（`SKILL.md` + `scripts/` + `references/`），
可直接用于 WorkBuddy、Claude Code 等支持该规范的工具。

其他工具（Cursor / Codex / Windsurf / Cline / Gemini CLI / Copilot）通过
`adapters/` 下的适配文件接入，安装方式见 `adapters/INSTALL.md`。

## 参考

- `references/vision-review.md` —— 视觉模型复核的提示词模板与 JSONL 格式
- `references/troubleshooting.md` —— 排障手册与参数调优
- `adapters/INSTALL.md` —— 在其他 AI 工具中安装
- `tests/selftest.py` —— 端到端自测（合成测试视频跑全流程）
