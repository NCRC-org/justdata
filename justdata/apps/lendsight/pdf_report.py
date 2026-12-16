# EXPORT STORE: finished PDF, Excel and PowerPoint files are stored and served
# again (shared/reporting/export_store.py). Raise export_store.EXPORT_REVISION
# whenever a change here alters what a downloaded file holds.
"""
LendSight magazine-style PDF report generator (v4 overhaul — senior-readable).

Layout philosophy: FLOW, DON'T PAGINATE.
Only 4 forced PageBreaks in the entire document:
  #1 After cover
  #2 After team page
  #3 Before landscape lender table
  #4 After landscape (return to portrait)
Everything else flows naturally with Spacer(1, 24) between sections.

Font sizes target readability for a 78-year-old on printed letter paper:
  Body text: 12pt, Table cells: 9.5pt, Headers: 10pt,
  Section headings: 20pt, Key findings: 13pt, Captions: 9pt.

Generates a 10-13 page PDF with:
  Cover → Team → Demographics/Key Findings/Charts → Section 1 table + AI →
  Section 2 tables + AI → Section 3 county comparison + AI → [landscape]
  Section 4 lenders → [portrait] Lender AI → Section 5 HHI → Trends →
  Methodology → About
"""

import os
from io import BytesIO
from datetime import datetime

import pandas as pd
from reportlab.platypus import (
    Spacer, NextPageTemplate, PageBreak, Paragraph,
    KeepTogether, KeepInFrame, Table, TableStyle as TS, Image, HRFlowable,
)
from reportlab.platypus.flowables import _listWrapOn
from reportlab.lib.units import inch
from reportlab.lib.colors import HexColor, white
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_JUSTIFY, TA_CENTER

from justdata.shared.pdf.base_report import (
    MagazineDocTemplate, USABLE_WIDTH, L_USABLE_WIDTH, CONTENT_HEIGHT, build_team_page,
)
from justdata.shared.pdf.styles import (
    HEADING_2, HEADING_3, BODY_TEXT, BODY_TEXT_SMALL,
    SOURCE_CAPTION, TABLE_CAPTION, LENDER_NAME_STYLE,
    TABLE_HEADER_TEXT,
    NAVY, RULE_COLOR, BODY_FONT, BODY_FONT_BOLD, BODY_FONT_ITALIC,
    HEADLINE_FONT_BOLD, HEADER_BG, ALT_ROW_BG, MEDIUM_GRAY,
    build_table_style, markdown_to_reportlab, pdf_text,
)
from justdata.shared.pdf import narrative_block as _nb
from justdata.shared.ncrc_reports import ncrc_report_url
from justdata.shared.pdf.components import (
    latest_year,
    build_data_table, build_key_findings,
    build_source_caption,
    ai_narrative_to_flowables,
    get_heat_color, render_pop_vs_lending_bars, format_change_cell,
)
from justdata.apps.lendsight.pdf_charts import (
    render_census_demographics_chart, render_hhi_chart,
    render_trend_line_chart, render_gap_chart,
    render_lender_bars_chart, render_income_share_chart,
    render_sparkline, chart_to_image,
)
from justdata.apps.lendsight.census_utils import acs_product_label
from justdata.apps.lendsight.version import __version__
from justdata.apps.lendsight.report_builder.income_base import INCOME_METHOD_SENTENCE
from justdata.apps.lendsight.method_notes import CENSUS_FILES, CONNECTICUT_NOTE, LIEN_RULE, LOAN_PURPOSE_RULE, POPULATION_WHO, is_connecticut
from justdata.apps.lendsight.report_builder.sections.concentration import HHI_METHOD_SENTENCE, hhi_comparison_rows
from justdata.shared.utils.no_data import NO_DATA, is_missing
from justdata.shared.utils import race_disclosure as _race_data
from justdata.shared.utils.report_time import analysis_date, analysis_stamp
from justdata.shared.pdf.area_comparison_table import build_area_comparison_table
from justdata.apps.lendsight.comparison import COMPARISON_METHOD, format_cell as comparison_cell
from justdata.apps.lendsight.lmi_text import texts as lmi_texts
from xml.sax.saxutils import escape as _esc


# ---------------------------------------------------------------------------
# Compact styles (local to this module for dense layout)
# ---------------------------------------------------------------------------
_COMPACT_BODY = ParagraphStyle(
    'CompactBody',
    fontName='Georgia',
    fontSize=12,
    leading=16,
    textColor=HexColor('#333333'),
    alignment=TA_JUSTIFY,
    spaceAfter=5,
)

_AI_TAG = ParagraphStyle(
    'AITag',
    fontName='Georgia-Italic',
    fontSize=9,
    leading=12,
    textColor=HexColor('#aaaaaa'),
    spaceAfter=3,
)

_COMPACT_CAPTION = ParagraphStyle(
    'CompactCaption',
    fontName='Georgia-Italic',
    fontSize=9,
    leading=12,
    textColor=HexColor('#999999'),
    spaceAfter=4,
)

_COMPACT_FINDING = ParagraphStyle(
    'CompactFinding',
    fontName='Georgia',
    fontSize=13,
    leading=17,
    textColor=HexColor('#333333'),
    alignment=TA_LEFT,
    spaceAfter=6,
    leftIndent=8,
)

_COMPACT_H1 = ParagraphStyle(
    'CompactH1',
    fontName=HEADLINE_FONT_BOLD,
    fontSize=20,
    leading=24,
    textColor=NAVY,
    spaceBefore=6,
    spaceAfter=6,
    keepWithNext=True,
)

_COMPACT_H2 = ParagraphStyle(
    'CompactH2',
    fontName=HEADLINE_FONT_BOLD,
    fontSize=15,
    leading=19,
    textColor=NAVY,
    spaceBefore=6,
    spaceAfter=4,
)

_INLINE_NARRATIVE = ParagraphStyle(
    'InlineNarrative',
    fontName='Georgia',
    fontSize=12,
    leading=16,
    textColor=HexColor('#333333'),
    alignment=TA_JUSTIFY,
    spaceAfter=4,
)

_METHODS_COMPACT = ParagraphStyle(
    'MethodsCompact',
    fontName='Georgia',
    fontSize=10,
    leading=13.5,
    textColor=HexColor('#666666'),
    alignment=TA_JUSTIFY,
    spaceAfter=4,
)

_TABLE_INTRO = ParagraphStyle(
    'TableIntro',
    fontName='Georgia',
    fontSize=12,
    leading=16,
    textColor=HexColor('#444444'),
    alignment=TA_JUSTIFY,
    spaceAfter=6,
)

_AI_DISCLAIMER = ParagraphStyle(
    'AIDisclaimer',
    fontName='Georgia-Italic',
    fontSize=9,
    leading=12,
    textColor=HexColor('#aaaaaa'),
    spaceBefore=4,
    spaceAfter=6,
)

# Change column color-coded styles
_CHANGE_POS = ParagraphStyle(
    'ChangePos', fontName=BODY_FONT, fontSize=9.5, leading=12,
    textColor=HexColor('#1a8fc9'), alignment=TA_CENTER,
)
_CHANGE_NEG = ParagraphStyle(
    'ChangeNeg', fontName=BODY_FONT, fontSize=9.5, leading=12,
    textColor=HexColor('#C62828'), alignment=TA_CENTER,
)

# Metric cell variants for parent-child hierarchy
_METRIC_AGG = ParagraphStyle(
    'MetricAgg', fontName=BODY_FONT_BOLD, fontSize=9.5,
    leading=12, textColor=HexColor('#1e3a5f'),
)
_METRIC_INDENT = ParagraphStyle(
    'MetricIndent', fontName=BODY_FONT, fontSize=9.5,
    leading=12, textColor=HexColor('#333333'),
)
_METRIC_CELL = ParagraphStyle(
    'MetricCell', fontName=BODY_FONT, fontSize=9.5,
    leading=12, textColor=HexColor('#333333'),
)


# ---------------------------------------------------------------------------
# Layout helpers
# ---------------------------------------------------------------------------
def _h1(text):
    """Compact section heading (15pt)."""
    return Paragraph(text, _COMPACT_H1)


def _h2(text):
    """Compact sub-heading (11pt)."""
    return Paragraph(text, _COMPACT_H2)


def _income_note(report_data):
    """The loans left out of the borrower income shares, latest year (2026-12-07)."""
    rows = [r for r in (report_data.get('income_exclusions') or []) if isinstance(r, dict) and r.get('note')]
    return ('Note: ' + rows[-1]['note']) if rows else ''


def _tract_note(report_data):
    """' <sentence>' when the quartile cutoffs used a smaller universe than the CBSA, else ''."""
    note = (report_data or {}).get('tract_universe_note')
    return ' ' + _esc(note) if note else ''


_RACE_METHOD_NOTE = ('Race and ethnicity are assigned as described in <a href="%s" color="#1f4e8c">NCRC race and ethnicity methodology</a>.'
                     % ncrc_report_url('race_ethnicity_method'))


def _caption(text):
    """Compact caption."""
    return Paragraph(text, _COMPACT_CAPTION)


def _race_text(report_data, latest=False):
    """The sentence under a race and ethnicity table: shares are of loans with race
    and ethnicity data, with the count left out (stored by the report; the rule
    alone when an older stored report has no count)."""
    info = report_data.get('race_disclosure') or {}
    text = info.get('latest_text' if latest else 'text')
    return text or _race_data.disclosure_sentence(None, None)


def _ai_tag():
    """AI-generated narrative label."""
    return Paragraph('AI-selected narrative \u2014 Anthropic Claude', _AI_TAG)


def _inline_two_col(text, style=None):
    """
    Create an inline two-column layout from narrative text.
    Uses a Table with two cells instead of switching to two_column PageTemplate.
    """
    if not text or not isinstance(text, str) or not text.strip():
        return Spacer(1, 0)

    style = style or _COMPACT_BODY
    paras = ai_narrative_to_flowables(text, style=style)
    if not paras:
        return Spacer(1, 0)

    # Split paragraphs roughly in half by cumulative text length
    lengths = []
    for p in paras:
        txt = getattr(p, 'text', '') or ''
        lengths.append(len(txt))
    total = sum(lengths)
    target = total / 2
    cumulative = 0
    split_idx = 1
    for i, length in enumerate(lengths):
        cumulative += length
        if cumulative >= target:
            split_idx = i + 1
            break
    split_idx = max(1, min(split_idx, len(paras) - 1)) if len(paras) > 1 else len(paras)

    left_paras = paras[:split_idx]
    right_paras = paras[split_idx:]

    gap = 14  # points
    col_w = (USABLE_WIDTH - gap) / 2

    t = Table(
        [[left_paras, right_paras]],
        colWidths=[col_w, col_w],
    )
    t.setStyle(TS([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (0, 0), 0),
        ('RIGHTPADDING', (0, 0), (0, 0), gap // 2),
        ('LEFTPADDING', (1, 0), (1, 0), gap // 2),
        ('RIGHTPADDING', (1, 0), (1, 0), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    return t


def _side_by_side(left_flowables, right_flowables, gap=14):
    """Place two groups of flowables side by side using a Table."""
    col_w = (USABLE_WIDTH - gap) / 2
    t = Table(
        [[left_flowables, right_flowables]],
        colWidths=[col_w, col_w],
    )
    t.setStyle(TS([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (0, 0), 0),
        ('RIGHTPADDING', (0, 0), (0, 0), gap // 2),
        ('LEFTPADDING', (1, 0), (1, 0), gap // 2),
        ('RIGHTPADDING', (1, 0), (1, 0), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    return t


def _side_by_side_uneven(left_flowables, right_flowables, left_pct=0.55, gap=14):
    """Place flowable groups side by side with uneven column widths."""
    left_w = USABLE_WIDTH * left_pct - gap // 2
    right_w = USABLE_WIDTH * (1 - left_pct) - gap // 2
    t = Table(
        [[left_flowables, right_flowables]],
        colWidths=[left_w, right_w],
    )
    t.setStyle(TS([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    return t


def _mini_img(buf):
    """Create an Image flowable sized for half-width (side-by-side) layout,
    at the chart's own shape: a fixed shape squeezed the charts flat (Jay,
    2026-12-07)."""
    if buf is None:
        return None
    from PIL import Image as PILImage
    gap = 14
    col_w = (USABLE_WIDTH - gap) / 2
    buf.seek(0)
    w, h = PILImage.open(buf).size
    buf.seek(0)
    return chart_to_image(buf, width=col_w, height=col_w * h / w)


def _on_one_page(flowables, table=None):
    """A table kept with the start of its narrative (see narrative_block)."""
    return _nb.on_one_page(flowables, table)


def _compact_key_findings(findings_text):
    """Build compact key findings callout box with smaller text."""
    if not findings_text:
        return Spacer(1, 0)

    import re
    lines = findings_text.strip().split('\n')
    finding_flowables = []

    for line in lines:
        line = line.strip()
        if not line:
            continue
        line = re.sub(r'^[\-\*•]\s*', '', line)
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


def _spans_2022(years):
    """True when the report's years include 2021 and 2022 (the tract boundary change)."""
    try:
        ys = sorted(int(y) for y in (years if isinstance(years, (list, tuple)) else str(years).split(',')) if str(y).strip())
    except ValueError:
        return False
    return bool(ys) and ys[0] <= 2021 and ys[-1] >= 2022


# The narrative box, its "What this means" paragraph and the table grouping are
# shared with BizSight and BranchSight (justdata.shared.pdf.narrative_block).
_explanation = _nb.explanation


def _ai_narrative_block(narrative_text, ai=False, explanation='', woven=False):
    """The gray narrative box, one piece per paragraph (see narrative_block)."""
    return _nb.narrative_block(narrative_text, ai=ai, explanation=explanation, woven=woven)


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


def _fmt_val(val, is_total_row=False):
    """Format a value for table display."""
    if val is None or val == '':
        return ''
    if isinstance(val, (int, float)):
        if is_total_row or abs(val) >= 1000:
            return f'{int(val):,}' if val == int(val) else f'{val:,.0f}'
        if isinstance(val, float):
            return f'{val:.1f}' if val != int(val) else str(int(val))
        return f'{val:,}'
    return str(val)


def _get_year_cols(row_dict):
    """Extract year column names from a data row, sorted ascending."""
    skip_keys = {'Metric', 'Population Share (%)', 'Change', 'Change Over Time',
                 'Loan Purpose', 'loan_purpose', 'Lender Name', 'Lender Type',
                 'Total Loans', 'LMIB', 'LMICT', 'MMCT', 'LMIB (%)', 'LMICT (%)', 'MMCT (%)'}
    year_cols = []
    for k in row_dict.keys():
        if k in skip_keys:
            continue
        if '(%)' in str(k) or 'Hispanic' in str(k) or 'Black' in str(k) or \
           'White' in str(k) or 'Asian' in str(k) or 'Native' in str(k) or \
           'Multi' in str(k):
            continue
        try:
            yr = int(str(k).strip())
            if 2000 <= yr <= 2030:
                year_cols.append(str(k))
        except (ValueError, TypeError):
            pass
    return sorted(year_cols)


def _find_change_col(row_dict):
    """Find the change column name in a data row."""
    for k in row_dict.keys():
        if 'change' in str(k).lower():
            return k
    return None


def _find_pop_share_col(row_dict):
    """Find the population share column name in a data row."""
    for k in row_dict.keys():
        kl = str(k).lower()
        if 'population' in kl and 'share' in kl:
            return k
    return None


def _build_col_order(year_cols, pop_share_col, change_col):
    """Build column order: Metric | Pop Share | years... | Change."""
    order = ['Metric']
    if pop_share_col:
        order.append(pop_share_col)
    order.extend(year_cols)
    if change_col:
        order.append(change_col)
    return order


def _sort_rows(data_rows, row_order):
    """Sort data rows according to specified row order by Metric column."""
    if not row_order or not data_rows:
        return data_rows
    ordered = []
    remaining = list(data_rows)
    for target in row_order:
        target_lower = target.lower()
        for row in remaining:
            metric = str(row.get('Metric', '')).lower()
            if target_lower in metric or metric in target_lower:
                ordered.append(row)
                remaining.remove(row)
                break
    ordered.extend(remaining)
    return ordered


def _adaptive_year_col_width(n_years, base=0.65):
    """Adjust year column width based on number of years."""
    width_map = {2: 1.0, 3: 0.85, 4: 0.75, 5: 0.65, 6: 0.55}
    return width_map.get(n_years, base) * inch


# ---------------------------------------------------------------------------
# Per-table builders
# ---------------------------------------------------------------------------
SECTION1_ROW_ORDER = [
    'Total Loans', 'Hispanic', 'Black', 'White', 'Asian',
    'Native American', 'Hawaiian/Pacific Islander', 'Multi-Racial',
]

SECTION2_T1_ROW_ORDER = [
    'Total Loans', 'Low to Moderate Income Borrowers',
    'Low Income Borrowers', 'Moderate Income Borrowers',
    'Middle Income Borrowers', 'Upper Income Borrowers',
]

SECTION2_T2_ROW_ORDER = [
    'Total Loans', 'Low to Moderate Income Census Tracts',
    'Low Income Census Tracts', 'Moderate Income Census Tracts',
    'Middle Income Census Tracts', 'Upper Income Census Tracts',
]

SECTION2_T3_ROW_ORDER = [
    'Total Loans', 'Majority Minority Census Tracts',
    'Low Minority Census Tracts', 'Moderate Minority Census Tracts',
    'Middle Minority Census Tracts', 'High Minority Census Tracts',
]

HHI_ROW_ORDER = ['All Loans', 'Home Purchase', 'Refinance', 'Home Equity']

# Short display labels for PDF tables (matching web report)
SECTION2_T1_LABELS = {
    'Low to Moderate Income Borrowers': 'LMI Borrowers',
    'Low Income Borrowers': 'Low',
    'Moderate Income Borrowers': 'Moderate',
    'Middle Income Borrowers': 'Middle',
    'Upper Income Borrowers': 'Upper',
}
SECTION2_T2_LABELS = {
    'Low to Moderate Income Census Tracts': 'LMI Tracts',
    'Low Income Census Tracts': 'Low',
    'Moderate Income Census Tracts': 'Moderate',
    'Middle Income Census Tracts': 'Middle',
    'Upper Income Census Tracts': 'Upper',
}
SECTION2_T3_LABELS = {
    'Majority Minority Census Tracts': 'MMCT',
    'Low Minority Census Tracts': 'Low',
    'Moderate Minority Census Tracts': 'Moderate',
    'Middle Minority Census Tracts': 'Middle',
    'High Minority Census Tracts': 'High',
}


def _shorten_label(val, label_map):
    """Shorten a metric label using case-insensitive fuzzy matching."""
    if not label_map:
        return val
    v = val.strip()
    if v in label_map:
        return label_map[v]
    v_lower = v.lower()
    for full, short in label_map.items():
        if full.lower() in v_lower or v_lower in full.lower():
            return short
    return v


def _matches_patterns(val, patterns):
    """Case-insensitive match: True if any pattern is a substring of val."""
    if not patterns:
        return False
    val_lower = val.lower().strip()
    for p in patterns:
        if p.lower() in val_lower:
            return True
    return False


def _parse_float(val):
    """Safely parse a value to float, returning None on failure."""
    if val is None or val == '':
        return None
    try:
        return float(str(val).replace(',', '').replace('%', '').strip())
    except (ValueError, TypeError):
        return None


def _build_visual_table(data, row_order, metric_label='Metric',
                        metric_width=90, pop_col_width=45, year_col_width=42,
                        trend_width=55, change_width=55,
                        shorten_labels=None, aggregate_metrics=None,
                        indent_metrics=None, show_pop_bars=False):
    """Build a section table with heat maps, sparklines, change arrows,
    and optional Pop vs Lending bars (Section 1 only).

    All widths are in points (not inches).
    """
    rows = _df_to_dicts(data)
    if not rows:
        return Spacer(1, 0), False

    sample = rows[0]
    year_cols = _get_year_cols(sample)
    change_col = _find_change_col(sample)
    pop_share_col = _find_pop_share_col(sample)
    n_years = len(year_cols)
    if not year_cols:
        return Spacer(1, 0), False

    sorted_rows = _sort_rows(rows, row_order)
    shorten = shorten_labels or {}
    agg_patterns = aggregate_metrics or []
    indent_patterns = indent_metrics or []

    # --- Gather raw numeric values for heat map + sparkline ---
    # Store raw floats per row per year (before formatting)
    raw_year_vals = []   # list of lists, one per sorted row
    for row in sorted_rows:
        vals = []
        for yc in year_cols:
            vals.append(_parse_float(row.get(yc, '')))
        raw_year_vals.append(vals)

    # Per-column min/max for heat map (exclude Total Loans row)
    col_min = [None] * n_years
    col_max = [None] * n_years
    for ri, row in enumerate(sorted_rows):
        metric = str(row.get('Metric', '')).lower()
        if 'total' in metric:
            continue  # skip totals for heat map range
        for ci in range(n_years):
            v = raw_year_vals[ri][ci]
            if v is not None:
                if col_min[ci] is None or v < col_min[ci]:
                    col_min[ci] = v
                if col_max[ci] is None or v > col_max[ci]:
                    col_max[ci] = v

    # Fill None mins/maxes with 0
    col_min = [m if m is not None else 0 for m in col_min]
    col_max = [m if m is not None else 1 for m in col_max]

    # --- Build header row ---
    header_labels = [metric_label]
    if show_pop_bars:
        header_labels.append('Pop. vs Lending')
    elif pop_share_col:
        header_labels.append('Pop.')
    header_labels.extend(f"'{str(yc)[-2:]}" for yc in year_cols)
    header_labels.append('Trend')
    if change_col:
        header_labels.append('Change')

    header_row = [Paragraph(str(h), TABLE_HEADER_TEXT) for h in header_labels]
    if show_pop_bars:
        # Color the words to match the bars: orange = population, blue = lending.
        # Blue is lightened so it stays readable on the navy header.
        header_row[1] = Paragraph(
            '<font color="#F0A15A">Population</font> vs<br/>'
            '<font color="#4DB8F0">Lending</font>',
            TABLE_HEADER_TEXT)

    # --- Build column widths ---
    widths = [metric_width]
    if show_pop_bars:
        widths.append(pop_col_width)
    elif pop_share_col:
        widths.append(pop_col_width)
    widths.extend([year_col_width] * n_years)
    widths.append(trend_width)
    if change_col:
        widths.append(change_width)

    # Track column index offsets for heat map styling
    year_start_col = len([metric_label]) + (1 if (show_pop_bars or pop_share_col) else 0)

    # --- Build data rows ---
    table_data = [header_row]
    agg_row_indices = []
    heat_map_commands = []   # (col, row, color) for per-cell heat map

    for ri, row_dict in enumerate(sorted_rows):
        cells = []
        metric_val = str(row_dict.get('Metric', ''))
        is_agg = _matches_patterns(metric_val, agg_patterns)
        is_indent = _matches_patterns(metric_val, indent_patterns)
        is_total = 'total' in metric_val.lower()
        display = _shorten_label(metric_val, shorten)

        # Metric column
        if is_agg:
            cells.append(Paragraph(display, _METRIC_AGG))
        elif is_indent:
            cells.append(Paragraph(display, _METRIC_INDENT))
        else:
            cells.append(Paragraph(display, _METRIC_CELL))

        # Pop column: bars (Section 1) or text (Section 2)
        if show_pop_bars and not is_total:
            pop_val = _parse_float(row_dict.get(pop_share_col, '')) if pop_share_col else None
            # Use latest year value as lending share
            lend_val = raw_year_vals[ri][-1] if raw_year_vals[ri] else None
            cells.append(render_pop_vs_lending_bars(pop_val, lend_val))
        elif show_pop_bars and is_total:
            cells.append('')   # no bars for total row
        elif pop_share_col:
            pv = _parse_float(row_dict.get(pop_share_col, ''))
            if pv is not None and not is_total:
                cells.append(f'{pv:.1f}%')
            else:
                cells.append(_fmt_val(row_dict.get(pop_share_col, ''), is_total_row=is_total))

        # Year columns (formatted text; heat map applied via style)
        for ci, yc in enumerate(year_cols):
            if is_total:
                v = _parse_float(row_dict.get(yc, ''))
                cells.append(f'{int(v):,}' if v is not None else '\u2014')
            else:
                v = raw_year_vals[ri][ci]
                cells.append(f'{v:.1f}%' if v is not None else '\u2014')
            # Heat map color (skip total row)
            if not is_total:
                v = raw_year_vals[ri][ci]
                if v is not None:
                    bg = get_heat_color(v, col_min[ci], col_max[ci])
                    tbl_row = ri + 1   # +1 for header
                    tbl_col = year_start_col + ci
                    heat_map_commands.append((tbl_col, tbl_row, bg))

        # Sparkline column — red for downward trends, blue for upward
        spark_vals = raw_year_vals[ri]
        # Determine direction from change column
        _change_raw = row_dict.get(change_col, '') if change_col else ''
        _change_num = _parse_float(_change_raw)
        _spark_down = (_change_num is not None and _change_num < 0) if _change_num is not None else None

        if not is_total and any(v is not None for v in spark_vals):
            spark_buf = render_sparkline(
                [v for v in spark_vals if v is not None],   # skip no-data years, never 0
                width_inches=trend_width / 72 * 0.85,
                height_inches=0.2,
                is_downward=_spark_down,
            )
            if spark_buf:
                cells.append(Image(spark_buf,
                                   width=trend_width * 0.85,
                                   height=0.2 * inch))
            else:
                cells.append('')
        else:
            # Total row: sparkline of counts
            count_vals = [_parse_float(row_dict.get(yc, '')) for yc in year_cols]
            if any(v is not None for v in count_vals):
                spark_buf = render_sparkline(
                    [v for v in count_vals if v is not None],   # skip no-data years, never 0
                    width_inches=trend_width / 72 * 0.85,
                    height_inches=0.2,
                    color='#666666',
                )
                if spark_buf:
                    cells.append(Image(spark_buf,
                                       width=trend_width * 0.85,
                                       height=0.2 * inch))
                else:
                    cells.append('')
            else:
                cells.append('')

        # Change column with colored arrows
        if change_col:
            change_val = row_dict.get(change_col, '')
            cells.append(format_change_cell(change_val, is_total_row=is_total))

        tbl_row_idx = len(table_data)
        if is_agg:
            agg_row_indices.append(tbl_row_idx)
        table_data.append(cells)

    # --- Create table ---
    num_rows = len(table_data)
    table = Table(table_data, colWidths=widths, repeatRows=1, hAlign='LEFT')

    # Custom visual table style (matches web report design)
    VT_HEADER = HexColor('#2C5F8A')
    style_cmds = [
        # Header row
        ('BACKGROUND', (0, 0), (-1, 0), VT_HEADER),
        ('TEXTCOLOR', (0, 0), (-1, 0), white),
        ('FONTNAME', (0, 0), (-1, 0), 'Georgia-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        # Data rows
        ('FONTNAME', (0, 1), (-1, -1), 'Georgia'),
        ('FONTSIZE', (0, 1), (-1, -1), 9.5),
        # Alignment
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        # Padding
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        # Grid
        ('GRID', (0, 0), (-1, -1), 0.5, HexColor('#E0E0E0')),
        ('LINEBELOW', (0, 0), (-1, 0), 1, VT_HEADER),
        # Total Loans row (first data row) — bold + separator
        ('FONTNAME', (0, 1), (-1, 1), 'Georgia-Bold'),
        ('LINEBELOW', (0, 1), (-1, 1), 1.5, VT_HEADER),
    ]

    # Add left padding to Pop vs Lending column so bars don't touch gridline
    if show_pop_bars or pop_share_col:
        style_cmds.append(('LEFTPADDING', (1, 0), (1, -1), 6))

    style = TS(style_cmds)

    # Apply heat map per-cell backgrounds
    for col_idx, row_idx, bg_color in heat_map_commands:
        style.add('BACKGROUND', (col_idx, row_idx), (col_idx, row_idx), bg_color)

    # Aggregate (parent) row styling
    agg_bg = HexColor('#EEF2F6')
    for idx in agg_row_indices:
        style.add('BACKGROUND', (0, idx), (-1, idx), agg_bg)
        style.add('FONTNAME', (0, idx), (-1, idx), BODY_FONT_BOLD)
        style.add('TEXTCOLOR', (0, idx), (-1, idx), HexColor('#1e3a5f'))

    # Child row left indent via cell padding (skip aggregate/parent rows)
    for ri, row_dict in enumerate(sorted_rows):
        metric_val = str(row_dict.get('Metric', ''))
        is_agg_row = _matches_patterns(metric_val, agg_patterns)
        if not is_agg_row and _matches_patterns(metric_val, indent_patterns):
            style.add('LEFTPADDING', (0, ri + 1), (0, ri + 1), 18)

    table.setStyle(style)
    return table, True


def _build_section1_table(data):
    """Section 1: Race/Ethnicity with Pop vs Lending bars."""
    return _build_visual_table(
        data, SECTION1_ROW_ORDER,
        metric_label='Race / Ethnicity',
        metric_width=100, year_col_width=44,
        trend_width=50, change_width=50,
        show_pop_bars=True,
        pop_col_width=90,
    )


def _build_section2_income_borrowers_table(data):
    return _build_visual_table(
        data, SECTION2_T1_ROW_ORDER,
        metric_label='Borrower Income',
        metric_width=110, pop_col_width=45, year_col_width=50,
        trend_width=55, change_width=55,
        shorten_labels=SECTION2_T1_LABELS,
        aggregate_metrics=['Low to Moderate Income Borrowers'],
        indent_metrics=['Low Income Borrowers', 'Moderate Income Borrowers'],
    )


def _build_section2_income_tracts_table(data):
    return _build_visual_table(
        data, SECTION2_T2_ROW_ORDER,
        metric_label='Tract Median Income',
        metric_width=110, pop_col_width=45, year_col_width=50,
        trend_width=55, change_width=55,
        shorten_labels=SECTION2_T2_LABELS,
        aggregate_metrics=['Low to Moderate Income Census Tracts'],
        indent_metrics=['Low Income Census Tracts', 'Moderate Income Census Tracts'],
    )


def _build_section2_minority_tracts_table(data):
    return _build_visual_table(
        data, SECTION2_T3_ROW_ORDER,
        metric_label='Tract Minority Pop.',
        metric_width=110, pop_col_width=45, year_col_width=50,
        trend_width=55, change_width=55,
        shorten_labels=SECTION2_T3_LABELS,
        aggregate_metrics=['Majority Minority Census Tracts'],
        indent_metrics=['Low Minority Census Tracts', 'Moderate Minority Census Tracts',
                        'Middle Minority Census Tracts', 'High Minority Census Tracts'],
    )


def _build_top_lenders_table(data, max_rows=20):
    """Build Section 4: Top Lenders table (landscape, one page).

    Uses abbreviated headers and compact styling to fit on a single
    landscape page.  *max_rows* is dynamically lowered if the table
    would overflow.
    """
    rows = _df_to_dicts(data)
    if not rows:
        return Spacer(1, 0), False

    rows = sorted(rows, key=lambda x: _parse_float(x.get('Total Loans', 0)) or 0,
                  reverse=True)[:max_rows]

    # Column definitions: (data_key, header_label, width_pt, align)
    # Widths fill the landscape page (the name takes what is left); Type fits "Mortgage Company"
    # and "Bank or Affiliate" on one line so 20 lenders fit one page (Jay, 2026-12-06).
    _COL_DEFS = [
        ('Lender Name',        'Lender Name',   0, 'LEFT'),
        ('Lender Type',        'Type',         94, 'LEFT'),
        ('Total Loans',        'Total',         48, 'RIGHT'),
        ('Hispanic (%)',       'Hisp.',         43, 'RIGHT'),
        ('Black (%)',          'Black',         43, 'RIGHT'),
        ('White (%)',          'White',         43, 'RIGHT'),
        ('Asian (%)',          'Asian',         43, 'RIGHT'),
        ('Multi-Racial (%)',   'Multi-R.',      55, 'RIGHT'),
        ('LMIB (%)',           'LMIB',          46, 'RIGHT'),
        ('LMICT (%)',          'LMICT',         48, 'RIGHT'),
        ('MMCT (%)',           'MMCT',          48, 'RIGHT'),
    ]

    sample = rows[0]
    col_order, display_headers, widths, aligns = [], [], [], []
    for key, header, w, align in _COL_DEFS:
        if key in sample:
            col_order.append(key)
            display_headers.append(header)
            widths.append(w)
            aligns.append(align)

    if not col_order:
        return Spacer(1, 0), False
    widths = [w if w else L_USABLE_WIDTH - sum(widths) for w in widths]

    # Dynamically size Lender Name column based on longest name
    if 'Lender Name' in col_order:
        from reportlab.pdfbase.pdfmetrics import stringWidth
        lender_names = [str(r.get('Lender Name', '')) for r in rows]
        longest = max(lender_names, key=len) if lender_names else ''
        measured_w = stringWidth(longest, 'Georgia', 9.5) + 20  # padding
        name_idx = col_order.index('Lender Name')
        old_name_w = widths[name_idx]
        new_name_w = max(120, min(measured_w, old_name_w))  # clamp
        saved = old_name_w - new_name_w
        widths[name_idx] = new_name_w
        # Distribute recovered space to data columns (skip Name and Type)
        data_cols = [i for i, k in enumerate(col_order)
                     if k not in ('Lender Name', 'Lender Type')]
        if data_cols and saved > 0:
            extra_each = saved / len(data_cols)
            for i in data_cols:
                widths[i] += extra_each

    # Lender-name paragraph style (readable for landscape)
    _lender_name = ParagraphStyle(
        'LenderNameCompact', fontName='Georgia', fontSize=9.5,
        leading=12, textColor=HexColor('#333333'),
    )
    # Header text style (white on dark blue)
    _hdr = ParagraphStyle(
        'LenderHeader', fontName='Georgia-Bold', fontSize=10,
        leading=12, textColor=white, alignment=TA_CENTER,
    )

    header_row = [Paragraph(str(h), _hdr) for h in display_headers]
    table_data = [header_row]

    for row in rows:
        cells = []
        for col in col_order:
            val = row.get(col, '')
            if val is None:
                val = ''
            if col == 'Lender Name':
                cells.append(Paragraph(pdf_text(val), _lender_name))
            elif col == 'Total Loans':
                cells.append(_fmt_val(val, is_total_row=True))
            elif col == 'Lender Type':
                # Full label (Bank or Affiliate, Mortgage Company), wrapped
                cells.append(Paragraph(pdf_text(val), _lender_name))
            else:
                # Demographic percentage — show one decimal
                try:
                    cells.append(f'{float(val):.1f}%')
                except (ValueError, TypeError):
                    cells.append(str(val))
        table_data.append(cells)

    num_rows = len(table_data)
    VT_HEADER = HexColor('#2C5F8A')

    style_cmds = [
        # Header row
        ('BACKGROUND', (0, 0), (-1, 0), VT_HEADER),
        ('TEXTCOLOR', (0, 0), (-1, 0), white),
        ('FONTNAME', (0, 0), (-1, 0), 'Georgia-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        # Data rows
        ('FONTSIZE', (0, 1), (-1, -1), 9.5),
        ('FONTNAME', (0, 1), (-1, -1), 'Georgia'),
        # Default alignment: center for data columns
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        # Name + Type columns left-aligned
        ('ALIGN', (0, 0), (1, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        # Padding — compact to fit 20 rows on one landscape page
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        # Grid
        ('GRID', (0, 0), (-1, -1), 0.4, HexColor('#E0E0E0')),
        ('LINEBELOW', (0, 0), (-1, 0), 1, VT_HEADER),
    ]

    # Alternating row backgrounds
    for i in range(1, num_rows):
        if i % 2 == 0:
            style_cmds.append(
                ('BACKGROUND', (0, i), (-1, i), HexColor('#F8FAFB'))
            )

    table = Table(table_data, colWidths=widths, repeatRows=1, hAlign='LEFT')
    table.setStyle(TS(style_cmds))

    return table, True


def _build_hhi_table(data):
    """Build Section 5: HHI table. Filters out rows with all-zero values."""
    rows = _df_to_dicts(data)
    if not rows:
        return Spacer(1, 0), False

    sample = rows[0]
    year_cols = []
    for k in sorted(sample.keys()):
        if k in ('Loan Purpose', 'loan_purpose'):
            continue
        try:
            yr = int(str(k).strip())
            if 2000 <= yr <= 2030:
                year_cols.append(k)
        except (ValueError, TypeError):
            pass

    if not year_cols:
        return Spacer(1, 0), False

    # Filter out rows where all year values are 0 or empty
    filtered_rows = []
    for row in rows:
        has_data = False
        for col in year_cols:
            val = row.get(col, '')
            try:
                if val and float(val) > 0:
                    has_data = True
                    break
            except (ValueError, TypeError):
                pass
        if has_data:
            filtered_rows.append(row)

    if not filtered_rows:
        return Spacer(1, 0), False

    # Single-purpose dedup: if only 2 rows remain and their values match,
    # drop the "All Loans" row to avoid redundancy
    if len(filtered_rows) == 2:
        def _row_vals(r):
            return tuple(r.get(c, '') for c in year_cols)
        if _row_vals(filtered_rows[0]) == _row_vals(filtered_rows[1]):
            # Keep the more specific row (not "All Loans")
            filtered_rows = [
                r for r in filtered_rows
                if 'all' not in str(r.get('Loan Purpose', '')).lower()
            ] or filtered_rows[:1]

    col_order = ['Loan Purpose'] + year_cols
    header_labels = ['Loan Purpose'] + year_cols
    widths = [2.0 * inch] + [0.8 * inch] * len(year_cols)

    sorted_rows = _sort_rows(filtered_rows, HHI_ROW_ORDER)

    for row in sorted_rows:
        for col in year_cols:
            val = row.get(col)
            if val is None or val == '' or is_missing(val):
                row[col] = NO_DATA
                continue
            try:
                row[col] = f'{int(float(val)):,}'
            except (ValueError, TypeError):
                row[col] = str(val)

    table = build_data_table(
        sorted_rows, col_order, widths,
        header_labels=header_labels,
        use_paragraph_col0=True,
    )

    return table, True


def _build_hhi_comparison_table(market_conc, states, metadata):
    """County HHI rows with the matching statewide rows (Workflow 13277160986)."""
    years = []
    for y in metadata.get('years', []) if isinstance(metadata.get('years'), list) else []:
        try:
            years.append(int(y))
        except (ValueError, TypeError):
            pass
    counties = metadata.get('counties') or []
    area = counties[0] if isinstance(counties, list) and len(counties) == 1 else 'Selected counties'
    rows = hhi_comparison_rows(_df_to_dicts(market_conc), states, sorted(years), area)
    if not rows:
        return Spacer(1, 0), False
    year_cols = [str(y) for y in sorted(years)]
    for row in rows:
        for col in year_cols:
            row[col] = f'{row[col]:,}' if row.get(col) is not None else '\u2014'
    table = build_data_table(
        rows, ['Market', 'Loan Purpose'] + year_cols,
        [1.9 * inch, 1.1 * inch] + [0.7 * inch] * len(year_cols),
        header_labels=['Market', 'Loan Purpose'] + year_cols,
        use_paragraph_col0=True,
    )
    return table, True


# ---------------------------------------------------------------------------
# Main PDF generator (v4 overhaul)
# ---------------------------------------------------------------------------
def generate_lendsight_pdf(report_data, metadata, ai_insights=None):
    """Generate a compact magazine-style PDF report and return as BytesIO."""
    ai = ai_insights or {}
    buf = BytesIO()

    doc = MagazineDocTemplate(
        buf,
        app_name='LendSight',
        footer_source='Source: HMDA, FFIEC, HUD, U.S. Census Bureau',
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

    # Loan purpose for cover
    loan_purpose = metadata.get('loan_purpose', '')
    if isinstance(loan_purpose, list):
        loan_purpose = ', '.join(str(lp).replace('_', ' ').title() for lp in loan_purpose)
    loan_purpose_str = str(loan_purpose).replace('_', ' ').title() if loan_purpose else ''

    # Set cover attributes on the doc (read by _draw_cover canvas callback)
    doc.cover_title = 'Mortgage Lending\nAnalysis'
    doc.cover_subtitle = county_display
    doc.cover_date_range = date_range
    doc.cover_generated = analysis_date(metadata)
    doc.cover_loan_purpose = loan_purpose_str

    # ==================================================================
    # PAGE 1: COVER
    # ==================================================================
    # Cover page background + text is drawn by _draw_cover callback.
    # We just need a minimal flowable to claim the page, then advance.
    story.append(Spacer(1, 1))
    story.append(NextPageTemplate('full_width'))
    story.append(PageBreak())

    # ==================================================================
    # PAGE 2: ABOUT THE NCRC RESEARCH TEAM
    # ==================================================================
    story.extend(build_team_page())
    story.append(NextPageTemplate('full_width'))
    story.append(PageBreak())

    # ==================================================================
    # PAGE 3: CENSUS CHART + KEY FINDINGS + MINI CHARTS
    # ==================================================================
    census_data = metadata.get('census_data', {}) or report_data.get('census_data', {})

    census_chart_buf = render_census_demographics_chart(census_data, counties)
    census_img = None
    if census_chart_buf is not None:
        # At the chart's own shape, so nothing is stretched (2026-12-07).
        from PIL import Image as PILImage
        census_chart_buf.seek(0)
        cw, ch = PILImage.open(census_chart_buf).size
        census_chart_buf.seek(0)
        census_img = chart_to_image(census_chart_buf, width=USABLE_WIDTH, height=USABLE_WIDTH * ch / cw)

    # The overview opens the report (Jay,
    # 2026-12-07: it is read first and says what the report is about).
    overview = ai.get('overview', '')
    if overview and isinstance(overview, str) and overview.strip():
        story.append(_h1('Overview'))
        story.extend(_nb.overview_block(ai))
        story.append(Spacer(1, 14))

    # The population chart under the overview, drawn short enough to fit there
    # at the size it prints: nothing is scaled down (Jay and Codex, 2026-12-07).
    if census_img:
        story.append(KeepTogether([
            _h1('Population Demographics'),
            census_img,
            _caption('Source: U.S. Census Bureau \u2014 2010 &amp; 2020 Decennial Census, American Community Survey'),
        ]))

    # Key findings
    key_findings = ai.get('key_findings', '')
    findings_block = []
    if key_findings and isinstance(key_findings, str) and key_findings.strip():
        findings_block = [Spacer(1, 4), _h1('Key Findings'), _compact_key_findings(key_findings)]

    # Mini charts: Trend line and Gap chart side-by-side
    demo_df = report_data.get('demographic_overview')
    demo_data = _df_to_dicts(demo_df)

    trend_buf = render_trend_line_chart(demo_data)
    gap_buf = render_gap_chart(demo_data)

    trend_img = _mini_img(trend_buf)
    gap_img = _mini_img(gap_buf)

    if trend_img or gap_img:
        left = [trend_img] if trend_img else [Spacer(1, 1)]
        right = [gap_img] if gap_img else [Spacer(1, 1)]
        findings_block += [Spacer(1, 14), _side_by_side(left, right)]
    if findings_block:
        story.append(KeepTogether(findings_block))


    # ==================================================================
    # SECTION 1: RACE & ETHNICITY (flows naturally)
    # ==================================================================
    story.append(Spacer(1, 24))

    def _narrative_for(key):
        # Each table's own narrative follows it (Jay, 2026-12-06), on the
        # same page as its table (2026-12-07).
        text = ai.get(key, '')
        if not (text and isinstance(text, str) and text.strip()):
            return []
        return [Spacer(1, 8)] + _nb.section_block(ai, key, text)

    # Section 1: Race & Ethnicity
    s1_table, s1_has_data = _build_section1_table(demo_df)
    if s1_has_data:
        # Title, intro, table, source and narrative move together.
        s1_block = [
            _h1('Section 1: Race &amp; Ethnicity in Mortgage Lending'),
            _h2('Table 1: Loans by Race and Ethnicity'),
            Paragraph(
                'This table shows the racial and ethnic composition of mortgage borrowers, '
                'compared to the population composition of the county. The Population Share '
                'column reflects the most recent ACS estimates. Year columns show the percentage '
                'of loans going to each group. The Trend column provides a visual indicator of '
                'the increase or decrease of each group over the entire span of years in the '
                'report, with positive changes displayed in blue and negative changes in red.',
                _TABLE_INTRO,
            ),
            s1_table, _caption('Source: Home Mortgage Disclosure Act (HMDA) data. ' + _RACE_METHOD_NOTE + ' '
                               + _esc(_race_text(report_data))),
        ]
        story.extend(_on_one_page(s1_block + _narrative_for('demographic_overview_discussion'), s1_table))
    else:
        story.extend(_narrative_for('demographic_overview_discussion'))

    # Section 2 header + first sub-table (Borrower Income)
    income_borrowers = report_data.get('income_borrowers')
    _lmi = lmi_texts(report_data)
    s2t1, s2t1_has = _build_section2_income_borrowers_table(income_borrowers)

    if s2t1_has:
        story.append(Spacer(1, 24))
        story.extend(_on_one_page([
            _h1('Section 2: Income &amp; Neighborhood Analysis'),
            _h2('Table 1: Lending to Income Borrowers'),
            Paragraph(
                'This table shows lending activity by borrower income level over the selected '
                'time period. ' + (_esc(_lmi['borrower']) or 'Borrower income is classified relative to '
                'the area median family income (AMFI) for the Metropolitan Statistical Area (MSA) or '
                'Metropolitan Division (MD) in which the property is located. Income thresholds are '
                'determined using FFIEC median family income data.') + ' Population share is explained in the note below the table. For borrower income, it comes from HUD '
                'Low-Mod Summary Data (ACS 2016 to 2020). HUD sets its own income limits by household size, so these shares are not measured against the FFIEC area median used for the lending shares. Compare them with care in high-income areas.',
                _TABLE_INTRO,
            ),
            s2t1, _caption(' '.join(x for x in ('Source: HMDA data.', _income_note(report_data), _esc('Population share is the share of people in each income band. Each person is counted in the band of the household they live in, from HUD Low-Mod Summary Data (ACS 2016 to 2020). The lending columns count loans by the borrower\'s income, so the two measure different things.')) if x)),
        ] + _narrative_for('income_borrowers_discussion'), s2t1))
    else:
        story.extend(_narrative_for('income_borrowers_discussion'))

    market_conc = report_data.get('market_concentration', [])
    if isinstance(market_conc, pd.DataFrame):
        market_conc = market_conc.to_dict('records') if not market_conc.empty else []

    # Section 2b: Census Tract Income
    income_tracts = report_data.get('income_tracts')
    s2t2, s2t2_has = _build_section2_income_tracts_table(income_tracts)
    if s2t2_has:
        story.append(Spacer(1, 24))
        story.extend(_on_one_page([
            _h2('Table 2: Lending to Census Tracts by Income'),
            Paragraph(
                'This table shows lending activity by census tract income level over the '
                'selected time period. ' + (_esc(_lmi['tract']) + ' ' if _lmi['tract'] else 'Census tract '
                'income is classified relative to the FFIEC area median family income. ') + 'The table shows lending to Low to '
                'Moderate Income Census Tracts (\u226480% of AMFI) and their breakdown by Low '
                'Income (\u226450% of AMFI), Moderate Income (&gt;50% and \u226480% of AMFI), '
                'Middle Income (&gt;80% and \u2264120% of AMFI), and Upper Income (&gt;120% of '
                'AMFI) census tracts.',
                _TABLE_INTRO,
            ),
            s2t2, _caption('Source: HMDA data and FFIEC census tract data.' + _tract_note(report_data)),
        ] + _narrative_for('income_tracts_discussion'), s2t2))
    tracts_said = s2t2_has and bool(_narrative_for('income_tracts_discussion'))

    # Section 2c: Minority Tracts
    minority_tracts = report_data.get('minority_tracts')
    s2t3, s2t3_has = _build_section2_minority_tracts_table(minority_tracts)
    if s2t3_has:
        story.append(Spacer(1, 24))
        story.extend(_on_one_page([
            _h2('Table 3: Lending to Census Tracts by Minority Population'),
            Paragraph(
                'This table shows lending activity by census tract minority population. '
                '"Majority-Minority" tracts are 50% or more residents of color. The '
                'table also divides tracts into four quartile groups based on the '
                'minority population percentages across all census tracts in the '
                'CBSA. Quartile boundaries are specific to this geography.'
                # The boundary note only when the years include 2021 and 2022
                + (' Note: Between 2021 and 2022, shifting census boundaries resulted in a ~30% '
                   'increase in majority-minority census tract designations nationally.'
                   if _spans_2022(metadata.get('years')) else ''),
                _TABLE_INTRO,
            ),
            s2t3, _caption('Source: HMDA data and FFIEC census tract data.' + _tract_note(report_data)),
        ] + _narrative_for('minority_tracts_discussion'), s2t3))
    minority_said = s2t3_has and bool(_narrative_for('minority_tracts_discussion'))
    # Older reports carry one combined Section 2 narrative instead.
    if not (tracts_said or minority_said):
        story.extend(_narrative_for('income_neighborhood_discussion'))

    # ==================================================================
    # SECTION 3: COUNTY, METRO, STATE AND NATIONAL COMPARISON (Jay, 2026-12-10)
    # ==================================================================
    cmp_rows = _df_to_dicts(report_data.get('comparison'))
    cmp_info = report_data.get('comparison_info') or {}
    cmp_table, cmp_has = build_area_comparison_table(cmp_rows, comparison_cell,
                                                     cmp_info.get('metro_label') or 'Metro',
                                                     trend=cmp_info.get('trend'))
    if cmp_has:
        story.append(Spacer(1, 24))
        story.extend(_on_one_page([
            _h1(_esc(cmp_info.get('title') or 'Section 3: County, State and National Comparison')),
            _h2(f"Table 1: Geographic Comparison - Home Loans ({cmp_info.get('year') or ''})".replace(' ()', '')),
            Paragraph(_esc(cmp_info.get('intro', '')), _TABLE_INTRO),
            cmp_table, _caption(_RACE_METHOD_NOTE + ' ' + _esc(('Source: HMDA data and FFIEC census tract data. '
                                      + (cmp_info.get('race_text') or _race_data.disclosure_sentence(None, None)) + ' '
                                      + (cmp_info.get('bases') or '') + ' '
                                      + (cmp_info.get('metro_note') or '') + ' ' + (cmp_info.get('scope_note') or '')).strip())),
        ] + _narrative_for('comparison_discussion'), cmp_table))
    else:
        story.extend(_narrative_for('comparison_discussion'))

    # ==================================================================
    # SECTION 4: TOP LENDERS (LANDSCAPE) — PageBreak #3 and #4
    # ==================================================================
    lenders_df = report_data.get('top_lenders_detailed')
    lender_rows = _df_to_dicts(lenders_df)
    lender_count = min(20, len(lender_rows)) if lender_rows else 0
    s3_table, s3_has = _build_top_lenders_table(lenders_df, max_rows=lender_count)

    if s3_has:
        story.append(NextPageTemplate('landscape'))
        story.append(PageBreak())                          # PageBreak #3
        lender_year = latest_year(metadata.get('years', ''))
        story.append(_h1(f'Section 4: Top Mortgage Lenders ({lender_year})' if lender_year
                         else 'Section 4: Top Mortgage Lenders'))
        story.append(Paragraph(
            f'Top {lender_count} lenders by total loan volume'
            + (f' in {lender_year}, the most recent year in this report' if lender_year else '')
            + '. Demographic columns show % of each '
            'lender\u2019s originations. Full lender list available in Excel export.',
            _TABLE_INTRO,
        ))
        story.append(Spacer(1, 4))
        story.append(KeepTogether([s3_table, _caption('Source: HMDA data. ' + _RACE_METHOD_NOTE + ' ' + _esc(_race_text(report_data, latest=True)) + ' '
                                                      'LMIB is the share of the lender’s '
                                                      'loans with reported income above zero, and shows a dash '
                                                      'for a lender with fewer than 30 such loans. Complete '
                                                      'lender list available in Excel export.')]))

    # Return to portrait — PageBreak #4
    story.append(NextPageTemplate('full_width'))
    story.append(PageBreak())                              # PageBreak #4

    # Lender AI narrative (flows on first portrait page after landscape)
    lender_narrative = ai.get('top_lenders_detailed_discussion', '')
    if lender_narrative and isinstance(lender_narrative, str) and lender_narrative.strip():
        story.append(_h2('Lender Analysis'))
        story.extend(_nb.section_block(ai, 'top_lenders_detailed_discussion', lender_narrative))

    # ==================================================================
    # SECTION 5: MARKET CONCENTRATION (flows naturally)
    # ==================================================================
    story.append(Spacer(1, 12))

    story.append(_h1('Section 5: Market Concentration'))

    # HHI info box + chart side by side
    hhi_info_text = (
        '<b>Herfindahl-Hirschman Index (HHI)</b><br/><br/>'
        'The HHI is a standard measure of market concentration calculated by '
        'summing the squares of each lender\u2019s market share.<br/><br/>'
        '<b>How to read:</b><br/>'
        '&bull; &lt;1,500 = Low concentration<br/>'
        '&bull; 1,500\u20132,500 = Moderate concentration<br/>'
        '&bull; &gt;2,500 = High concentration<br/><br/>'
        'Based on total loan origination amounts (dollars). '
        'Range: 0\u201310,000.'
    )
    _hhi_info_style = ParagraphStyle(
        'HHIInfo', fontName='Georgia', fontSize=10, leading=13.5,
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

    # Full-width HHI chart
    hhi_full_buf = render_hhi_chart(market_conc)
    chart_w = USABLE_WIDTH * 0.63
    hhi_full_img = chart_to_image(hhi_full_buf, width=chart_w, height_inches=2.6)

    if hhi_full_img:
        # Side-by-side: info box (left ~1/3) + chart (right ~2/3)
        gap = 14
        left_w = USABLE_WIDTH * 0.34 - gap // 2
        right_w = USABLE_WIDTH * 0.66 - gap // 2
        hhi_layout = Table(
            [[[hhi_info_box], [hhi_full_img]]],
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
        'Source: HMDA data. HHI &lt;1,500 = low concentration, '
        '1,500\u20132,500 = moderate concentration, &gt;2,500 = high concentration'
    ))

    # County beside statewide HHI, same loans and years
    hhi_cmp_tbl, hhi_cmp_has = _build_hhi_comparison_table(
        market_conc, report_data.get('market_concentration_state') or [], metadata)
    if hhi_cmp_has:
        story.append(Spacer(1, 8))
        story.append(KeepTogether([_h2('County and statewide HHI'), hhi_cmp_tbl, _caption(HHI_METHOD_SENTENCE)]))

    # HHI AI narrative
    hhi_narrative = ai.get('market_concentration_discussion', '')
    if hhi_narrative and isinstance(hhi_narrative, str) and hhi_narrative.strip():
        story.append(Spacer(1, 4))
        story.extend(_nb.section_block(ai, 'market_concentration_discussion', hhi_narrative))

    # ==================================================================
    # TRENDS ANALYSIS (flows naturally after Section 5)
    # ==================================================================
    trends_text = ai.get('trends_analysis', '')
    if trends_text and isinstance(trends_text, str) and trends_text.strip():
        story.append(Spacer(1, 24))
        story.append(_h1('Trends Analysis'))
        story.extend(_ai_narrative_block(trends_text))

    # ==================================================================
    # METHODOLOGY (flows naturally)
    # ==================================================================
    story.append(Spacer(1, 24))
    story.append(HRFlowable(
        width='100%', thickness=0.5, color=RULE_COLOR,
        spaceAfter=8, spaceBefore=4,
    ))
    meth_heading = _h1('Methodology')

    _meth_h3 = ParagraphStyle(
        'MethH3', fontName=BODY_FONT_BOLD, fontSize=12, leading=15,
        textColor=NAVY, spaceBefore=6, spaceAfter=3,
    )
    _meth_h4 = ParagraphStyle(
        'MethH4', fontName=BODY_FONT_BOLD, fontSize=10, leading=13,
        textColor=HexColor('#333333'), spaceBefore=4, spaceAfter=2,
    )
    _meth_bullet = ParagraphStyle(
        'MethBullet', fontName='Georgia', fontSize=9.5, leading=12.5,
        textColor=HexColor('#666666'), leftIndent=10, spaceAfter=1,
    )

    meth_elements = []

    # Data Sources
    meth_elements.append(Paragraph('Data Sources', _meth_h3))
    meth_elements.append(Paragraph(
        '<b>HMDA Data:</b> This report uses data from the Home Mortgage Disclosure Act '
        '(HMDA), which requires financial institutions to report information about mortgage '
        'loan applications and originations. HMDA data is collected and made publicly available '
        'by the Consumer Financial Protection Bureau (CFPB). The data used in this report is '
        'sourced from NCRC\u2019s curated HMDA databases, compiled and maintained by NCRC '
        'Research staff.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>HMDA Data Coverage:</b> This analysis includes mortgage loan originations '
        '(action taken = 1) for owner-occupied, site-built, 1\u20134 unit properties. '
        'Reverse mortgages are excluded from the analysis. ' + LIEN_RULE + ' ' + LOAN_PURPOSE_RULE,
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>Census Data:</b> Population demographic data is sourced from the U.S. Census '
        'Bureau, including the 2010 Decennial Census, 2020 Decennial Census, and American '
        'Community Survey (ACS) ' + acs_product_label(census_data).replace('ACS ', '', 1) + '.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>HUD Data:</b> Income category population shares are sourced from the U.S. '
        'Department of Housing and Urban Development (HUD) Low-Mod Summary Data, which shows '
        'the share of people by the income band of the household each person lives in, based on ACS 2016 to 2020 data. '
        'HUD sets its own income limits by household size, so these shares are not measured against the FFIEC area median used for the lending shares. Compare them with care in high-income areas.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(_esc(CENSUS_FILES + ' ' + POPULATION_WHO), _METHODS_COMPACT))
    if is_connecticut(metadata):
        meth_elements.append(Paragraph(_esc('Connecticut: ' + CONNECTICUT_NOTE), _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>Data Filters Applied:</b> Originations only (action taken = 1); Site-built '
        'properties (construction method = 1); Owner-occupied (occupancy type = 1); '
        'Forward loans (excludes reverse mortgages); 1\u20134 unit properties; ' + LIEN_RULE,
        _METHODS_COMPACT))
    # No "Data Cleaning" paragraph: it claimed loan amounts outside the 1st-99th
    # percentile were excluded, but no query or report step does that (spec 04
    # decision 2: keep an exclusion claim only if the code doing it can be named).

    # Definitions
    meth_elements.append(Paragraph('Definitions', _meth_h3))
    meth_elements.append(Paragraph(
        '<b>Loan Originations:</b> Completed mortgage loans where action taken = 1. '
        'Excludes applications, denials, and withdrawn/incomplete applications.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>Low-to-Moderate Income Borrower (LMIB):</b> Borrowers whose income is at or '
        'below 80% of Area Median Family Income (AMFI) for the MSA or MD where the '
        'property is located.',
        _METHODS_COMPACT))

    meth_elements.append(Paragraph('Borrower Income Categories', _meth_h4))
    for line in [
        'Low Income: \u226450% of AMFI',
        'Moderate Income: &gt;50% to \u226480% of AMFI',
        'Middle Income: &gt;80% to \u2264120% of AMFI',
        'Upper Income: &gt;120% of AMFI',
    ]:
        meth_elements.append(Paragraph(f'&bull; {line}', _meth_bullet))

    meth_elements.append(Paragraph('Census Tract Income Categories', _meth_h4))
    for line in [
        'Low Income Tract: Median family income \u226450% of AMFI',
        'Moderate Income Tract: &gt;50% to \u226480% of AMFI',
        'Middle Income Tract: &gt;80% to \u2264120% of AMFI',
        'Upper Income Tract: &gt;120% of AMFI',
        'LMI Census Tract (LMICT): \u226480% of AMFI (Low + Moderate combined)',
    ]:
        meth_elements.append(Paragraph(f'&bull; {line}', _meth_bullet))

    meth_elements.append(Paragraph(
        '<b>Majority-Minority Census Tract (MMCT):</b> Tracts where minority populations '
        'represent 50% or more of the total population.',
        _METHODS_COMPACT))

    # Calculations
    meth_elements.append(Paragraph('Calculations', _meth_h3))
    meth_elements.append(Paragraph(
        '<b>Race/Ethnicity Classification:</b> Hispanic if any ethnicity field indicates '
        'Hispanic (codes 1, 11\u201314), regardless of race. Non-Hispanic race determined '
        'from the first valid race code.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>Percentages:</b> Race/ethnicity = group loans / loans with demographic data '
        '\u00d7 100. The LMIB share uses the lender\u2019s loans with reported income above zero '
        '(a dash below 30 such loans); LMICT and MMCT use total loans. '
        'A group is displayed if it is at least 1% of loans with race and ethnicity data in any one year.',
        _METHODS_COMPACT))
    meth_elements.append(Paragraph(_race_data.METHODS_HEADING, _meth_h4))
    for _paragraph in _race_data.METHODS_PARAGRAPHS:
        meth_elements.append(Paragraph(_esc(_paragraph), _METHODS_COMPACT))
    meth_elements.append(Paragraph(_esc(_race_text(report_data)), _METHODS_COMPACT))
    meth_elements.append(Paragraph('<b>Borrower income:</b> ' + INCOME_METHOD_SENTENCE, _METHODS_COMPACT))
    meth_elements.append(Paragraph(
        '<b>Change Over Time:</b> For shares: Last Year \u2212 First Year, expressed in '
        'percentage points (pp). For counts: ((Last \u2212 First) / First) \u00d7 100. '
        'Positive changes shown in blue; negative in red.',
        _METHODS_COMPACT))

    meth_elements.append(Paragraph('<b>County comparison (Section 3):</b> ' + _esc(COMPARISON_METHOD),
                                   _METHODS_COMPACT))
    # LMI in dollars and the comparison metro's counties (Jay, 2026-12-10).
    for _text in (lmi_texts(report_data)['methods'], lmi_texts(report_data)['metro_counties']):
        if _text:
            meth_elements.append(Paragraph(_esc(_text), _METHODS_COMPACT))

    meth_elements.append(Paragraph('Herfindahl-Hirschman Index (HHI)', _meth_h4))
    meth_elements.append(Paragraph(
        'A standard measure of market concentration. HHI = \u03a3(market share)<sup>2</sup>. '
        'Based on total loan origination amounts. Ranges 0\u201310,000. '
        '&lt;1,500 = low concentration; 1,500\u20132,500 = moderate concentration; &gt;2,500 = high concentration.'
        ' These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.',
        _METHODS_COMPACT))

    # Abbreviations
    meth_elements.append(Paragraph('Abbreviations', _meth_h3))
    abbrevs = [
        'ACS: American Community Survey',
        'AMFI: Area Median Family Income',
        'CBSA: Core Based Statistical Area',
        'CFPB: Consumer Financial Protection Bureau',
        'HHI: Herfindahl-Hirschman Index',
        'HMDA: Home Mortgage Disclosure Act',
        'HUD: U.S. Dept. of Housing and Urban Development',
        'LMIB: Low-to-Moderate Income Borrower',
        'LMICT: Low-to-Moderate Income Census Tract',
        'MMCT: Majority-Minority Census Tract',
    ]
    for a in abbrevs:
        meth_elements.append(Paragraph(f'&bull; {a}', _meth_bullet))

    # AI Disclosure: kept whole with the About block at the end, so the last
    # page never holds a split-off tail of this paragraph (Jay, 2026-12-06).
    closing = [Paragraph('How the report text is written', _meth_h3)]
    closing.append(Paragraph(
        'The figures, tables and charts in this report come from public data and NCRC\u2019s own code. The narrative text marked \u201cAI-generated text\u201d is written with a woven method. An AI model (Claude Opus 5.5, developed by Anthropic) writes the prose, and every figure, year, group or lender name, definition and statement of fact in it is filled in by NCRC\u2019s code from the tables. Code then checks each sentence: a figure must sit with the group it belongs to, a word such as \u201cabove\u201d or \u201crose\u201d must match the figures beside it, and the AI\u2019s own words may not add a figure, a cause or a judgment. A second AI model (Claude Haiku 5.5, developed by Anthropic) then reads each narrative beside the figures and statements it was written from, and refuses any sentence they do not support. A narrative that fails either check is written again and told what went wrong, up to six times. If it still fails, the section shows sentences written by code alone, with no mark. The AI never calculates a figure. Because the AI chooses what to write about, the tables may hold findings the text does not mention. Key Findings are written by code alone. The opening paragraph of the overview is written by code. If the AI is not available, all text is written by code. All figures come from HMDA, Census Bureau, FFIEC and HUD data.',
        _METHODS_COMPACT))

    # KeepTogether ONLY on heading + first subsection header
    story.append(KeepTogether([
        meth_heading,
        Spacer(1, 4),
        Paragraph('Data Sources', _meth_h3),
    ]))

    # Strip the duplicate "Data Sources" heading — already in KeepTogether above
    meth_elements = meth_elements[1:]

    # Render remaining methodology as flat flowables (NOT a two-column Table,
    # which is unsplittable and crashes when content exceeds frame height)
    story.extend(meth_elements)

    # Horizontal rule before About
    closing.append(Spacer(1, 4))
    closing.append(HRFlowable(
        width='100%', thickness=0.5, color=RULE_COLOR,
        spaceAfter=6, spaceBefore=4,
    ))

    # About (compact single line)
    gen_date = analysis_date(metadata)
    about_style = ParagraphStyle(
        'AboutText', fontName='Georgia', fontSize=10,
        leading=13.5, textColor=HexColor('#333333'),
    )
    about_meta = ParagraphStyle(
        'AboutMeta', fontName='Georgia', fontSize=9,
        leading=12, textColor=HexColor('#666666'), spaceAfter=0,
    )
    closing.append(Paragraph(
        f'<b><font color="#1e3a5f">About This Report</font></b> \u2014 '
        f'Generated by NCRC LendSight v{__version__}, {gen_date}. Part of the JustData platform.',
        about_style,
    ))
    closing.append(Paragraph(
        'National Community Reinvestment Coalition \u00b7 '
        '740 15th St NW, Suite 400, Washington DC 20005 \u00b7 '
        'ncrc.org \u00b7 justdata.org',
        about_meta,
    ))
    story.append(KeepTogether(closing))

    # ------------------------------------------------------------------
    # Build the PDF
    # ------------------------------------------------------------------
    doc.build(story)
    buf.seek(0)
    return buf
