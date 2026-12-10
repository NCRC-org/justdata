"""Section 3's narrative facts and claims (Jay, 2026-12-10), from the
comparison facts and claims the three Sight apps share
(shared/analysis/narrative/area_compare.py). Code writes every sentence; the
woven narrative chooses among them, as in the other sections. A county share
resting on fewer than 30 loans makes no claim.
"""

from typing import Any, Dict, List

from justdata.shared.analysis.narrative.area_compare import add_area_facts, share_claims, total_claim
from justdata.shared.analysis.narrative.claims import Claim, ClaimSection
from justdata.shared.analysis.narrative.facts import FactSet, fmt_pct
from justdata.apps.lendsight.comparison import RACE_BASE, SHARE_ROWS, TOTAL

KEY = 'comparison_discussion'
RACE_WHO = {'Hispanic': 'Hispanic borrowers', 'Black': 'Black borrowers', 'Asian': 'Asian borrowers',
            'White': 'White borrowers', 'Native American': 'Native American borrowers',
            'Hawaiian/Pacific Islander': 'Hawaiian and Pacific Islander borrowers',
            'Multi-Racial': 'multiracial borrowers'}


def specs() -> List[tuple]:
    """(row label, base, what the share did) for each share row."""
    out = []
    for label, _, _ in SHARE_ROWS:
        if label.endswith(RACE_BASE):
            group = label[:-len(RACE_BASE)].strip()
            out.append((label, 'loans with race or ethnicity data', f'went to {RACE_WHO[group]}'))
        elif label.startswith('Low to Moderate Income Borrowers'):
            out.append((label, 'loans with reported income', 'went to low- and moderate-income borrowers'))
        elif label.startswith('Low to Moderate Income Census Tracts'):
            out.append((label, 'loans', 'were in low- and moderate-income census tracts'))
        else:
            out.append((label, 'loans', 'were in majority-minority census tracts'))
    return out


def _rows(value) -> List[Dict[str, Any]]:
    if hasattr(value, 'to_dict'):
        return value.to_dict('records') if not value.empty else []
    return list(value or [])


def _display(label: str, v: float) -> str:
    return fmt_pct(v) if '%' in label else f"{int(round(v)):,}"


def state_name(county: str) -> str:
    """The state in a stored "County, State" name."""
    return county.rsplit(',', 1)[1].strip() if ',' in str(county) else ''


def add_comparison_facts(fs: FactSet, report_data: Dict[str, Any], county: str) -> None:
    """The comparison table's facts (compare.<area>.<row>), with the metro,
    DC and state kept on the fact set for the claims and the overview."""
    info = report_data.get('comparison_info') or {}
    rows = _rows(report_data.get('comparison'))
    if not rows or not info:
        return
    dc = bool(info.get('dc'))
    fs.reference['comparison'] = True
    fs.reference['metro'] = info.get('metro')
    fs.reference['dc'] = dc
    fs.reference['state_name'] = '' if dc else state_name(county)
    n = info.get('county_n') or {}
    add_area_facts(fs, rows, int(info.get('year') or fs.last_year), _display,
                   lambda label: 'pct' if '%' in label else 'count', dc=dc,
                   county_n=lambda label: n.get(label), metro=info.get('metro'),
                   state_name=fs.reference['state_name'])


def comparison_claims(fs: FactSet) -> List[Claim]:
    """The county's total beside the wider areas', then one claim per share
    row, largest gaps first. No claim for a share on fewer than 30 loans."""
    if not fs.reference.get('comparison'):
        return []
    metro, state = fs.reference.get('metro'), fs.reference.get('state_name') or ''
    last = fs.last_year
    # AP: a comma closes "County, State," mid-sentence.
    place = fs.place + ("," if "," in fs.place else "")
    total = total_claim(fs, TOTAL, f"Lenders made {{county}} home loans in {place} in {last}", metro, state)
    # A race group under 1% of the county's population is not named (Jay, 2026-12-10).
    from justdata.apps.lendsight.analysis import narrated_race
    from justdata.shared.analysis.narrative.facts import slug
    keep = [s for s in specs() if not s[0].endswith(RACE_BASE)
            or narrated_race(fs, slug(s[0][:-len(RACE_BASE)].strip()))]
    return total + share_claims(fs, keep, place, metro, state, last)


def comparison_section(fs: FactSet) -> List[ClaimSection]:
    """The ClaimSection for Section 3, or none when the report has no comparison."""
    if not fs.reference.get('comparison'):
        return []
    from justdata.apps.lendsight.comparison import comparison_wording
    words = comparison_wording(bool(fs.reference.get('dc')), fs.reference.get('metro'))
    heading = f"Table: home loans, {'DC' if fs.reference.get('dc') else 'county'} beside {words['areas']}"
    return [ClaimSection(KEY, heading, comparison_claims(fs), default=4, max_claims=5)]


def compared_areas(fs: FactSet) -> str:
    """What the overview says the report compares the county with, or ''."""
    if not fs.reference.get('comparison'):
        return ''
    from justdata.apps.lendsight.comparison import comparison_wording
    dc = bool(fs.reference.get('dc'))
    return (f"It compares {'DC' if dc else 'the county'} with "
            f"{comparison_wording(dc, fs.reference.get('metro'))['areas']}.")


def about(fs: FactSet) -> str:
    """What the table sets side by side, for the woven narrative."""
    from justdata.apps.lendsight.comparison import comparison_wording
    dc = bool(fs.reference.get('dc'))
    areas = comparison_wording(dc, fs.reference.get('metro'))['areas']
    return (f"The table sets {'DC' if dc else 'the county'}'s home loans in the latest year beside those in "
            f"{areas}: the number of loans and the shares that went to each racial and ethnic group, to low- and "
            "moderate-income borrowers and to low- and moderate-income and majority-minority census tracts.")
FOCUS = ("How to read the county beside its wider areas: a county's own people and neighborhoods shape its "
         "shares, so a share above or below the metro area, state or nation describes the county; it does not "
         "grade it.")
