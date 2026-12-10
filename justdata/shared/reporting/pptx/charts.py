"""Native, editable PowerPoint charts in the export's style: NCRC colors,
Arial 18 pt for every axis, category, data label and legend, labels on the
bars, light gridlines on line charts only, dashed gray reference lines.

Horizontal bar charts reverse the category axis so the first category is at
the top; that also puts the first series at the top of each cluster, so a
comparison reads County, Metro, State, National top to bottom, the order the
legend lists them.
"""

import math
from typing import Optional

from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from justdata.shared.reporting.pptx import theme as T
from justdata.shared.reporting.pptx.spec import Chart

PCT_FORMAT = '[=0]0"%";[<1]0.00"%";0.0"%"'   # 0%, 0.06% stays 0.06%, the rest one decimal
COUNT_FORMAT = '#,##0'

_POS = {'above': XL_LABEL_POSITION.ABOVE, 'below': XL_LABEL_POSITION.BELOW,
        'right': XL_LABEL_POSITION.RIGHT, 'left': XL_LABEL_POSITION.LEFT,
        'outside_end': XL_LABEL_POSITION.OUTSIDE_END}
_KIND = {'bar': XL_CHART_TYPE.BAR_CLUSTERED, 'column': XL_CHART_TYPE.COLUMN_CLUSTERED,
         'line': XL_CHART_TYPE.LINE_MARKERS}


def rgb(hex_color: str) -> RGBColor:
    return RGBColor.from_string(hex_color)


def font(f, size: float = T.CHART_PT, color: str = T.INK, bold: bool = False) -> None:
    f.name = T.FONT
    f.size = Pt(size)
    f.color.rgb = rgb(color)
    f.bold = bold


def set_descr(shape, text: str) -> None:
    """Alt text (the description PowerPoint's accessibility checker reads)."""
    shape._element.xpath('.//p:cNvPr')[0].set('descr', text)


def nice_axis(top: float, room: float = 1.25, ticks: int = 4):
    """(maximum, major unit) for a value axis: a round step (1, 2, 2.5 or 5
    times a power of ten) giving about `ticks` gridlines, and a maximum that
    is a whole number of steps at or above top * room."""
    want = max(float(top or 0) * room, 1e-9)
    mag = 10 ** math.floor(math.log10(want / ticks))
    unit = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag * ticks >= want)
    return unit * math.ceil(want / unit - 1e-9), unit


def _style_axis(axis, visible: bool = True) -> None:
    axis.visible = visible
    font(axis.tick_labels.font)
    axis.format.line.color.rgb = rgb(T.GRID)
    axis.has_major_gridlines = False
    axis.has_minor_gridlines = False


def _fill(series, color: str, outline: Optional[str]) -> None:
    series.format.fill.solid()
    series.format.fill.fore_color.rgb = rgb(color)
    if outline:
        series.format.line.color.rgb = rgb(outline)
        series.format.line.width = Pt(1)
    else:
        series.format.line.fill.background()


def _labels(series, fmt: str, position=None, color: str = T.INK) -> None:
    dl = series.data_labels
    dl.show_value = True
    dl.number_format = fmt
    dl.number_format_is_linked = False
    font(dl.font, color=color)
    if position is not None:
        dl.position = position


def _line(series, color: str, width: float = 3.0, dash=None, marker: bool = True) -> None:
    series.smooth = False
    series.format.line.color.rgb = rgb(color)
    series.format.line.width = Pt(width)
    if dash:
        series.format.line.dash_style = dash
    if marker:
        series.marker.style = XL_MARKER_STYLE.CIRCLE
        series.marker.size = 9
        series.marker.format.fill.solid()
        series.marker.format.fill.fore_color.rgb = rgb(color)
        series.marker.format.line.color.rgb = rgb(color)
    else:
        series.marker.style = XL_MARKER_STYLE.NONE


def _tag(point, text: str, position, color: str = T.MUTED) -> None:
    """A custom text label on one point (the reference line's name)."""
    dl = point.data_label
    dl.has_text_frame = True
    dl.text_frame.text = text
    dl.text_frame._txBody.find(qn('a:bodyPr')).set('wrap', 'none')
    for p in dl.text_frame.paragraphs:
        for r in p.runs:
            font(r.font, color=color)
    dl.position = position


def _point_format(data_label, fmt: str) -> None:
    """A point's own label takes the series' number format (a point label
    otherwise shows the raw value, 36.6 for 36.6%)."""
    dlbl = data_label._get_or_add_dLbl()
    old = dlbl.find(qn('c:numFmt'))
    if old is not None:
        dlbl.remove(old)
    el = dlbl.makeelement(qn('c:numFmt'), {'formatCode': fmt, 'sourceLinked': '0'})
    for tag in ('c:spPr', 'c:txPr', 'c:dLblPos', 'c:showLegendKey', 'c:showVal'):
        nxt = dlbl.find(qn(tag))
        if nxt is not None:
            nxt.addprevious(el)
            return
    dlbl.append(el)


def _drop_legend_entry(legend, idx: int) -> None:
    """Leave one series out of the legend (threshold lines carry their own tag)."""
    el = legend._element
    entry = el.makeelement(qn('c:legendEntry'), {})
    entry.append(entry.makeelement(qn('c:idx'), {'val': str(idx)}))
    entry.append(entry.makeelement(qn('c:delete'), {'val': '1'}))
    # c:legendEntry follows c:legendPos in the schema.
    pos = el.find(qn('c:legendPos'))
    (pos.addnext(entry) if pos is not None else el.insert(0, entry))


def add_chart(slide, spec: Chart, alt: str, x: float = T.MARGIN, y: float = T.CHART_Y,
              w: float = T.CHART_W, h: float = T.CHART_H):
    """Draw spec on slide; returns the graphic frame."""
    cd = CategoryChartData()  # the format goes on the labels (its XML is not escaped here)
    cd.categories = list(spec.categories)
    for s in spec.series:
        cd.add_series(s.name, list(s.values))
    gf = slide.shapes.add_chart(_KIND[spec.kind], Inches(x), Inches(y), Inches(w), Inches(h), cd)
    gf.name = 'Chart'
    set_descr(gf, alt)
    ch = gf.chart
    font(ch.font)
    ch.has_title = False
    plot = ch.plots[0]

    if spec.kind in ('bar', 'column'):
        plot.gap_width = spec.gap_width
        plot.overlap = 0
        for sr, s in zip(plot.series, spec.series):
            _fill(sr, s.color, s.outline)
            if s.labels:
                _labels(sr, spec.number_format, XL_LABEL_POSITION.OUTSIDE_END)
        _style_axis(ch.category_axis)
        if spec.kind == 'bar':
            ch.category_axis.reverse_order = True
        _style_axis(ch.value_axis, visible=spec.value_axis)
    else:
        for sr, s in zip(plot.series, spec.series):
            if s.reference:
                _line(sr, s.color, width=2.25, dash=MSO_LINE_DASH_STYLE.DASH, marker=False)
                if s.tag is not None:
                    i, text = s.tag
                    _tag(sr.points[i], text, _POS[s.tag_position])
            else:
                _line(sr, s.color)
                if s.labels:
                    _labels(sr, spec.number_format, _POS['above'])
                    for i, pos in enumerate(s.label_positions or []):
                        if pos and s.values[i] is not None:
                            sr.points[i].data_label.position = _POS[pos]
                            font(sr.points[i].data_label.font)
                            _point_format(sr.points[i].data_label, spec.number_format)
        _style_axis(ch.category_axis)
        _style_axis(ch.value_axis, visible=True)
        ch.value_axis.has_major_gridlines = True
        ch.value_axis.major_gridlines.format.line.color.rgb = rgb(T.GRID)
        ch.value_axis.major_gridlines.format.line.width = Pt(0.75)
        ch.value_axis.tick_labels.number_format = spec.number_format.split(';')[-1] \
            .replace('0.0"%"', '0"%"')
        ch.value_axis.tick_labels.number_format_is_linked = False

    ch.value_axis.minimum_scale = spec.axis_min
    if spec.axis_max is not None:
        ch.value_axis.maximum_scale = spec.axis_max
    if spec.major_unit is not None:
        ch.value_axis.major_unit = spec.major_unit

    # A single series needs no legend: the title and subtitle name it.
    if spec.legend and sum(1 for s in spec.series if s.in_legend) > 1:
        ch.has_legend = True
        # Above the chart (Jay, 2026-12-10, from Greg Wilson's review): older
        # readers learn the colors before they read the bars. Entries follow
        # the series order, the order the bars and lines appear.
        ch.legend.position = XL_LEGEND_POSITION.TOP
        ch.legend.include_in_layout = False
        font(ch.legend.font)
        for i, s in enumerate(spec.series):
            if not s.in_legend:
                _drop_legend_entry(ch.legend, i)
    else:
        ch.has_legend = False
    return gf
