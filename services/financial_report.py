from __future__ import annotations

import io
from datetime import date, datetime
from typing import Any

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

DOCX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)

ORGANIZATION_ACRONYM = "SJBFWA"
ORGANIZATION_NAME = "San Juan Babay Fisherfolk & Workers Association"
REPORT_TITLE = "FINANCIAL TRANSACTION REPORT"
CONFIDENTIALITY_NOTICE = (
    "This document contains confidential financial information. "
    "Unauthorized distribution is prohibited."
)
EMPTY_SECTION_TEXT = "No transactions recorded"

TABLE_HEADERS = (
    "Member ID",
    "Member Name",
    "Transaction Date",
    "Transaction Details",
    "Amount",
    "Status",
)

SECTION_DEFINITIONS = (
    ("savings", "Savings Transactions"),
    ("loan", "Loan Transactions"),
    ("dues", "Monthly Dues Transactions"),
    ("social", "Social Funds Transactions"),
    ("penalties", "Penalties"),
)

MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

FONT_NAME = "Calibri"
PRIMARY_COLOR = RGBColor(0x12, 0x50, 0x2F)
MONTH_HEADING_COLOR = RGBColor(0x17, 0x67, 0x3C)
MUTED_COLOR = RGBColor(0x5B, 0x6B, 0x63)
WHITE_COLOR = RGBColor(0xFF, 0xFF, 0xFF)

PRIMARY_FILL = "12502F"
ALT_ROW_FILL = "F1F7F3"
BORDER_COLOR = "B4C8BC"
DIVIDER_COLOR = "C9D8CF"

COLUMN_WIDTHS = (
    Inches(0.85),
    Inches(1.45),
    Inches(0.95),
    Inches(1.95),
    Inches(1.0),
    Inches(0.87),
)


def format_report_date(value: Any) -> str:
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return f"{MONTH_NAMES[value.month - 1]} {value.day}, {value.year}"
    return str(value or "")


def format_currency(value: Any) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    sign = "-" if amount < 0 else ""
    return f"{sign}\u20b1{abs(amount):,.2f}"


def format_month_year(year: int, month: int) -> str:
    return f"{MONTH_NAMES[month - 1]} {year}"


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.min


def group_transactions_by_month(
    rows: list[dict[str, Any]],
) -> list[tuple[str, list[dict[str, Any]]]]:
    buckets: dict[tuple[int, int] | None, list[dict[str, Any]]] = {}
    for row in rows:
        raw_date = row.get("date")
        if isinstance(raw_date, datetime):
            raw_date = raw_date.date()
        key = (raw_date.year, raw_date.month) if isinstance(raw_date, date) else None
        buckets.setdefault(key, []).append(row)

    ordered_keys = sorted(key for key in buckets if key is not None)
    if None in buckets:
        ordered_keys.append(None)

    groups: list[tuple[str, list[dict[str, Any]]]] = []
    for key in ordered_keys:
        month_rows = sorted(
            buckets[key],
            key=lambda row: (_as_date(row.get("date")), row.get("id") or 0),
        )
        label = (
            format_month_year(key[0], key[1])
            if key is not None
            else "Undated Transactions"
        )
        groups.append((label, month_rows))
    return groups


def _set_run_font(
    run,
    *,
    size: float | None = None,
    bold: bool | None = None,
    italic: bool | None = None,
    color: RGBColor | None = None,
) -> None:
    run.font.name = FONT_NAME
    r_pr = run._element.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is not None:
        for attribute in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            r_fonts.set(qn(attribute), FONT_NAME)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if color is not None:
        run.font.color.rgb = color


def _add_bottom_border(paragraph, *, color: str, size: str) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), size)
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), color)
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def _add_text_paragraph(
    document,
    text: str,
    *,
    size: float = 10,
    bold: bool = False,
    italic: bool = False,
    color: RGBColor | None = None,
    align=WD_ALIGN_PARAGRAPH.LEFT,
    space_before: float = 0,
    space_after: float = 0,
    keep_with_next: bool = False,
):
    paragraph = document.add_paragraph()
    paragraph.alignment = align
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(space_before)
    fmt.space_after = Pt(space_after)
    fmt.line_spacing = 1.0
    fmt.keep_with_next = keep_with_next
    run = paragraph.add_run(text)
    _set_run_font(run, size=size, bold=bold, italic=italic, color=color)
    return paragraph


def _add_field(paragraph, code: str, *, size: float = 8) -> None:
    begin_run = paragraph.add_run()
    _set_run_font(begin_run, size=size, color=MUTED_COLOR)
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    begin_run._r.append(begin)

    instr_run = paragraph.add_run()
    _set_run_font(instr_run, size=size, color=MUTED_COLOR)
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {code} "
    instr_run._r.append(instr)

    separate_run = paragraph.add_run()
    _set_run_font(separate_run, size=size, color=MUTED_COLOR)
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    separate_run._r.append(separate)

    value_run = paragraph.add_run("1")
    _set_run_font(value_run, size=size, color=MUTED_COLOR)

    end_run = paragraph.add_run()
    _set_run_font(end_run, size=size, color=MUTED_COLOR)
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    end_run._r.append(end)


def _configure_header(header) -> None:
    paragraph = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
    for child in list(paragraph._p):
        if child.tag != qn("w:pPr"):
            paragraph._p.remove(child)
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(2)
    run = paragraph.add_run(f"{ORGANIZATION_ACRONYM}  |  Financial Transaction Report")
    _set_run_font(run, size=8, color=MUTED_COLOR)
    _add_bottom_border(paragraph, color=DIVIDER_COLOR, size="4")


def _configure_footer(footer) -> None:
    paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    for child in list(paragraph._p):
        if child.tag != qn("w:pPr"):
            paragraph._p.remove(child)
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.space_before = Pt(2)
    paragraph.paragraph_format.space_after = Pt(1)

    run = paragraph.add_run(f"{ORGANIZATION_ACRONYM}  |  Page ")
    _set_run_font(run, size=8, color=MUTED_COLOR)
    _add_field(paragraph, "PAGE", size=8)
    run = paragraph.add_run(" of ")
    _set_run_font(run, size=8, color=MUTED_COLOR)
    _add_field(paragraph, "NUMPAGES", size=8)

    org_paragraph = footer.add_paragraph()
    org_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    org_paragraph.paragraph_format.space_before = Pt(0)
    org_paragraph.paragraph_format.space_after = Pt(1)
    run = org_paragraph.add_run(ORGANIZATION_NAME)
    _set_run_font(run, size=7.5, color=MUTED_COLOR)

    notice_paragraph = footer.add_paragraph()
    notice_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    notice_paragraph.paragraph_format.space_before = Pt(0)
    notice_paragraph.paragraph_format.space_after = Pt(0)
    run = notice_paragraph.add_run(CONFIDENTIALITY_NOTICE)
    _set_run_font(run, size=7.5, italic=True, color=MUTED_COLOR)


def _configure_document(document, *, generated_on, scope, member=None, member_count=None) -> None:
    section = document.sections[0]
    section.page_width = Inches(8.27)
    section.page_height = Inches(11.69)
    section.top_margin = Inches(0.7)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.6)
    section.right_margin = Inches(0.6)
    section.header_distance = Inches(0.3)
    section.footer_distance = Inches(0.3)

    normal = document.styles["Normal"]
    normal.font.name = FONT_NAME
    normal.font.size = Pt(10)
    normal.paragraph_format.space_after = Pt(0)
    normal_r_pr = normal.element.get_or_add_rPr()
    normal_fonts = normal_r_pr.find(qn("w:rFonts"))
    if normal_fonts is not None:
        for attribute in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            normal_fonts.set(qn(attribute), FONT_NAME)

    document.core_properties.title = f"{REPORT_TITLE} - {ORGANIZATION_ACRONYM}"
    document.core_properties.author = ORGANIZATION_ACRONYM
    document.core_properties.subject = "Financial Transaction Report"

    section.different_first_page_header_footer = True
    _configure_header(section.header)
    _configure_footer(section.footer)
    _configure_footer(section.first_page_footer)

    _add_text_paragraph(
        document,
        ORGANIZATION_ACRONYM,
        size=20,
        bold=True,
        color=PRIMARY_COLOR,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_after=0,
    )
    _add_text_paragraph(
        document,
        ORGANIZATION_NAME,
        size=10.5,
        bold=True,
        color=MUTED_COLOR,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_after=8,
    )
    _add_text_paragraph(
        document,
        REPORT_TITLE,
        size=15,
        bold=True,
        color=PRIMARY_COLOR,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_before=4,
        space_after=4,
    )
    _add_text_paragraph(
        document,
        f"Report Generated: {format_report_date(generated_on)}",
        size=9.5,
        color=MUTED_COLOR,
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_after=2,
    )

    if scope == "admin":
        count = int(member_count or 0)
        label = "member" if count == 1 else "members"
        last_paragraph = _add_text_paragraph(
            document,
            f"Coverage: All Members ({count} {label})",
            size=9.5,
            bold=True,
            color=PRIMARY_COLOR,
            align=WD_ALIGN_PARAGRAPH.CENTER,
            space_after=4,
        )
    else:
        member = member or {}
        _add_text_paragraph(
            document,
            f"Member: {member.get('name') or 'Unknown Member'}",
            size=9.5,
            bold=True,
            color=PRIMARY_COLOR,
            align=WD_ALIGN_PARAGRAPH.CENTER,
            space_after=2,
        )
        last_paragraph = _add_text_paragraph(
            document,
            f"Member ID: {member.get('id') or 'N/A'}",
            size=9.5,
            color=MUTED_COLOR,
            align=WD_ALIGN_PARAGRAPH.CENTER,
            space_after=4,
        )

    _add_bottom_border(last_paragraph, color=DIVIDER_COLOR, size="6")


def _set_cell_background(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    tc_pr.append(shading)


def _set_table_borders(table) -> None:
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "4")
        element.set(qn("w:space"), "0")
        element.set(qn("w:color"), BORDER_COLOR)
        borders.append(element)
    tbl_pr.append(borders)


def _set_table_fixed_layout(table) -> None:
    tbl_pr = table._tbl.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tbl_pr.append(layout)


def _set_repeat_table_header(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    header = OxmlElement("w:tblHeader")
    header.set(qn("w:val"), "true")
    tr_pr.append(header)


def _set_row_cant_split(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    cant_split = OxmlElement("w:cantSplit")
    tr_pr.append(cant_split)


def _write_cell(
    cell,
    value: Any,
    *,
    bold: bool = False,
    size: float = 8.2,
    color: RGBColor | None = None,
    align=WD_ALIGN_PARAGRAPH.LEFT,
) -> None:
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    paragraph = cell.paragraphs[0]
    for child in list(paragraph._p):
        if child.tag != qn("w:pPr"):
            paragraph._p.remove(child)
    paragraph.alignment = align
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(1.5)
    fmt.space_after = Pt(1.5)
    fmt.line_spacing = 1.0
    text = " ".join(str("" if value is None else value).split())
    run = paragraph.add_run(text)
    _set_run_font(run, size=size, bold=bold, color=color)


def _add_transactions_table(document, rows) -> None:
    table = document.add_table(rows=1, cols=len(TABLE_HEADERS))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    _set_table_borders(table)
    _set_table_fixed_layout(table)

    header_row = table.rows[0]
    _set_repeat_table_header(header_row)
    _set_row_cant_split(header_row)
    for index, label in enumerate(TABLE_HEADERS):
        cell = header_row.cells[index]
        cell.width = COLUMN_WIDTHS[index]
        _set_cell_background(cell, PRIMARY_FILL)
        _write_cell(
            cell,
            label,
            bold=True,
            size=8.5,
            color=WHITE_COLOR,
            align=WD_ALIGN_PARAGRAPH.CENTER,
        )

    ordered_rows = sorted(
        rows,
        key=lambda row: (_as_date(row.get("date")), row.get("id") or 0),
    )

    for row_index, record in enumerate(ordered_rows):
        row = table.add_row()
        _set_row_cant_split(row)
        values = (
            record.get("member_id") or "",
            record.get("member_name") or "",
            format_report_date(record.get("date")),
            record.get("details") or "",
            format_currency(record.get("amount")),
            record.get("status") or "",
        )
        alignments = (
            WD_ALIGN_PARAGRAPH.LEFT,
            WD_ALIGN_PARAGRAPH.LEFT,
            WD_ALIGN_PARAGRAPH.LEFT,
            WD_ALIGN_PARAGRAPH.LEFT,
            WD_ALIGN_PARAGRAPH.RIGHT,
            WD_ALIGN_PARAGRAPH.CENTER,
        )
        for index, value in enumerate(values):
            cell = row.cells[index]
            cell.width = COLUMN_WIDTHS[index]
            if row_index % 2 == 1:
                _set_cell_background(cell, ALT_ROW_FILL)
            _write_cell(
                cell,
                value,
                size=8.2,
                align=alignments[index],
            )

    for index, width in enumerate(COLUMN_WIDTHS):
        table.columns[index].width = width


def _add_section_heading(document, index: int, title: str) -> None:
    paragraph = document.add_paragraph(style="Heading 2")
    paragraph.paragraph_format.space_before = Pt(16)
    paragraph.paragraph_format.space_after = Pt(5)
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.line_spacing = 1.0
    run = paragraph.add_run(f"{index}. {title}")
    _set_run_font(run, size=12.5, bold=True, italic=False, color=PRIMARY_COLOR)


def _add_month_heading(document, label: str) -> None:
    paragraph = document.add_paragraph(style="Heading 3")
    paragraph.paragraph_format.space_before = Pt(10)
    paragraph.paragraph_format.space_after = Pt(3)
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.line_spacing = 1.0
    run = paragraph.add_run(label)
    _set_run_font(
        run,
        size=10.5,
        bold=True,
        italic=False,
        color=MONTH_HEADING_COLOR,
    )


def build_financial_report(
    *,
    scope: str,
    generated_on: date,
    categories: dict[str, list[dict[str, Any]]],
    member: dict[str, str] | None = None,
    member_count: int | None = None,
) -> bytes:
    document = Document()
    _configure_document(
        document,
        generated_on=generated_on,
        scope=scope,
        member=member,
        member_count=member_count,
    )

    for index, (key, title) in enumerate(SECTION_DEFINITIONS, start=1):
        _add_section_heading(document, index, title)
        rows = categories.get(key) or []
        if not rows:
            _add_text_paragraph(
                document,
                EMPTY_SECTION_TEXT,
                size=9.5,
                italic=True,
                color=MUTED_COLOR,
                space_after=2,
            )
            continue
        for month_label, month_rows in group_transactions_by_month(rows):
            _add_month_heading(document, month_label)
            _add_transactions_table(document, month_rows)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
