"""Slide specs the three apps share: a count by year, a share by year beside
its population share, the county beside the rest of its metro, its state and
the nation, market concentration (HHI) by year, and the top lenders or banks.

Each takes a Context (the place, years and series the subtitle names) and
the stored values, and returns a SlideSpec whose notes list every value it
draws. The app's slide list supplies the claims text and any definitions or
caveats of its own.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from justdata.shared.analysis.narrative.glossary import HHI_HIGH, HHI_MODERATE, hhi_band
from justdata.shared.reporting.area_comparison import AREAS
from justdata.shared.reporting.pptx import notes as N
from justdata.shared.reporting.pptx import theme as T
from justdata.shared.reporting.pptx.charts import COUNT_FORMAT, PCT_FORMAT, nice_axis
from justdata.shared.reporting.pptx.spec import Chart, Series, SlideSpec, join, money, num, pct, years_text


@dataclass
class Context:
    """What every slide of one report shares."""
    app: str                            # "LendSight"
    place: str                          # first mention: "Montgomery County, MD", "Washington, DC"
    place_text: str                     # later mentions: "Montgomery County, MD", "DC"
    years: List[int]
    series: str                         # "Home purchase loans", "Small business loans", "Bank branches"
    data_name: str                      # "HMDA", "CRA small business data", "FDIC Summary of Deposits"
    source_note: str                    # the full source sentence for every slide's notes
    subtitle_latest: str = ''
    subtitle_trend: str = ''
    dc: bool = False
    state: str = ''                     # state name, '' for DC or a multi-state report
    single: bool = True                 # one county: comparison slides are drawn
    unit_one: str = 'loan'
    unit_many: str = 'loans'
    caveats: List[str] = field(default_factory=list)   # added to every data slide

    @property
    def first(self) -> int:
        return min(self.years)

    @property
    def last(self) -> int:
        return max(self.years)

    def source(self, latest: bool = False) -> str:
        return f'Source: {self.data_name} {self.last if latest else years_text(self.years)}. Analysis: NCRC JustData.'


def _notes(ctx: Context, what, numbers, definitions=(), caveats=()):
    return [N.block(N.WHAT, what), N.block(N.NUMBERS, numbers), N.block(N.DEFINITIONS, definitions),
            N.block(N.CAVEATS, list(caveats) + list(ctx.caveats)), N.block(N.SOURCE, [ctx.source_note])]


def fmt(value, unit: str) -> str:
    return pct(value) if unit == 'pct' else num(value)


# ---- counts by year -------------------------------------------------------------

def by_year_columns(ctx: Context, key: str, title: str, values: Dict[int, Optional[float]], series_name: str,
                    what: List[str], unit: str = 'count', definitions=(), caveats=(), scale: float = 1.0,
                    number_format: str = COUNT_FORMAT, axis_unit: str = '') -> SlideSpec:
    """A column per year. scale divides the drawn values (dollars drawn in
    millions); the notes give the stored values."""
    ys = sorted(ctx.years)
    drawn = [None if values.get(y) is None else values[y] / scale for y in ys]
    top = max([v for v in drawn if v is not None] or [1])
    chart = Chart('column', [str(y) for y in ys], [Series(series_name, drawn, T.BLUE)], number_format,
                  axis_max=top * 1.15, legend=False, gap_width=70)
    lines = [f'{y}: {_value(ctx, values.get(y), unit)}.' for y in ys]
    alt = (f'{title}. Column chart of {series_name.lower()}{axis_unit} in {ctx.place_text}, '
           f'{years_text(ys)}.')
    return SlideSpec(key, title, ctx.subtitle_trend, ctx.source(), chart, alt,
                     _notes(ctx, what, lines, definitions, caveats))


def _value(ctx: Context, v, unit: str) -> str:
    if unit == 'money':
        return money(v)
    if unit == 'pct':
        return pct(v)
    return f'{num(v)} {ctx.unit_one if v == 1 else ctx.unit_many}'


# ---- a share by year beside its population share --------------------------------

def trend_with_reference(ctx: Context, key: str, title: str, values: Dict[int, Optional[float]],
                         reference: Optional[float], series_name: str, reference_name: str, what: List[str],
                         definitions=(), caveats=(), unit_noun: str = 'loans') -> SlideSpec:
    """A line of the county's share by year and a dashed line at the
    population share. Each point's label sits on the side away from the
    reference line; the reference line's name sits where the lines are
    furthest apart, on its own side."""
    ys = sorted(ctx.years)
    main = [values.get(y) for y in ys]
    series = [Series(series_name, main, T.BLUE)]
    if reference is not None:
        main_pos = ['above' if (v is None or v >= reference) else 'below' for v in main]
        gaps = [(abs(v - reference), i) for i, v in enumerate(main) if v is not None]
        far = max(gaps)[1] if gaps else len(ys) // 2
        series[0].label_positions = main_pos
        series.append(Series(f'Population share ({pct(reference)})', [reference] * len(ys), T.GRAY,
                             reference=True, labels=False, tag=(far, f'Population {pct(reference)}'),
                             tag_position='below' if main_pos[far] == 'above' else 'above'))
    top = max([v for v in main + [reference] if v is not None] or [1])
    axis_max, unit = nice_axis(min(top, 100 / 1.3), 1.3)
    chart = Chart('line', [str(y) for y in ys], series, PCT_FORMAT, axis_max=min(axis_max, 100),
                  major_unit=unit, value_axis=True)
    lines = [f'{y}: {pct(values.get(y))} of {unit_noun}.' for y in ys]
    if reference is not None:
        lines.append(f'{reference_name}: {pct(reference)}.')
    alt = (f'{title}. Line chart of the {series_name[0].lower() + series_name[1:]} share in {ctx.place_text}, '
           f'{years_text(ys)}' + (', with the population share as a dashed reference line.'
                                  if reference is not None else '.'))
    return SlideSpec(key, title, ctx.subtitle_trend, ctx.source(), chart, alt,
                     _notes(ctx, what, lines, definitions, caveats))


# ---- county, metro, state and national comparison ------------------------------

def area_names(ctx: Context, metro: Optional[Dict], present: Sequence[str]) -> List[Tuple[str, str]]:
    """(area key, legend name) in AREAS order, for the areas the rows have:
    County first, the metro as "Metro" or "Micro area", the state by name;
    DC has no State."""
    names = {'County': 'DC' if ctx.dc else 'County',
             'Metro': 'Micro area' if (metro or {}).get('kind') == 'micro' else 'Metro',
             'State': ctx.state or 'State', 'National': 'National'}
    out = []
    for a in AREAS:
        if a not in present or (a == 'State' and ctx.dc) or (a == 'Metro' and not metro):
            continue
        out.append((a, names[a]))
    return out


def comparison(ctx: Context, key: str, title: str, values: Dict[str, Dict[str, Optional[float]]],
               measures: List[Tuple[str, str]], metro: Optional[Dict], what: List[str], year: int,
               definitions=(), caveats=(), extra_numbers=(), unit: str = 'pct') -> SlideSpec:
    """Clustered horizontal bars: one cluster per measure, one bar per area,
    County at the top. values: {measure: {area: value}}; measures:
    [(measure key, category label)]."""
    present = {a for m, _ in measures for a, v in (values.get(m) or {}).items() if v is not None}
    areas = area_names(ctx, metro, present)
    series = []
    for a, name in areas:
        color, outline = T.AREA_COLORS[a]
        series.append(Series(name, [(values.get(m) or {}).get(a) for m, _ in measures], color, outline))
    top = max([v for s in series for v in s.values if v is not None] or [1])
    chart = Chart('bar', [label for _, label in measures], series, PCT_FORMAT if unit == 'pct' else COUNT_FORMAT,
                  axis_max=top * 1.15, gap_width=25)
    lines = []
    for m, label in measures:
        parts = [f'{name.lower() if a in ("County", "Metro", "National") and name != "DC" else name} '
                 f'{fmt((values.get(m) or {}).get(a), unit)}' for a, name in areas]
        lines.append(f'{label}: {join(parts)}.')
    lines.extend(extra_numbers)
    where = join([n for a, n in areas if a != 'County'])
    alt = (f'{title}. Bar chart comparing {ctx.place_text} with ' + where.replace('Metro', 'its metro area')
           .replace('Micro area', 'its micropolitan area').replace('National', 'the nation') +
           f' on {len(measures)} {year} measures.')
    return SlideSpec(key, title, ctx.subtitle_latest, ctx.source(latest=True), chart, alt,
                     _notes(ctx, what, lines, definitions, caveats))


# ---- market concentration ------------------------------------------------------

def hhi(ctx: Context, key: str, title: str, county: Dict[int, Optional[float]],
        state: Optional[Dict[int, Optional[float]]], what: List[str], market: str,
        definitions=(), caveats=()) -> SlideSpec:
    """HHI by year for the place and, when stored, its state. The 1,500 and
    2,500 lines are drawn only when they fit an axis that keeps the data
    readable (the highest value at least half the line); otherwise the notes
    say how far below them the values are."""
    ys = sorted(ctx.years)
    c_vals = [None if county.get(y) is None else round(county[y]) for y in ys]
    s_vals = [None if (state or {}).get(y) is None else round(state[y]) for y in ys] if state else None
    has_state = bool(s_vals and any(v is not None for v in s_vals))
    data = [v for v in c_vals + (s_vals or []) if v is not None]
    top = max(data or [1])
    lines_drawn = [t for t in (HHI_MODERATE, HHI_HIGH) if top >= t / 2]
    series = [Series(ctx.place, c_vals, T.BLUE)]
    if has_state:
        series.append(Series(ctx.state, s_vals, T.GRAY))
        above = [a is not None and b is not None and a >= b for a, b in zip(c_vals, s_vals)]
        series[0].label_positions = ['above' if up else 'below' for up in above]
        series[1].label_positions = ['below' if up else 'above' for up in above]
    for t in lines_drawn:
        series.append(Series(f'{t:,} threshold', [t] * len(ys), T.MUTED, reference=True, labels=False,
                             tag=(len(ys) - 1, f'{t:,}'), tag_position='above', in_legend=False))
    axis_max, unit = nice_axis(max([top] + lines_drawn), 1.2)
    chart = Chart('line', [str(y) for y in ys], series, COUNT_FORMAT, axis_max=axis_max,
                  major_unit=unit, value_axis=True)
    numbers = [f'{y}: {ctx.place_text} {num(c)}' + (f', {ctx.state} {num(s)}' if has_state else '') + '.'
               for y, c, s in zip(ys, c_vals, s_vals or [None] * len(ys))]
    scale = []
    missing = [t for t in (HHI_MODERATE, HHI_HIGH) if t not in lines_drawn]
    if missing:
        scale.append(f'The highest value is {num(top)}, {hhi_band(top)}. The chart leaves out the '
                     f'{join([f"{t:,}" for t in missing])} threshold line{"s" if len(missing) > 1 else ""} '
                     f'so the lines stay readable; drawn to that scale they would sit flat near the bottom.')
    alt = (f'{title}. Line chart of the Herfindahl-Hirschman Index for {market} in {ctx.place_text}'
           + (f' and {ctx.state}' if has_state else '') + f', {years_text(ys)}.'
           + (f' Dashed lines mark {join([f"{t:,}" for t in lines_drawn])}.' if lines_drawn else ''))
    return SlideSpec(key, title, ctx.subtitle_trend, ctx.source(), chart, alt,
                     _notes(ctx, list(what) + scale, numbers,
                            [N.HHI_DEFINITION, N.HHI_BANDS] + list(definitions), caveats))


# ---- top lenders or banks ------------------------------------------------------

_SUFFIXES = (', National Association', ' National Association', ', N.A.', ' N.A.', ' Trust Company',
             ', Inc.', ' Inc.', ', LLC', ' LLC', ' Corporation')
NAME_MAX = 30


def short_name(name: str) -> str:
    """A name that fits the category axis: corporate suffixes off, then cut
    at a word boundary. The notes give every full name."""
    out = str(name or '').strip()
    for s in _SUFFIXES:
        if out.endswith(s) and len(out) > NAME_MAX:
            out = out[:-len(s)].strip()
    if len(out) > NAME_MAX:
        cut = out[:NAME_MAX].rsplit(' ', 1)[0]
        out = cut.rstrip(',&- ') or out[:NAME_MAX]
    return out


def top_bars(ctx: Context, key: str, title: str, ranked: List[Tuple[str, float, str]], series_name: str,
             what: List[str], noun: str, definitions=(), caveats=(), unit: str = 'count') -> SlideSpec:
    """The top TOP_ON_SLIDE as bars, ranked; ranked holds (name, value, the
    rest of the notes line). The notes list the top TOP_IN_NOTES."""
    drawn = ranked[:T.TOP_ON_SLIDE]
    shorts = [short_name(n) for n, _, _ in drawn]
    chart = Chart('bar', shorts, [Series(series_name, [v for _, v, _ in drawn], T.BLUE)],
                  PCT_FORMAT if unit == 'pct' else COUNT_FORMAT,
                  axis_max=max([v for _, v, _ in drawn] or [1]) * 1.15, legend=False)
    lines = [f'{i}. {n}: {fmt(v, unit)}{" " + ctx.unit_many if unit == "count" else ""}{extra}.'
             for i, (n, v, extra) in enumerate(ranked[:T.TOP_IN_NOTES], 1)]
    shortened = [f'{n} is shortened to {s} on the slide.' for (n, _, _), s in zip(drawn, shorts) if n != s]
    more = ''
    if len(ranked) > T.TOP_ON_SLIDE:
        more = (f'The chart shows the top {len(drawn)} {noun}. '
                f'{"The next ones appear" if len(ranked[:T.TOP_IN_NOTES]) - len(drawn) > 1 else "The next one appears"}'
                ' only below.')
    alt = (f'{title}. Bar chart of the {len(drawn)} {noun} with the most {series_name.lower()} in '
           f'{ctx.place_text} in {ctx.last}.')
    return SlideSpec(key, title, ctx.subtitle_latest, ctx.source(latest=True), chart, alt,
                     _notes(ctx, list(what) + ([more] if more else []), lines,
                            list(definitions) + shortened, caveats))
