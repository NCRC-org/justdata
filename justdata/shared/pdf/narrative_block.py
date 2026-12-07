"""The narrative box under a report table, shared by LendSight, BizSight and
BranchSight (2026-12-07).

A box holds code's sentences and, when the model's paragraph passed every
check, a "What this means" paragraph under them. It is a stack of pieces,
one per paragraph, so a long box carries on to the next page between
paragraphs at full size instead of jumping whole or shrinking (Jay,
2026-12-07: never scale text or tables to fit a page; keep white space low).
The AI tag rides with the first paragraph, the "What this means" label with
the paragraph it heads and the closing note with the last paragraph, so
none is ever left alone on a page.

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

AI_TAG_TEXT = 'AI-selected narrative — Anthropic Claude'
SELECTED_CAPTION = 'Sentences above are written by NCRC’s code from its data. AI selected and arranged them.'
# The caption when a section carries the model's "What this means" paragraph.
EXPLAIN_CAPTION = ('The sentences above “What this means” are written by NCRC’s code from its data, '
                   'and AI selected and arranged them. AI wrote “What this means” from those sentences, and '
                   'NCRC’s code checked it: it holds no figures of its own, and every statement about which '
                   'way the data point was filled in by code.')


def explanation(ai, key):
    """The model's checked "What this means" paragraph for a section, or ''."""
    return ((ai or {}).get('section_explanations') or {}).get(key) or ''


def narrative_block(narrative_text, ai=False, explanation='', width=None):
    """The gray narrative box as a list of pieces (Tables), one per paragraph.
    ai=True labels code's sentences as selected by AI; explanation adds the
    "What this means" paragraph."""
    if not narrative_text or not isinstance(narrative_text, str) or not narrative_text.strip():
        return []
    explained = bool(explanation and isinstance(explanation, str) and explanation.strip())
    pieces = [[p] for p in ai_narrative_to_flowables(narrative_text, style=INLINE_NARRATIVE)]
    if not pieces:
        return []
    more = []
    if ai or explained:
        pieces[0].insert(0, Paragraph(AI_TAG_TEXT, AI_TAG))
    if explained:
        # The model's plain-words paragraph, which code checked (2026-12-06).
        more = [[p] for p in ai_narrative_to_flowables(explanation, style=INLINE_NARRATIVE)]
        if more:
            more[0].insert(0, Paragraph('WHAT THIS MEANS', EXPLAIN_LABEL))
            pieces.extend(more)
    if ai or explained:
        pieces[-1].append(Paragraph(EXPLAIN_CAPTION if explained and more else SELECTED_CAPTION, AI_DISCLAIMER))

    label_at = len(pieces) - len(more) if more else -1
    out = []
    for i, cell in enumerate(pieces):
        top = 10 if i == 0 else 8 if i == label_at else 0   # the label's space above it
        out.append(Table([[cell]], colWidths=[(width or USABLE_WIDTH) - 8], style=TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), HexColor('#F0F0F0')),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('TOPPADDING', (0, 0), (-1, -1), top),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10 if i == len(pieces) - 1 else 4),
        ])))
    return out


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
