"""Draw a DeckSpec as a .pptx: a blue cover, one chart per data slide and a
Sources and methods slide, every slide with the NCRC mark bottom right as a
picture on the slide itself (so it survives "use destination theme" when a
member pastes one slide into their own deck).

Built on download from the stored report: no BigQuery, no AI.
"""

from io import BytesIO
from typing import List

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from justdata.shared.reporting.pptx import notes as N
from justdata.shared.reporting.pptx import theme as T
from justdata.shared.reporting.pptx.charts import add_chart, font, rgb, set_descr
from justdata.shared.reporting.pptx.spec import DeckSpec, SlideSpec

_TITLE_ONLY = 5          # the default template's "Title Only" layout

# Sources and methods: about this many characters fit one line at 20 pt, and
# this many lines fit above the footer.
_METHODS_LINE_CHARS = 64
_METHODS_MAX_LINES = 7


def _run(run, size, bold=False, color=T.INK):
    font(run.font, size=size, color=color, bold=bold)


def _text(slide, x, y, w, h, text, size, bold=False, color=T.INK, anchor=MSO_ANCHOR.TOP, name=None):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.LEFT
    r = p.add_run()
    r.text = text
    _run(r, size, bold, color)
    return tb


def _title(slide, text, x=T.MARGIN, y=T.TITLE_Y, w=T.CHART_W, h=T.TITLE_H, size=T.TITLE_PT, color=T.BLACK):
    t = slide.shapes.title
    t.left, t.top, t.width, t.height = Inches(x), Inches(y), Inches(w), Inches(h)
    tf = t.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.TOP
    tf.text = ''
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.LEFT
    r = p.add_run()
    r.text = text
    _run(r, size, True, color)
    return t


def _mark(slide, reverse=False):
    h = T.LOGO_W * T.LOGO_ASPECT
    y = T.RULE_Y + (T.FOOTER_H - h) / 2
    pic = slide.shapes.add_picture(BytesIO(T.MARK_REVERSE_BYTES if reverse else T.MARK_BLACK_BYTES),
                                   Inches(T.SLIDE_W - T.MARGIN - T.LOGO_W), Inches(y), width=Inches(T.LOGO_W))
    pic.name = T.MARK_NAME
    set_descr(pic, 'NCRC logo mark')
    return pic


def _rule(slide, y, color=T.CYAN, x=T.MARGIN, w=T.CHART_W, h=0.03):
    s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    s.fill.solid()
    s.fill.fore_color.rgb = rgb(color)
    s.line.fill.background()
    s.shadow.inherit = False
    s.name = 'Accent rule'
    return s


def _footer(slide, source, disclosure=''):
    if not disclosure:
        _rule(slide, T.RULE_Y)
        _text(slide, T.MARGIN, T.RULE_Y, T.CHART_W - T.LOGO_W - 0.2, T.FOOTER_H, source, T.SOURCE_PT,
              color=T.MUTED, anchor=MSO_ANCHOR.MIDDLE, name='Source')
        _mark(slide)
        return
    # The source line, then the disclosure in the same style. The footer is lifted a little
    # (theme.DISCLOSURE_LIFT) so both fit; the mark stays where it is on every slide.
    rule_y = T.RULE_Y - T.DISCLOSURE_LIFT
    width = T.CHART_W - T.LOGO_W - 0.2
    _rule(slide, rule_y)
    line = T.SOURCE_PT * 1.2 / 72
    _text(slide, T.MARGIN, rule_y + 0.05, width, line, source, T.SOURCE_PT, color=T.MUTED, name='Source')
    _text(slide, T.MARGIN, rule_y + 0.05 + line, width, T.DISCLOSURE_H, disclosure, T.SOURCE_PT,
          color=T.MUTED, name='Disclosure')
    _mark(slide)


def _notes(slide, sections):
    slide.notes_slide.notes_text_frame.text = N.render(sections)


def _cover(prs, deck: DeckSpec):
    s = prs.slides.add_slide(prs.slide_layouts[_TITLE_ONLY])
    bg = s.background.fill
    bg.solid()
    bg.fore_color.rgb = rgb(T.BLUE)
    _text(s, 0.6, 0.75, 8.8, 0.45, deck.app_name, 24, bold=True, color=T.WHITE, name='App name')
    _rule(s, 1.32, color=T.CYAN, x=0.6, w=1.6, h=0.06)
    _title(s, deck.cover_title, x=0.6, y=1.55, w=8.8, h=1.2, size=T.COVER_TITLE_PT, color=T.WHITE)
    _text(s, 0.6, 2.85, 8.8, 0.4, deck.cover_subtitle, T.SUBTITLE_PT, color=T.WHITE, name='Subtitle')
    _text(s, 0.6, 4.35, 6.5, 0.35, 'Prepared with NCRC JustData', 18, color=T.WHITE, name='Prepared')
    _text(s, 0.6, 4.75, 6.5, 0.35, deck.date_text, 18, color=T.WHITE, name='Date')
    _mark(s, reverse=True)
    _notes(s, deck.cover_notes)


def _data_slide(prs, spec: SlideSpec):
    s = prs.slides.add_slide(prs.slide_layouts[_TITLE_ONLY])
    _title(s, spec.title)
    _text(s, T.MARGIN, T.SUBTITLE_Y, T.CHART_W, T.SUBTITLE_H, spec.subtitle, T.SUBTITLE_PT, color=T.MUTED,
          name='Subtitle')
    _footer(s, spec.source, spec.disclosure)
    add_chart(s, spec.chart, spec.alt)
    _notes(s, spec.notes)


def methods_bullets(bullets: List[str], left_out) -> List[str]:
    """The bullets that fit the slide: the app's, then one per slide left out,
    folded into a single bullet when they would not all fit."""
    def lines(b):
        return -(-len(b) // _METHODS_LINE_CHARS)
    out = list(bullets)
    singles = [f'Left out: {title} ({why})' for title, why in left_out]
    if not left_out or sum(map(lines, out + singles)) <= _METHODS_MAX_LINES:
        return out + singles
    folded = 'Slides left out (see notes): ' + ', '.join(title for title, _ in left_out)
    if sum(map(lines, out + [folded])) <= _METHODS_MAX_LINES:
        return out + [folded]
    reasons = {why for _, why in left_out}
    why = f': {reasons.pop()}' if len(reasons) == 1 else ''
    return out + [f'{len(left_out)} slides left out{why} (see notes)']


def _methods(prs, deck: DeckSpec):
    s = prs.slides.add_slide(prs.slide_layouts[_TITLE_ONLY])
    _title(s, 'Sources and methods')
    _footer(s, 'Analysis: NCRC JustData.')
    tb = s.shapes.add_textbox(Inches(T.MARGIN), Inches(1.05), Inches(T.CHART_W), Inches(3.8))
    tb.name = 'Bullets'
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = 0
    for i, b in enumerate(methods_bullets(deck.methods_bullets, deck.left_out)):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        ppr = p._p.get_or_add_pPr()
        ppr.set('marL', str(Inches(0.3)))
        ppr.set('indent', str(-Inches(0.3)))
        ppr.append(ppr.makeelement(qn('a:buChar'), {'char': '•'}))
        p.space_after = Pt(10)
        r = p.add_run()
        r.text = b
        _run(r, T.BODY_PT)
    sections = list(deck.methods_notes)
    if deck.left_out:
        sections.append(('Slides left out', [f'{title}: {why}' for title, why in deck.left_out]))
    _notes(s, sections)


def build(deck: DeckSpec) -> BytesIO:
    """The deck as .pptx bytes. A fresh Presentation per call and no
    module-level state changed, so concurrent downloads cannot meet."""
    deck.validate()
    prs = Presentation()
    prs.slide_width = Inches(T.SLIDE_W)
    prs.slide_height = Inches(T.SLIDE_H)
    cp = prs.core_properties
    cp.title = deck.cover_title
    cp.author = 'NCRC JustData'
    cp.subject = f'{deck.app_name} report'
    _cover(prs, deck)
    for spec in deck.slides:
        _data_slide(prs, spec)
    _methods(prs, deck)
    buf = BytesIO()
    prs.save(buf)
    buf.seek(0)
    return buf
