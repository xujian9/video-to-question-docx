# -*- coding: utf-8 -*-
"""Word 文档渲染。

产出结构（企业级试卷版式）：
    封面      标题 / 来源视频 / 题量统计 / 生成时间
    正文      按题型分节，题号连续，选项对齐
    答题卡    表格形式，供打印涂卡
    答案区    集中列出答案；视频无答案时留空并注明
    质检附录  缺号、存疑题、OCR 低置信清单

排版细节：
  * 正文宋体 10.5pt，标题黑体，页边距上下 2.54cm 左右 2.2cm；
  * 选项短（≤12 字）则四个一行，否则一行一个；
  * 题干与选项之间用段前段后间距区分，不靠空行；
  * 答题卡每行 10 题，题号 + 涂卡格；
  * 页脚居中页码。
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Dict, List, Optional

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import model as M

BODY_FONT = "宋体"
HEAD_FONT = "黑体"
MONO_FONT = "Consolas"

GREY = RGBColor(0x66, 0x66, 0x66)
RED = RGBColor(0xC0, 0x30, 0x30)
ACCENT = RGBColor(0x1F, 0x4E, 0x79)


def _set_font(run, name: str = BODY_FONT, size: float = 10.5,
              bold: bool = False, color: Optional[RGBColor] = None) -> None:
    run.font.name = name
    run.font.size = Pt(size)
    run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    # 中文字形必须显式指定 eastAsia，否则 Word 会回退到默认字体
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    rfonts.set(qn("w:eastAsia"), name)


def _para(doc, text: str = "", font: str = BODY_FONT, size: float = 10.5,
          bold: bool = False, color: Optional[RGBColor] = None,
          align=None, space_before: float = 0, space_after: float = 4,
          indent: float = 0.0, line_spacing: float = 1.5):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(space_before)
    pf.space_after = Pt(space_after)
    pf.line_spacing = line_spacing
    if indent:
        pf.left_indent = Cm(indent)
    if align is not None:
        p.alignment = align
    if text:
        r = p.add_run(text)
        _set_font(r, font, size, bold, color)
    return p


def _setup_page(doc) -> None:
    for sec in doc.sections:
        sec.top_margin = Cm(2.54)
        sec.bottom_margin = Cm(2.54)
        sec.left_margin = Cm(2.2)
        sec.right_margin = Cm(2.2)


def _add_page_number(doc) -> None:
    """页脚居中「第 X 页」域代码。"""
    for sec in doc.sections:
        p = sec.footer.paragraphs[0] if sec.footer.paragraphs else sec.footer.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run("第 ")
        _set_font(r, BODY_FONT, 9, color=GREY)
        fld = p.add_run()
        fld._element.append(_field("PAGE"))
        _set_font(fld, BODY_FONT, 9, color=GREY)
        r2 = p.add_run(" 页")
        _set_font(r2, BODY_FONT, 9, color=GREY)


def _field(instr: str):
    from docx.oxml import OxmlElement

    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), instr)
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "1"
    r.append(t)
    fld.append(r)
    return fld


def _set_cell_text(cell, text: str, size: float = 9, bold: bool = False,
                   align=WD_ALIGN_PARAGRAPH.CENTER, color: Optional[RGBColor] = None):
    cell.text = ""
    p = cell.paragraphs[0]
    p.alignment = align
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.line_spacing = 1.0
    r = p.add_run(text)
    _set_font(r, BODY_FONT, size, bold, color)


def _shade_cell(cell, hex_color: str) -> None:
    from docx.oxml import OxmlElement

    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcpr.append(shd)


# ---------------- 各部分 ----------------

def add_cover(doc, title: str, subtitle: str, stats: Dict) -> None:
    _para(doc, "", space_after=60)
    _para(doc, title, font=HEAD_FONT, size=22, bold=True,
          align=WD_ALIGN_PARAGRAPH.CENTER, space_after=10, line_spacing=1.2)
    if subtitle:
        _para(doc, subtitle, font=BODY_FONT, size=12, color=GREY,
              align=WD_ALIGN_PARAGRAPH.CENTER, space_after=40)

    tbl = doc.add_table(rows=0, cols=2)
    tbl.style = "Table Grid"
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    rows = [
        ("题目总数", str(stats.get("total", 0))),
        ("题型分布", stats.get("qtype_text", "—")),
        ("含答案题目", str(stats.get("with_answer", 0))),
        ("存疑待复核", str(stats.get("flagged", 0))),
        ("来源视频", stats.get("video", "—")),
        ("生成时间", stats.get("generated_at", datetime.now().strftime("%Y-%m-%d %H:%M"))),
    ]
    for k, v in rows:
        cells = tbl.add_row().cells
        _set_cell_text(cells[0], k, size=10, bold=True, align=WD_ALIGN_PARAGRAPH.RIGHT)
        _set_cell_text(cells[1], v, size=10, align=WD_ALIGN_PARAGRAPH.LEFT)
        _shade_cell(cells[0], "F2F5F9")
    for row in tbl.rows:
        row.cells[0].width = Cm(3.5)
        row.cells[1].width = Cm(10.5)

    _para(doc, "", space_after=20)
    note = stats.get("note", "")
    if note:
        _para(doc, note, size=9.5, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER)
    doc.add_page_break()


def add_question(doc, q: M.Question, show_answer_inline: bool = False) -> None:
    """渲染一道题。"""
    head = "%d. " % q.no
    p = _para(doc, "", space_before=8, space_after=3, line_spacing=1.5)
    r = p.add_run(head)
    _set_font(r, BODY_FONT, 10.5, bold=True)
    r2 = p.add_run(q.stem or "（题干未识别）")
    _set_font(r2, BODY_FONT, 10.5)

    # 选项：短的四个一行，长的逐行
    texts = q.options
    short = all(len(o.text) <= 12 for o in texts) and 2 <= len(texts) <= 4
    if short:
        line = "    ".join("%s. %s" % (o.label, o.text) for o in texts)
        _para(doc, line, size=10.5, indent=0.75, space_after=3)
    else:
        for o in texts:
            _para(doc, "%s. %s" % (o.label, o.text), size=10.5, indent=0.75,
                  space_after=2)

    if show_answer_inline and q.answer:
        _para(doc, "答案：%s" % q.answer, size=10, indent=0.75, color=ACCENT,
              space_after=2)
    if show_answer_inline and q.analysis:
        _para(doc, "解析：%s" % q.analysis, size=10, indent=0.75, color=GREY,
              space_after=2)
    if q.flags:
        tags = [f for f in q.flags if not f.startswith("invalid:")]
        if tags:
            _para(doc, "⚠ 待复核：%s" % "、".join(tags), size=8.5, indent=0.75,
                  color=RED, space_after=2)


def add_section_title(doc, text: str) -> None:
    _para(doc, text, font=HEAD_FONT, size=14, bold=True, space_before=16,
          space_after=8, line_spacing=1.2)


def add_body(doc, questions: List[M.Question], show_answer_inline: bool = False) -> None:
    """按题型分节渲染正文。"""
    groups: Dict[str, List[M.Question]] = {}
    for q in questions:
        groups.setdefault(q.qtype, []).append(q)
    ordered = [t for t in M.QTYPE_ORDER if t in groups] + \
              [t for t in groups if t not in M.QTYPE_ORDER]
    for qt in ordered:
        qs = sorted(groups[qt], key=lambda x: x.no)
        add_section_title(doc, "%s（共 %d 题）" % (qt, len(qs)))
        for q in qs:
            add_question(doc, q, show_answer_inline)


def add_answer_sheet(doc, questions: List[M.Question], per_row: int = 10) -> None:
    """答题卡：题号 + 涂卡格。"""
    add_section_title(doc, "答题卡")
    _para(doc, "请将正确答案涂黑。", size=9.5, color=GREY, space_after=8)

    qs = sorted(questions, key=lambda x: x.no)
    rows = (len(qs) + per_row - 1) // per_row
    tbl = doc.add_table(rows=rows * 2, cols=per_row)
    tbl.style = "Table Grid"
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, q in enumerate(qs):
        r = (i // per_row) * 2
        c = i % per_row
        _set_cell_text(tbl.cell(r, c), str(q.no), size=8.5, bold=True)
        _shade_cell(tbl.cell(r, c), "EDF1F6")
        n_opt = max(2, min(8, len(q.options) or (2 if q.qtype == M.JUDGE else 4)))
        letters = M.OPTION_LABELS[:n_opt]
        _set_cell_text(tbl.cell(r + 1, c), " ".join(letters), size=8)
    # 补齐空单元格
    for r in range(rows * 2):
        for c in range(per_row):
            cell = tbl.cell(r, c)
            if not cell.text.strip():
                _set_cell_text(cell, "", size=8)
    doc.add_page_break()


def add_answer_section(doc, questions: List[M.Question], per_row: int = 5) -> None:
    """答案区：集中列出答案。"""
    add_section_title(doc, "参考答案")
    with_ans = [q for q in questions if q.answer]
    if not with_ans:
        _para(doc, "视频中未出现答案，以下留空待填。", size=10, color=RED, space_after=8)
    qs = sorted(questions, key=lambda x: x.no)
    rows = (len(qs) + per_row - 1) // per_row
    tbl = doc.add_table(rows=rows * 2, cols=per_row)
    tbl.style = "Table Grid"
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, q in enumerate(qs):
        r = (i // per_row) * 2
        c = i % per_row
        _set_cell_text(tbl.cell(r, c), str(q.no), size=9, bold=True)
        _shade_cell(tbl.cell(r, c), "EDF1F6")
        _set_cell_text(tbl.cell(r + 1, c), q.answer or "", size=9.5)
    for r in range(rows * 2):
        for c in range(per_row):
            cell = tbl.cell(r, c)
            if not cell.text.strip() and (r % 2 == 1):
                _set_cell_text(cell, "", size=9)


def add_qc_appendix(doc, qc: Dict) -> None:
    """质检附录。"""
    add_section_title(doc, "质检附录")
    lines = qc.get("summary_lines", [])
    for ln in lines:
        _para(doc, ln, size=10, space_after=3)
    detail = qc.get("detail", [])
    if detail:
        _para(doc, "存疑题目明细：", size=10, bold=True, space_before=8, space_after=4)
        for d in detail:
            _para(doc, d, size=9, indent=0.5, space_after=2, color=GREY)


# ---------------- 入口 ----------------

def build_docx(
    questions: List[M.Question],
    out_path: str,
    title: str = "题库",
    subtitle: str = "",
    video_name: str = "",
    with_answer_sheet: bool = True,
    with_answer_section: bool = True,
    show_answer_inline: bool = False,
    qc: Optional[Dict] = None,
    note: str = "",
) -> str:
    """渲染完整 Word 文档，返回输出路径。"""
    doc = Document()
    _setup_page(doc)
    _add_page_number(doc)

    # 默认样式
    style = doc.styles["Normal"]
    style.font.name = BODY_FONT
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)

    questions = sorted(questions, key=lambda x: x.no)
    qtype_count: Dict[str, int] = {}
    for q in questions:
        qtype_count[q.qtype] = qtype_count.get(q.qtype, 0) + 1
    qtype_text = "　".join("%s %d" % (k, v) for k, v in sorted(
        qtype_count.items(), key=lambda kv: M.QTYPE_ORDER.index(kv[0])
        if kv[0] in M.QTYPE_ORDER else 99))

    stats = {
        "total": len(questions),
        "qtype_text": qtype_text or "—",
        "with_answer": len([q for q in questions if q.answer]),
        "flagged": len([q for q in questions if q.flags]),
        "video": video_name or "—",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "note": note,
    }

    add_cover(doc, title, subtitle, stats)
    add_body(doc, questions, show_answer_inline)
    doc.add_page_break()
    if with_answer_sheet:
        add_answer_sheet(doc, questions)
    if with_answer_section:
        add_answer_section(doc, questions)
    if qc:
        doc.add_page_break()
        add_qc_appendix(doc, qc)

    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    doc.save(out_path)
    return out_path
