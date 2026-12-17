# EXPORT STORE: finished PDF, Excel and PowerPoint files are stored and served
# again (shared/reporting/export_store.py). Raise export_store.EXPORT_REVISION
# whenever a change here alters what a downloaded file holds.
"""
BranchSight magazine-style PDF report generator.

Matches the LendSight PDF style: Georgia fonts, navy headers, KeepTogether
for section blocks, AI narrative boxes, proper number formatting.

Layout: FLOW, DON'T PAGINATE.
Forced PageBreaks:
  #1 After cover
  #2 After team page
  #3 Before landscape bank table (if needed)
  #4 After landscape (return to portrait)
Everything else flows naturally with Spacer(1, 24) between sections.
"""

import os
import re
from io import BytesIO
from datetime import datetime

import pandas as pd
from reportlab.platypus import (
    Spacer, NextPageTemplate, PageBreak, Paragraph,
    KeepTogether, Table, TableStyle as TS, Image, HRFlowable,
)
from reportlab.lib.units import inch
from reportlab.lib.colors import HexColor, white
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_JUSTIFY, TA_CENTER

from justdata.shared.utils.report_time import analysis_date, analysis_stamp
from justdata.shared.pdf.base_report import (
    MagazineDocTemplate, USABLE_WIDTH, L_USABLE_WIDTH, build_team_page,
)
from justdata.shared.pdf.styles import (
    HEADING_2, BODY_TEXT, BODY_TEXT_SMALL,
    SOURCE_CAPTION, TABLE_CAPTION,
    TABLE_HEADER_TEXT, TABLE_CELL_TEXT, TABLE_CELL_NUMBER,
    NAVY, RULE_COLOR, BODY_FONT, BODY_FONT_BOLD, BODY_FONT_ITALIC,
    HEADLINE_FONT_BOLD, HEADER_BG, ALT_ROW_BG, MEDIUM_GRAY,
    build_table_style, markdown_to_reportlab, pdf_text,
)
from justdata.shared.pdf import narrative_block as _nb
from justdata.shared.pdf.components import (
    latest_year,
    build_data_table, build_key_findings, build_source_caption,
    ai_narrative_to_flowables, format_change_cell,
)
from justdata.apps.branchsight.pdf_charts import (
    render_branch_trend_chart, render_hhi_chart, chart_to_image, hhi_of,
)
from justdata.apps.branchsight.version import __version__
from justdata.shared.utils.no_data import NO_DATA, is_missing
from justdata.shared.reporting.report_builder import BANK_CHANGE_NOTE, NEW_TO_COUNTY
from justdata.apps.branchsight.comparison import METHODS as COMPARISON_METHODS
from justdata.apps.branchsight import lmi as _lmi
from justdata.apps.branchsight import population as _pop
from justdata.apps.branchsight.comparison_pdf import comparison_story


# ---------------------------------------------------------------------------
# Compact styles (local to this module)
# ---------------------------------------------------------------------------
_COMPACT_BODY = ParagraphStyle(
    'BSCompactBody', fontName='Georgia', fontSize=12, leading=16,
    textColor=HexColor('#333333'), alignment=TA_JUSTIFY, spaceAfter=5,
)

_AI_TAG = ParagraphStyle(
    'BSAITag', fontName='Georgia-Italic', fontSize=9, leading=12,
    textColor=HexColor('#aaaaaa'), spaceAfter=3,
)

_COMPACT_CAPTION = ParagraphStyle(
    'BSCompactCaption', fontName='Georgia-Italic', fontSize=9, leading=12,
    textColor=HexColor('#999999'), spaceAfter=4,
)

_COMPACT_FINDING = ParagraphStyle(
    'BSCompactFinding', fontName='Georgia', fontSize=13, leading=17,
    textColor=HexColor('#333333'), alignment=TA_LEFT, spaceAfter=6,
    leftIndent=8,
)

_COMPACT_H1 = ParagraphStyle(
    'BSCompactH1', fontName=HEADLINE_FONT_BOLD, fontSize=20, leading=24,
    textColor=NAVY, spaceBefore=6, spaceAfter=6, keepWithNext=True,
)

_COMPACT_H2 = ParagraphStyle(
    'BSCompactH2', fontName=HEADLINE_FONT_BOLD, fontSize=15, leading=19,
    textColor=NAVY, spaceBefore=6, spaceAfter=4,
)

_INLINE_NARRATIVE = ParagraphStyle(
    'BSInlineNarrative', fontName='Georgia', fontSize=12, leading=16,
    textColor=HexColor('#333333'), alignment=TA_JUSTIFY, spaceAfter=4,
)

_TABLE_INTRO = ParagraphStyle(
    'BSTableIntro', fontName='Georgia', fontSize=12, leading=16,
    textColor=HexColor('#444444'), alignment=TA_JUSTIFY, spaceAfter=6,
)

_AI_DISCLAIMER = ParagraphStyle(
    'BSAIDisclaimer', fontName='Georgia-Italic', fontSize=9, leading=12,
    textColor=HexColor('#aaaaaa'), spaceBefore=4, spaceAfter=6,
)

_METHODS_COMPACT = ParagraphStyle(
    'BSMethodsCompact', fontName='Georgia', fontSize=10, leading=13.5,
    textColor=HexColor('#666666'), alignment=TA_JUSTIFY, spaceAfter=4,
)

_METRIC_CELL = ParagraphStyle(
    'BSMetricCell', fontName=BODY_FONT, fontSize=9.5, leading=12,
    textColor=HexColor('#333333'),
)

_METRIC_BOLD = ParagraphStyle(
    'BSMetricBold', fontName=BODY_FONT_BOLD, fontSize=9.5, leading=12,
    textColor=HexColor('#1e3a5f'),
)


# ---------------------------------------------------------------------------
# Layout helpers
# ---------------------------------------------------------------------------
def _h1(text):
    return Paragraph(text, _COMPACT_H1)


def _h2(text):
    return Paragraph(text, _COMPACT_H2)


def _caption(text):
    return Paragraph(text, _COMPACT_CAPTION)


def _ai_tag():
    return Paragraph('AI-selected narrative \u2014 Anthropic Claude', _AI_TAG)


def _ai_narrative_block(narrative_text, ai=False, explanation=''):
    """The gray narrative box, one piece per paragraph, with the checked "What
    this means" paragraph when there is one (shared with LendSight, 2026-12-07)."""
    return _nb.narrative_block(narrative_text, ai=ai, explanation=explanation)


def _narrative(ai, key, text):
    """One section's narrative box after a small gap, or nothing."""
    if not (text and isinstance(text, str) and text.strip()):
        return []
    return [Spacer(1, 6)] + _nb.section_block(ai, key, text)


def _compact_key_findings(findings_text):
    """Build compact key findings callout box."""
    if not findings_text:
        return Spacer(1, 0)

    import re
    lines = findings_text.strip().split('\n')
    finding_flowables = []

    for line in lines:
        line = line.strip()
        if not line:
            continue
        line = re.sub(r'^[\-\*\u2022]\s*', '', line)
        line = re.sub(r'^\d+\.\s*', '', line)
        line = markdown_to_reportlab(line)
        if line:
            finding_flowables.append(
                Paragraph(f'&bull; {line}', _COMPACT_FINDING)
            )

    if not finding_flowables:
        return Spacer(1, 0)

    callout = Table(
        [[finding_flowables]],
        colWidths=[USABLE_WIDTH],
        style=TS([
            ('BACKGROUND', (0, 0), (-1, -1), HexColor('#f0f7ff')),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ]),
    )
    return callout


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------
def _df_to_dicts(df_or_list):
    """Convert DataFrame or list-of-dicts to list of dicts."""
    if df_or_list is None:
        return []
    if isinstance(df_or_list, pd.DataFrame):
        if df_or_list.empty:
            return []
        return df_or_list.to_dict('records')
    if isinstance(df_or_list, list):
        return df_or_list
    return []


def _fmt_int(val):
    """Format an integer with comma separators."""
    if is_missing(val) or val == '' or val == NO_DATA:
        return NO_DATA
    try:
        return f'{int(float(str(val).replace(",", ""))):,}'
    except (ValueError, TypeError):
        return str(val)


def _fmt_deposits(val):
    """Format deposits string (already in millions from report_builder)."""
    if is_missing(val) or val in ('', 'N/A', NO_DATA):
        return NO_DATA
    return f'${val}M' if not str(val).startswith('$') else val


def _fmt_pct(val):
    """Format a percentage to 1 decimal place."""
    if is_missing(val) or val == '' or val == NO_DATA:
        return NO_DATA
    try:
        return f'{float(val):.1f}%'
    except (ValueError, TypeError):
        return str(val)


def _fmt_change(val):
    """Format a change value with sign."""
    if is_missing(val) or val == '' or val == NO_DATA:
        return NO_DATA
    try:
        v = int(float(str(val).replace(',', '')))
        if v > 0:
            return f'+{v:,}'
        elif v < 0:
            return f'{v:,}'
        else:
            return '0'
    except (ValueError, TypeError):
        return str(val)


# ---------------------------------------------------------------------------
# Section 1: Yearly Summary Table
# ---------------------------------------------------------------------------
def _build_summary_table(summary_data, report_data=None):
    """Build the yearly branch summary table.

    summary_data: DataFrame or list of dicts with 'Variable' key and year columns.
    """
    rows = _df_to_dicts(summary_data)
    if not rows:
        return Spacer(1, 0), False

    sample = rows[0]

    # Find year columns and special columns
    year_cols = []
    for k in sorted(sample.keys()):
        if k in ('Variable', 'Net Change'):
            continue
        try:
            yr = int(str(k).strip())
            if 2000 <= yr <= 2030:
                year_cols.append(str(k))
        except (ValueError, TypeError):
            pass

    if not year_cols:
        return Spacer(1, 0), False

    has_net_change = 'Net Change' in sample
    # Population Share (Jay, 2026-12-14): the share of the county's population in each tract type.
    has_pop = _pop.get(report_data) is not None

    # Build header
    header_labels = ['Variable'] + year_cols
    if has_pop:
        header_labels.append('Pop. Share')
    if has_net_change:
        header_labels.append('Net Change')
    header_row = [Paragraph(str(h), TABLE_HEADER_TEXT) for h in header_labels]

    # Column widths
    var_width = 2.0 * inch
    year_width = 0.8 * inch
    change_width = 0.8 * inch
    widths = [var_width] + [year_width] * len(year_cols)
    if has_pop:
        widths.append(change_width)
    if has_net_change:
        widths.append(change_width)

    # Build data rows
    table_data = [header_row]
    for row in rows:
        cells = []
        var_name = str(row.get('Variable', ''))
        is_total = 'total' in var_name.lower()

        # Variable name cell
        style = _METRIC_BOLD if is_total else _METRIC_CELL
        cells.append(Paragraph(var_name, style))

        # Year columns
        for yc in year_cols:
            cells.append(_fmt_int(row.get(yc, '')))

        # Population share of the tract type (the Total row is the whole county)
        if has_pop:
            ps = 100.0 if is_total else _pop.share_for(report_data, var_name)
            cells.append(_fmt_pct(ps) if ps is not None else NO_DATA)

        # Net Change
        if has_net_change:
            cells.append(_fmt_change(row.get('Net Change', '')))

        table_data.append(cells)

    num_rows = len(table_data)
    table = Table(table_data, colWidths=widths, repeatRows=1, hAlign='LEFT')

    VT_HEADER = HexColor('#2C5F8A')
    style_cmds = [
        ('BACKGROUND', (0, 0), (-1, 0), VT_HEADER),
        ('TEXTCOLOR', (0, 0), (-1, 0), white),
        ('FONTNAME', (0, 0), (-1, 0), 'Georgia-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('FONTNAME', (0, 1), (-1, -1), 'Georgia'),
        ('FONTSIZE', (0, 1), (-1, -1), 9.5),
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('GRID', (0, 0), (-1, -1), 0.5, HexColor('#E0E0E0')),
        ('LINEBELOW', (0, 0), (-1, 0), 1, VT_HEADER),
        # Bold the Total Branches row (first data row)
        ('FONTNAME', (0, 1), (-1, 1), 'Georgia-Bold'),
        ('LINEBELOW', (0, 1), (-1, 1), 1.5, VT_HEADER),
    ]

    # Alternating row backgrounds
    for i in range(2, num_rows):
        if i % 2 == 0:
            style_cmds.append(('BACKGROUND', (0, i), (-1, i), HexColor('#F8FAFB')))

    table.setStyle(TS(style_cmds))
    return table, True


# ---------------------------------------------------------------------------
# Section 3: Bank Networks Table
# ---------------------------------------------------------------------------
def _build_bank_table(bank_data, max_rows=20):
    """Build the top banks table.

    bank_data: DataFrame or list of dicts from create_bank_summary.
    Columns: Bank Name, Total Branches, Deposits ($ Millions),
             LMI Only Branches, MMCT Only Branches, Both LMICT/MMCT Branches,
             Net Change
    """
    rows = _df_to_dicts(bank_data)
    if not rows:
        return Spacer(1, 0), False, False

    # Sort by total branches descending, take top N
    rows = sorted(rows, key=lambda x: int(str(x.get('_total_branches', x.get('Total Branches', 0))).replace(',', '') or 0),
                  reverse=True)[:max_rows]

    _TRACT_KEYS = ('LMI Only Branches', 'MMCT Only Branches', 'Both LMICT/MMCT Branches')
    # (data_key, header_label, width_pt). Bank Name takes the rest of the page width, so names and
    # "New to this county" stay on one line and the list fits one landscape page (Jay, 2026-12-06).
    _COL_DEFS = [
        ('Bank Name', 'Bank Name', 0), ('Total Branches', 'Branches', 56), ('Deposits ($ Millions)', 'Deposits ($M)', 60),
        ('LMI Only Branches', 'LMI Only', 64), ('MMCT Only Branches', 'MMCT Only', 64),
        ('Both LMICT/MMCT Branches', 'Both', 64), ('Net Change', 'Net Chg.', 78)]

    # Filter to columns that exist in data
    sample = rows[0]
    col_order, display_headers, widths = [], [], []
    for key, header, w in _COL_DEFS:
        if key in sample:
            col_order.append(key)
            display_headers.append(header)
            widths.append(w)

    if not col_order:
        return Spacer(1, 0), False, False

    # Check if this needs landscape (7+ columns with many rows)
    needs_landscape = len(col_order) >= 7 and len(rows) > 15
    page_w = L_USABLE_WIDTH if needs_landscape else USABLE_WIDTH
    if not needs_landscape:
        widths = [w if w else 104 for w in widths]
        widths = [w * page_w / sum(widths) for w in widths]
    else:
        widths = [w if w else page_w - sum(widths) for w in widths]

    # Lender-name paragraph style
    _bank_name = ParagraphStyle(
        'BankNameCompact', fontName='Georgia', fontSize=9.5 if len(rows) <= 16 else 9,
        leading=12 if len(rows) <= 16 else 11, textColor=HexColor('#333333'),
    )
    _hdr = ParagraphStyle(
        'BankHeader', fontName='Georgia-Bold', fontSize=8.5,
        leading=12, textColor=white, alignment=TA_CENTER,
    )
    _new_bank = ParagraphStyle(
        'NewBank', fontName='Georgia', fontSize=8, leading=9.5,
        textColor=HexColor('#333333'), alignment=TA_CENTER,
    )

    header_row = [Paragraph(str(h), _hdr) for h in display_headers]
    table_data = [header_row]

    for row in rows:
        cells = []
        for col in col_order:
            val = row.get(col, '')
            if val is None:
                val = ''
            if col == 'Bank Name':
                cells.append(Paragraph(pdf_text(val), _bank_name))
            elif col == 'Net Change' and val == NEW_TO_COUNTY:
                cells.append(Paragraph(pdf_text(val), _new_bank))
            elif col == 'Net Change':
                cells.append(_fmt_change(val))
            elif col in _TRACT_KEYS:
                # The PDF shows shares only; counts are on the page's Number view and in Excel (Jay, 2026-12-13).
                _m = re.search(r'\(\s*([\d.]+)%\s*\)', str(val))
                cells.append(f'{_m.group(1)}%' if _m else str(val))
            else:
                cells.append(str(val))
        table_data.append(cells)

    num_rows = len(table_data)
    VT_HEADER = HexColor('#2C5F8A')

    style_cmds = [
        ('BACKGROUND', (0, 0), (-1, 0), VT_HEADER),
        ('TEXTCOLOR', (0, 0), (-1, 0), white),
        ('FONTNAME', (0, 0), (-1, 0), 'Georgia-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('FONTSIZE', (0, 1), (-1, -1), 9.5 if num_rows <= 17 else 9),
        ('FONTNAME', (0, 1), (-1, -1), 'Georgia'),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 3 if num_rows <= 17 else 1),  # 20 banks fit one page
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3 if num_rows <= 17 else 1),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('GRID', (0, 0), (-1, -1), 0.4, HexColor('#E0E0E0')),
        ('LINEBELOW', (0, 0), (-1, 0), 1, VT_HEADER),
    ] + [('BACKGROUND', (0, i), (-1, i), HexColor('#F8FAFB')) for i in range(2, num_rows, 2)]
    table = Table(table_data, colWidths=widths, repeatRows=1, hAlign='LEFT')
    table.setStyle(TS(style_cmds))
    return table, True, needs_landscape


# ---------------------------------------------------------------------------
# County-by-County Table (unused — single-county only app)
# ---------------------------------------------------------------------------
def _build_county_table(county_data):
    """Build the county-by-county comparison table."""
    rows = _df_to_dicts(county_data)
    if not rows or len(rows) < 2:
        return Spacer(1, 0), False

    _COL_DEFS = [
        ('County', 'County', 150),
        ('Total Branches', 'Branches', 65),
        ('LMI Only Branches', 'LMI Only', 75),
        ('MMCT Only Branches', 'MMCT Only', 75),
        ('Both LMICT/MMCT Branches', 'Both LMI/MMCT', 80),
        ('Number of Banks', 'Banks', 55),
    ]

    sample = rows[0]
    col_order, display_headers, widths = [], [], []
    for key, header, w in _COL_DEFS:
        if key in sample:
            col_order.append(key)
            display_headers.append(header)
            widths.append(w)

    if not col_order:
        return Spacer(1, 0), False

    _hdr = ParagraphStyle(
        'CountyHeader', fontName='Georgia-Bold', fontSize=10,
        leading=12, textColor=white, alignment=TA_CENTER,
    )

    header_row = [Paragraph(str(h), _hdr) for h in display_headers]
    table_data = [header_row]

    for row in rows:
        cells = []
        for col in col_order:
            val = row.get(col, '')
            if col == 'County':
                cells.append(Paragraph(pdf_text(val), _METRIC_CELL))
            else:
                cells.append(str(val) if val is not None else '')
        table_data.append(cells)

    num_rows = len(table_data)
    VT_HEADER = HexColor('#2C5F8A')

    style_cmds = [
        ('BACKGROUND', (0, 0), (-1, 0), VT_HEADER),
        ('TEXTCOLOR', (0, 0), (-1, 0), white),
        ('FONTNAME', (0, 0), (-1, 0), 'Georgia-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('FONTSIZE', (0, 1), (-1, -1), 9.5),
        ('FONTNAME', (0, 1), (-1, -1), 'Georgia'),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('GRID', (0, 0), (-1, -1), 0.5, HexColor('#E0E0E0')),
        ('LINEBELOW', (0, 0), (-1, 0), 1, VT_HEADER),
    ]

    for i in range(2, num_rows):
        if i % 2 == 0:
            style_cmds.append(('BACKGROUND', (0, i), (-1, i), HexColor('#F8FAFB')))

    table = Table(table_data, colWidths=widths, repeatRows=1, hAlign='LEFT')
    table.setStyle(TS(style_cmds))
    return table, True


# ---------------------------------------------------------------------------
# Section: HHI Table
# ---------------------------------------------------------------------------
def _build_hhi_table(hhi_by_year_data):
    """Build a simple HHI by year table."""
    if not hhi_by_year_data:
        return Spacer(1, 0), False

    years = []
    values = []
    for item in hhi_by_year_data:
        try:
            yr = int(item.get('year', 0))
            hhi = hhi_of(item)  # same field as the web chart (hhi_value)
            if yr:
                years.append(str(yr))
                values.append(f'{round(hhi):,}' if hhi is not None and hhi > 0 else '\u2014')
        except (ValueError, TypeError):
            continue

    if not years:
        return Spacer(1, 0), False

    header_labels = ['Year'] + years
    data_row = ['HHI'] + values
    header_row = [Paragraph(str(h), TABLE_HEADER_TEXT) for h in header_labels]

    widths = [1.2 * inch] + [0.8 * inch] * len(years)
    table_data = [header_row, data_row]

    table = Table(table_data, colWidths=widths, hAlign='LEFT')
    table.setStyle(build_table_style(num_rows=2))
    return table, True


# ---------------------------------------------------------------------------
# Main PDF generator
# ---------------------------------------------------------------------------
def generate_branchsight_pdf(report_data, metadata, ai_insights=None):
    """Generate a magazine-style PDF report and return as BytesIO."""
    ai = ai_insights or {}
    buf = BytesIO()

    doc = MagazineDocTemplate(
        buf,
        app_name='BranchSight \u2014 Branch Access Analysis',
        footer_source='Source: FDIC Summary of Deposits compiled by NCRC',
    )

    story = []

    # ------------------------------------------------------------------
    # Prepare metadata
    # ------------------------------------------------------------------
    counties = metadata.get('counties', [])
    if isinstance(counties, dict):
        counties = list(counties.values()) or list(counties.keys())
    elif not isinstance(counties, (list, tuple)):
        counties = [counties] if counties else []

    county_display = ', '.join(str(c) for c in counties[:3])
    if len(counties) > 3:
        county_display += f' (+{len(counties) - 3} more)'

    years = metadata.get('years', '')
    if isinstance(years, (list, tuple)):
        year_strs = sorted(str(y) for y in years)
        date_range = f'{year_strs[0]} \u2013 {year_strs[-1]}' if len(year_strs) > 1 else year_strs[0] if year_strs else ''
    else:
        date_range = str(years) if years else ''

    # Set cover attributes (read by _draw_cover canvas callback)
    doc.cover_title = 'Branch Access\nAnalysis'
    doc.cover_subtitle = county_display
    doc.cover_date_range = date_range
    doc.cover_loan_purpose = ''  # Not applicable for BranchSight
    doc.cover_generated = analysis_date(metadata)

    # ==================================================================
    # PAGE 1: COVER
    # ==================================================================
    story.append(Spacer(1, 1))
    story.append(NextPageTemplate('full_width'))
    story.append(PageBreak())

    # ==================================================================
    # PAGE 2: ABOUT THE NCRC RESEARCH TEAM
    # ==================================================================
    story.extend(build_team_page())
    story.append(NextPageTemplate('full_width'))
    story.append(PageBreak())

    # Overview: the one validated paragraph the model may write, labeled AI only when it did.
    overview = ai.get('overview', '')
    if overview and isinstance(overview, str) and overview.strip():
        story.append(_h1('Overview'))
        story.extend(_nb.overview_block(ai))
        story.append(Spacer(1, 6))

    # ==================================================================
    # KEY FINDINGS
    # ==================================================================
    key_findings = ai.get('key_findings', '')
    if key_findings and isinstance(key_findings, str) and key_findings.strip():
        story.append(_h1('Key Findings'))
        story.append(_compact_key_findings(key_findings))
        story.append(Spacer(1, 12))

    # ==================================================================
    # SECTION 1: YEARLY BREAKDOWN
    # ==================================================================
    summary_df = report_data.get('summary')
    s1_table, s1_has = _build_summary_table(summary_df, report_data)
    table_narratives = ai.get('table_narratives', {})
    s1_narrative = _narrative(ai, 'table1', table_narratives.get('table1', ''))

    if s1_has:
        story.append(Spacer(1, 24))
        # The table shares a page with the start of its narrative; nothing is
        # scaled down (Jay, 2026-12-07).
        story.extend(_nb.on_one_page([
            _h1('Section 1: Yearly Breakdown'),
            Paragraph(
                'This table shows the annual branch counts for the selected geography '
                'from the FDIC Summary of Deposits. Branch categories are mutually exclusive: '
                'LMI Only branches are in low-to-moderate income census tracts that are not '
                'majority-minority; MMCT Only branches are in majority-minority tracts that '
                'are not LMI; Both LMICT/MMCT are in tracts that meet both criteria. '
                'Net Change is calculated from the first to last year of the analysis period. '
                + (_pop.note(report_data) + ' ' if _pop.note(report_data) else '')
                + _lmi.pdf_text(_lmi.tract_sentence(report_data, metadata)),
                _TABLE_INTRO,
            ),
            s1_table, _caption('Source: FDIC Summary of Deposits (SOD), compiled by NCRC'),
        ] + s1_narrative, s1_table))
    else:
        story.extend(s1_narrative)

    # ==================================================================
    # BRANCH TREND CHART
    # ==================================================================
    summary_rows = _df_to_dicts(summary_df)
    trend_buf = render_branch_trend_chart(summary_rows)
    if trend_buf:
        story.append(Spacer(1, 16))
        trend_img = _nb.image_at_width(trend_buf, USABLE_WIDTH)   # its own shape, never squeezed
        if trend_img:
            story.append(KeepTogether([trend_img, _caption(
                'Source: FDIC Summary of Deposits. Shows total unique branch locations per year.'
            )]))

    # ==================================================================
    # SECTION 2: COUNTY, METRO, STATE AND NATIONAL COMPARISON
    # ==================================================================
    story.extend(comparison_story(report_data.get('comparison') or {}, _h1, _TABLE_INTRO, _caption, _narrative(
        ai, 'comparison', table_narratives.get('comparison', '')), _nb.on_one_page, _h2))

    # ==================================================================
    # SECTION 3: BANK NETWORKS
    # ==================================================================
    bank_df = report_data.get('by_bank')
    s2_table, s2_has, s2_landscape = _build_bank_table(bank_df)

    if s2_has:
        if s2_landscape:
            story.append(NextPageTemplate('landscape'))
            story.append(PageBreak())
        else:
            story.append(Spacer(1, 24))

        bank_count = min(20, len(_df_to_dicts(bank_df)))
        bank_year = latest_year(metadata.get('years', ''))
        story.append(KeepTogether([
            _h1('Section 3: Bank Networks'),
            Paragraph(
                f'Top {bank_count} banks by branch count in the selected geography'
                + (f' in {bank_year}, the most recent year in this report' if bank_year else '')
                + '. '
                'Deposits are in millions of dollars. LMI Only, MMCT Only, and Both '
                'columns show the share of each bank\'s branches in those tracts. Net Change is '
                'the difference in a bank\'s total branches between the first and last year, '
                'matched on its FDIC RSSD ID.',
                _TABLE_INTRO,
            ),
        ]))
        s2_narrative = _narrative(ai, 'table2', table_narratives.get('table2', ''))
        tail = [_caption(BANK_CHANGE_NOTE),
                _caption('Source: FDIC Summary of Deposits. Full bank list available in Excel export.')]
        if s2_landscape:
            story.extend([s2_table] + tail)
            story.append(NextPageTemplate('full_width'))
            story.append(PageBreak())
            story.extend(s2_narrative)
        else:
            # The bank table with the start of its narrative (2026-12-07).
            story.extend(_nb.on_one_page([s2_table, KeepTogether(tail)] + s2_narrative, s2_table))
    else:
        story.extend(_narrative(ai, 'table2', table_narratives.get('table2', '')))

    # ==================================================================
    # SECTION 4: MARKET CONCENTRATION (HHI)
    # ==================================================================
    hhi_by_year = report_data.get('hhi_by_year', [])
    if hhi_by_year:
        story.append(Spacer(1, 24))
        story.append(_h1('Section 4: Market Concentration'))

        # HHI info box + chart side by side
        hhi_info_text = (
            '<b>Herfindahl-Hirschman Index (HHI)</b><br/><br/>'
            'The HHI measures market concentration by summing the squares of '
            'each bank\u2019s deposit market share.<br/><br/>'
            '<b>How to read:</b><br/>'
            '&bull; &lt;1,500 = Low concentration<br/>'
            '&bull; 1,500\u20132,500 = Moderate concentration<br/>'
            '&bull; &gt;2,500 = High concentration<br/><br/>'
            'Based on total deposit amounts. Range: 0\u201310,000.'
        )
        _hhi_info_style = ParagraphStyle(
            'BSHHIInfo', fontName='Georgia', fontSize=10, leading=13.5,
            textColor=HexColor('#444444'),
        )
        hhi_info_box = Table(
            [[[Paragraph(hhi_info_text, _hhi_info_style)]]],
            colWidths=[USABLE_WIDTH * 0.34 - 7],
            style=TS([
                ('BACKGROUND', (0, 0), (-1, -1), HexColor('#f5f5f5')),
                ('LEFTPADDING', (0, 0), (-1, -1), 10),
                ('RIGHTPADDING', (0, 0), (-1, -1), 10),
                ('TOPPADDING', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ]),
        )

        hhi_chart_buf = render_hhi_chart(hhi_by_year)
        chart_w = USABLE_WIDTH * 0.63
        hhi_chart_img = _nb.image_at_width(hhi_chart_buf, chart_w)     # its own shape, never squeezed

        if hhi_chart_img:
            gap = 14
            left_w = USABLE_WIDTH * 0.34 - gap // 2
            right_w = USABLE_WIDTH * 0.66 - gap // 2
            hhi_layout = Table(
                [[[hhi_info_box], [hhi_chart_img]]],
                colWidths=[left_w, right_w],
            )
            hhi_layout.setStyle(TS([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            story.append(hhi_layout)
        else:
            story.append(hhi_info_box)

        story.append(_caption(
            'Source: FDIC Summary of Deposits. HHI &lt;1,500 = low concentration, '
            '1,500\u20132,500 = moderate concentration, &gt;2,500 = high concentration'
        ))

        # HHI table
        hhi_table, hhi_has = _build_hhi_table(hhi_by_year)
        hhi_narrative = _narrative(ai, 'hhi_trends_discussion', ai.get('hhi_trends_discussion', ''))
        if hhi_has:
            # The table whole, with the start of its narrative (2026-12-07: its
            # header row was left alone at the foot of a page).
            story.append(Spacer(1, 8))
            story.extend(_nb.on_one_page([hhi_table, Spacer(1, 0)] + hhi_narrative, hhi_table))
        else:
            story.extend(hhi_narrative)

    # ==================================================================
    # METHODOLOGY
    # ==================================================================
    story.append(Spacer(1, 24))
    story.append(HRFlowable(
        width='100%', thickness=0.5, color=RULE_COLOR,
        spaceAfter=8, spaceBefore=4,
    ))

    _meth_h3 = ParagraphStyle(
        'BSMethH3', fontName=BODY_FONT_BOLD, fontSize=12, leading=15,
        textColor=NAVY, spaceBefore=6, spaceAfter=3,
    )
    _meth_h4 = ParagraphStyle(
        'BSMethH4', fontName=BODY_FONT_BOLD, fontSize=10, leading=13,
        textColor=HexColor('#333333'), spaceBefore=4, spaceAfter=2,
    )
    _meth_bullet = ParagraphStyle(
        'BSMethBullet', fontName='Georgia', fontSize=9.5, leading=12.5,
        textColor=HexColor('#666666'), leftIndent=10, spaceAfter=1,
    )

    meth_heading = _h1('Methodology')
    meth_elements = []

    # Data Sources
    meth_elements.append(Paragraph('Data Sources', _meth_h3))
    meth_elements.append(Paragraph(
        '<b>FDIC Summary of Deposits:</b> This report uses data from the Federal Deposit '
        'Insurance Corporation (FDIC) Summary of Deposits (SOD). Branch-level data is '
        'sourced from the FDIC\u2019s annual survey of all FDIC-insured institutions, '
        'compiled and maintained in NCRC\u2019s curated databases.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>Branch Service Types:</b> This analysis includes all branch service types '
        'reported in the FDIC Summary of Deposits, including Full Service Branches, '
        'Limited Service Branches, Drive-Through Branches, and other service types.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>Census Data:</b> Census tract characteristics (income level, minority share and '
        'population) come from the FFIEC census tract table.',
        _METHODS_COMPACT))

    # Definitions
    meth_elements.append(Paragraph('Definitions', _meth_h3))
    meth_elements.append(Paragraph(
        '<b>Branch:</b> A unique physical branch location identified using the FDIC branch '
        'number (uninumbr), the persistent branch identifier. The RSSD ID identifies the institution. Branch counts represent distinct physical locations.',
        _METHODS_COMPACT))

    meth_elements.append(Paragraph('Census Tract Income Categories', _meth_h4))
    for line in [
        'Low Income Tract: Median family income under 50% of AMFI',
        'Moderate Income Tract: 50% to under 80% of AMFI',
        'Middle Income Tract: 80% to under 120% of AMFI',
        'Upper Income Tract: 120% of AMFI or more',
        'LMI Census Tract (LMICT): under 80% of AMFI (Low + Moderate combined)',
    ]:
        meth_elements.append(Paragraph(f'&bull; {line}', _meth_bullet))
    meth_elements.extend(Paragraph(_lmi.pdf_text(t), _METHODS_COMPACT) for t in _lmi.methods_texts(report_data, metadata))

    meth_elements.append(Paragraph(
        '<b>Majority-Minority Census Tract (MMCT):</b> Census tracts where minority '
        'populations represent 50% or more of the total population.',
        _METHODS_COMPACT))

    meth_elements.append(Paragraph('Branch Category Classifications (Mutually Exclusive)', _meth_h4))
    for line in [
        'LMI Only Branches: In LMI tracts that are not MMCT',
        'MMCT Only Branches: In MMCT that are not LMI tracts',
        'Both LMICT/MMCT Branches: In tracts that are both LMI and MMCT',
        'Other Branches: Neither LMICT nor MMCT',
    ]:
        meth_elements.append(Paragraph(f'&bull; {line}', _meth_bullet))

    meth_elements.append(Paragraph(
        '<b>2020 Census Boundary Changes:</b> The 2020 census boundaries that took effect '
        'in 2022 resulted in a 30% increase in the number of majority-minority census tracts '
        'nationally. Large changes in MMCT branch counts between 2021 and 2022 may reflect '
        'statistical reclassification rather than actual branch movements.',
        _METHODS_COMPACT))

    # Calculations
    meth_elements.append(Paragraph('Calculations', _meth_h3))
    meth_elements.append(Paragraph(
        '<b>Branch Counts:</b> Unique branches identified using the FDIC branch number (uninumbr). '
        'Counts represent distinct physical branch locations.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>Net Change:</b> Difference between branch counts in the first year and '
        'the final year of the analysis period. In the bank table, banks are matched '
        'across years on their FDIC RSSD ID. A bank '
        'with no first-year branches and none that another institution held is shown as new to this county.',
        _METHODS_COMPACT))

    meth_elements.append(Paragraph('County, Metro, State and National Comparison (Section 2)', _meth_h4))
    meth_elements.extend(Paragraph(f'<b>{t}:</b> {b}', _METHODS_COMPACT) for t, b in COMPARISON_METHODS)

    meth_elements.append(Paragraph('Herfindahl-Hirschman Index (HHI)', _meth_h4))
    meth_elements.append(Paragraph(
        'HHI = \u03a3(market share)<sup>2</sup>, with each deposit market share expressed as a percentage (0 to 100). '
        'Ranges 0\u201310,000. &lt;1,500 = low concentration; 1,500\u20132,500 = moderate concentration; '
        '&gt;2,500 = high concentration.'
        ' These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.',
        _METHODS_COMPACT))

    # Abbreviations
    meth_elements.append(Paragraph('Abbreviations', _meth_h3))
    for a in [
        'AMFI: Area Median Family Income',
        'FDIC: Federal Deposit Insurance Corporation',
        'FIPS: Federal Information Processing Standards',
        'HHI: Herfindahl-Hirschman Index',
        'LMI: Low-to-Moderate Income',
        'LMICT: Low-to-Moderate Income Census Tract',
        'MMCT: Majority-Minority Census Tract',
        'SOD: Summary of Deposits',
    ]:
        meth_elements.append(Paragraph(f'&bull; {a}', _meth_bullet))

    # AI Disclosure
    meth_elements.append(Paragraph('How the report text is written', _meth_h3))
    meth_elements.append(Paragraph(
        'The figures, tables and charts in this report come from public data and NCRC\u2019s own code. The narrative text marked \u201cAI-generated text\u201d is written with a woven method. An AI model (Claude Opus 5.5, developed by Anthropic) writes the prose, and every figure, year, bank name, definition and statement of fact in it is filled in by NCRC\u2019s code from the tables. Code then checks each sentence: a figure must sit with the group it belongs to, a word such as \u201cabove\u201d or \u201crose\u201d must match the figures beside it, and the AI\u2019s own words may not add a figure, a cause or a judgment. A second AI model (Claude Haiku 5.5, developed by Anthropic) then reads each narrative beside the figures and statements it was written from, and refuses any sentence they do not support. A narrative that fails either check is written again and told what went wrong, up to six times. If it still fails, the section shows sentences written by code alone, with no mark. The AI never calculates a figure. Because the AI chooses what to write about, the tables may hold findings the text does not mention. Key Findings are written by code alone. The opening paragraph of the overview is written by code. If the AI is not available, all text is written by code. All figures come from FDIC and Census data.',
        _METHODS_COMPACT))

    # KeepTogether on heading + first subsection
    story.append(KeepTogether([
        meth_heading,
        Spacer(1, 4),
        Paragraph('Data Sources', _meth_h3),
    ]))

    # Remove duplicate "Data Sources" heading
    meth_elements = meth_elements[1:]
    story.extend(meth_elements)

    # About
    story.append(Spacer(1, 4))
    story.append(HRFlowable(
        width='100%', thickness=0.5, color=RULE_COLOR,
        spaceAfter=6, spaceBefore=4,
    ))

    gen_date = analysis_date(metadata)
    about_style = ParagraphStyle(
        'BSAboutText', fontName='Georgia', fontSize=10,
        leading=13.5, textColor=HexColor('#333333'),
    )
    about_meta = ParagraphStyle(
        'BSAboutMeta', fontName='Georgia', fontSize=9,
        leading=12, textColor=HexColor('#666666'), spaceAfter=0,
    )
    story.append(Paragraph(
        f'<b><font color="#1e3a5f">About This Report</font></b> \u2014 '
        f'Generated by NCRC BranchSight v{__version__}, {gen_date}. Part of the JustData platform.',
        about_style,
    ))
    story.append(Paragraph(
        'National Community Reinvestment Coalition \u00b7 '
        '740 15th St NW, Suite 400, Washington DC 20005 \u00b7 '
        'ncrc.org \u00b7 justdata.org',
        about_meta,
    ))

    # ------------------------------------------------------------------
    # Build the PDF
    # ------------------------------------------------------------------
    doc.build(story)
    buf.seek(0)
    return buf
