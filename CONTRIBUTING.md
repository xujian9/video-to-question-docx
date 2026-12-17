# 贡献指南

## 先说清楚这个项目的底线

这是一个**提取**工具，不是生成工具。有一条规则贯穿所有代码：

> **视频里没有的内容，绝不编造。**

- 视频里没有答案 → 答案区留空并注明，不要"顺手补上"
- 某题在视频里一闪而过没停留 → 报告缺号，不要拿相邻题内容顶替
- 长行尾字被录屏边界裁掉 → 报告，不要用常识补字
- OCR 置信度低 → 标记 `low_conf` 交复核，不要擅自改写

PR 里凡是"让输出看起来更完整"但内容来源不明的改动，一律不接受。

## 本地开发

```bash
git clone https://github.com/your-name/video-to-question-docx.git
cd video-to-question-docx

python -m pip install -r requirements.txt
python scripts/vq.py doctor          # 确认 ffmpeg / OCR 就绪

python tests/test_logic.py           # 纯逻辑单测，秒级
python tests/selftest.py             # 端到端自测（合成视频跑全流程）
```

改了解析规则就跑 `test_logic.py`，改了流水线就跑 `selftest.py`。两者都应在提交前全绿。

## 改代码时注意

**解析规则要有测试。** `tests/test_logic.py` 里的每个用例都对应一个真实踩过的坑
（页面引导语混进题干、题干序号被当成选项、OCR 把选项拆成两块……）。
新增规则请补一条对应用例，并写清"为什么需要它"。

**不要引入新的重依赖。** 目前必需依赖只有 pillow / numpy / python-docx，
OCR 走 rapidocr-onnxruntime。ffmpeg 靠探测复用，不强制下载。
引入 OpenCV 之类的大依赖前先开 Issue 讨论。

**保持跨平台。** 路径一律用 `os.path.join` 与列表参数（不走 shell），
ffmpeg 调用统一走 `vqlib/video.py`，不要在别处拼 ffmpeg 命令。

**改了行为就同步文档。** `SKILL.md`、`AGENTS.md`、`references/` 三处描述同一套流程，
改了一处要核对另外两处，否则不同 AI 工具会按不同说明执行。

## 提交 PR

- 一个 PR 只做一件事
- 标题写清动机，例如 `fix: 判断题页面无 A/B 标记时补标准选项`
- 填完 PR 模板里的自查项
- 修 bug 请在描述里写根因，不要只写"修好了"

## 报告问题

用 Issue 模板。**务必附上 `vq_work/` 里的 `layout.json`、`qc.json` 和一张题目裁切图** ——
这三样能把复现效率提高一个数量级。

设 `VQ_DEBUG=1` 可以拿到完整异常栈：

```bash
VQ_DEBUG=1 python scripts/vq.py run "<视频>" --work vq_work
```

## 加新题型 / 新版式

1. 在 `scripts/vqlib/ocr.py` 的 `_TYPE_PATTERNS` 加题型关键词
2. 在 `scripts/vqlib/model.py` 补 `QTYPE_ORDER` 与 `validate()` 规则
3. 在 `scripts/vqlib/transcribe.py` 处理该题型特有的页面结构
4. 在 `tests/test_logic.py` 补用例
5. 在 `tests/selftest.py` 的 `QUESTIONS` 加一道该题型的样题

## 加新 AI 工具适配

内容只写在 `SKILL.md`（Agent Skills 规范）与 `AGENTS.md`（跨工具开放标准）两处，
`adapters/install.py` 只做路径重写与格式转换，**不复制逻辑** ——
多份副本必然漂移。加新工具时：

1. 在 `adapters/install.py` 加 `install_<tool>()`，复用 `_rewrite_paths`
2. 登记到 `TARGETS` 与 `_PROJECT_TARGETS`
3. 更新 `adapters/INSTALL.md` 的支持表
4. 验证幂等安装与干净卸载
