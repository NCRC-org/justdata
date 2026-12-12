#!/usr/bin/env python3
"""
BranchSight report narrative (Jay, 2026-12-04).

Code writes the Key Findings and every section narrative from fixed
templates, using facts read from the tables the page shows: the yearly
branch summary (Table 1, whose LMI-only, MMCT-only and both categories do not
overlap), the county comparison (Section 2, comparison.py), the bank table
(Table 2, Section 3) and HHI by year (Section 4).

HHI: the report states the DOJ/FTC band and whether the index rose or fell,
never the index value, so the facts carry no HHI figure and a narrative that
quotes one fails validation.

The model writes one overview paragraph (two at most) from a short fact
list, through justdata.shared.analysis.narrative.generate: validated,
retried once, then replaced by the template overview if it still fails.
"""

from justdata.shared.utils.geo_data import place_in_text
import re
from typing import Any, Dict, List, Optional

import pandas as pd

from justdata.shared.analysis.ai_provider import AIAnalyzer, NCRC_STYLE_GUIDE
from justdata.shared.analysis.narrative import templates as T
from justdata.shared.analysis.narrative.area_compare import (
    add_area_facts, share_claims as area_share_claims, total_claim as area_total_claim)
from justdata.shared.analysis.narrative.facts import (
    Fact, FactSet, fmt_int, fmt_pct, hhi_facts, parse_number, rank_facts, series_direction, slug)
from justdata.shared.reporting.area_comparison import comparison_wording
from justdata.apps.branchsight.comparison import BOTH, LMI_WHITE, MMCT_MUI, TOTAL as COMPARE_TOTAL, county_branches
from justdata.shared.analysis.narrative.claims import (
    CLAIMS_MAX_TOKENS, TRACT_BOUNDARY_YEAR, Claim, ClaimSection, Composed, ap, compose, crosses_tract_boundary,
    hhi_claims, plural, rank_claims, sources)
from justdata.shared.analysis.narrative.explain import (
    EXPLAIN_MAX_TOKENS, Direction, Domain, ExplainItem, explain)
from justdata.shared.analysis.narrative.glossary import hhi_band
from justdata.shared.analysis.narrative.weave import (
    OVERVIEW_ANGLE, VERIFY_EFFORT, VERIFY_MAX_TOKENS, VERIFY_MODEL, WEAVE_EFFORT, WEAVE_LAST_EFFORT, WEAVE_MAX_TOKENS, WEAVE_MODEL, WeaveSection,
    hhi_definitions, overview_fields, statements_section, weave, weave_into)

REPORT = "bank branch report (FDIC Summary of Deposits)"
TERMS = ("SOD", "FDIC", "LMI", "LMI tract", "MMCT", "HHI", "DOJ", "FTC")

CATEGORIES = (('Total Branches', 'total', 'bank branches'),
              ('LMI Only Branches', 'lmi_only', 'branches in LMI tracts that are not majority-minority'),
              ('MMCT Only Branches', 'mmct_only', 'branches in majority-minority tracts that are not LMI'),
              ('Both LMICT/MMCT Branches', 'both', 'branches in tracts that are both LMI and majority-minority'))


class BranchSightAnalyzer(AIAnalyzer):
    """BranchSight's one model call: choosing and ordering the report's claims."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('style_guide', NCRC_STYLE_GUIDE)
        kwargs.setdefault('app_name', 'branchsight')
        super().__init__(*args, **kwargs)

    def compose(self, sections: List[ClaimSection], place: str) -> Dict[str, Composed]:
        return compose(sections, lambda prompt: self._call_ai(prompt, max_tokens=CLAIMS_MAX_TOKENS),
                       REPORT, place, app='branchsight')

    def weave(self, sections: List[WeaveSection]) -> Dict[str, str]:
        """The woven narratives: Claude Opus 5.5 at low effort writes each
        section's prose around code's statements; code checks it (2026-12-07)."""
        def write(prompt, effort):
            return self._call_ai(prompt, max_tokens=WEAVE_MAX_TOKENS, model=WEAVE_MODEL, effort=effort)

        def verify(prompt):
            return self._call_ai(prompt, max_tokens=VERIFY_MAX_TOKENS, model=VERIFY_MODEL, effort=VERIFY_EFFORT)
        return weave(sections, write, app='branchsight', verify=verify)

    def explain(self, items: List[ExplainItem], place: str, names: List[str]) -> Dict[str, str]:
        """The second model call: a plain-words paragraph per section, checked."""
        return explain(items, lambda prompt: self._call_ai(prompt, max_tokens=EXPLAIN_MAX_TOKENS),
                       REPORT, place, names, domain=DOMAIN)


def _rows(value) -> List[Dict[str, Any]]:
    if isinstance(value, pd.DataFrame):
        return value.to_dict('records') if not value.empty else []
    return list(value or [])


def _place(counties: List[str]) -> str:
    # The Census Bureau writes independent cities "Richmond city"; readers
    # know them as "Richmond City" (Jay, 2026-12-07).
    counties = [re.sub(r"\b city(?=,|$)", " City", place_in_text(c)) for c in counties or []]
    return counties[0] if len(counties) == 1 else T.join(counties) if len(counties) <= 3 else \
        f"the {len(counties)} selected counties"


def _state_name(counties: List[str]) -> str:
    """The state of a single county_state ("Hillsborough County, Florida" -> "Florida")."""
    return str(counties[0]).rsplit(',', 1)[-1].strip() if len(counties or []) == 1 and ',' in str(counties[0]) else ''


def build_facts(report_data: Dict[str, Any], counties: List[str], years: List[int]) -> FactSet:
    years = sorted(int(y) for y in years)
    fs = FactSet('branchsight', _place(counties), years)
    first, last = years[0], years[-1]
    summary = {str(r.get('Variable')): r for r in _rows(report_data.get('summary'))}
    for label, key, noun in CATEGORIES:
        row = summary.get(label)
        if not row:
            continue
        values = {y: parse_number(row.get(str(y), row.get(y))) for y in years}
        for y in years:
            if values.get(y) is not None:
                fs.add(Fact(f'branches.{key}.{y}', f'Number of {noun}, {y}', int(values[y]),
                            fmt_int(values[y]), 'count', (y,)))
        net = parse_number(row.get('Net Change'))
        if net is not None and first != last:
            fs.add(Fact(f'branches.{key}.change', f'Net change in {noun}, {first} to {last}', int(net),
                        f"{int(abs(net)):,}", 'count', (first, last),
                        direction=series_direction([values.get(y) for y in years])))

    banks = _rows(report_data.get('by_bank'))
    ranked = [(b.get('Bank Name'), parse_number(b.get('Total Branches')), fmt_int(b.get('Total Branches')))
              for b in banks if parse_number(b.get('Total Branches')) is not None]
    ranked.sort(key=lambda t: -t[1])
    rank_facts(fs, 'bank', ranked, 'branches', last, 'Branches of bank', top=5)
    for b in banks[:5]:
        name = b.get('Bank Name')
        for col, key in (('Net Change', 'net'), ('Acquired', 'acquired'), ('Transferred Out', 'transferred_out')):
            v = parse_number(b.get(col))
            if v is not None and name:
                fs.add(Fact(f'bank.{key}.{name}', f'{col} for {name}, {first} to {last}', int(v),
                            f"{int(abs(v)):,}", 'count', (first, last), entity=str(name)))

    # Section 2: the county beside the rest of its metro, its state and the
    # nation, with the facts the three Sight apps share (area_compare). A
    # county share rests on the county's branches (30 or more to compare).
    comparison = report_data.get('comparison') or {}
    if comparison.get('rows'):
        dc = bool(comparison.get('dc'))
        state = '' if dc else _state_name(counties)
        fs.reference['metro'], fs.reference['dc'], fs.reference['state'] = comparison.get('metro'), dc, state
        n = county_branches(comparison)
        add_area_facts(fs, comparison['rows'], int(comparison.get('year') or last),
                       lambda label, v: fmt_pct(v) if '%' in label else fmt_int(v),
                       lambda label: 'pct' if '%' in label else 'count',
                       dc=dc, county_n=lambda label: n, metro=comparison.get('metro'), state_name=state)

    hhi_facts(fs, 'hhi', {int(r['year']): parse_number(r.get('hhi_value_exact', r.get('hhi_value')))
                          for r in report_data.get('hhi_by_year') or [] if r.get('year') is not None},
              'deposits')
    # The FFIEC area figure behind the LMI tract labels, in dollars (Jay, 2026-12-10).
    from justdata.shared.reporting.lmi_definition import add_lmi_fact
    add_lmi_fact(fs, (report_data.get('lmi_definition') or {}).get('info'))
    return fs


def summary_text(fs: FactSet) -> str:
    first, last = fs.first_year, fs.last_year
    blocks = []
    a, b = fs.get(f'branches.total.{first}'), fs.get(f'branches.total.{last}')
    change = fs.get('branches.total.change')
    if a and b:
        blocks.append(T.total_change('bank branches', fs.place, first, T.ap(a.display), last, T.ap(b.display),
                                     direction=change.direction if change else None, unit='branches'))
    vals = {k: fs.get(f'branches.{k}.{last}') for _, k, _ in CATEGORIES}
    if vals['total']:
        blocks.append(T.branch_counts(last, fs.place, vals['total'].display,
                                      *(vals[k].display if vals[k] else '' for k in ('lmi_only', 'mmct_only', 'both'))))
    for _, key, noun in CATEGORIES[1:]:
        c = fs.get(f'branches.{key}.change')
        if c is not None and c.value:
            blocks.append(f"The number of {noun} {'rose' if c.value > 0 else 'fell'} by {T.ap(c.display)} "
                          f"from {first} to {last}.")
    blocks.append(T.census_note(fs.years))
    return T.paragraphs([T.paragraph(blocks[:2])] + blocks[2:])


def banks_text(fs: FactSet, report_data: Dict[str, Any]) -> str:
    first, last = fs.first_year, fs.last_year
    top = [f for f in (fs.get(f'bank.branches.{i}') for i in range(1, 6)) if f is not None]
    if not top:
        return ''
    lead = T.paragraph([
        T.top_by('branches', top[0].entity, f"{T.ap(top[0].display)} branches", last, place=fs.place),
        T.ranked_list([(f.entity, T.ap(f.display)) for f in top[1:]], 'branches', last, noun='branches'),
    ])
    blocks = [lead]
    if first != last:
        for bank in _rows(report_data.get('by_bank'))[:3]:
            blocks.append(T.bank_change(bank.get('Bank Name'), first, last, fmt_int(bank.get('Total Branches')),
                                        bank.get('Net Change'), bank.get('Acquired'), bank.get('Transferred Out')))
    return T.paragraphs(blocks)


def _latest_band(fs: FactSet):
    """(year, band fact) for the last year with deposit data, or (None, None)."""
    rows = {int(f.id.rsplit('.', 1)[1]): f for f in fs.facts if f.id.startswith('hhi.band.')}
    return (max(rows), rows[max(rows)]) if rows else (None, None)


def hhi_text(fs: FactSet) -> str:
    # The first and last years with deposit data (a year without data has no band).
    rows = {int(f.id.rsplit('.', 1)[1]): f for f in fs.facts if f.id.startswith('hhi.band.')}
    if not rows:
        return ''
    first, last = min(rows), max(rows)
    band_last = rows[last]
    direction = fs.get('hhi.direction')
    s1 = f"Deposits in {fs.place} were {band_last.display} in {last} under the DOJ/FTC bands, based on the HHI."
    blocks = [T.paragraph([s1, T.hhi_bands()])]
    band_first = rows.get(first)
    if band_first is not None and first != last:
        if band_first.display == band_last.display:
            blocks.append(f"The market was {band_last.display} in both {first} and {last}.")
        else:
            blocks.append(f"The market moved from {band_first.display} in {first} to {band_last.display} in {last}.")
    if direction is not None and direction.direction in ('up', 'down'):
        blocks.append(f"The HHI {'rose' if direction.direction == 'up' else 'fell'} every year.")
    return T.paragraphs(blocks)


def key_findings_text(fs: FactSet) -> str:
    first, last = fs.first_year, fs.last_year
    items = []
    a, b = fs.get(f'branches.total.{first}'), fs.get(f'branches.total.{last}')
    if a and b:
        items.append(("Branches", T.total_change('bank branches', fs.place, first, T.ap(a.display), last,
                                                 T.ap(b.display), unit='branches')))
    vals = {k: fs.get(f'branches.{k}.{last}') for _, k, _ in CATEGORIES}
    if vals['total']:
        items.append(("Branches by tract type", T.branch_counts(
            last, fs.place, vals['total'].display,
            *(vals[k].display if vals[k] else '' for k in ('lmi_only', 'mmct_only', 'both')))))
    top = fs.get('bank.branches.1')
    if top:
        items.append(("Most branches", T.top_by('branches', top.entity, f"{T.ap(top.display)} branches", last)))
    year, band = _latest_band(fs)
    if band:
        items.append(("Market concentration",
                      f"Deposits booked in the area were {band.display} in {year} under the DOJ/FTC bands, based on "
                      "the HHI, which counts deposits where banks book them."))
    return "\n".join(f"\u2022 **{t}:** {s}" for t, s in items if s)


def template_overview(fs: FactSet) -> str:
    first, last = fs.first_year, fs.last_year
    a, b = fs.get(f'branches.total.{first}'), fs.get(f'branches.total.{last}')
    parts = []
    if a and b:
        parts.append(T.total_change('bank branches', fs.place, first, T.ap(a.display), last, T.ap(b.display),
                                    unit='branches'))
    top = fs.get('bank.branches.1')
    if top:
        parts.append(T.top_by('branches', top.entity, f"{T.ap(top.display)} branches", last))
    year, band = _latest_band(fs)
    if band:
        parts.append(f"Deposits were {band.display} in {year} under the DOJ/FTC bands.")
    return T.paragraph(parts)


def _overview_subset(fs: FactSet) -> FactSet:
    last = fs.last_year
    year, _ = _latest_band(fs)
    return fs.subset(lambda f: f.id.startswith('branches.') or f.id == f'hhi.band.{year}'
                     or (f.id.startswith('bank.branches.') and (f.rank or 9) <= 3))


# ---- claims (Jay, 2026-12-06) -------------------------------------------------

CATEGORY_NOUNS = {'lmi_only': 'branches in low- and moderate-income tracts that are not majority-minority',
                  'mmct_only': 'branches in majority-minority tracts that are not low- or moderate-income',
                  'both': 'branches in tracts that are both low- or moderate-income and majority-minority'}


def _mid(fs: FactSet) -> str:
    """The place mid-sentence: AP closes "City, Virginia," with a comma."""
    return fs.place + ("," if "," in fs.place else "")


def _branch_claims(fs: FactSet) -> List[Claim]:
    first, last = fs.first_year, fs.last_year
    out = []
    a, b = fs.get(f'branches.total.{first}'), fs.get(f'branches.total.{last}')
    if a and b and first != last and int(a.value) >= 0 and int(b.value) >= 0:
        net = int(b.value) - int(a.value)
        if net == 0:
            v = (f"{fs.place} had {ap(b.value)} bank branches in both {first} and {last}.",)
        else:
            word, change = ('fell', 'a net loss') if net < 0 else ('rose', 'a net gain')
            v = (f"Bank branches in {_mid(fs)} {word} from {ap(a.value)} in {first} to {ap(b.value)} in {last}, "
                 f"{change} of {plural(abs(net), 'branch', 'branches')}.",
                 f"Between {first} and {last}, bank branches in {_mid(fs)} {word} from {ap(a.value)} to "
                 f"{ap(b.value)}, {change} of {plural(abs(net), 'branch', 'branches')}.")
        out.append(Claim('branches.total', v, priority=20, lead=True))
    # Tract categories use 2020 census tracts from 2022: compare from 2022 on.
    start = TRACT_BOUNDARY_YEAR if crosses_tract_boundary(first, last) else first
    for key, noun in CATEGORY_NOUNS.items():
        a, b = fs.get(f'branches.{key}.{start}'), fs.get(f'branches.{key}.{last}')
        if not (a and b) or start == last or int(a.value) < 0 or int(b.value) < 0:
            continue
        first = start
        x, y = int(a.value), int(b.value)
        if x == y:
            v = (f"The number of {noun} stayed at {ap(y)} from {first} to {last}.",)
            pr = 2
        else:
            word = 'rose' if y > x else 'fell'
            v = (f"The number of {noun} {word} from {ap(x)} in {first} to {ap(y)} in {last}.",
                 f"Between {first} and {last}, the number of {noun} {word} from {ap(x)} to {ap(y)}.")
            pr = 6 + abs(y - x)
        out.append(Claim(f'branches.{key}', v, priority=pr, lead=x != y))
    return out


def _bank_claims(fs: FactSet) -> List[Claim]:
    first, last = fs.first_year, fs.last_year
    ranked = [fs.get(f'bank.branches.{i}') for i in range(1, 6)]
    out = rank_claims('bank', ranked, last, 'branch', 'branches', 'had', 'had the most branches')
    for f in [r for r in ranked if r is not None]:
        net = fs.get(f'bank.net.{f.entity}')
        if net is None or first == last:
            continue
        now, change = int(f.value), int(net.value)
        before = now - change
        if change == 0:
            v = (f"{f.entity} had {plural(now, 'branch', 'branches')} in both {first} and {last}.",)
            pr = 1
        else:
            word = 'down' if change < 0 else 'up'
            v = (f"{f.entity} had {plural(now, 'branch', 'branches')} in {last}, {word} from {ap(before)} in "
                 f"{first}.",)
            pr = 4 + abs(change)
        out.append(Claim(f'bank.net.{f.entity}', v, priority=pr, lead=abs(change) >= 2))
    return out


# Section 2 rows: (label, base, what), for the shared comparison claims.
COMPARE_SPECS = (
    (LMI_WHITE, 'branches', 'were in low- or moderate-income tracts that are majority-White'),
    (MMCT_MUI, 'branches', 'were in majority-minority tracts that are middle- or upper-income'),
    (BOTH, 'branches', 'were in tracts that are both low- or moderate-income and majority-minority'),
)


def compare_claims(fs: FactSet) -> List[Claim]:
    """Section 2 claims, from the shared comparison claims: the county beside
    the rest of its metro, its state (not for DC) and the nation."""
    if fs.get(f"compare.county.{slug(COMPARE_TOTAL)}") is None:
        return []
    metro, state = fs.reference.get('metro'), fs.reference.get('state') or ''
    year = fs.get(f"compare.county.{slug(COMPARE_TOTAL)}").years[0]
    total = area_total_claim(fs, COMPARE_TOTAL, f"{_mid(fs)} had {{county}} bank branches in {year}", metro, state)
    # AP closes "County, State," mid-sentence (_mid).
    return total + area_share_claims(fs, COMPARE_SPECS, _mid(fs), metro, state, year)


def _compare_heading(fs: FactSet) -> str:
    dc = bool(fs.reference.get('dc'))
    words = comparison_wording(dc, fs.reference.get('metro'))
    return f"Section 2 table: bank branches, {'DC' if dc else 'county'} beside {words['areas']}"


def report_claims(fs: FactSet, report_data: Dict[str, Any]) -> List[ClaimSection]:
    last = fs.last_year
    sections = []
    if _rows(report_data.get('summary')):
        sections.append(ClaimSection('table1', 'Table 1: branches by year and tract type',
                                     _branch_claims(fs) + share_claims(fs), note=T.census_note(fs.years),
                                     default=4, max_claims=5))
    if (report_data.get('comparison') or {}).get('rows'):
        sections.append(ClaimSection('comparison', _compare_heading(fs), compare_claims(fs), max_claims=4))
    if _rows(report_data.get('by_bank')):
        sections.append(ClaimSection('table2', f'Table 2: banks with the most branches in {last}',
                                     _bank_claims(fs) + top_banks_claim(fs, report_data)
                                     + bank_change_claim(fs, report_data), default=4, max_claims=6))
    if report_data.get('hhi_by_year'):
        sections.append(ClaimSection('hhi_trends_discussion', 'Chart: market concentration of deposits (HHI)',
                                     hhi_claims(fs, 'bank deposits'), note=booked_note(fs, report_data)))
    head = overview_claims(fs, sections, report_data)
    return [ClaimSection('overview', 'the report overview, read first', head, paragraphs=3, default=7, max_claims=7,
                         min_claims=min(5, len(head)), must='branches.total')] + sections


# ---- deeper narratives (Jay, 2026-12-07) ----------------------------------------
# The same two layers as LendSight and BizSight: code writes comparison
# sentences the tables do not spell out (shares of branches by tract type, the
# largest banks' share, how many banks gained or lost branches), and the model
# writes a checked "What this means" paragraph under each section. Deposits
# per branch are left out: the FDIC books a bank's deposits where it chooses,
# often its main office, so they say little about a branch.

DOMAIN = Domain(
    reader="banks and bank branches",
    pattern=("which neighborhoods have bank branches nearby and which do not, and why a\n  reader would care "
             "where banks open and close branches"),
    exceptions='"the banks with the most branches" (the table\'s title)',
    no_people=("the report counts branches,\n  not customers, and a branch closing is not a count of people "
               "who lost a bank"),
    whole="the number of bank branches as a whole",
    example_level="had fewer branches at the end of the period than at the start",
    example_extra="compared with the first year",
    terms_example=("what a low- or moderate-income census tract is, what a majority-minority\n  tract is, "
                   "what a bank's deposits are"),
    lenders="- for banks, why it matters which banks keep branches in a community.",
)

# Shares rest on 30 or more branches (the report's small-sample rule).
MIN_BRANCHES = 30

# The HHI counts deposits where banks book them. In some cases a bank books an
# extraordinarily large amount at one office, often a main office (Richmond
# City, 2026: one Bank of America office held 64.1% of the city's deposits).
# No threshold can tell those offices from a small town's genuinely dominant
# bank without mistakes, so every report says it plainly instead (Jay,
# 2026-12-07).
BOOKED_NOTE = ("The HHI counts deposits at the office where each bank books them. In some cases a bank books an "
               "extraordinarily large amount of deposits at one office, often its main office, including deposits "
               "gathered far beyond the area, and that can throw off the HHI.")


def booked_note(fs: FactSet, report_data: Dict[str, Any]) -> str:
    """Code's note under the HHI, in every report that has one."""
    return BOOKED_NOTE if any(fs.get(f'hhi.{y}') is not None for y in fs.years) else ''


def share_claims(fs: FactSet) -> List[Claim]:
    """The share of branches in low- and moderate-income tracts and in
    majority-minority tracts in the last year, from Table 1's counts. A
    branch in a tract that is both counts in each."""
    last = fs.last_year
    total = fs.get(f'branches.total.{last}')
    if total is None or int(total.value) < MIN_BRANCHES:
        return []
    n = int(total.value)
    get = lambda k: fs.get(f'branches.{k}.{last}')
    lmi_only, mmct_only, both = get('lmi_only'), get('mmct_only'), get('both')
    if None in (lmi_only, mmct_only, both):
        return []
    lmi, mmct = int(lmi_only.value) + int(both.value), int(mmct_only.value) + int(both.value)
    pct = lambda k: f"{k / n * 100:.1f}%"
    return [Claim('branches.shares', (
        f"In {last}, {ap(lmi)} of the {ap(n)} branches in {fs.place}, {pct(lmi)}, were in low- and "
        f"moderate-income census tracts, and {ap(mmct)}, {pct(mmct)}, were in majority-minority tracts.",
        f"Of the {ap(n)} branches in {_mid(fs)} in {last}, {pct(lmi)} were in low- and moderate-income census "
        f"tracts and {pct(mmct)} in majority-minority tracts.",
    ), priority=12, lead=True)]


def top_banks_claim(fs: FactSet, report_data: Dict[str, Any], k: int = 3) -> List[Claim]:
    """How many of the area's branches the k banks with the most hold."""
    last = fs.last_year
    total = fs.get(f'branches.total.{last}')
    banks = sorted((parse_number(b.get('Total Branches')) or 0 for b in _rows(report_data.get('by_bank'))),
                   reverse=True)
    if total is None or int(total.value) < MIN_BRANCHES or len(banks) <= k or banks[k - 1] == banks[k]:
        return []                      # too few branches, or a tie at the cut
    held, n = int(sum(banks[:k])), int(total.value)
    return [Claim('bank.top_share', (
        f"The {ap(k)} banks with the most branches had {ap(held)} of the {ap(n)} branches in {last}, or "
        f"{held / n * 100:.1f}%.",
    ), priority=10, lead=True)]


def bank_change_claim(fs: FactSet, report_data: Dict[str, Any]) -> List[Claim]:
    """How many of the banks in the table had more, fewer or the same number of
    branches at the end of the period, from its Net Change column."""
    first, last = fs.first_year, fs.last_year
    rows = _rows(report_data.get('by_bank'))
    if first == last or len(rows) < 3:
        return []
    more = fewer = same = new = 0
    for b in rows:
        v = b.get('Net Change')
        if isinstance(v, str) and 'new' in v.lower():
            new += 1
            continue
        x = parse_number(v)
        if x is None:
            return []                  # a value the claim cannot read
        more, fewer, same = more + (x > 0), fewer + (x < 0), same + (x == 0)
    parts = [f"{ap(more)} had more branches in {last} than in {first}" if more else '',
             f"{ap(fewer)} had fewer" if fewer else '',
             f"{ap(same)} had the same number" if same else '',
             f"{ap(new)} {'was' if new == 1 else 'were'} new to the area" if new else '']
    parts = [p for p in parts if p]
    return [Claim('bank.changes', (
        f"Of the {ap(len(rows))} banks with branches in {_mid(fs)} in {last}, {T.join(parts)}.",
    ), priority=9, lead=fewer > 0)]


def overview_intro(fs: FactSet) -> str:
    """What the report covers and its source. Fixed text, so always true."""
    first, last = fs.first_year, fs.last_year
    span = f"from {first} through {last}" if first != last else f"in {last}"
    # Washington, DC on first mention (Jay, 2026-12-09).
    place = 'Washington, DC,' if fs.place == 'DC' else fs.place + ("," if "," in fs.place else "")
    compares = ''
    if fs.get(f"compare.county.{slug(COMPARE_TOTAL)}") is not None:
        dc = bool(fs.reference.get('dc'))
        areas = comparison_wording(dc, fs.reference.get('metro'))['areas']
        compares = f" compares {'DC' if dc else 'the county'} with {areas},"
    return (f"This report describes bank branches in {place} {span}. It uses the FDIC’s Summary of "
            "Deposits, which every FDIC-insured bank files each year, listing its branches and the deposits "
            "booked at each as of June 30. Credit unions are not included. The report counts branches in "
            f"low- and moderate-income census tracts and in majority-minority tracts,{compares} shows which "
            "banks have the most branches and how their numbers changed, and measures how concentrated "
            "deposits are among banks.")


# By the HHI, which counts deposits where banks book them (see BOOKED_NOTE): the
# sentence never says a few banks hold most of what people keep here.
HHI_PLAIN = {
    "unconcentrated": "Deposits booked here had low concentration by the HHI, spread across many banks.",
    "moderately concentrated": "Deposits booked here had moderate concentration by the HHI.",
    "highly concentrated": "Deposits booked here had high concentration by the HHI.",
}


def overview_claims(fs: FactSet, sections: List[ClaimSection],
                    report_data: Optional[Dict[str, Any]] = None) -> List[Claim]:
    by_id = {c.id: c for sec in sections for c in sec.claims}
    out = [by_id[c] for c in ('branches.total', 'branches.shares', 'bank.top_share', 'bank.changes', 'bank.leader')
           if c in by_id]
    out += sorted([c for c in by_id.values() if c.id in ('branches.lmi_only', 'branches.mmct_only', 'branches.both')
                   and c.lead], key=lambda c: -c.priority)[:2]
    years = [y for y in fs.years if fs.get(f'hhi.{y}') is not None]
    hhi = fs.get(f'hhi.{years[-1]}') if years else None
    if hhi is not None and isinstance(hhi.value, (int, float)) and 0 < float(hhi.value) <= 10000:
        out.append(Claim('overview.hhi', (
            # Its year, so it may stand anywhere in a paragraph (2026-12-07).
            f"In {hhi.years[0]}, " + HHI_PLAIN[_fact_band(fs, hhi)][0].lower() + HHI_PLAIN[_fact_band(fs, hhi)][1:],),
            priority=8))
    return out


TRACT_WORDS = {
    'lmi_only': ('low- and moderate-income tracts that are not majority-minority',),
    'mmct_only': ('majority-minority tracts that are not low- or moderate-income',),
    'both': ('tracts that are both low- or moderate-income and majority-minority',),
}
FOCUS = {
    'table1': ("What the tract types in the table are, in everyday words (a low- or moderate-income tract, a "
               "majority-minority tract), and why it matters to a neighborhood whether it has a bank branch "
               "nearby."),
    'table2': ("Why it matters which banks keep branches in a community, and how to read a bank's row: its "
               "branches now and how many it added or closed over the period."),
    'comparison': ("How to read the county beside the rest of its metro area, the state and the nation, and "
                   "that a county's own neighborhoods shape its shares, so a share above or below another "
                   "area's describes the county; it does not grade it."),
    'hhi_trends_discussion': ("What concentration of deposits means in plain words: whether a community's "
                              "deposits sit with many banks or a few."),
}


def _band(fs: FactSet) -> str:
    """The DOJ/FTC band in the last year with an HHI, for the concentration
    paragraph's check (2026-12-07)."""
    years = [y for y in fs.years if fs.get(f'hhi.{y}') is not None]
    f = fs.get(f'hhi.{years[-1]}') if years else None
    v = f.value if f is not None else None
    return _fact_band(fs, f) if isinstance(v, (int, float)) and 0 < float(v) <= 10000 else ''


def _fact_band(fs: FactSet, hhi_fact) -> str:
    """The band from the unrounded HHI, which the band fact carries. The HHI
    fact's value is rounded for display and can sit on the wrong side of 1,500
    or 2,500."""
    band = fs.get(f'hhi.band.{hhi_fact.years[0]}')
    return band.value if band is not None and band.value else hhi_band(hhi_fact.value)


def explain_items(fs: FactSet, sections: List[ClaimSection], texts: Dict[str, Composed]) -> List[ExplainItem]:
    by_key = {s.key: s for s in sections}
    items = []
    for key in ('table1', 'table2', 'hhi_trends_discussion'):
        sec, text = by_key.get(key), texts.get(key)
        if sec is None or text is None or not text.text.strip():
            continue
        dirs = []
        if key == 'table1':
            for c in sec.claims:
                k = c.id.split('.', 1)[1]
                if k not in TRACT_WORDS:
                    continue
                trend = 'up' if ' rose from ' in c.variants[0] else 'down' if ' fell from ' in c.variants[0] else ''
                if trend:
                    dirs.append(Direction(TRACT_WORDS[k], '', trend, token=k.replace('_only', ''), trend_text={
                        'up': "had more branches at the end of the period than at the start",
                        'down': "had fewer branches at the end of the period than at the start"}))
        items.append(ExplainItem(key, sec.heading, text.text, dirs, focus=FOCUS[key],
                                 concentration=key == 'hhi_trends_discussion', band=_band(fs)))
    return items


WEAVE_DEFINITIONS = {
    "def_tract": "a census tract is a neighborhood-sized area drawn by the Census Bureau",
    "def_lmi_tract": ("a low- or moderate-income census tract is one where the median family income is below "
                      "80% of the area's"),
    "def_mmct": "a majority-minority census tract is one where people of color are 50% or more of residents",
}
WEAVE_ABOUT = {
    'table1': "The table counts bank branches by year and by the kind of census tract they are in.",
    'table2': "The table lists the banks with the most branches and how each bank's count changed.",
    'comparison': ("The table sets the county's branches beside the rest of its metro area, its state and the "
                   "nation for the latest year: the total and the share in each kind of census tract."),
    'hhi_trends_discussion': "The section measures how concentrated bank deposits are among banks, with the HHI.",
}


def all_weave_sections(fs: FactSet, sections: List[ClaimSection], names: List[str]) -> List[WeaveSection]:
    """A woven-narrative request for every section of the report, each built
    from that section's code-written statements."""
    common = {'year': str(fs.last_year), 'first_year': str(fs.first_year), 'place': fs.place}
    out = []
    for sec in sections:
        if sec.key == 'overview':
            made = statements_section(sec, common, "This is the report's overview, read first: what the whole "
                                      "report found.", OVERVIEW_ANGLE, {}, names, 'branches.total', 12)
        else:
            defs = hhi_definitions('bank', 'deposits', 'are') if sec.key == 'hhi_trends_discussion' else WEAVE_DEFINITIONS
            made = statements_section(sec, common, WEAVE_ABOUT.get(sec.key, ''), FOCUS.get(sec.key, ''), defs,
                                      names, '', 10)
        if made is not None:
            out.append(made)
    return out


def build_narratives(report_data: Dict[str, Any], counties: List[str], years: List[int],
                     analyzer: Optional[BranchSightAnalyzer] = None) -> Dict[str, Any]:
    """Every narrative key the page and PDF read. Code writes every factual
    sentence; the model, when available, chooses and orders them
    (section_sources "ai"), otherwise code's own selection is used
    ("template"). Key Findings are code only."""
    fs = build_facts(report_data, counties, years)
    sections = report_claims(fs, report_data)
    # Code's own selection of its sentences: what a section shows when the
    # model is unavailable or its narrative fails a check.
    texts = compose(sections, None, REPORT, fs.place, app='branchsight')
    if analyzer is not None:
        names = [str(b.get('Bank Name')) for b in _rows(report_data.get('by_bank')) if b.get('Bank Name')]
        try:
            weave_into(texts, analyzer.weave(all_weave_sections(fs, sections, names)), Composed)
        except Exception as exc:
            # Code's sentences stand; say why, so a broken step is seen.
            print(f"[narrative-weave] branchsight failed: {exc!r}", flush=True)
    overview = texts.pop('overview')
    out = {
        **overview_fields(overview_intro(fs), overview),
        'section_sources': sources(texts),
        'section_explanations': {},
        'key_findings': key_findings_text(fs),
        'table_narratives': {k: texts[k].text for k in ('table1', 'comparison', 'table2') if k in texts},
    }
    if 'hhi_trends_discussion' in texts:
        out['hhi_trends_discussion'] = texts['hhi_trends_discussion'].text
    return out
