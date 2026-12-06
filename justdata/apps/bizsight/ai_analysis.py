#!/usr/bin/env python3
"""
BizSight report narrative (Jay, 2026-12-04).

Code writes every section narrative from fixed templates, using facts read
from the tables the page shows: the county summary (Section 2), the county,
state and national comparison (Section 3), the top lenders (Section 4) and
HHI by year (Section 5). Figures are formatted the way the page formats them
(counts with commas, shares to one decimal, dollars by format_money), so a
sentence quotes the cell the reader sees.

Count and dollar figures are separate facts: the number sections quote loan
counts, the amount sections quote dollars, and the lender with the most
loans is never called the lender with the most dollars unless the amount
ranking says so.

The model writes one overview paragraph (two at most) from a short fact
list, through justdata.shared.analysis.narrative.generate: validated,
retried once, then replaced by the template overview if it still fails.
"""

from typing import Any, Dict, List, Optional

import pandas as pd

from justdata.apps.bizsight.money import format_money
from justdata.shared.analysis.ai_provider import AIAnalyzer, NCRC_STYLE_GUIDE
from justdata.shared.analysis.narrative import templates as T
from justdata.shared.analysis.narrative.facts import (
    Fact, FactSet, fmt_int, fmt_pct, hhi_facts, parse_number, rank_facts, round_half_up, series_direction, slug)
from justdata.shared.analysis.narrative.generate import (
    OVERVIEW_MAX_TOKENS, OverviewResult, generate_overview, overview_or_template)

REPORT = "small business lending report (CRA small business loans)"
TERMS = ("CRA", "LMI", "LMI tract", "HHI", "DOJ", "FTC", "PPP", "FFIEC")
# Real counties carry about eight shares; the model follows a stated split far
# better than a percentage count (live-model runs, 2026-12-04).
LAYOUT = ("Exactly two short paragraphs. First paragraph: the change in the number of loans and in the "
          "dollar amount, then the shares of the number of loans (loans under $100K, loans to businesses "
          "under $1M in revenue, loans in LMI census tracts). Second paragraph: the same shares of the "
          "dollar amount, then the top lenders by count and by dollar amount and market concentration. "
          "One share per sentence.")

# Section 2 and 3 rows the narrative describes: (row label, holder phrase).
# Section 2 rows the narrative describes: (row label, base, what the share is).
NUMBER_SHARES = (
    ('Loans Under $100K (% of Total)', 'loans', 'were under $100,000'),
    ('Loans to Businesses Under $1M Revenue (% of Total)', 'loans', 'went to businesses with revenue under $1 million'),
    ('Loans to LMI Tracts (% of Classified Loans)', 'loans with a tract income level', 'were in LMI tracts'),
)
AMOUNT_SHARES = (
    ('Amount Under $100K (% of Total)', 'loan dollars', 'were in loans under $100,000'),
    ('Amount to Businesses Under $1M Revenue (% of Total)', 'loan dollars',
     'went to businesses with revenue under $1 million'),
    ('Amount to LMI Tracts (% of Classified Amount)', 'loan dollars with a tract income level', 'were in LMI tracts'),
)
# Loan size and revenue thresholds the report itself defines.
THRESHOLDS = ['$100,000', '$100K', '$250,000', '$250K', '$1 million', '$1M']
COMPARISON_NUMBER = (
    ('Loans to Businesses Under $1M Revenue (% of Total)', 'loans', 'went to businesses with revenue under $1 million'),
    ('Loans Under $100K (% of Total)', 'loans', 'were under $100,000'),
)
COMPARISON_AMOUNT = (
    ('Amount to Businesses Under $1M Revenue (% of Total)', 'loan dollars',
     'went to businesses with revenue under $1 million'),
    ('Amount Under $100K (% of Total)', 'loan dollars', 'were in loans under $100,000'),
)
TOTAL_LOANS = 'Total Loans'
TOTAL_AMOUNT = 'Total loan amount'


class BizSightAnalyzer:
    """The one model call BizSight makes: the overview."""

    def __init__(self):
        self.ai = AIAnalyzer(style_guide=NCRC_STYLE_GUIDE, app_name='bizsight')

    def generate_overview(self, facts: FactSet, fallback) -> OverviewResult:
        return generate_overview(facts, fallback,
                                 lambda prompt: self.ai.generate_text(prompt, max_tokens=OVERVIEW_MAX_TOKENS),
                                 REPORT, TERMS, layout=LAYOUT)


# ---- facts -------------------------------------------------------------------

def _rows(value) -> List[Dict[str, Any]]:
    if isinstance(value, pd.DataFrame):
        return value.to_dict('records') if not value.empty else []
    return list(value or [])


def _cell(row, year):
    return row.get(str(year), row.get(year)) if row else None


def _display(label: str, value) -> str:
    """The cell as the page shows it (bs_report.js countyValue)."""
    if '%' in label:
        return fmt_pct(value)
    if 'amount' in label.lower():
        return format_money(value)
    return fmt_int(value)


def build_facts(result: Dict[str, Any], county_name: str, state_name: str, years: List[int]) -> FactSet:
    years = sorted(int(y) for y in years)
    fs = FactSet('bizsight', county_name, years, flags={'national_benchmark'})
    fs.reference['dollars'] = THRESHOLDS
    first, last = years[0], years[-1]
    county = {str(r.get('Variable', '')): r for r in _rows(result.get('county_summary_table'))}

    loans = {y: parse_number(_cell(county.get(TOTAL_LOANS), y)) for y in years}
    n_last = int(loans[last]) if loans.get(last) is not None else None
    for label, unit, key in ((TOTAL_LOANS, 'count', 'loans'), (TOTAL_AMOUNT, 'dollars', 'amount')):
        row = county.get(label)
        if not row:
            continue
        values = {y: parse_number(_cell(row, y)) for y in years}
        for y, v in values.items():
            if v is not None:
                fs.add(Fact(f'{key}.{y}', f'{label}, {y}', v, _display(label, v), unit, (y,),
                            n=int(loans[y]) if loans.get(y) is not None else None))
        a, b = values.get(first), values.get(last)
        if a and b is not None and first != last:
            change = (b - a) / a * 100
            fs.add(Fact(f'{key}.change', f'Change in {label.lower()}, {first} to {last}', change,
                        f"{'+' if change >= 0 else ''}{change:.1f}%", 'pct_change', (first, last),
                        n=int(min(loans[first] or 0, loans[last] or 0)),
                        direction=series_direction([values.get(y) for y in years])))
    for label, _, _ in NUMBER_SHARES + AMOUNT_SHARES:
        row = county.get(label)
        v = parse_number(_cell(row, last))
        if v is not None:
            fs.add(Fact(f'share.{slug(label)}.{last}', f'{label}, {last}', v, fmt_pct(v), 'pct', (last,), n=n_last))
        v0 = parse_number(_cell(row, first))
        if v0 is not None and first != last:
            fs.add(Fact(f'share.{slug(label)}.{first}', f'{label}, {first}', v0, fmt_pct(v0), 'pct', (first,),
                        n=int(loans[first]) if loans.get(first) is not None else None))

    comp = _rows(result.get('comparison_table'))
    for row in comp:
        label = str(row.get('Metric', ''))
        for col in row:
            place = str(col).split(' (')[0]
            if place not in ('County', 'State', 'National'):
                continue
            v = parse_number(row.get(col))
            if v is None:
                continue
            unit = 'pct' if '%' in label else 'dollars' if 'amount' in label.lower() else 'count'
            fs.add(Fact(f'compare.{place.lower()}.{slug(label)}', f'{label}, {place.lower()}, {last}', v,
                        _display(label, v), unit, (last,), n=n_last if place == 'County' else None))

    lenders = _rows(result.get('top_lenders_table'))
    by_count = sorted(((r.get('Lender Name'), parse_number(r.get('Num Total')), fmt_int(r.get('Num Total')))
                       for r in lenders if parse_number(r.get('Num Total')) is not None), key=lambda t: -t[1])
    by_amount = sorted(((r.get('Lender Name'), parse_number(r.get('Amt Total')), format_money(r.get('Amt Total')))
                        for r in lenders if parse_number(r.get('Amt Total')) is not None), key=lambda t: -t[1])
    rank_facts(fs, 'lender', by_count, 'count', last, 'Small business loans made by lender', n=n_last)
    rank_facts(fs, 'lender', by_amount, 'amount', last, 'Dollar amount of small business loans by lender', n=n_last)

    hhi_rows = [r for r in result.get('hhi_by_year') or [] if r.get('year') is not None]
    hhi_facts(fs, 'hhi', {int(float(r['year'])): parse_number(r.get('hhi_value')) for r in hhi_rows},
              'small business lending')
    state = next((r for r in hhi_rows if int(float(r['year'])) == last and parse_number(r.get('state_hhi_value')) is not None), None)
    if state:
        whole = round_half_up(parse_number(state['state_hhi_value']))
        fs.add(Fact(f'hhi.state.{last}', f"Statewide HHI for {state.get('state_name') or state_name}, {last}",
                    whole, f'{whole:,}', 'hhi', (last,)))
    return fs


# ---- section text --------------------------------------------------------------

def _total(fs: FactSet, key: str, subject: str) -> str:
    first, last = fs.first_year, fs.last_year
    a, b, c = fs.get(f'{key}.{first}'), fs.get(f'{key}.{last}'), fs.get(f'{key}.change')
    if not (a and b):
        return ''
    return T.total_change(subject, fs.place, first, a.display, last, b.display, c.display if c else '',
                          c.direction if c else None, n=c.n if c else b.n)


def _shares(fs: FactSet, rows) -> List[str]:
    first, last = fs.first_year, fs.last_year
    out = []
    for label, base, phrase in rows:
        f = fs.get(f'share.{slug(label)}.{last}')
        if f is None:
            continue
        if f.small:
            out.append(T.small_sample(f"the share of {base} that {phrase}"))
            continue
        s = f"In {last}, {f.display} of {base} {phrase}."
        start = fs.get(f'share.{slug(label)}.{first}')
        if start is not None and not start.small:
            s += f" In {first}, the share was {start.display}."
        out.append(s)
    return out


def county_number_text(fs: FactSet) -> str:
    return T.paragraphs([_total(fs, 'loans', 'small business loans')] + _shares(fs, NUMBER_SHARES))


def county_amount_text(fs: FactSet) -> str:
    return T.paragraphs([_total(fs, 'amount', 'the dollar amount of small business loans')] +
                        _shares(fs, AMOUNT_SHARES))


def _comparison(fs: FactSet, rows, state_name: str) -> str:
    last = fs.last_year
    blocks = []
    for label, base, phrase in rows:
        c, s, n = (fs.get(f'compare.{p}.{slug(label)}') for p in ('county', 'state', 'national'))
        if c is None:
            continue
        if c.small:
            blocks.append(T.small_sample(f"the county comparison in {last}"))
            continue
        text = f"In {last}, {c.display} of {base} in the county {phrase}"
        others = [f"{s.display} in {state_name or 'the state'}" if s else '', f"{n.display} nationally" if n else '']
        others = [o for o in others if o]
        text += f", compared with {T.join(others)}." if others else "."
        blocks.append(text)
    return T.paragraphs(blocks)


def comparison_number_text(fs: FactSet, state_name: str) -> str:
    total = fs.get(f'compare.county.{slug(TOTAL_LOANS)}')
    lead = f"In {fs.last_year}, lenders made {T.ap(total.display)} small business loans in {fs.place}." if total else ''
    return T.paragraphs([lead, _comparison(fs, COMPARISON_NUMBER, state_name)])


def comparison_amount_text(fs: FactSet, state_name: str) -> str:
    total = fs.get(f'compare.county.{slug(TOTAL_AMOUNT)}')
    lead = f"In {fs.last_year}, small business loans in {fs.place} totaled {total.display}." if total else ''
    return T.paragraphs([lead, _comparison(fs, COMPARISON_AMOUNT, state_name)])


def lenders_text(fs: FactSet, measure: str) -> str:
    last = fs.last_year
    top = [f for f in (fs.get(f'lender.{measure}.{i}') for i in range(1, 6)) if f is not None]
    if not top:
        return ''
    unit = '' if measure == 'amount' else ' loans'
    first = top[0]
    value = first.display if measure == 'amount' else f"{T.ap(first.display)} loans"
    s1 = T.top_by(measure, first.entity, value, last, place=fs.place, n=first.n)
    if first.small:
        return s1
    s2 = T.ranked_list([(f.entity, f"{f.display if measure == 'amount' else T.ap(f.display)}{unit}")
                        for f in top[1:]], measure, last)
    other = fs.get(f"lender.{'count' if measure == 'amount' else 'amount'}.1")
    s3 = ''
    if other is not None and other.entity != first.entity:
        s3 = f"By {'dollar amount' if measure == 'count' else 'number of loans'}, {other.entity} ranked first."
    return T.paragraph([s1, s2, s3])


def hhi_text(fs: FactSet, state_name: str) -> str:
    first, last = fs.first_year, fs.last_year
    years = [y for y in fs.years if fs.get(f'hhi.{y}') is not None]
    if not years:
        return ''
    latest, start = fs.get(f'hhi.{years[-1]}'), fs.get(f'hhi.{years[0]}')
    direction = fs.get('hhi.direction')
    state = fs.get(f'hhi.state.{last}')
    return T.paragraphs([
        T.paragraph([T.hhi(years[-1], latest.value, fs.place, 'small business lending'), T.hhi_bands()]),
        T.hhi_change(years[0], start.value, years[-1], latest.value, direction.direction if direction else None),
        T.county_vs_state(last, latest.value, state.value, state_name) if state and years[-1] == last else '',
    ])


def template_overview(fs: FactSet) -> str:
    last = fs.last_year
    parts = [_total(fs, 'loans', 'small business loans')]
    top = fs.get('lender.count.1')
    if top:
        parts.append(T.top_by('count', top.entity, f"{T.ap(top.display)} loans", last, n=top.n))
    f = fs.get(f"share.{slug('Loans to LMI Tracts (% of Classified Loans)')}.{last}")
    if f:
        parts.append(T.share_vs_population(last, f.display, 'loans with a tract income level', 'LMI tracts',
                                           verb='were in', n=f.n, subject='loans in LMI tracts'))
    return T.paragraph(parts)


def _overview_subset(fs: FactSet) -> FactSet:
    first, last = fs.first_year, fs.last_year
    keep_ids = {f'loans.{first}', f'loans.{last}', 'loans.change', f'amount.{first}', f'amount.{last}',
                'amount.change', f'hhi.{last}', f'hhi.band.{last}'}
    return fs.subset(lambda f: f.id in keep_ids or (f.id.startswith('share.') and f.id.endswith(f'.{last}'))
                     or (f.id.startswith('lender.') and (f.rank or 9) <= 2))


def build_narratives(result: Dict[str, Any], county_name: str, state_name: str, years: List[int],
                     analyzer: Optional[BizSightAnalyzer] = None) -> Dict[str, Any]:
    """Every narrative key the page and PDF read. Only "overview" can come
    from the model; overview_source says which."""
    fs = build_facts(result, county_name, state_name, years)
    overview = overview_or_template(analyzer, _overview_subset(fs), lambda: template_overview(fs))
    return {
        'overview': overview.text,
        'overview_source': overview.source,
        'county_summary_number_discussion': county_number_text(fs),
        'county_summary_amount_discussion': county_amount_text(fs),
        'comparison_number_discussion': comparison_number_text(fs, state_name),
        'comparison_amount_discussion': comparison_amount_text(fs, state_name),
        'top_lenders_number_discussion': lenders_text(fs, 'count'),
        'top_lenders_amount_discussion': lenders_text(fs, 'amount'),
        'hhi_trends_discussion': hhi_text(fs, state_name),
    }
