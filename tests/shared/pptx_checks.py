"""Read-back checks for the PowerPoint export, shared by the three apps'
tests: open the built .pptx with python-pptx and check what a member gets
against the spec it was drawn from and the size rules (Jay, 2026-12-10)."""

import io
import zipfile

from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from justdata.shared.reporting.pptx import theme as T

SENTINEL = 'ZZQ-AI-SENTINEL-7731'


def open_deck(buf):
    data = buf.getvalue() if hasattr(buf, 'getvalue') else buf
    return Presentation(io.BytesIO(data)), data


def xml_text(data: bytes) -> str:
    """Every XML part of the package, joined: slides, charts, embedded
    workbooks' sheet XML, notes and properties."""
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            blob = z.read(name)
            if name.endswith('.xlsx'):
                with zipfile.ZipFile(io.BytesIO(blob)) as inner:
                    out.extend(inner.read(n).decode('utf-8', 'replace') for n in inner.namelist()
                               if n.endswith('.xml'))
            elif name.endswith(('.xml', '.rels')):
                out.append(blob.decode('utf-8', 'replace'))
    return '\n'.join(out)


def notes_of(prs):
    return [s.notes_slide.notes_text_frame.text if s.has_notes_slide else '' for s in prs.slides]


def _floor(shape, slide):
    if shape == slide.shapes.title:
        return T.TITLE_FLOOR_PT
    if shape.name in ('Source', 'Disclosure'):
        return T.SOURCE_PT
    return T.CHART_PT


def chart_sizes(chart):
    """Every font size set anywhere in the chart's XML, in points."""
    cs = chart._chartSpace
    sizes = [int(el.get('sz')) / 100 for el in cs.iter() if el.tag in (qn('a:defRPr'), qn('a:rPr'))
             and el.get('sz') is not None]
    return sizes


def check_deck(buf, spec):
    """Assert the read-back rules; returns the Presentation."""
    prs, data = open_deck(buf)
    assert abs(Emu(prs.slide_width).inches - T.SLIDE_W) < 1e-6
    assert abs(Emu(prs.slide_height).inches - T.SLIDE_H) < 1e-6
    slides = list(prs.slides)
    assert len(slides) == len(spec.slides) + 2          # cover, data slides, sources and methods
    for i, slide in enumerate(slides):
        marks = [s for s in slide.shapes if s.shape_type == 13 and s.name == T.MARK_NAME]
        assert len(marks) == 1, f'slide {i + 1}: {len(marks)} marks'
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            for p in shape.text_frame.paragraphs:
                for r in p.runs:
                    assert r.font.name == T.FONT, f'slide {i + 1} {shape.name}: font {r.font.name}'
                    assert r.font.size is not None and r.font.size >= Pt(_floor(shape, slide)), \
                        f'slide {i + 1} {shape.name}: {r.font.size} for {r.text[:30]!r}'
        assert slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip()
    for slide, s in zip(slides[1:-1], spec.slides):
        names = [sh.name for sh in slide.shapes]
        charts = [sh for sh in slide.shapes if sh.has_chart]
        assert len(charts) == 1, s.key
        assert slide.shapes.title.text_frame.text == s.title
        assert 'Subtitle' in names and 'Source' in names
        sub = next(sh for sh in slide.shapes if sh.name == 'Subtitle').text_frame.text
        src = next(sh for sh in slide.shapes if sh.name == 'Source').text_frame.text
        assert sub == s.subtitle and len(sub) <= T.SUBTITLE_MAX
        assert src == s.source and len(src) <= T.SOURCE_MAX
        assert len(s.title) <= T.TITLE_MAX
        gf = charts[0]
        assert gf._element.xpath('.//p:cNvPr')[0].get('descr'), f'{s.key}: no alt text'
        chart = gf.chart
        sizes = chart_sizes(chart)
        assert sizes and min(sizes) >= T.CHART_PT, f'{s.key}: chart text {min(sizes)} pt'
        plot = chart.plots[0]
        got = [(sr.name, [None if v is None else round(v, 6) for v in sr.values]) for sr in plot.series]
        want = [(x.name, [None if v is None else round(float(v), 6) for v in x.values]) for x in s.chart.series]
        assert got == want, f'{s.key}: series {got} != {want}'
        if chart.has_legend:
            pos = chart.legend._element.find(qn('c:legendPos'))
            assert pos is not None and pos.get('val') == 't', f'{s.key}: legend not at the top'
            assert len([x for x in s.chart.series if x.in_legend]) > 1
        else:
            assert len([x for x in s.chart.series if x.in_legend]) <= 1 or not s.chart.legend
    return prs
