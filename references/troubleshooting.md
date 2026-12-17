# 排障手册

## 1. probe 阶段

### 「未能在采样帧中识别到题号行」

先看采样帧：

```
vq_work/probe/p*.jpg
```

用 ViewImage 打开 2~3 张，判断：

- **题号行确实存在但样式特殊**（如「43/90」没有「第」「题」字，或用纯数字）
  → 手工指定坐标：
  ```bash
  python scripts/vq.py probe "<视频>" --work vq_work \
      --no-box 165,0,400,60 --body-box 146,0,1280,720 --total 90
  ```
- **画面里根本没有题号**（只有题干和选项）
  → 本技能不适用。改用「整屏变化检测 + 逐题人工编号」的思路。

### no_box 框住了题号但 body_box 切掉了内容

`body_box` 的 x1 必须是视频宽度。检查：

```bash
python -c "import json;d=json.load(open('vq_work/layout.json',encoding='utf-8'));print(d['width'],d['height'],d['body_box'])"
```

x1 等于 width 才算正确。

---

## 2. segment 阶段

### 大量缺号

**原因 A：题号行纵坐标漂移。** 浏览器地址栏显示/隐藏时整页内容上下位移 60~80px，
固定裁切框会切空。

处理：把 `no_box` 的 y0 上移到 0、y1 下移覆盖两种版式：

```bash
python scripts/vq.py probe "<视频>" --work vq_work --no-box 165,0,400,140
python scripts/vq.py segment "<视频>" --work vq_work --rescue
```

**原因 B：题目停留太短。** 用 `--rescue` 提高采样率重扫：

```bash
python scripts/vq.py segment "<视频>" --work vq_work --fps 5 --rescue
```

**原因 C：视频里确实没停留**（划得太快）。任何抽取都拿不到，文档保留空位并说明。

### 题号乱序 / 跳号

正常现象：用户可能回看错题、跳题。切题按题号聚合，不要求时间单调。
如果同一个题号出现两段（用户回头重看），取采样点更多的那个中位数。

### fps 怎么选

| 题目停留时长 | 建议 fps |
|---|---|
| ≥ 2 s | 2.0 ~ 2.5 |
| 1 ~ 2 s | 4 |
| < 1 s | 6 ~ 8 |

采样点太少会导致中位数不稳（易取到过渡帧）。经验值：90 题视频用 2.5 fps。

---

## 3. extract 阶段

### 某题内容是相邻题

代表帧取到了翻页过渡区。`--verify` 会把这类题标为 `retake`：

```bash
python scripts/vq.py segment "<视频>" --work vq_work --verify
```

对标记的题逐个微调：

```bash
# 先看 segment.json 里该题的 t_start / t_end，取中间值
python scripts/vq.py extract "<视频>" --work vq_work --at 123:205.9
python scripts/vq.py transcribe --work vq_work --keep-old
```

### 题目图模糊

提高放大倍数和候选帧数：

```bash
python scripts/vq.py extract "<视频>" --work vq_work --scale 2.4 --candidates 7
```

代价是处理变慢。960p 录屏一般 1.9 倍足够。

---

## 4. transcribe 阶段

### 选项字母丢失（A/B/C/D 不见了）

`body_box` 左侧切太靠右。左移到导航栏右缘：

```bash
python scripts/vq.py probe "<视频>" --work vq_work --body-box 120,0,1280,720
```

### 选项内容被并进题干

说明 OCR 把选项行和题干行判成了同一视觉行。检查裁切图是否清晰，
必要时提高 `--scale`。

### 判断题选项为空

页面只有「正确/错误」两个按钮、没有 A/B 标记。解析器会自动按题型补
`A: 正确` / `B: 错误`；若页面用对勾/叉，题干会保留原样。

### 题干里残留题号（如「43. 43. 题干」）

质检会报 `leftover_no`。这是题号行没被剥离干净，通常是题号行和题干行贴得太近，
把 `no_box` 的 y1 下移一点即可。

---

## 5. qc 阶段

### `duplicate_stem`（重复题干）

**先看图再判定。** 样题本身可能重复出题：

```bash
# 找到重复的题号
python -c "
import json
from collections import Counter
qs=[json.loads(l) for l in open('vq_work/questions.jsonl',encoding='utf-8')]
c=Counter(q['stem'] for q in qs)
for s,n in c.items():
    if n>1: print(n,[q['no'] for q in qs if q['stem']==s], s[:40])
"
```

用 ViewImage 看这两题的裁切图，确认题号行是否不同。不同 = 真的重复出题，保留。

### `missing`（缺号）

视频里确实没拍到的题：文档保留空位，在交付说明里写明，不要用相邻题顶替。

---

## 6. render 阶段

### Word 中文显示成方框

缺中文字体。安装微软雅黑或 Noto Sans CJK 后重跑。

### 答题卡太宽

`render.py` 里 `add_answer_sheet` 默认每行 10 题。题目数少时改 `per_row`。

### 答案区想留空待填

答案区默认在视频无答案时留空并注明。也可以完全去掉：

```bash
python scripts/vq.py render --work vq_work --out 题库.docx --no-answer-section
```

---

## 7. 性能

| 视频规模 | 建议 |
|---|---|
| < 30 题 | 默认参数即可 |
| 30 ~ 150 题 | 默认参数，extract 阶段耗时最长 |
| > 150 题 | 降低 `--candidates` 到 3，`--scale` 降到 1.6 |
| 超长（> 2 小时） | 分段处理：用 `--total` 配合人工指定区间 |

OCR 是 CPU 密集型，90 题视频全流程约 3~8 分钟（取决于机器）。

---

## 8. 调试

设置环境变量打印完整异常栈：

```bash
VQ_DEBUG=1 python scripts/vq.py run "<视频>" --work vq_work
```

工作目录可随时删除重跑，不影响源视频。
