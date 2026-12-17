<div align="center">

# video-to-question-docx

**Turn a video of exam questions into a print-ready Word question bank.**

Screen recordings, review sessions, phone-captured screens → stems + options + question types + answer sheet + answer key + QC appendix

[![CI](https://github.com/your-name/video-to-question-docx/actions/workflows/ci.yml/badge.svg)](https://github.com/your-name/video-to-question-docx/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](requirements.txt)
[![Agent Skills](https://img.shields.io/badge/Agent_Skills-open_spec-green.svg)](SKILL.md)

[中文文档](README.md) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Cross-tool install](#one-command-for-every-ai-tool) · [Troubleshooting](references/troubleshooting.md)

</div>

---

## What it is

An **Agent Skill** that also runs as a **standalone CLI**.

Give it a video containing exam questions and it does the rest: locate question
numbers → segment each question → pick the sharpest frame → OCR transcribe →
quality check → render to Word. Everything runs **locally and offline** — no
model quota consumed.

```bash
python scripts/vq.py run "exam-recording.mp4" --title "Final Mock Exam"
# → ~/Desktop/exam-recording-题库.docx
```

Or just ask Claude Code / Cursor / WorkBuddy in plain language:

> "I have a screen recording of exam questions — extract them into a Word doc"

### What the Word file contains

| Section | Content |
|---|---|
| **Cover** | Title, source video, question count, type distribution, flagged count |
| **Body** | Grouped by question type, continuous numbering, aligned options |
| **Answer sheet** | Table with question numbers + bubble cells, print-ready |
| **Answer key** | Listed together; **left blank with a note when the video has no answers — never invented** |
| **QC appendix** | Missing numbers, duplicates, low-confidence questions |

### The problems it actually solves

Generic "video to text" tools fail on this material because:

- **Handheld video shakes**, so frame-similarity segmentation collapses
  (measured: a 150-question recording yielded only 58 segments)
- **Option letters look like stem numbering** — `1.` and `(2)` get mistaken for options
- **Page chrome** ("Please write your answer below", "Answered 0/90") leaks into stems
- **Long lines get clipped at the recording edge**, and auto-cropping cuts off
  question numbers and A/B/C/D labels entirely

Each of these is an **explicit rule with a regression test** here, not something
left to a model's judgement.

---

## Quick start

### 1. Install dependencies (first run)

```bash
python scripts/vq.py doctor --install
```

Installs `pillow`, `numpy`, `python-docx`, `rapidocr-onnxruntime` and locates
ffmpeg (system PATH → `imageio-ffmpeg` static binary → scan common install dirs).
**You do not need to install ffmpeg yourself.**

### 2. Run the whole pipeline

```bash
python scripts/vq.py run "video.mp4" --title "Exam title"
```

Output goes to your Desktop by default; the full path is printed when done.

### 3. Stage-by-stage when you need to tune

Every stage writes its output to disk and can be re-run alone:

```bash
python scripts/vq.py probe      "video.mp4" --work vq_work      # layout detection
python scripts/vq.py segment    "video.mp4" --work vq_work --rescue --verify
python scripts/vq.py extract    "video.mp4" --work vq_work      # per-question crops
python scripts/vq.py transcribe --work vq_work                  # OCR → structure
python scripts/vq.py qc         --work vq_work                  # quality check
python scripts/vq.py render     --work vq_work --out bank.docx
```

---

## How it works

```
doctor      environment check + dependency bootstrap (ffmpeg / RapidOCR / python-docx)
   ↓
probe       sample frames → OCR locates the question-number row and body region → layout.json
   ↓
segment     sample the number row → OCR reads numbers → number→time map → segment.json
   ↓        (median time as the representative frame; scene-change cross-check)
extract     multiple candidate frames → pick sharpest by Laplacian variance → crop & upscale → q/001.jpg
   ↓
transcribe  OCR → parse stem / options / type / answer → questions.jsonl
   ↓        (low-confidence questions get flagged)
qc          missing / duplicate / structure / answer validity / confidence → qc.json
   ↓
render      cover + body by type + answer sheet + answer key + QC appendix → .docx
```

### Five design decisions worth knowing

**1. The anchor is the printed question number, not pixel similarity.**
`第N/M题` is stamped into the frame and survives handheld shake. Each question
takes the **median** of its sample times as the representative frame — farthest
from the page-turn boundary.

**2. Layout is auto-detected; humans only step in on failure.**
`probe` finds the number row via OCR and takes the median bounding box to absorb
vertical drift from a browser address bar appearing/disappearing. Override with
`--no-box` / `--body-box` when detection is wrong.

**3. Cropping follows hard rules — no "smart cropping".**
Right edge always reaches the video's right edge; left edge starts at the nav bar;
upscale 1.9×. Text-bounding-box cropping is deliberately avoided because it
usually lands right of the body's left edge and slices off numbers and labels.

**4. Visual-row merging plus noise filtering.**
OCR often splits `A.` and the option text into separate boxes; rows are merged
before parsing. Fixed page chrome is filtered by rule and never reaches a stem.

**5. Quality control is quantified, not "looks fine".**
Seven check categories produce a machine-readable `qc.json` that also becomes the
Word appendix: numbering continuity, structural completeness, answer validity,
duplicate stems, OCR confidence, content anomalies, coverage.

---

## One command for every AI tool

```bash
python adapters/install.py --target all                       # user level
python adapters/install.py --target all --project /path/repo  # project level
```

| Tool | Target | Location | Scope |
|---|---|---|---|
| WorkBuddy | `workbuddy` | `~/.workbuddy/skills/` | user |
| Claude Code | `claude` | `~/.claude/skills/` | user |
| OpenAI Codex | `codex` | `~/.codex/skills/` | user |
| Generic AGENTS.md | `agents` | `<project>/AGENTS.md` | project |
| Cursor | `cursor` | `<project>/.cursor/rules/*.mdc` | project |
| Windsurf | `windsurf` | `<project>/.windsurf/rules/*.md` | project |
| Cline | `cline` | `<project>/.clinerules/*.md` | project |
| Gemini CLI | `gemini` | `<project>/GEMINI.md` | project |
| GitHub Copilot | `copilot` | `<project>/.github/copilot-instructions.md` | project |

Architecture: **single source of truth + thin adapters**. `SKILL.md`
([Agent Skills open spec](https://agentskills.io)) and `AGENTS.md` (the cross-tool
open standard) hold all content; `adapters/install.py` only rewrites paths and
converts formats. No logic is duplicated — copies always drift.

Installs are idempotent; uninstall removes everything cleanly.
See [adapters/INSTALL.md](adapters/INSTALL.md).

---

## Vision-model review (optional)

OCR degrades on handwriting, heavy glare and very low resolution. `transcribe`
prints a list of flagged question numbers; hand those crops to a vision model and
merge the results back:

```bash
python scripts/vq.py merge --work vq_work --only 12,37,58
```

When two results share a question number, the higher-quality one wins
(confidence × effective length − penalty for missing fields).
Prompt templates and the JSONL format: [references/vision-review.md](references/vision-review.md).

---

## Hard constraints

These are enforced in code, not suggestions:

- **Never invent answers the video does not contain.** If the page shows
  "Answered 0/N", the document says "questions only".
- **Report missing numbers honestly.** Questions that flashed by keep an empty
  slot; neighbouring content is never used as filler.
- **Text clipped at the recording edge cannot be recovered** — no guessing from context.
- **Low-confidence questions are flagged, not rewritten.**
- **A repeated stem is not automatically an OCR error** — the source may repeat
  questions. Check the number row on both frames before deciding.

---

## Known limitations

- Not applicable when questions are **spoken only, with no on-screen text**.
- Text clipped at the right edge of the recording cannot be recovered.
- Questions that flash by too fast are not recoverable; the document keeps a
  blank slot and reports it.
- OCR accuracy drops on handwriting, glare and very low resolution — use
  vision-model review.
- Requires a visible question number (`第N/M题`, `N.`, `(N)`, `Question N`, …).
  **Not applicable when the frame has no question numbers at all.**

---

## Testing

```bash
python tests/test_logic.py      # 32 pure-logic unit tests, seconds, no OCR/ffmpeg needed
python tests/selftest.py        # end-to-end: synthesises a 6-question exam video and runs everything
```

`selftest.py` renders a synthetic exam recording covering single-choice,
multi-choice, true/false and fill-in-the-blank, runs
`probe → segment → extract → transcribe → qc → render`, then asserts question
count, numbering continuity, stem hits, Word section completeness, and that page
chrome never leaks into a stem.

CI runs unit tests on Ubuntu / Windows / macOS × Python 3.9 / 3.11 / 3.13, plus
an end-to-end run and adapter install/uninstall verification on Ubuntu.

---

## Common issues

| Symptom | Cause | Fix |
|---|---|---|
| probe reports "no question-number row" | unusual numbering style | Inspect `vq_work/probe/`, pass `--no-box` / `--body-box` |
| Many missing numbers | number row drifts (address bar) | Widen `no_box` vertically, re-run segment |
| A question shows its neighbour | representative frame hit a transition | `extract --at N:seconds` |
| Stems truncated at the end | body region stops short of the right edge | Set `body_box` x1 to the video width |
| Option letters missing | body region starts too far right | Move `body_box` x0 left to the nav bar edge |
| True/false options empty | page only has Correct/Incorrect buttons | Expected — A:Correct / B:Incorrect are filled in |
| ffmpeg not found | not installed and pip failed | Set `VQ_FFMPEG` to the ffmpeg executable |

Full guide: [references/troubleshooting.md](references/troubleshooting.md).

---

## Contributing

PRs welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first — it states the one
non-negotiable rule: **never invent content the video does not contain.**

When filing an issue, attach `layout.json`, `qc.json` and one question crop.

---

## License

[MIT](LICENSE)
