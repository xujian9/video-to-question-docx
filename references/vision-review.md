# 视觉模型复核指南

本地 OCR 能搞定绝大多数印刷体题目，但以下情况需要视觉模型介入：

- 置信度低于阈值（默认 0.80）的题
- 画面模糊、拍屏反光、手持抖动
- 含公式、代码、表格等 OCR 易错的结构
- 质检报出 `retake` / `no_mismatch` / `empty_stem` / `no_options` 的题

复核原则：**只修识别错误，不改写内容、不补全视频里没有的信息。**

---

## 1. 筛选待复核题目

`transcribe` 结束后会打印存疑题号清单。也可以直接读数据：

```bash
python -c "
import json
qs=[json.loads(l) for l in open('vq_work/questions.jsonl',encoding='utf-8')]
bad=[q for q in qs if q['flags'] or q['conf']<0.80]
print(len(bad),'题待复核')
print([q['no'] for q in bad])
"
```

## 2. 分派子代理

按每批 15~25 张图分片，`run_in_background: true` 并行 3~4 路。

### 提示词模板

> 任务：逐字抄写图片里的中文考试题目，修正 OCR 识别错误。
>
> 图片目录：`<绝对路径>/vq_work/q/`
> 需要处理：012.jpg、037.jpg、058.jpg（共 3 个）
>
> 每张图是考试录屏的裁切图，顶部有「单选题/多选题 第N/90题」，下面是题干和 A/B/C/D 选项。
>
> 对每一张图：用 ViewImage 查看（一次一张），逐字转写题号、题干全文、每个选项的字母与文字。
>
> 写入：`<绝对路径>/vq_work/vision.jsonl`
>
> 格式：每题一行 JSON（不要代码块、不要解释）：
> ```
> {"no": 12, "qtype": "单选", "stem": "题干全文", "options": [{"label": "A", "text": "选项A"}, {"label": "B", "text": "选项B"}], "answer": "", "analysis": ""}
> ```
>
> 硬性要求：
> - `no` 写画面上真实印着的题号（`第N/90题` 里的 N），不是文件名
> - 逐字转写，保留中文标点，不改写不润色
> - 判断题写 `A: 正确` / `B: 错误`
> - 视频里没有答案就留空 `answer: ""`，**不要编答案**
> - 只有真的看不清才写 `[不清]`，不要滥用

## 3. 融合结果

```bash
python scripts/vq.py merge --work vq_work
# 或只融合指定题号
python scripts/vq.py merge --work vq_work --only 12,37,58
```

融合策略：同题号取质量评分更高者。评分 = OCR 置信度 × 100 + 题干字数权重
+ 选项数 × 3 - 结构问题数 × 15。视觉模型结果自带 `vision` 标记，融合后保留。

## 4. 什么时候不用复核

- 全部题目置信度 ≥ 0.90 且质检无结构问题 → 直接交付
- 只有 1~2 题低置信但题干完整 → 在交付说明里指出题号即可

## 5. 复核后的二次质检

```bash
python scripts/vq.py qc --work vq_work
python scripts/vq.py render --work vq_work --out "D:/out/题库.docx" --title "标题"
```

务必重跑质检，确认复核没有引入新的结构问题（选项字母重复、答案指向不存在项等）。
