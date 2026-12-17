"""What a deck holds, as plain data: the slide lists (apps/<app>/pptx_slides.py)
build these and deck.py draws them. Specs are checked here, before anything
is drawn: titles, subtitles and source lines keep to the lengths set for
older readers (Jay, 2026-12-10).
"""

import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

from justdata.shared.reporting.pptx import theme as T

Notes = List[Tuple[str, List[str]]]


class SpecError(ValueError):
    """A slide spec breaks a size or length rule."""


@dataclass
class Series:
    name: str
    values: List[Optional[float]]
    color: str = T.BLUE
    outline: Optional[str] = None
    reference: bool = False             # a dashed population or threshold line, no markers
    labels: bool = True                 # data labels on the points
    # Per point "above" or "below" (line charts) to keep labels apart; None
    # leaves the chart's default.
    label_positions: Optional[List[Optional[str]]] = None
    # One custom label on a reference line: (point index, text).
    tag: Optional[Tuple[int, str]] = None
    tag_position: str = 'below'
    in_legend: bool = True


@dataclass
class Chart:
    kind: str                           # 'bar' (horizontal), 'column' or 'line'
    categories: List[str]
    series: List[Series]
    number_format: str = '#,##0'        # data labels and the value axis
    axis_max: Optional[float] = None
    axis_min: float = 0.0
    major_unit: Optional[float] = None
    value_axis: bool = False            # shown with gridlines (line charts)
    legend: bool = True
    gap_width: int = 45

    def validate(self, where: str) -> None:
        if self.kind not in ('bar', 'column', 'line'):
            raise SpecError(f'{where}: unknown chart kind {self.kind!r}')
        if not self.categories or not self.series:
            raise SpecError(f'{where}: a chart needs categories and series')
        for s in self.series:
            if len(s.values) != len(self.categories):
                raise SpecError(f'{where}: series {s.name!r} has {len(s.values)} values for '
                                f'{len(self.categories)} categories')


@dataclass
class SlideSpec:
    key: str                            # stable id, e.g. "race", "hhi"
    title: str
    subtitle: str
    source: str
    chart: Chart
    alt: str                            # alt text for the chart
    notes: Notes = field(default_factory=list)
    # A sentence printed in the footer under the Source line (the race and ethnicity
    # data disclosure); two lines at most.
    disclosure: str = ''

    def validate(self) -> None:
        where = f'slide {self.key!r}'
        if len(self.disclosure) > T.DISCLOSURE_MAX:
            raise SpecError(f'{where}: disclosure is over {T.DISCLOSURE_MAX} characters')
        if not self.title or len(self.title) > T.TITLE_MAX:
            raise SpecError(f'{where}: title {self.title!r} is over {T.TITLE_MAX} characters')
        if not self.subtitle or len(self.subtitle) > T.SUBTITLE_MAX:
            raise SpecError(f'{where}: subtitle {self.subtitle!r} is over {T.SUBTITLE_MAX} characters')
        if not self.source or len(self.source) > T.SOURCE_MAX:
            raise SpecError(f'{where}: source {self.source!r} is over {T.SOURCE_MAX} characters')
        if not self.alt:
            raise SpecError(f'{where}: no alt text')
        self.chart.validate(where)


@dataclass
class DeckSpec:
    app_name: str                       # "LendSight"
    cover_title: str                    # "Home lending in Montgomery County, MD"
    cover_subtitle: str                 # "2021 to 2025 | Home purchase loans"
    date_text: str                      # the report's own date, so two builds match
    cover_notes: Notes
    slides: List[SlideSpec]
    methods_bullets: List[str]
    methods_notes: Notes
    left_out: List[Tuple[str, str]] = field(default_factory=list)   # (slide, why)

    def validate(self) -> None:
        for s in self.slides:
            s.validate()
        keys = [s.key for s in self.slides]
        if len(keys) != len(set(keys)):
            raise SpecError(f'duplicate slide keys: {keys}')


# ---- wording and number helpers shared by the slide lists ----------------------

def pct(v, digits: int = 1) -> str:
    """A stored percentage for slides and notes. Values under 1 keep two
    decimals so 0.06% does not read as 0.1%."""
    if v is None:
        return 'no data'
    v = float(v)
    return f'{v:.2f}%' if 0 < abs(v) < 1 else f'{v:.{digits}f}%'


def num(v) -> str:
    if v is None:
        return 'no data'
    return f'{int(round(float(v))):,}'


def money(v) -> str:
    """Dollars in plain words: $804.6 million, $1.2 billion, $63,000."""
    if v is None:
        return 'no data'
    v = float(v)
    if abs(v) >= 1e9:
        return f'${v / 1e9:,.1f} billion'
    if abs(v) >= 1e6:
        return f'${v / 1e6:,.1f} million'
    return f'${v:,.0f}'


def join(items: Iterable[str]) -> str:
    """NCRC style: no Oxford comma."""
    items = [i for i in items if i]
    if len(items) <= 1:
        return ''.join(items)
    return ', '.join(items[:-1]) + ' and ' + items[-1]


def years_text(years: Sequence[int]) -> str:
    ys = sorted({int(y) for y in years or []})
    if not ys:
        return ''
    return str(ys[0]) if len(ys) == 1 else f'{ys[0]} to {ys[-1]}'


def parse(v) -> Optional[float]:
    """A stored cell as a number: 8016, "8,016", "46.3%", "-0.9pp"; None for
    blanks, dashes and anything else."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if v != v else float(v)
    m = re.search(r'-?\d[\d,]*(?:\.\d+)?', str(v).replace('−', '-'))
    if not m:
        return None
    try:
        return float(m.group(0).replace(',', ''))
    except ValueError:
        return None


def subtitle(place: str, years: Sequence[int], series: str = '', short_place: str = '') -> Tuple[str, bool]:
    """The subtitle and whether it had to leave something for the notes.

    Tries "place | years | series"; then the short place (e.g. "3 counties in
    MS"); then without the series. The bool is True when the series or the
    full place moved to the notes."""
    yt = years_text(years)
    candidates = []
    for p in (place, short_place):
        if p:
            candidates.append(((' | '.join(x for x in (p, yt, series) if x)), p != place))
    for p in (place, short_place):
        if p:
            candidates.append((' | '.join(x for x in (p, yt) if x), True))
    for text, moved in candidates:
        if len(text) <= T.SUBTITLE_MAX:
            return text, moved
    text = short_place or place
    return text[:T.SUBTITLE_MAX], True


def mid(place: str) -> str:
    """A place in mid-sentence, AP style: a comma after a state
    ("Montgomery County, MD, had"); "DC" and a name with no state unchanged."""
    return f'{place},' if ',' in place else place
