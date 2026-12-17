"""Facts, claims and code-written text for the county comparison table,
shared by BizSight, LendSight and BranchSight (Jay, 2026-12-10).

The table sets the county beside the rest of its metro area, its state and the
nation (shared/reporting/area_comparison.py). Code computes every figure and
every comparison word here; the model only chooses among the claims and words
them, as in the other sections, and the same checks apply.

Fact ids: compare.<area>.<slug of the row label>, area one of county, metro,
state, national. DC has no state figures (it is its own state). A county row
resting on fewer than 30 loans or branches (the n passed in) makes no claim.
"""

from typing import Callable, Dict, List, Optional, Sequence, Tuple

from justdata.shared.analysis.narrative.claims import Claim, compare_word, join
from justdata.shared.analysis.narrative.facts import Fact, FactSet, parse_number, slug
from justdata.shared.reporting.area_comparison import AREAS, metro_phrase

# (row label, base, what the share did): "In 2025, 9.0% of loans in DC were in
# low-income census tracts, ..." -> label, "loans", "were in low-income census tracts"
Spec = Tuple[str, str, str]


def add_area_facts(fs: FactSet, rows: Sequence[Dict], year: int, display: Callable[[str, float], str],
                   unit_of: Callable[[str], str], dc: bool = False, county_n: Optional[Callable[[str], Optional[int]]] = None,
                   metro: Optional[Dict] = None, state_name: str = '', metric_key: str = 'Metric') -> None:
    """One fact per area cell of the comparison table. county_n(label) gives
    the loans or branches a county share rests on, for the small-sample rule."""
    if metro:
        fs.add_name(metro.get('name'))
    if state_name and not dc:
        fs.add_name(state_name)
    for row in rows:
        label = str(row.get(metric_key, ''))
        for col, raw in row.items():
            area = str(col).split(' (')[0]
            if area not in AREAS or (dc and area == 'State'):
                continue
            v = parse_number(raw)
            if v is None:
                continue
            fs.add(Fact(f'compare.{area.lower()}.{slug(label)}', f'{label}, {area.lower()}, {year}', v,
                        display(label, v), unit_of(label), (year,),
                        n=(county_n(label) if county_n else None) if area == 'County' else None))


def _others(fs: FactSet, key: str, metro: Optional[Dict], state_name: str) -> List[Tuple[Fact, str]]:
    """The wider areas present for a row, nearest first, with how a sentence
    names each."""
    out = []
    for area, phrase in (('metro', f"in {metro_phrase(metro)}" if metro else ''),
                         ('state', f"in {state_name}" if state_name else 'in the state'),
                         ('national', 'nationally')):
        f = fs.get(f'compare.{area}.{key}')
        if f is not None and (area != 'metro' or metro):
            out.append((f, phrase))
    return out


def total_claim(fs: FactSet, label: str, sentence_start: str, metro: Optional[Dict], state_name: str,
                claim_id: str = 'compare.total') -> List[Claim]:
    """The county's total beside the wider areas'. sentence_start holds the
    county figure, e.g. "Lenders reported 19,312 small business loans in DC in
    2025"."""
    key = slug(label)
    c = fs.get(f'compare.county.{key}')
    others = _others(fs, key, metro, state_name)
    if c is None or not others:
        return []
    rest = join([f"{f.display} {p.replace('nationally', 'nationwide')}" for f, p in others])
    return [Claim(claim_id, (f"{sentence_start.format(county=c.display)}, against {rest}.",), priority=3)]


def share_claims(fs: FactSet, specs: Sequence[Spec], place: str, metro: Optional[Dict], state_name: str,
                 year: int, prefix: str = 'compare') -> List[Claim]:
    """One claim per share row: the county share and how it stands against
    each wider area. Largest gaps first; a gap of 3 points or more may lead."""
    out = []
    for label, base, what in specs:
        key = slug(label)
        c = fs.get(f'compare.county.{key}')
        others = _others(fs, key, metro, state_name)
        if c is None or c.small or not others:
            continue
        parts = [f"{compare_word(c.value, f.value)} the {f.display} share {p}" for f, p in others]
        gap = max(abs(float(c.value) - float(f.value)) for f, _ in others)
        out.append(Claim(f'{prefix}.{key}', (
            f"In {year}, {c.display} of {base} in {place} {what}, {join(parts)}.",
            f"Of {base} in {place} in {year}, {c.display} {what}, {join(parts)}.",
        ), priority=gap, lead=gap >= 3))
    return out


def share_text(fs: FactSet, specs: Sequence[Spec], place: str, metro: Optional[Dict], state_name: str,
               year: int, small_note: Callable[[str], str]) -> List[str]:
    """Code-written sentences for the same rows, used when no narrative passes
    its checks. small_note(what) words the small-sample sentence."""
    blocks = []
    for label, base, what in specs:
        key = slug(label)
        c = fs.get(f'compare.county.{key}')
        if c is None:
            continue
        if c.small:
            blocks.append(small_note(f"the county comparison in {year}"))
            continue
        others = [f"{f.display} {p}" for f, p in _others(fs, key, metro, state_name)]
        text = f"In {year}, {c.display} of {base} in {place} {what}"
        blocks.append(text + (f", compared with {join(others)}." if others else "."))
    return blocks
