"""The report's place as slides name it: "Montgomery County, MD" and
"Washington, DC" in subtitles and on first mention, "DC" after
(geo_data.place_label and place_in_text). A report of several counties is
named in full when that fits the subtitle, else "3 counties in MS", with the
list in the notes.
"""

from dataclasses import dataclass
from typing import Any, List

from justdata.shared.utils.geo_data import is_dc, place_in_text, place_label, place_with_state_abbr, state_abbr


@dataclass
class Place:
    names: List[str]                    # stored "County, State" names
    label: str                          # subtitle and first mention
    text: str                           # later mentions
    short: str                          # "3 counties in MS" ('' for one county)
    state: str                          # state name, '' for DC or several states
    dc: bool
    connecticut: bool

    @property
    def single(self) -> bool:
        return len(self.names) == 1

    def listing(self) -> str:
        from justdata.shared.reporting.pptx.spec import join
        return join([place_label(n) for n in self.names])


def county_names(counties: Any) -> List[str]:
    """Stored county entries as "County, State" strings: plain strings
    (LendSight, BranchSight) or dicts with a name (BizSight)."""
    if isinstance(counties, dict):
        counties = list(counties.values())
    if isinstance(counties, str):
        counties = [counties]
    out = []
    for c in counties or []:
        name = c.get('name') or c.get('county_name') if isinstance(c, dict) else c
        if name:
            out.append(str(name).strip())
    return out


def _state(name: str) -> str:
    return name.rpartition(',')[2].strip() if ',' in name else ''


def _noun(names: List[str], n: int) -> str:
    if all(x.split(',')[0].endswith('Planning Region') for x in names):
        return 'planning regions'
    if all(x.split(',')[0].endswith('Parish') for x in names):
        return 'parishes'
    return 'counties'


def describe(counties: Any) -> Place:
    names = county_names(counties)
    dc = len(names) == 1 and is_dc(names[0])
    states = sorted({_state(n) for n in names if _state(n)})
    connecticut = any(s == 'Connecticut' for s in states)
    if len(names) == 1:
        label = place_with_state_abbr(names[0])
        return Place(names, label, place_in_text(label) if dc else label, '', '' if dc else (states or [''])[0],
                     dc, connecticut)
    from justdata.shared.reporting.pptx.spec import join
    label = join([place_with_state_abbr(n) for n in names]) or 'the selected counties'
    abbrs = [state_abbr(s) for s in states]
    short = f'{len(names)} {_noun(names, len(names))}' + (f' in {join(abbrs)}' if abbrs else '')
    text = label if len(label) <= 60 else short
    return Place(names, label, text, short, states[0] if len(states) == 1 else '', False, connecticut)
