#!/usr/bin/env python3
"""
BranchSight report narrative (Jay, 2026-12-04).

Code writes the Key Findings and every section narrative from fixed
templates, using facts read from the tables the page shows: the yearly
branch summary (Table 1, whose LMI-only, MMCT-only and both categories do not
overlap), the bank table (Table 2) and HHI by year (Section 3).

HHI: the report states the DOJ/FTC band and whether the index rose or fell,
never the index value, so the facts carry no HHI figure and a narrative that
quotes one fails validation.

The model writes one overview paragraph (two at most) from a short fact
list, through justdata.shared.analysis.narrative.generate: validated,
retried once, then replaced by the template overview if it still fails.
"""

from typing import Any, Dict, List, Optional

import pandas as pd

from justdata.shared.analysis.ai_provider import AIAnalyzer, NCRC_STYLE_GUIDE
from justdata.shared.analysis.narrative import templates as T
from justdata.shared.analysis.narrative.facts import (
    Fact, FactSet, fmt_int, hhi_facts, parse_number, rank_facts, series_direction)
from justdata.shared.analysis.narrative.claims import (
    CLAIMS_MAX_TOKENS, TRACT_BOUNDARY_YEAR, Claim, ClaimSection, Composed, ap, compose, crosses_tract_boundary,
    hhi_claims, plural, rank_claims, sources)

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


def _rows(value) -> List[Dict[str, Any]]:
    if isinstance(value, pd.DataFrame):
        return value.to_dict('records') if not value.empty else []
    return list(value or [])


def _place(counties: List[str]) -> str:
    counties = [str(c) for c in counties or []]
    return counties[0] if len(counties) == 1 else T.join(counties) if len(counties) <= 3 else \
        f"the {len(counties)} selected counties"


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

    hhi_facts(fs, 'hhi', {int(r['year']): parse_number(r.get('hhi_value'))
                          for r in report_data.get('hhi_by_year') or [] if r.get('year') is not None},
              'deposits')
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
                      f"Deposits were {band.display} in {year} under the DOJ/FTC bands, based on the HHI."))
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
            v = (f"Bank branches in {fs.place} {word} from {ap(a.value)} in {first} to {ap(b.value)} in {last}, "
                 f"{change} of {plural(abs(net), 'branch', 'branches')}.",
                 f"Between {first} and {last}, bank branches in {fs.place} {word} from {ap(a.value)} to "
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


def report_claims(fs: FactSet, report_data: Dict[str, Any]) -> List[ClaimSection]:
    last = fs.last_year
    sections = []
    if _rows(report_data.get('summary')):
        sections.append(ClaimSection('table1', 'Table 1: branches by year and tract type', _branch_claims(fs),
                                     note=T.census_note(fs.years)))
    if _rows(report_data.get('by_bank')):
        sections.append(ClaimSection('table2', f'Table 2: banks with the most branches in {last}', _bank_claims(fs)))
    if report_data.get('hhi_by_year'):
        sections.append(ClaimSection('hhi_trends_discussion', 'Chart: market concentration of deposits (HHI)',
                                     hhi_claims(fs, 'bank deposits')))
    by_id = {c.id: c for sec in sections for c in sec.claims}
    head = [c for c in [by_id.get('branches.total')] +
            sorted([c for c in by_id.values() if c.id.startswith('branches.') and c.id != 'branches.total'
                    and c.lead], key=lambda c: -c.priority)[:2] +
            [by_id.get('bank.leader'), by_id.get('hhi.level')] if c]
    return [ClaimSection('overview', 'the report overview, read first', head, paragraphs=3, default=5, max_claims=5,
                         must='branches.total')] + sections


def build_narratives(report_data: Dict[str, Any], counties: List[str], years: List[int],
                     analyzer: Optional[BranchSightAnalyzer] = None) -> Dict[str, Any]:
    """Every narrative key the page and PDF read. Code writes every factual
    sentence; the model, when available, chooses and orders them
    (section_sources "ai"), otherwise code's own selection is used
    ("template"). Key Findings are code only."""
    fs = build_facts(report_data, counties, years)
    sections = report_claims(fs, report_data)
    texts = None
    if analyzer is not None:
        try:
            texts = analyzer.compose(sections, fs.place)
        except Exception:
            texts = None
    if texts is None:
        texts = compose(sections, None, REPORT, fs.place, app='branchsight')
    overview = texts.pop('overview')
    out = {
        'overview': overview.text,
        'overview_source': overview.source,
        'section_sources': sources(texts),
        'key_findings': key_findings_text(fs),
        'table_narratives': {k: texts[k].text for k in ('table1', 'table2') if k in texts},
    }
    if 'hhi_trends_discussion' in texts:
        out['hhi_trends_discussion'] = texts['hhi_trends_discussion'].text
    return out
