<div align="center">

# video-to-question-docx

**把录了题目的视频，变成一份能直接打印的 Word 题库。**

考试录屏、刷题回放、手机拍屏 → 题干 + 选项 + 题型 + 答题卡 + 答案区 + 质检附录

[![CI](https://github.com/your-name/video-to-question-docx/actions/workflows/ci.yml/badge.svg)](https://github.com/your-name/video-to-question-docx/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](requirements.txt)
[![Agent Skills](https://img.shields.io/badge/Agent_Skills-open_spec-green.svg)](SKILL.md)

[English](README.en.md) · [快速开始](#快速开始) · [工作原理](#工作原理) · [跨 AI 工具](#跨-ai-工具装一条命令) · [排障](references/troubleshooting.md)

</div>

---

## 这是什么

一个 **AI 技能（Agent Skill）**，同时也是一个**可以独立跑的 CLI**。

给它一个录了题目的视频，它自己完成：定位题号 → 切分每道题 → 挑最清晰的一帧 →
OCR 转写 → 质检 → 渲染成 Word。全程**本地离线**，不消耗模型额度。

```bash
python scripts/vq.py run "考试录屏.mp4" --title "2026 期末模拟卷"
# → 桌面/考试录屏-题库.docx
```

也可以在 Claude Code / Cursor / WorkBuddy 里直接说一句话：

> "我有个录屏视频，帮我把里面的题提取成 Word"

### 产出的 Word 长什么样

| 章节 | 内容 |
|---|---|
| **封面** | 标题、来源视频、题量统计、题型分布、存疑题数 |
| **正文** | 按题型分节，题号连续，选项对齐（短选项四个一行） |
| **答题卡** | 表格形式，题号 + 涂卡格，可直接打印 |
| **参考答案** | 集中列出；**视频里没答案就留空并注明，绝不编造** |
| **质检附录** | 缺号、重复题号、低置信度题目清单 |

### 它解决的核心难题

普通"视频转文字"工具在这类素材上会翻车，因为：

- **手拍视频会抖**，帧间相似度切题彻底失效（实测 150 题素材只切出 58 段）
- **选项字母和题干序号长得像**，`1.` `（2）` 会被误当成选项
- **页面有一堆固定文案**（"请在答题区填写答案"、"已答 0/90"）会混进题干
- **长行尾字被录屏边界裁掉**，自动裁切会把题号和 A/B/C/D 一起切没

这个技能把上述每一条都做成了**显式规则 + 回归测试**，而不是靠模型"看着办"。

---

## 快速开始

### 1. 装依赖（首次必跑）

```bash
python scripts/vq.py doctor --install
```

自动补齐 `pillow`、`numpy`、`python-docx`、`rapidocr-onnxruntime`，
并探测 ffmpeg（系统 PATH → `imageio-ffmpeg` 静态二进制 → 扫描常见安装目录，
**不要求你手工装 ffmpeg**）。

> 国内网络 pip 慢时加镜像：
> `python -m pip install -i https://mirrors.aliyun.com/pypi/simple/ rapidocr-onnxruntime`

### 2. 一键跑通

```bash
python scripts/vq.py run "视频.mp4" --title "试卷标题"
```

输出默认写到桌面。跑完会打印完整路径。

### 3. 需要调参时分阶段执行

每个阶段产物落盘，可单独重跑，不用从头再来：

```bash
python scripts/vq.py probe      "视频.mp4" --work vq_work      # 版式探测
python scripts/vq.py segment    "视频.mp4" --work vq_work --rescue --verify
python scripts/vq.py extract    "视频.mp4" --work vq_work      # 导出题目裁切图
python scripts/vq.py transcribe --work vq_work                 # OCR 转写
python scripts/vq.py qc         --work vq_work                 # 质检
python scripts/vq.py render     --work vq_work --out 题库.docx
```

---

## 工作原理

```
doctor      环境自检 + 依赖自举（ffmpeg / RapidOCR / python-docx）
   ↓
probe       采样帧 → OCR 定位题号行与正文区 → layout.json
   ↓
segment     连续采样题号行 → OCR 读题号 → 题号→时间映射 → segment.json
   ↓        （中位数做代表帧，避开换题边界；场景切换交叉校验）
extract     每题多候选帧 → 按拉普拉斯方差挑最清晰 → 裁切放大 → q/001.jpg
   ↓
transcribe  OCR 转写 → 解析题干/选项/题型/答案 → questions.jsonl
   ↓        （低置信度题目进 flags）
qc          缺号 / 重复 / 结构 / 答案合法性 / 置信度 → qc.json
   ↓
render      封面 + 分题型正文 + 答题卡 + 答案区 + 质检附录 → .docx
```

### 五个关键设计决策

**1. 锚点用画面上的题号，不用像素相似度。**
题号（`第N/M题`）是画面上印死的可靠锚点，手拍抖动也拿它没办法。
切题时每个题号取其所有采样时间的**中位数**作代表帧 —— 离换题边界最远。

**2. 版式自动探测，失败才人工介入。**
`probe` 在采样帧里用 OCR 找题号行，对包围盒取中位数抗地址栏显隐造成的位移，
并据此推导正文区。探测不准时用 `--no-box` / `--body-box` 手工覆盖。

**3. 裁切有硬规则，不做"智能裁切"。**
右侧一直取到视频右边缘，左侧从导航栏右边界开始，放大 1.9 倍。
不用文字包围盒自动裁切 —— 它常落在正文左缘右侧，把题号和选项字母整体切掉。

**4. 视觉行合并 + 噪声过滤。**
OCR 常把 `A.` 和 `选项文字` 拆成两块，先按视觉行合并再解析；
页面固定文案（导航、按钮、答题区引导语）用规则剔除，不进题干。

**5. 质检量化，不是"看一眼觉得没问题"。**
七类检查输出机器可读的 `qc.json`，同时进 Word 附录：
题号连续性、结构完整性、答案合法性、重复题干、OCR 置信度、内容异常、覆盖率。

### 中间产物

```
vq_work/
├── layout.json      版式坐标（题号行 / 正文区 / 总题数）
├── segment.json     题号→时间映射、缺号清单、采样明细
├── q/001.jpg …      题目裁切图（人工复核用）
├── questions.jsonl  结构化题目 —— 唯一中间表示，可人工编辑
├── qc.json          质检报告
└── probe/           采样帧，供人工复核版式
```

`questions.jsonl` 是整个流程的枢纽：可以手工改，可以增量重跑，
可以融合视觉模型复核结果（`merge` 子命令）。

---

## 跨 AI 工具：装一条命令

同一份源码，装到所有主流 AI 工具。

```bash
python adapters/install.py --target all                       # 用户级
python adapters/install.py --target all --project /path/repo  # 项目级
```

| 工具 | 目标名 | 位置 | 范围 |
|---|---|---|---|
| WorkBuddy | `workbuddy` | `~/.workbuddy/skills/` | 用户级 |
| Claude Code | `claude` | `~/.claude/skills/` | 用户级 |
| OpenAI Codex | `codex` | `~/.codex/skills/` | 用户级 |
| 通用 AGENTS.md | `agents` | `<项目>/AGENTS.md` | 项目级 |
| Cursor | `cursor` | `<项目>/.cursor/rules/*.mdc` | 项目级 |
| Windsurf | `windsurf` | `<项目>/.windsurf/rules/*.md` | 项目级 |
| Cline | `cline` | `<项目>/.clinerules/*.md` | 项目级 |
| Gemini CLI | `gemini` | `<项目>/GEMINI.md` | 项目级 |
| GitHub Copilot | `copilot` | `<项目>/.github/copilot-instructions.md` | 项目级 |

架构是**单一事实来源 + 薄适配层**：`SKILL.md`（[Agent Skills 开放规范](https://agentskills.io)）
与 `AGENTS.md`（跨工具开放标准）是唯一内容源，`adapters/install.py` 只做路径重写与格式转换，
不复制逻辑 —— 多份副本必然漂移。

安装幂等（重复执行不重复写入），卸载干净（不留空壳文件）。
详见 [adapters/INSTALL.md](adapters/INSTALL.md)。

---

## 视觉模型复核（可选）

OCR 对手写体、严重反光、极低分辨率素材会掉准确率。`transcribe` 会打印存疑题号清单，
把这些题的裁切图交给视觉模型看图转写，结果写入 `vq_work/vision.jsonl` 再融合：

```bash
python scripts/vq.py merge --work vq_work --only 12,37,58
```

融合时同题号取质量更高者（置信度 × 有效字数 − 缺项惩罚）。
提示词模板与 JSONL 格式见 [references/vision-review.md](references/vision-review.md)。

---

## 硬性约束

这些不是建议，是代码里强制执行的规则：

- **视频里没有答案就不要编答案。** 页面显示「已答 0/N」说明一题未做，交付时明确说明「只有题目」。
- **缺号如实报告。** 视频里没停留的题在文档保留空位，不用相邻题内容顶替。
- **右侧被裁掉的字无法恢复**，不用相邻题内容或常识补字。
- **低置信度题目不擅自改写**，标记出来交复核。
- **同一题干出现两次不等于识别错** —— 样题本身可能重复出题，回看两帧题号行再判定。

---

## 已知限制

- 题目**纯靠口述、画面无文字**的场景不适用。
- 视频右侧被录屏边界裁掉的字无法恢复。
- 视频里一闪而过没停留的题目提取不到，文档保留空位并如实报告。
- OCR 对手写体、严重反光、极低分辨率素材准确率下降，需视觉模型复核。
- 依赖画面上有题号（`第N/M题`、`N.`、`（N）`、`Question N` 等）。**画面里完全没有题号时不适用。**

---

## 测试

```bash
python tests/test_logic.py      # 纯逻辑单测，32 项，秒级，不需要 OCR / ffmpeg
python tests/selftest.py        # 端到端：合成 6 题仿考试录屏，跑完整流水线
```

`selftest.py` 合成一段包含单选/多选/判断/填空的仿考试页面视频，
跑完 `probe → segment → extract → transcribe → qc → render` 并断言：
题数、题号连续性、题干命中、Word 章节完整性、页面提示语不混入题干。

CI 在 Ubuntu / Windows / macOS × Python 3.9 / 3.11 / 3.13 上跑单测，
另在 Ubuntu 上跑端到端自测与适配器安装脚本验证。

---

## 目录结构

```
SKILL.md                    技能说明（Agent Skills 规范）
AGENTS.md                   跨工具统一入口（Codex/Cursor/Windsurf/Cline/Gemini/Copilot）
scripts/vq.py               CLI 入口（9 个子命令，支持断点续跑）
scripts/vqlib/
├── paths.py                技能目录自解析（解决各工具 cwd 不一致）
├── env.py                  环境探测与依赖自举
├── video.py                视频元信息与抽帧（统一封装 ffmpeg）
├── ocr.py                  OCR 引擎封装 + 题号/题型解析
├── detect.py               版式探测
├── segment.py              切题：题号→时间映射
├── extract.py              题目裁切图导出（最清晰帧优选）
├── transcribe.py           OCR 转写与结构化解析
├── model.py                题目数据模型与校验
├── render.py               Word 渲染
└── qc.py                   质检
adapters/
├── install.py              一键安装到各工具（幂等重装 + 干净卸载）
└── INSTALL.md              各工具安装说明
references/
├── vision-review.md        视觉模型复核指南
└── troubleshooting.md      排障手册
tests/
├── test_logic.py           纯逻辑单元测试
└── selftest.py             端到端自测
```

---

## 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| probe 报「未识别到题号行」 | 题号样式特殊 | 看 `vq_work/probe/` 采样帧，手工 `--no-box` / `--body-box` |
| 大量缺号 | 题号行坐标漂移（地址栏显隐） | 扩大 `no_box` 上下边界后重跑 segment |
| 某题内容是相邻题 | 代表帧取到过渡区 | `extract --at N:秒` 微调 |
| 题干被截尾 | 正文区右侧没到画面边缘 | `body_box` 的 x1 设为视频宽度 |
| 选项字母丢失 | 正文区左侧切太靠右 | `body_box` 的 x0 左移到导航栏右缘 |
| 判断题选项为空 | 页面只有「正确/错误」按钮 | 正常，会自动补 A:正确 / B:错误 |
| 找不到 ffmpeg | 未安装且 pip 装不上 | 设环境变量 `VQ_FFMPEG` 指向 ffmpeg 可执行文件 |

完整排障见 [references/troubleshooting.md](references/troubleshooting.md)。

---

## 贡献

欢迎 PR。提交前请读 [CONTRIBUTING.md](CONTRIBUTING.md)，
里面写了这个项目唯一不可妥协的底线：**视频里没有的内容，绝不编造。**

报告问题请用 Issue 模板，并附上 `layout.json`、`qc.json` 和一张题目裁切图。

---

## License

[MIT](LICENSE)
