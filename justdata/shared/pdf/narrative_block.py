"""The narrative box under a report table, shared by LendSight, BizSight and
BranchSight (2026-12-07).

A box holds code's sentences and, when the model's paragraph passed every
check, a "What this means" paragraph under them. It is a stack of pieces,
one per paragraph, so a long box carries on to the next page between
paragraphs at full size instead of jumping whole or shrinking (Jay,
2026-12-07: never scale text or tables to fit a page; keep white space low).
The "AI-generated text" mark rides with the paragraph it heads, so it is
never left alone on a page.

on_one_page() keeps a table with its heading, intro, source line and the
first piece of its narrative; the rest follows on.
"""
from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_JUSTIFY
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, KeepTogether, Paragraph, Table, TableStyle

from justdata.shared.pdf.base_report import USABLE_WIDTH
from justdata.shared.pdf.components import ai_narrative_to_flowables

AI_TAG = ParagraphStyle('NarrativeAITag', fontName='Georgia-Italic', fontSize=9, leading=12,
                        textColor=HexColor('#aaaaaa'), spaceAfter=3)
INLINE_NARRATIVE = ParagraphStyle('NarrativeInline', fontName='Georgia', fontSize=12, leading=16,
                                  textColor=HexColor('#333333'), alignment=TA_JUSTIFY, spaceAfter=4)
AI_DISCLAIMER = ParagraphStyle('NarrativeAIDisclaimer', fontName='Georgia-Italic', fontSize=9, leading=12,
                               textColor=HexColor('#aaaaaa'), spaceBefore=4, spaceAfter=6)
EXPLAIN_LABEL = ParagraphStyle('NarrativeExplainLabel', fontName='Helvetica-Bold', fontSize=8.5, leading=11,
                               textColor=HexColor('#555555'), spaceBefore=8, spaceAfter=2)

# AI-written text carries one small mark and nothing more (Jay, 2026-12-07): the
# method and the model are described once, in the methodology.
AI_MARK = 'AI-generated text'


def explanation(ai, key):
    """The model's checked "What this means" paragraph for a section, or ''."""
    return ((ai or {}).get('section_explanations') or {}).get(key) or ''


def narrative_block(narrative_text, ai=False, explanation='', width=None, woven=False):
    """The gray narrative box as a list of pieces (Tables), one per paragraph.
    woven: the model wrote the narrative (code filled its figures), so the
    whole box is marked. explanation: the model's checked paragraph, marked,
    under code's sentences. ai (the model chose code's sentences) adds no
    mark: no text there is AI-written."""
    if not narrative_text or not isinstance(narrative_text, str) or not narrative_text.strip():
        return []
    pieces = [[p] for p in ai_narrative_to_flowables(narrative_text, style=INLINE_NARRATIVE)]
    if not pieces:
        return []
    mark_at = -1
    if woven:
        pieces[0].insert(0, Paragraph(AI_MARK, AI_TAG))
    elif explanation and isinstance(explanation, str) and explanation.strip():
        more = [[p] for p in ai_narrative_to_flowables(explanation, style=INLINE_NARRATIVE)]
        if more:
            more[0].insert(0, Paragraph(AI_MARK, AI_TAG))
            mark_at = len(pieces)
            pieces.extend(more)

    out = []
    for i, cell in enumerate(pieces):
        top = 10 if i == 0 else 8 if i == mark_at else 0     # space above the mark
        out.append(Table([[cell]], colWidths=[(width or USABLE_WIDTH) - 8], style=TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), HexColor('#F0F0F0')),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('TOPPADDING', (0, 0), (-1, -1), top),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10 if i == len(pieces) - 1 else 4),
        ])))
    return out


def section_block(ai, key, text):
    """A section's narrative box: marked as AI-generated when the model wove
    it, plain when it is code's own sentences."""
    woven = ((ai or {}).get('section_sources') or {}).get(key) == 'woven'
    return narrative_block(text, woven=woven, explanation=explanation(ai, key))


def overview_block(ai):
    """The overview: the fixed intro (code) unmarked, then the findings,
    marked when the model wove them."""
    ai = ai or {}
    woven = ai.get('overview_woven')
    if woven and isinstance(woven, str) and woven.strip():
        return narrative_block(ai.get('overview_intro') or '', explanation=woven)
    return narrative_block(ai.get('overview') or '')


def on_one_page(flowables, table=None):
    """A table and the narrative that reads it (Jay, 2026-12-07). Nothing is
    ever scaled down, and as little page is left blank as can be: the
    heading, intro, table, its source line and the narrative's first
    paragraph always share a page; the rest of the narrative follows on,
    onto the next page at full size when it must. Returns a list."""
    if table is None or table not in flowables:
        return [KeepTogether(flowables)]
    cut = flowables.index(table) + 2                     # the table and its source line
    rest = flowables[cut:]
    first = next((i for i, f in enumerate(rest) if isinstance(f, Table)), None)
    if first is None:
        return [KeepTogether(flowables)]
    return [KeepTogether(flowables[:cut] + rest[:first + 1])] + rest[first + 1:]


def image_at_width(buf, width):
    """A chart at the given width and its own shape: a fixed height squeezes
    it (Jay, 2026-12-07)."""
    if buf is None:
        return None
    from PIL import Image as PILImage
    buf.seek(0)
    w, h = PILImage.open(buf).size
    buf.seek(0)
    return Image(buf, width=width, height=width * h / w)
