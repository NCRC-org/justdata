"""The PowerPoint export's look (Jay, 2026-12-10): NCRC colors, Arial, the
type sizes set for older readers and the layout of a 10 x 5.625 in slide.

Every size here is a floor or a fixed value the read-back tests check.
"""

import os

# ---- slide ---------------------------------------------------------------------

SLIDE_W, SLIDE_H = 10.0, 5.625          # inches, the NCRC template size (16:9)
MARGIN = 0.4
FOOTER_H = 0.6
RULE_Y = SLIDE_H - FOOTER_H             # the cyan rule above the source line
# A slide with a disclosure line (race and ethnicity data) lifts its footer rule by this much, into
# the chart frame's empty bottom padding (the plot ends about 0.15 in above the frame's edge), so
# the chart is not resized or moved and the source line stays one line (Jay, 2026-12-12).
DISCLOSURE_LIFT = 0.17
DISCLOSURE_H = 0.45                     # two lines at SOURCE_PT
TITLE_Y, TITLE_H = 0.28, 0.55
SUBTITLE_Y, SUBTITLE_H = 0.86, 0.35
CHART_Y = 1.3
CHART_H = RULE_Y - 0.08 - CHART_Y       # about 3.65 in
CHART_W = SLIDE_W - 2 * MARGIN          # 9.2 in
LOGO_W = 1.3                            # the mark, bottom right of every slide
LOGO_ASPECT = 255 / 902                 # height / width of the mark files

# ---- type ----------------------------------------------------------------------

FONT = 'Arial'
TITLE_PT = 32
TITLE_FLOOR_PT = 28
COVER_TITLE_PT = 36
SUBTITLE_PT = 20
SUBTITLE_FLOOR_PT = 18
CHART_PT = 18                           # axis, category, data labels, legend
BODY_PT = 20                            # the Sources and methods bullets
SOURCE_PT = 14                          # the only slide text under 18 pt

# ---- length limits (characters) ------------------------------------------------

TITLE_MAX = 36
SUBTITLE_MAX = 65
SOURCE_MAX = 75
DISCLOSURE_MAX = 140                    # two lines at SOURCE_PT beside the mark

# ---- colors (hex, no #) --------------------------------------------------------

BLUE = '034EA0'          # the county or subject series
PURPLE = '552D87'
DKCYAN = '167AA8'        # Metro
MAGENTA = 'EB2F89'
GRAY = '818390'          # State; population reference
LTGRAY = 'C4C5CC'        # National, drawn with a dark outline
CYAN = '2FADE3'          # accent rule only, never text
BLACK = '000000'
INK = '24252A'
MUTED = '5F6069'
GRID = 'DFE0E3'
WHITE = 'FFFFFF'

# Category order for series that are not areas.
CATEGORICAL = (BLUE, PURPLE, DKCYAN, MAGENTA, GRAY)

# Areas in the comparison, in the order PowerPoint shows them top to bottom.
AREA_COLORS = {
    'County': (BLUE, None),
    'Metro': (DKCYAN, None),
    'State': (GRAY, None),
    'National': (LTGRAY, MUTED),
}

# ---- rules the slide lists share -----------------------------------------------

SMALL_BASE = 30          # a slide whose main base is under this is left out
TOP_ON_SLIDE = 8         # lenders or banks drawn; 9 and 10 go in the notes
TOP_IN_NOTES = 10
MAX_RACE_GROUPS = 5      # groups drawn; every group is in the notes
RACE_MIN_POP_SHARE = 1.0

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets')
MARK_BLACK = os.path.join(ASSETS, 'ncrc_mark_black.png')
MARK_REVERSE = os.path.join(ASSETS, 'ncrc_mark_reverse.png')
MARK_NAME = 'NCRC mark'


def _read(path: str) -> bytes:
    with open(path, 'rb') as f:
        return f.read()


# Read once at import; bytes are immutable, so concurrent builds share them
# safely and each build wraps them in its own stream.
MARK_BLACK_BYTES = _read(MARK_BLACK)
MARK_REVERSE_BYTES = _read(MARK_REVERSE)

PPTX_MIME = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
