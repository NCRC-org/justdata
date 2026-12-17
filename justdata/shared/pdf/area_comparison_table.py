"""The county comparison table for the PDF, shared by BizSight, LendSight and
BranchSight (Jay, 2026-12-10). See shared/reporting/area_comparison.py.

Two heading rows: the years on top, spanning their columns ("Since 2021" over
Change, the latest year over County, Metro, State and National), and the plain
area names below, so no heading wraps on the portrait page. The first data row
(the total) is bold. Nothing is shrunk to fit: five data columns of about 68
points each fit beside a 180-point metric column at full size.
"""

import re
from typing import Callable, Dict, List, Optional

from reportlab.lib.colors import HexColor, white
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from justdata.shared.pdf.base_report import USABLE_WIDTH
from justdata.shared.reporting.area_comparison import ordered_rows, short_metric
from justdata.shared.pdf.styles import BODY_FONT, TABLE_HEADER_TEXT
from justdata.shared.utils.no_data import NO_DATA, is_missing

HEADER_BLUE = HexColor('#2C5F8A')
METRIC_CELL = ParagraphStyle('AreaCompareMetric', fontName=BODY_FONT, fontSize=9.5, leading=12,
                             textColor=HexColor('#333333'))


def change_cell(metric: str, value) -> str:
    """Change since the first year: percentage points for a share row (its
    label holds "%"), percent for a total."""
    if is_missing(value):
        return NO_DATA
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value) if value else NO_DATA
    return f"{'+' if v > 0 else ''}{v:.1f}{'pp' if '%' in metric else '%'}"


# LendSight's PDF sparkline colors (pdf_charts.render_sparkline), Jay 2026-12-10.
SPARK_UP, SPARK_DOWN, SPARK_FILL = HexColor('#1a8fc9'), HexColor('#C62828'), HexColor('#E0E0E0')


def change_with_sparkline(metric: str, value, trend, width: float):
    """The change cell: the county's trend over the report's years as a
    sparkline, with the change figure under it. Falls back to the figure
    alone with fewer than two years of values."""
    from reportlab.graphics.shapes import Circle, Drawing, Polygon, PolyLine, String
    vals = []
    for v in trend or []:
        try:
            if v is not None and v == v:
                vals.append(float(v))
        except (TypeError, ValueError):
            pass
    text = change_cell(metric, value)
    if len(vals) < 2:
        return text
    w, line_h, h = max(30.0, width), 13.0, 25.0
    d = Drawing(w, h)
    sw = min(46.0, w - 4)
    x0, y0 = (w - sw) / 2, h - line_h
    mn, mx = min(vals), max(vals)
    rng = (mx - mn) or 1.0
    pts = [(x0 + i * sw / (len(vals) - 1), y0 + 1.5 + (v - mn) / rng * (line_h - 3)) for i, v in enumerate(vals)]
    color = SPARK_UP if vals[-1] >= vals[0] else SPARK_DOWN
    d.add(Polygon([c for p in pts for c in p] + [pts[-1][0], y0, pts[0][0], y0],
                  fillColor=SPARK_FILL, strokeColor=None))
    d.add(PolyLine([c for p in pts for c in p], strokeColor=color, strokeWidth=1.1))
    d.add(Circle(pts[-1][0], pts[-1][1], 1.4, fillColor=color, strokeColor=None))
    d.add(String(w / 2, 1.5, text, fontName='Georgia', fontSize=8.5, fillColor=HexColor('#333333'),
                 textAnchor='middle'))
    return d


def _split(heading: str, metro_label: str):
    h = str(heading)
    m = re.match(r'% Change Since (\d{4})$', h)
    if m:
        return f'Since {m.group(1)}', 'Change'
    m = re.match(r'(.+) \((\d{4})\)$', h)
    if m:
        return m.group(2), (metro_label if m.group(1) == 'Metro' else m.group(1))
    return '', h


def build_area_comparison_table(rows: List[Dict], format_cell: Callable[[str, str, object], str],
                                metro_label: str = 'Metro', metric_key: str = 'Metric',
                                metric_width: float = 180, bold_first_row: bool = True,
                                trend: Optional[Dict[str, List]] = None):
    """(table, has_rows). `rows` hold the metric under `metric_key` and the
    comparison columns in the shared order; `format_cell(metric, column,
    value)` formats an area cell (the change column is formatted here).
    `trend` maps a metric to the county's values by year: the change cell
    then shows a sparkline above the change."""
    if not rows:
        return Spacer(1, 0), False
    rows = ordered_rows(rows, metric_key)
    cols = [k for k in rows[0].keys() if k != metric_key]
    tops = [_split(c, metro_label)[0] for c in cols]
    header_top = [Paragraph('Metric', TABLE_HEADER_TEXT)] + [Paragraph(t, TABLE_HEADER_TEXT) if t else '' for t in tops]
    header_row = [''] + [Paragraph(_split(c, metro_label)[1], TABLE_HEADER_TEXT) for c in cols]
    spans, start = [], 0
    for i in range(1, len(tops) + 1):
        if i == len(tops) or tops[i] != tops[start]:
            if i - start > 1 and tops[start]:
                spans.append(('SPAN', (start + 1, 0), (i, 0)))
            start = i

    other_w = (USABLE_WIDTH - metric_width) / max(1, len(cols))
    data = [header_top, header_row]
    for row in rows:
        metric = str(row.get(metric_key, ''))
        data.append([Paragraph(short_metric(metric), METRIC_CELL)] +
                    [change_with_sparkline(metric, row.get(c), (trend or {}).get(metric), other_w - 10)
                     if str(c).startswith('% Change') else format_cell(metric, c, row.get(c))
                     for c in cols])

    style = [
        ('BACKGROUND', (0, 0), (-1, 1), HEADER_BLUE),
        ('TEXTCOLOR', (0, 0), (-1, 1), white),
        ('FONTNAME', (0, 0), (-1, 1), 'Georgia-Bold'),
        ('FONTSIZE', (0, 0), (-1, 1), 10),
        ('SPAN', (0, 0), (0, 1)),
        ('FONTNAME', (0, 2), (-1, -1), 'Georgia'),
        ('FONTSIZE', (0, 2), (-1, -1), 9.5),
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('GRID', (0, 0), (-1, -1), 0.5, HexColor('#E0E0E0')),
        ('LINEBELOW', (1, 0), (-1, 0), 0.5, white),
        ('LINEBELOW', (0, 1), (-1, 1), 1, HEADER_BLUE),
    ] + spans
    if bold_first_row:
        style += [('FONTNAME', (0, 2), (-1, 2), 'Georgia-Bold'), ('LINEBELOW', (0, 2), (-1, 2), 1.5, HEADER_BLUE)]
    for i in range(3, len(data)):
        if i % 2 == 1:
            style.append(('BACKGROUND', (0, i), (-1, i), HexColor('#F8FAFB')))
    table = Table(data, colWidths=[metric_width] + [other_w] * len(cols), repeatRows=2, hAlign='LEFT')
    table.setStyle(TableStyle(style))
    return table, True
