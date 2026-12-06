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
from justdata.shared.analysis.narrative.generate import (
    OVERVIEW_MAX_TOKENS, OverviewResult, generate_overview, overview_or_template)

REPORT = "bank branch report (FDIC Summary of Deposits)"
TERMS = ("SOD", "FDIC", "LMI", "LMI tract", "MMCT", "HHI", "DOJ", "FTC")

CATEGORIES = (('Total Branches', 'total', 'bank branches'),
              ('LMI Only Branches', 'lmi_only', 'branches in LMI tracts that are not majority-minority'),
              ('MMCT Only Branches', 'mmct_only', 'branches in majority-minority tracts that are not LMI'),
              ('Both LMICT/MMCT Branches', 'both', 'branches in tracts that are both LMI and majority-minority'))


class BranchSightAnalyzer(AIAnalyzer):
    """The one model call BranchSight makes: the overview."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('style_guide', NCRC_STYLE_GUIDE)
        kwargs.setdefault('app_name', 'branchsight')
        super().__init__(*args, **kwargs)

    def generate_overview(self, facts: FactSet, fallback) -> OverviewResult:
        return generate_overview(facts, fallback,
                                 lambda prompt: self._call_ai(prompt, max_tokens=OVERVIEW_MAX_TOKENS),
                                 REPORT, TERMS)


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
        for y in (first, last):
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
              'deposits', show_value=False)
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


def build_narratives(report_data: Dict[str, Any], counties: List[str], years: List[int],
                     analyzer: Optional[BranchSightAnalyzer] = None) -> Dict[str, Any]:
    """Every narrative key the page and PDF read. Only "overview" can come
    from the model; overview_source says which."""
    fs = build_facts(report_data, counties, years)
    overview = overview_or_template(analyzer, _overview_subset(fs), lambda: template_overview(fs))
    narratives = {}
    if _rows(report_data.get('summary')):
        narratives['table1'] = summary_text(fs)
    if _rows(report_data.get('by_bank')):
        narratives['table2'] = banks_text(fs, report_data)
    out = {
        'overview': overview.text,
        'overview_source': overview.source,
        'key_findings': key_findings_text(fs),
        'table_narratives': narratives,
    }
    if report_data.get('hhi_by_year'):
        out['hhi_trends_discussion'] = hhi_text(fs)
    return out
