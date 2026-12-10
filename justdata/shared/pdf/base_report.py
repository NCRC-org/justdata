# EXPORT STORE: finished PDF, Excel and PowerPoint files are stored and served
# again (shared/reporting/export_store.py). Raise export_store.EXPORT_REVISION
# whenever a change here alters what a downloaded file holds.
"""
Magazine-style PDF document template.

Provides MagazineDocTemplate with four page templates:
  cover       — full-width, no header/footer
  two_column  — two-column text flow with header/footer
  full_width  — single-frame full-width with header/footer
  landscape   — 11x8.5 single-frame with header/footer
"""

from justdata.shared.utils.report_time import analysis_date, et_date
from justdata.shared.contact import NCRC_CONTACT
import os
import re
from io import BytesIO
from datetime import datetime, timezone

from reportlab.lib.pagesizes import letter, landscape as landscape_size
from reportlab.lib.units import inch
from reportlab.lib.colors import white, Color
from reportlab.platypus import (
    BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer,
    NextPageTemplate, PageBreak, CondPageBreak,
    Table, TableStyle as TS, Image,
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.colors import HexColor

from justdata.shared.pdf.styles import (
    NAVY, DARK_NAVY, RULE_COLOR, SOURCE_COLOR, DARK_GRAY,
    COVER_TITLE, COVER_SUBTITLE, COVER_DATE, COVER_META, COVER_DISCLAIMER,
    BODY_FONT, BODY_FONT_BOLD, HEADLINE_FONT_BOLD,
)

# Logo paths
ASSETS_DIR = os.path.join(os.path.dirname(__file__), 'assets')
LOGO_WHITE_PATH = os.path.join(ASSETS_DIR, 'justdata_logo_white.png')
NCRC_LOGO_WHITE_PATH = os.path.join(ASSETS_DIR, 'ncrc_logo_white.png')

# ---------------------------------------------------------------------------
# Page geometry — letter portrait (per v2 spec Section 2)
# ---------------------------------------------------------------------------
PAGE_W, PAGE_H = letter  # 612 x 792 pt
MARGIN_LEFT = 0.65 * inch    # 46.8 pt
MARGIN_RIGHT = 0.65 * inch
MARGIN_TOP = 0.6 * inch      # 43.2 pt
MARGIN_BOTTOM = 0.6 * inch
HEADER_HEIGHT = 0.45 * inch  # 32.4 pt
FOOTER_HEIGHT = 0.35 * inch  # 25.2 pt
GUTTER = 0.25 * inch         # 18 pt

USABLE_WIDTH = PAGE_W - MARGIN_LEFT - MARGIN_RIGHT  # ~518.4 pt
CONTENT_W = USABLE_WIDTH  # alias for backward compat
CONTENT_HEIGHT = PAGE_H - MARGIN_TOP - MARGIN_BOTTOM - HEADER_HEIGHT - FOOTER_HEIGHT
COL_W = (USABLE_WIDTH - GUTTER) / 2.0  # ~250.2 pt

# Landscape geometry
L_PAGE_W, L_PAGE_H = landscape_size(letter)  # 792 x 612
L_CONTENT_W = L_PAGE_W - MARGIN_LEFT - MARGIN_RIGHT  # ~698.4 pt
L_USABLE_WIDTH = L_CONTENT_W  # alias


# ---------------------------------------------------------------------------
# Header / footer drawing (per v2 spec Section 4)
# ---------------------------------------------------------------------------
def _draw_header_footer(canvas, doc):
    """Draw running header and footer on non-cover pages."""
    canvas.saveState()

    page_w = canvas._pagesize[0]
    page_h = canvas._pagesize[1]
    m_left = MARGIN_LEFT
    m_right = MARGIN_RIGHT

    # --- Header ---
    header_text_y = page_h - MARGIN_TOP + 4
    header_rule_y = header_text_y - 6

    # Header text
    canvas.setFont(BODY_FONT, 8.5)
    canvas.setFillColor(DARK_GRAY)
    app_name = getattr(doc, 'app_name', 'LendSight')
    canvas.drawString(m_left, header_text_y, app_name)
    canvas.drawRightString(page_w - m_right, header_text_y, 'NCRC')

    # Header rule
    canvas.setStrokeColor(RULE_COLOR)
    canvas.setLineWidth(0.5)
    canvas.line(m_left, header_rule_y, page_w - m_right, header_rule_y)

    # --- Footer ---
    footer_rule_y = MARGIN_BOTTOM + FOOTER_HEIGHT - 12 + 14
    footer_text_y = MARGIN_BOTTOM + FOOTER_HEIGHT - 12

    # Footer rule
    canvas.line(m_left, footer_rule_y, page_w - m_right, footer_rule_y)

    # Footer text
    canvas.setFont(BODY_FONT, 8.5)
    canvas.setFillColor(DARK_GRAY)
    source = getattr(doc, 'footer_source', 'Source: HMDA, U.S. Census Bureau')
    canvas.drawString(m_left, footer_text_y, source)

    # Page number: doc.page - 1 so first content page shows "Page 1"
    page_num = doc.page - 1
    if page_num > 0:
        canvas.drawRightString(page_w - m_right, footer_text_y, f'Page {page_num}')

    canvas.restoreState()


def cover_label(doc) -> str:
    """The cover's "<App> Report" label. app_name may carry a subtitle
    after an em dash ("BizSight — Small Business Lending Analysis");
    the label uses the app name only."""
    app_name = getattr(doc, 'app_name', None) or 'LendSight'
    return f"{app_name.split(chr(0x2014))[0].strip()} Report"


# NCRC brand (Brand Guidelines V19b): black type, white page, cyan the one accent.
BRAND_CYAN = HexColor('#2FADE3')
BRAND_BLACK = HexColor('#000000')
BRAND_GRAY = HexColor('#5F6069')
NCRC_LOGO_COLOR_PATH = os.path.join(ASSETS_DIR, 'ncrc_logo_color.png')
JUSTDATA_LOGO_BLACK_PATH = os.path.join(ASSETS_DIR, 'justdata_logo_black.png')


def cover_years(value) -> str:
    """"2021 through 2025" from a list, a range string or "2021,2022,...". """
    years = sorted(set(re.findall(r"(?:19|20)\d{2}", str(value or ''))))
    if not years:
        return ''
    return years[0] if len(years) == 1 else f"{years[0]} through {years[-1]}"


def cover_place(value: str) -> str:
    """The Census Bureau's "Baltimore city" reads as "Baltimore City"."""
    return re.sub(r"\b city(?=,|$)", " City", str(value or ''))


def _draw_cover(canvas, doc):
    """The cover as a magazine cover (Jay, 2026-12-07): a white page with
    room to breathe, black type, cyan as the one accent, NCRC's own colors.
    The title sits in the upper third, left-aligned; nothing else competes."""
    from reportlab.lib.utils import simpleSplit
    canvas.saveState()
    left = MARGIN_LEFT + 0.15 * inch
    right = PAGE_W - MARGIN_RIGHT - 0.15 * inch
    width = right - left

    def logo(path, x, y, w, anchor_right=False):
        try:
            from PIL import Image as PILImage
            with PILImage.open(path) as im:
                ow, oh = im.size
            h = w * oh / ow
            canvas.drawImage(path, x - w if anchor_right else x, y, width=w, height=h, mask='auto')
        except Exception:
            pass

    # Masthead: a cyan bar the width of the text, the app's name above it.
    top = PAGE_H - 0.95 * inch
    canvas.setFillColor(BRAND_CYAN)
    canvas.rect(left, top, width, 6, fill=1, stroke=0)
    canvas.setFont('Helvetica-Bold', 10)
    canvas.setFillColor(BRAND_BLACK)
    label = cover_label(doc).upper()
    canvas.drawString(left, top + 14, ' '.join(label))           # tracked caps
    logo(NCRC_LOGO_COLOR_PATH, right, top + 12, 0.95 * inch, anchor_right=True)

    # Title: large, black, left-aligned.
    y = PAGE_H - 2.55 * inch
    title = ' '.join(getattr(doc, 'cover_title', 'Mortgage Lending Analysis').split())
    canvas.setFont(HEADLINE_FONT_BOLD, 40)
    for line in simpleSplit(title, HEADLINE_FONT_BOLD, 40, width):
        canvas.drawString(left, y, line)
        y -= 46

    # The place, a cyan rule, then the years and loan purpose in italic.
    subtitle = cover_place(getattr(doc, 'cover_subtitle', ''))
    if subtitle:
        y -= 8
        canvas.setFont(BODY_FONT, 24)
        canvas.setFillColor(BRAND_BLACK)
        for line in simpleSplit(subtitle, BODY_FONT, 24, width):
            canvas.drawString(left, y, line)
            y -= 30
    y -= 10
    canvas.setFillColor(BRAND_CYAN)
    canvas.rect(left, y, 54, 4, fill=1, stroke=0)
    y -= 26
    deck = [d for d in (cover_years(getattr(doc, 'cover_date_range', '')),
                        getattr(doc, 'cover_loan_purpose', '') and
                        f"{getattr(doc, 'cover_loan_purpose')} loans") if d]
    if deck:
        canvas.setFont('Georgia-Italic', 13)
        canvas.setFillColor(BRAND_GRAY)
        canvas.drawString(left, y, '  \u00b7  '.join(deck))

    # Foot: a hairline, JustData on the left, the date and site on the right.
    foot = 0.95 * inch
    canvas.setStrokeColor(BRAND_BLACK)
    canvas.setLineWidth(0.5)
    canvas.line(left, foot, right, foot)
    logo(JUSTDATA_LOGO_BLACK_PATH, left, foot - 30, 1.05 * inch)
    gen_date = getattr(doc, 'cover_generated', None) or et_date(datetime.now(timezone.utc))
    canvas.setFont(BODY_FONT, 8)
    canvas.setFillColor(BRAND_GRAY)
    canvas.drawRightString(right, foot - 16, f'Generated {gen_date}')
    canvas.drawRightString(right, foot - 28, 'justdata.org')
    canvas.restoreState()


# ---------------------------------------------------------------------------
# MagazineDocTemplate
# ---------------------------------------------------------------------------
class MagazineDocTemplate(BaseDocTemplate):
    """
    Multi-template document for magazine-style PDF reports.
    """

    def __init__(self, filename_or_buf, app_name='LendSight',
                 footer_source='Source: HMDA, U.S. Census Bureau', **kw):
        self.app_name = app_name
        self.footer_source = footer_source

        kw.setdefault('pagesize', letter)
        kw.setdefault('leftMargin', MARGIN_LEFT)
        kw.setdefault('rightMargin', MARGIN_RIGHT)
        kw.setdefault('topMargin', MARGIN_TOP)
        kw.setdefault('bottomMargin', MARGIN_BOTTOM)
        kw.setdefault('title', f'{app_name} Report')
        kw.setdefault('author', 'NCRC')

        super().__init__(filename_or_buf, **kw)
        self._build_templates()

    def _build_templates(self):
        """Create the four page templates."""
        # --- Cover (single full-width frame) ---
        cover_frame = Frame(
            MARGIN_LEFT, MARGIN_BOTTOM,
            USABLE_WIDTH, PAGE_H - MARGIN_TOP - MARGIN_BOTTOM,
            id='cover_frame',
            leftPadding=0, rightPadding=0,
            topPadding=0, bottomPadding=0,
        )
        cover_tpl = PageTemplate(
            id='cover',
            frames=[cover_frame],
            onPage=_draw_cover,
            pagesize=letter,
        )

        # --- Two-column ---
        # Frame starts below header, ends above footer
        frame_top = PAGE_H - MARGIN_TOP - HEADER_HEIGHT
        frame_bottom = MARGIN_BOTTOM + FOOTER_HEIGHT
        frame_h = frame_top - frame_bottom

        left_frame = Frame(
            MARGIN_LEFT, frame_bottom,
            COL_W, frame_h,
            id='left_col',
            leftPadding=0, rightPadding=4,
            topPadding=0, bottomPadding=0,
        )
        right_frame = Frame(
            MARGIN_LEFT + COL_W + GUTTER, frame_bottom,
            COL_W, frame_h,
            id='right_col',
            leftPadding=4, rightPadding=0,
            topPadding=0, bottomPadding=0,
        )
        two_col_tpl = PageTemplate(
            id='two_column',
            frames=[left_frame, right_frame],
            onPage=_draw_header_footer,
            pagesize=letter,
        )

        # --- Full-width ---
        full_frame = Frame(
            MARGIN_LEFT, frame_bottom,
            USABLE_WIDTH, frame_h,
            id='full_frame',
            leftPadding=0, rightPadding=0,
            topPadding=0, bottomPadding=0,
        )
        full_tpl = PageTemplate(
            id='full_width',
            frames=[full_frame],
            onPage=_draw_header_footer,
            pagesize=letter,
        )

        # --- Landscape ---
        l_frame_top = L_PAGE_H - MARGIN_TOP - HEADER_HEIGHT
        l_frame_bottom = MARGIN_BOTTOM + FOOTER_HEIGHT
        l_frame_h = l_frame_top - l_frame_bottom
        landscape_frame = Frame(
            MARGIN_LEFT, l_frame_bottom,
            L_CONTENT_W, l_frame_h,
            id='landscape_frame',
            leftPadding=0, rightPadding=0,
            topPadding=0, bottomPadding=0,
        )
        landscape_tpl = PageTemplate(
            id='landscape',
            frames=[landscape_frame],
            onPage=_draw_header_footer,
            pagesize=landscape_size(letter),
        )

        self.addPageTemplates([cover_tpl, two_col_tpl, full_tpl, landscape_tpl])


# ---------------------------------------------------------------------------
# Cover page flowables builder (per v2 spec Section 5)
# ---------------------------------------------------------------------------
def build_cover_page(title, subtitle='', date_range='', metadata=None):
    """
    Return a list of flowables for the cover page.
    """
    story = []

    # Push content down into the navy band area
    story.append(Spacer(1, 2.8 * inch))

    story.append(Paragraph(title, COVER_TITLE))
    if subtitle:
        story.append(Paragraph(subtitle, COVER_SUBTITLE))
    if date_range:
        story.append(Spacer(1, 8))
        story.append(Paragraph(date_range, COVER_DATE))

    if metadata:
        loan_purpose = metadata.get('loan_purpose', '')
        if isinstance(loan_purpose, list):
            loan_purpose = ', '.join(str(lp).replace('_', ' ').title() for lp in loan_purpose)
        if loan_purpose:
            story.append(Paragraph(f'Loan Purpose: {loan_purpose}', COVER_DATE))

    # White area below the navy band
    story.append(Spacer(1, 2.0 * inch))
    gen_date = analysis_date(metadata)
    story.append(Paragraph(f'Generated {gen_date}', COVER_META))
    story.append(Paragraph('NCRC JustData Platform — justdata.org', COVER_META))

    story.append(Spacer(1, 0.5 * inch))
    disclaimer = (
        "This report was generated by NCRC's JustData platform using publicly available "
        "Home Mortgage Disclosure Act (HMDA) data. AI-generated narrative analysis is produced "
        "by Anthropic's Claude. All quantitative data is derived directly from federal sources."
    )
    story.append(Paragraph(disclaimer, COVER_DISCLAIMER))

    # Push to next page after cover
    story.append(NextPageTemplate('full_width'))
    story.append(PageBreak())

    return story


# ---------------------------------------------------------------------------
# Team page flowables builder (shared across all JustData reports)
# ---------------------------------------------------------------------------
TEAM_PHOTO_PATH = os.path.join(ASSETS_DIR, 'team_photo.png')


def build_team_page():
    """
    Build the NCRC Research Team page with photo, bios, and member services callout.
    Returns a list of flowables for page 2 of any JustData PDF report.
    """
    _TEAM_HEADING = ParagraphStyle(
        'TeamHeading', fontName=HEADLINE_FONT_BOLD, fontSize=20,
        leading=24, textColor=NAVY, spaceBefore=6, spaceAfter=6,
    )
    _TEAM_BODY = ParagraphStyle(
        'TeamBody', fontName=BODY_FONT, fontSize=11, leading=14.5,
        textColor=HexColor('#333333'), alignment=TA_LEFT, spaceAfter=4,
    )
    _TEAM_BIO = ParagraphStyle(
        'TeamBio', fontName=BODY_FONT, fontSize=10.5, leading=14,
        textColor=HexColor('#333333'), alignment=TA_LEFT, spaceAfter=3,
    )
    _TEAM_H2 = ParagraphStyle(
        'TeamH2', fontName=HEADLINE_FONT_BOLD, fontSize=15, leading=19,
        textColor=NAVY, spaceBefore=8, spaceAfter=4,
    )
    _TEAM_CONTACT = ParagraphStyle(
        'TeamContact', fontName=BODY_FONT, fontSize=12, leading=16,
        textColor=HexColor('#333333'), spaceAfter=2,
    )

    elements = []
    elements.append(Paragraph('About the NCRC Research Team', _TEAM_HEADING))
    elements.append(Spacer(1, 6))

    body_paras = [
        "The NCRC Research Department produces original research and supports advocacy "
        "organizations with data analysis, visualization, report production, and mapping. "
        "Our work spans redlining, the racial wealth gap, public health, segregation, "
        "bank branches, mortgage and small business lending, gentrification, and displacement.",

        "We help nonprofits, advocates, and local leaders use data to drive change \u2014 "
        "understanding who is lending in your community, who is being left out, and how "
        "lending and access shape local outcomes.",

        "Our services include custom reports on banking and lending activity, data "
        "consultation, contract research at member pricing, and support for organizations "
        "working toward economic and racial equity.",

        "The Research Department is part of the National Community Reinvestment Coalition "
        "(NCRC), a coalition of more than 700 member organizations working for fair "
        "lending, community reinvestment, and economic justice. Learn more about NCRC at "
        '<link href="https://ncrc.org" color="#1a5fb4"><u>ncrc.org</u></link>.',
    ]

    bios = [
        "<b>Jason Richardson</b> \u2014 Senior Director of Research. Geographer. "
        "Leads development of the JustData data platform and directs the research "
        "team\u2019s analytical work on lending, community investment, and economic equity.",

        "<b>Jad Edlebi</b> \u2014 GIS Data Engineer. Urban Planner. "
        "Manages data infrastructure, production systems, geospatial analysis, "
        "and platform deployment.",
    ]

    # Build text content: paragraphs + bios
    text_content = []
    for para in body_paras:
        text_content.append(Paragraph(para, _TEAM_BODY))

    text_content.append(Spacer(1, 4))
    text_content.append(Paragraph('Research Team', _TEAM_H2))
    for bio in bios:
        text_content.append(Paragraph(bio, _TEAM_BIO))

    # Photo on right — text wraps beside it, then continues below
    photo_w = 3.6 * inch
    photo_img = None
    if os.path.exists(TEAM_PHOTO_PATH):
        try:
            from PIL import Image as PILImage
            pil_img = PILImage.open(TEAM_PHOTO_PATH)
            orig_w, orig_h = pil_img.size
            pil_img.close()
            aspect = orig_h / orig_w
            photo_h = photo_w * aspect
            photo_img = Image(TEAM_PHOTO_PATH, width=photo_w, height=photo_h)
        except Exception:
            try:
                photo_img = Image(TEAM_PHOTO_PATH, width=photo_w, height=photo_w)
            except Exception:
                pass

    if photo_img:
        from reportlab.platypus.flowables import ImageAndFlowables
        iaf = ImageAndFlowables(
            photo_img, text_content,
            imageLeftPadding=14, imageRightPadding=0,
            imageTopPadding=0, imageBottomPadding=14,
            imageSide='right',
        )
        elements.append(iaf)
    else:
        elements.extend(text_content)

    elements.append(Spacer(1, 6))

    # Member Services callout box (no street address, just email)
    callout_text = (
        "<b>NCRC Member Services</b> \u2014 NCRC members receive priority access to "
        "custom data analysis, research consultation, and JustData platform features. "
        f"Contact {NCRC_CONTACT['email']} for more information."
    )

    callout = Table(
        [[[Paragraph(callout_text, _TEAM_BODY)]]],
        colWidths=[USABLE_WIDTH],
        style=TS([
            ('BACKGROUND', (0, 0), (-1, -1), HexColor('#f0f4f8')),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ]),
    )
    elements.append(callout)

    return elements
