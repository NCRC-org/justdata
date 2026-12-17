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
from justdata.shared.utils.geo_data import is_dc

import pandas as pd

from justdata.apps.bizsight.money import format_money
from justdata.shared.utils.lender_names import proper_case
from justdata.shared.analysis.ai_provider import AIAnalyzer, NCRC_STYLE_GUIDE
from justdata.shared.analysis.narrative import templates as T
from justdata.shared.analysis.narrative.area_compare import (add_area_facts, share_claims as area_share_claims,
                                                         total_claim as area_total_claim)
from justdata.shared.reporting.area_comparison import comparison_wording
from justdata.shared.reporting.lmi_definition import add_lmi_fact
from justdata.shared.analysis.narrative.facts import (
    SMALL_SAMPLE, Fact, FactSet, fmt_int, fmt_pct, hhi_facts, parse_number, rank_facts, round_half_up, series_direction, slug)
from justdata.shared.analysis.narrative.claims import (
    CLAIMS_MAX_TOKENS, TRACT_BOUNDARY_YEAR, Claim, ClaimSection, Composed, compare_word, compose,
    crosses_tract_boundary,
    hhi_claims, rank_claims, sources, total_claim)
from justdata.shared.analysis.narrative.compare import Measure, lender_market_claims, lender_rows
from justdata.shared.analysis.narrative.explain import (
    EXPLAIN_MAX_TOKENS, Direction, Domain, ExplainItem, explain)
from justdata.shared.analysis.narrative.glossary import hhi_band
from justdata.shared.analysis.narrative.weave import (
    OVERVIEW_ANGLE, VERIFY_EFFORT, VERIFY_MAX_TOKENS, VERIFY_MODEL, WEAVE_EFFORT, WEAVE_LAST_EFFORT, WEAVE_MAX_TOKENS, WEAVE_MODEL, WeaveSection,
    hhi_definitions, overview_fields, statements_section, weave, weave_into)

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
    """BizSight's one model call: choosing and ordering the report's claims."""

    def __init__(self):
        self.ai = AIAnalyzer(style_guide=NCRC_STYLE_GUIDE, app_name='bizsight')

    def compose(self, sections: List[ClaimSection], place: str) -> Dict[str, Composed]:
        return compose(sections, lambda prompt: self.ai.generate_text(prompt, max_tokens=CLAIMS_MAX_TOKENS),
                       REPORT, place, app='bizsight')

    def weave(self, sections: List[WeaveSection]) -> Dict[str, str]:
        """The woven narratives: Claude Opus 5.5 at low effort writes each
        section's prose around code's statements; code checks it (2026-12-07)."""
        def write(prompt, effort):
            return self.ai._call_ai(prompt, max_tokens=WEAVE_MAX_TOKENS, model=WEAVE_MODEL, effort=effort)

        def verify(prompt):
            return self.ai._call_ai(prompt, max_tokens=VERIFY_MAX_TOKENS, model=VERIFY_MODEL, effort=VERIFY_EFFORT)
        return weave(sections, write, app='bizsight', verify=verify)

    def explain(self, items: List[ExplainItem], place: str, names: List[str]) -> Dict[str, str]:
        """The second model call: a plain-words paragraph per section, checked."""
        return explain(items, lambda prompt: self.ai.generate_text(prompt, max_tokens=EXPLAIN_MAX_TOKENS),
                       REPORT, place, names, domain=DOMAIN)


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



def _text_names(county_name: str, state_name: str):
    """Names for sentences: DC is "DC" after the page's first "Washington, DC"
    (Jay, 2026-12-09), and its state comparison is DC too."""
    from justdata.shared.utils.geo_data import is_dc, place_in_text
    if is_dc(county_name):
        return 'DC', 'DC'
    return place_in_text(county_name), state_name


def build_facts(result: Dict[str, Any], county_name: str, state_name: str, years: List[int]) -> FactSet:
    dc = is_dc(county_name)
    county_name, state_name = _text_names(county_name, state_name)
    years = sorted(int(y) for y in years)
    fs = FactSet('bizsight', county_name, years, flags={'national_benchmark'})
    fs.reference['dollars'] = list(THRESHOLDS)  # a copy: add_lmi_fact adds the LMI cutoffs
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
        for y in years:
            v = parse_number(_cell(row, y))
            if v is not None:
                fs.add(Fact(f'share.{slug(label)}.{y}', f'{label}, {y}', v, fmt_pct(v), 'pct', (y,),
                            n=int(loans[y]) if loans.get(y) is not None else None))

    # Section 3: the county beside the rest of its metro, its state and the
    # nation, with the facts the three Sight apps share (area_compare).
    metro = result.get('comparison_metro')
    fs.reference['metro'] = metro
    fs.reference['dc'] = dc
    add_area_facts(fs, _rows(result.get('comparison_table')), last, _display,
                   lambda label: 'pct' if '%' in label else 'dollars' if 'amount' in label.lower() else 'count',
                   dc=dc, county_n=lambda label: n_last, metro=metro, state_name=state_name)
    # The FFIEC area figure behind the LMI tract levels, in dollars (Jay, 2026-12-10).
    add_lmi_fact(fs, result.get('lmi_info'))

    lenders = _rows(result.get('top_lenders_table'))
    by_count = sorted(((r.get('Lender Name'), parse_number(r.get('Num Total')), fmt_int(r.get('Num Total')))
                       for r in lenders if parse_number(r.get('Num Total')) is not None), key=lambda t: -t[1])
    by_amount = sorted(((r.get('Lender Name'), parse_number(r.get('Amt Total')), format_money(r.get('Amt Total')))
                        for r in lenders if parse_number(r.get('Amt Total')) is not None), key=lambda t: -t[1])
    # Each ranked lender carries its own loan count (Num Total), so the
    # 30-loan rule tests that lender and not the county's total.
    own = {r.get('Lender Name'): parse_number(r.get('Num Total')) for r in lenders}
    own_n = lambda ranked: [None if own.get(t[0]) is None else int(own[t[0]]) for t in ranked]
    rank_facts(fs, 'lender', by_count, 'count', last, 'Small business loans made by lender',
               n=n_last, counts=own_n(by_count))
    rank_facts(fs, 'lender', by_amount, 'amount', last, 'Dollar amount of small business loans by lender',
               n=n_last, counts=own_n(by_amount))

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


# ---- claims (Jay, 2026-12-06) -------------------------------------------------

# (row label, base, what the share did) for the county summary claims
SHARE_CLAIMS = (
    ('Loans Under $100K (% of Total)', 'loans', 'were for less than $100,000'),
    ('Loans to Businesses Under $1M Revenue (% of Total)', 'loans', 'went to businesses with revenue under $1 million'),
    ('Loans to LMI Tracts (% of Classified Loans)', 'loans with a tract income level',
     'were in low- and moderate-income census tracts'),
    ('Amount Under $100K (% of Total)', 'loan dollars', 'were in loans of less than $100,000'),
    ('Amount to Businesses Under $1M Revenue (% of Total)', 'loan dollars',
     'went to businesses with revenue under $1 million'),
    ('Amount to LMI Tracts (% of Classified Amount)', 'loan dollars with a tract income level',
     'were in low- and moderate-income census tracts'),
)
# comparison rows: (label, base, what)
COMPARE_CLAIMS = (
    ('Loans Under $100K (% of Total)', 'loans', 'were for less than $100,000'),
    ('Loans $100K-$250K (% of Total)', 'loans', 'were for $100,000 to $250,000'),
    ('Loans $250K-$1M (% of Total)', 'loans', 'were for $250,000 to $1 million'),
    ('Loans to Businesses Under $1M Revenue (% of Total)', 'loans', 'went to businesses with revenue under $1 million'),
    ('Loans to Low Income Tracts (% of Classified Loans)', 'loans with a tract income level',
     'were in low-income census tracts'),
    ('Loans to Moderate Income Tracts (% of Classified Loans)', 'loans with a tract income level',
     'were in moderate-income census tracts'),
    ('Loans to Middle- or Upper-Income Tracts (% of Classified Loans)', 'loans with a tract income level',
     'were in middle- or upper-income census tracts'),
    ('Amount Under $100K (% of Total)', 'loan dollars', 'were in loans of less than $100,000'),
    ('Amount $100K-$250K (% of Total)', 'loan dollars', 'were in loans of $100,000 to $250,000'),
    ('Amount $250K-$1M (% of Total)', 'loan dollars', 'were in loans of $250,000 to $1 million'),
    ('Amount to Businesses Under $1M Revenue (% of Total)', 'loan dollars',
     'went to businesses with revenue under $1 million'),
    ('Amount to Low Income Tracts (% of Classified Amount)', 'loan dollars with a tract income level',
     'were in low-income census tracts'),
    ('Amount to Moderate Income Tracts (% of Classified Amount)', 'loan dollars with a tract income level',
     'were in moderate-income census tracts'),
    ('Amount to Middle- or Upper-Income Tracts (% of Classified Amount)', 'loan dollars with a tract income level',
     'were in middle- or upper-income census tracts'),
)


def _share_claims(fs: FactSet, amount: bool) -> List[Claim]:
    first, last = fs.first_year, fs.last_year
    out = []
    for label, base, what in SHARE_CLAIMS:
        if label.startswith('Amount') != amount:
            continue
        key = f'share.{slug(label)}'
        f = fs.get(f'{key}.{last}')
        if f is None or f.small:
            continue
        tract = 'Tracts' in label
        out.append(Claim(f'{key}.share', (f"In {last}, {f.display} of {base} {what}.",
                                          f"Of {base}, {f.display} {what} in {last}."),
                         priority=10 if ('LMI' in label or 'Revenue' in label) else 5,
                         lead='LMI' in label or 'Revenue' in label))
        start = TRACT_BOUNDARY_YEAR if tract and crosses_tract_boundary(first, last) else first
        a = fs.get(f'{key}.{start}')
        if a is None or a.small or start == last or abs(float(f.value) - float(a.value)) < 2.0:
            continue
        # 30 or more loans in the group at both ends (share times that year's
        # loans), not 30 in the county (Codex, 2026-12-06).
        if min(float(a.value) * (a.n or 0), float(f.value) * (f.n or 0)) / 100 < SMALL_SAMPLE:
            continue
        word = 'rose' if f.value > a.value else 'fell'
        out.append(Claim(f'{key}.change', (
            f"The share of {base} that {what} {word} from {a.display} in {start} to {f.display} in {last}.",
            f"Between {start} and {last}, the share of {base} that {what} {word} from {a.display} to {f.display}.",
        ), priority=abs(float(f.value) - float(a.value)) / 2))
    return out


def _compare_claims(fs: FactSet, state_name: str, amount: bool) -> List[Claim]:
    """Section 3 claims from the shared comparison claims: the county beside
    the rest of its metro, its state (not for DC) and the nation."""
    last, metro = fs.last_year, fs.reference.get('metro')
    state = '' if fs.reference.get('dc') else state_name
    total = (area_total_claim(fs, TOTAL_AMOUNT, f"Small business loans in {fs.place} totaled {{county}} in {last}",
                              metro, state) if amount else
             area_total_claim(fs, TOTAL_LOANS, f"Lenders reported {{county}} small business loans in {fs.place} in {last}",
                              metro, state))
    specs = [s for s in COMPARE_CLAIMS if s[0].startswith('Amount') == amount]
    return total + area_share_claims(fs, specs, fs.place, metro, state, last)


def _compare_heading(fs: FactSet, what: str) -> str:
    words = comparison_wording(bool(fs.reference.get('dc')), fs.reference.get('metro'))
    return f"Table: {what}, {'DC' if fs.reference.get('dc') else 'county'} beside {words['areas']}"


def report_claims(fs: FactSet, state_name: str, result: Optional[Dict[str, Any]] = None) -> List[ClaimSection]:
    first, last = fs.first_year, fs.last_year
    note = T.census_note(fs.years)
    tot_n = [total_claim('loans.total', 'small business loans', fs.place, fs.get(f'loans.{first}'),
                         fs.get(f'loans.{last}'), fs.get('loans.change'))] \
        if fs.get(f'loans.{first}') and fs.get(f'loans.{last}') and first != last else []
    tot_a = [total_claim('amount.total', 'the dollar amount of small business loans', fs.place,
                         fs.get(f'amount.{first}'), fs.get(f'amount.{last}'), fs.get('amount.change'))] \
        if fs.get(f'amount.{first}') and fs.get(f'amount.{last}') and first != last else []
    number, amount = tot_n + _share_claims(fs, False), tot_a + _share_claims(fs, True) + average_claims(fs, state_name)
    by_count = rank_claims('lender_count', [fs.get(f'lender.count.{i}') for i in range(1, 6)], last,
                           'loan', 'loans', 'reported', 'reported the most small business loans') \
        + lender_comparison_claims(fs, result)
    by_amount = rank_claims('lender_amount', [fs.get(f'lender.amount.{i}') for i in range(1, 6)], last,
                            '', '', 'reported', 'reported the largest dollar amount', amount=True) \
        + lender_size_claims(result, last)
    sections = [
        ClaimSection('county_summary_number_discussion', 'Table 1: number of small business loans by year',
                     number, note=note),
        ClaimSection('county_summary_amount_discussion', 'Table 2: dollar amount of small business loans by year',
                     amount, note=note),
        ClaimSection('comparison_number_discussion', _compare_heading(fs, 'number of loans'),
                     _compare_claims(fs, state_name, False), max_claims=3),
        ClaimSection('comparison_amount_discussion', _compare_heading(fs, 'loan dollars'),
                     _compare_claims(fs, state_name, True), max_claims=3),
        ClaimSection('top_lenders_number_discussion', f'Table: lenders with the most loans in {last}', by_count,
                     default=4, max_claims=6, paragraphs=3),
        ClaimSection('top_lenders_amount_discussion', f'Table: lenders with the largest dollar amounts in {last}',
                     by_amount, default=3, max_claims=5),
        ClaimSection('hhi_trends_discussion', 'Chart: market concentration (HHI), county and statewide',
                     hhi_claims(fs, 'small business lending')),
    ]
    head = overview_claims(fs, sections, state_name)
    return [ClaimSection('overview', 'the report overview, read first', head, paragraphs=3, default=8, max_claims=8,
                         min_claims=6, must='overview.total')] + sections


# ---- deeper narratives (Jay, 2026-12-07) ----------------------------------------
# The same two layers as LendSight: code writes comparison sentences the
# tables do not spell out (average loan size, lenders against the county), and
# the model writes a checked "What this means" paragraph under each section.

DOMAIN = Domain(
    reader="small business lending",
    pattern=("which businesses and neighborhoods are getting loans here and which are\n  not, and why a reader "
             "would care that small business lending reaches some businesses or neighborhoods\n  more than others"),
    exceptions='"the lenders that made the most loans" (the table\'s title)',
    state_rule=("- Say how the county compares with the state only through the placeholders; never in your own "
                "words.\n"),
    no_people="the report counts loans",
    whole="small business lending as a whole",
    example_level="held a smaller share of loans in the county than across the state",
    example_extra="compared with the statewide share",
    terms_example=("what a low- or moderate-income census tract is, what a business\n  with revenue under "
                   "$1 million is, why loan size matters to a small business. On loan size, "
                   "say only that loans at the lower end of the range may help shops and young firms cover "
                   "payroll, inventory or equipment, and that loans near the top of the range may fund "
                   "expansions or property for established firms; always with \"may\", never as fact"),
    lenders=("- for lenders, why it matters which lenders a community's businesses depend on, and what it\n  "
             "means that some lenders make many small loans while others make fewer, larger ones."),
)

# Lenders the comparisons cover: the ten with the most loans, the page's own
# default table (the PDF shows twenty, which includes them).
LENDER_SET = 10


def _about(dollars: float) -> str:
    """A dollar average in round words: about $24,000; about $1.2M."""
    if dollars >= 1_000_000:
        return f"about {format_money(dollars)}"
    if dollars >= 10_000:
        return f"about ${round_half_up(dollars / 1000) * 1000:,}"
    return f"about ${round_half_up(dollars / 100) * 100:,}"


def _place(fs: FactSet, state_name: str) -> str:
    return f"{fs.place}, {state_name}" if state_name and state_name not in fs.place and fs.place != state_name else fs.place


def average_claims(fs: FactSet, state_name: str) -> List[Claim]:
    """The average loan, dollars over loans: the county beside the state and
    the nation in the last year, and the county's own change. Each average
    rests on 30 or more loans."""
    first, last = fs.first_year, fs.last_year
    out = []

    def avg(place):
        n = fs.get(f'compare.{place}.{slug(TOTAL_LOANS)}')
        d = fs.get(f'compare.{place}.{slug(TOTAL_AMOUNT)}')
        if n is None or d is None or not n.value or n.value < SMALL_SAMPLE:
            return None
        return float(d.value) / float(n.value)

    c, s, n = avg('county'), avg('state'), avg('national')
    if c is not None and s is not None and n is not None:
        out.append(Claim('average.compare', (
            f"In {last}, the average small business loan in {fs.place} was {_about(c)}, against {_about(s)} in "
            f"{state_name} and {_about(n)} nationally.",
            f"The average small business loan in {fs.place} in {last}, {_about(c)}, compares with {_about(s)} in "
            f"{state_name} and {_about(n)} nationally.",
        ), priority=9, lead=True))
    la, lb = fs.get(f'loans.{first}'), fs.get(f'loans.{last}')
    da, db = fs.get(f'amount.{first}'), fs.get(f'amount.{last}')
    if first != last and all(f is not None and f.value for f in (la, lb, da, db)) \
            and min(la.value, lb.value) >= SMALL_SAMPLE:
        a, b = float(da.value) / float(la.value), float(db.value) / float(lb.value)
        if _about(a) != _about(b):
            word = 'rose' if b > a else 'fell'
            out.append(Claim('average.change', (
                f"The average loan in {fs.place} {word} from {_about(a)} in {first} to {_about(b)} in {last}.",
                f"Between {first} and {last}, the average small business loan {word} from {_about(a)} to {_about(b)}.",
            ), priority=8))
    return out


def _top_rows(result: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = [r for r in _rows((result or {}).get('top_lenders_table')) if parse_number(r.get('Num Total')) is not None]
    return sorted(rows, key=lambda r: -parse_number(r.get('Num Total')))[:LENDER_SET]


LMI_LOANS = 'Loans to LMI Tracts (% of Classified Loans)'
REVENUE_LOANS = 'Loans to Businesses Under $1M Revenue (% of Total)'


def lender_measures(fs: FactSet) -> List[Measure]:
    """The lender table's columns with a county figure on the same base: LMI
    tract share of loans with a tract income level, and the share of all
    loans to businesses with revenue under $1 million."""
    last = fs.last_year
    out = []
    lmi = fs.get(f'share.{slug(LMI_LOANS)}.{last}')
    if lmi is not None and not lmi.small:
        out.append(Measure('lmi', 'Lmi Tract', float(lmi.value), lmi.display,
                           'loans with a tract income level that were in low- and moderate-income census tracts',
                           'loans in low- and moderate-income census tracts', exact=False))
    rev = fs.get(f'share.{slug(REVENUE_LOANS)}.{last}')
    if rev is not None and not rev.small:
        out.append(Measure('rev', 'Numsb Under 1M %', float(rev.value), rev.display,
                           'loans that went to businesses with revenue under $1 million',
                           'loans to businesses with revenue under $1 million', exact=False))
    return out


def lender_comparison_claims(fs: FactSet, result: Optional[Dict[str, Any]]) -> List[Claim]:
    """How the ten lenders with the most loans compare with all lenders in the
    county, from the table's own columns."""
    rows = _top_rows(result)
    if not rows:
        return []
    measures = lender_measures(fs)
    lenders = lender_rows(rows, measures, total_col='Num Total')
    return lender_market_claims(lenders, measures, f"the {T.ap(len(lenders))} lenders with the most loans",
                                fs.last_year)


def lender_size_claims(result: Optional[Dict[str, Any]], year: int) -> List[Claim]:
    """The spread of average loan size among the lenders with the most loans:
    some make many small loans, others fewer, larger ones."""
    rows = _top_rows(result)
    avgs = []
    for r in rows:
        n, d = parse_number(r.get('Num Total')), parse_number(r.get('Amt Total'))
        name = str(r.get('Lender Name') or '').strip()
        if n and n >= SMALL_SAMPLE and d is not None and name:
            avgs.append((float(d) / float(n), name))
    if len(avgs) < 3:
        return []
    avgs.sort()
    (lo, lo_name), (hi, hi_name) = avgs[0], avgs[-1]
    if _about(lo) == _about(hi) or _about(avgs[1][0]) == _about(lo) or _about(avgs[-2][0]) == _about(hi):
        return []                      # a tie at either end, as the reader sees it
    among = (f"the {T.ap(len(rows))} lenders with the most loans" if len(avgs) == len(rows) else
             f"the {T.ap(len(avgs))} of the {T.ap(len(rows))} lenders with the most loans that made "
             f"{SMALL_SAMPLE} or more")
    return [Claim('lender_amount.average_range', (
        f"Among {among}, the average loan in {year} ran from {_about(lo)} at {lo_name} to {_about(hi)} at "
        f"{hi_name}.",
        f"In {year}, {lo_name} made the smallest loans on average among {among}, {_about(lo)}, and {hi_name} "
        f"the largest, {_about(hi)}.",
    ), priority=9, lead=True, kind='lender')]


def overview_intro(fs: FactSet, state_name: str) -> str:
    """What the report covers and its sources. Fixed text, so always true."""
    first, last = fs.first_year, fs.last_year
    span = f"from {first} through {last}" if first != last else f"in {last}"
    dc = fs.place == 'DC'
    # Washington, DC on first mention (Jay, 2026-12-09); DC has no state comparison.
    place = 'Washington, DC' if dc else _place(fs, state_name)
    areas = comparison_wording(dc, fs.reference.get('metro'))['areas']
    compares = f"how {'DC' if dc else 'the county'} compares with {areas}"
    return (f"This report describes small business lending in {place}, {span}. It counts business loans of "
            "$1 million or less that banks reported under the Community Reinvestment Act (CRA), data the "
            "Federal Financial Institutions Examination Council (FFIEC) publishes each year. Only banks above a "
            "size set by regulators must report, so the data leave out loans from smaller banks, credit unions "
            "and lenders that are not banks. The report shows how many loans were made and for how much, how "
            "much went to businesses with revenue under $1 million and to low- and moderate-income "
            f"neighborhoods, {compares}, and which lenders made the most loans.")


def overview_total_claim(fs: FactSet, state_name: str) -> Optional[Claim]:
    """The change in the number of loans and in dollars, as whole percentages
    computed from the endpoints."""
    first, last = fs.first_year, fs.last_year
    la, lb = fs.get(f'loans.{first}'), fs.get(f'loans.{last}')
    if not (la and lb) or first == last or not la.value:
        return None

    def change(a, b):
        if a.value == b.value:
            return "stayed the same"
        pct = round_half_up(abs(float(b.value) - float(a.value)) / float(a.value) * 100)
        word = 'rose' if b.value > a.value else 'fell'
        return f"{word} {pct}%" if pct >= 1 else f"{word} less than 1%"

    place = _place(fs, state_name)
    place = place + ("," if "," in place else "")
    da, db = fs.get(f'amount.{first}'), fs.get(f'amount.{last}')
    dollars = f", and the dollars lent {change(da, db)}" if da and db and da.value else ""
    return Claim('overview.total', (
        f"Between {first} and {last}, the number of small business loans in {place} {change(la, lb)}{dollars}. "
        f"The rest of this report looks at which businesses and neighborhoods received those loans and which "
        f"lenders made them.",
    ), priority=20, lead=True)


HHI_PLAIN = {
    "unconcentrated": "Small business lending here was spread across many lenders rather than held by a few.",
    "moderately concentrated": "Small business lending here had moderate concentration: a few large lenders held "
                               "a sizable part of the market.",
    "highly concentrated": "Small business lending here had high concentration: a few lenders held most of the "
                           "market.",
}


def overview_claims(fs: FactSet, sections: List[ClaimSection], state_name: str) -> List[Claim]:
    """The overview's pool: the headline change, the average loan beside the
    state, the shares to smaller businesses and to low- and moderate-income
    tracts, the leading lenders and the market's concentration in plain words."""
    by_id = {c.id: c for sec in sections for c in sec.claims}
    out = []
    total = overview_total_claim(fs, state_name)
    if total:
        out.append(total)
    for cid in ('average.compare', 'average.change', f'compare.{slug(REVENUE_LOANS)}',
                f'share.{slug(LMI_LOANS)}.share', f'share.{slug(LMI_LOANS)}.change',
                'lender_count.leader', 'lender_amount.leader', 'lender_amount.average_range'):
        if by_id.get(cid) is not None:
            out.append(by_id[cid])
    hhi = fs.get(f'hhi.{fs.last_year}')
    if hhi is not None and isinstance(hhi.value, (int, float)) and 0 < float(hhi.value) <= 10000:
        out.append(Claim('overview.hhi', (
            # Its year, so it may stand anywhere in a paragraph (2026-12-07).
            f"In {fs.last_year}, " + HHI_PLAIN[hhi_band(hhi.value)][0].lower() + HHI_PLAIN[hhi_band(hhi.value)][1:],),
            priority=8))
    return out


# The groups a "What this means" paragraph may point at, by placeholder:
# (row label, placeholder, the words for the group, its verb). Each group is a
# subject that reads on its own ("low-income census tracts held a smaller
# share of loans in the county than across Arizona"), 2026-12-07.
SUMMARY_GROUPS = (
    ('Loans Under $100K (% of Total)', 'small', ('loans under $100,000', 'small loans'), 'made up'),
    (REVENUE_LOANS, 'rev', ('businesses with revenue under $1 million', 'smaller businesses'), 'received'),
    (LMI_LOANS, 'lmi', ('low- and moderate-income census tracts', 'low- and moderate-income neighborhoods'),
     'held'),
    ('Amount Under $100K (% of Total)', 'small', ('loans under $100,000', 'small loans'), 'made up'),
    ('Amount to Businesses Under $1M Revenue (% of Total)', 'rev',
     ('businesses with revenue under $1 million', 'smaller businesses'), 'received'),
    ('Amount to LMI Tracts (% of Classified Amount)', 'lmi',
     ('low- and moderate-income census tracts', 'low- and moderate-income neighborhoods'), 'held'),
)
COMPARE_GROUPS = (
    ('Loans Under $100K (% of Total)', 'small', ('loans under $100,000', 'small loans'), 'made up'),
    (REVENUE_LOANS, 'rev', ('businesses with revenue under $1 million', 'smaller businesses'), 'received'),
    ('Loans to Low Income Tracts (% of Classified Loans)', 'low',
     ('low-income census tracts', 'low-income neighborhoods'), 'held'),
    ('Loans to Moderate Income Tracts (% of Classified Loans)', 'moderate',
     ('moderate-income census tracts', 'moderate-income neighborhoods'), 'held'),
    ('Amount Under $100K (% of Total)', 'small', ('loans under $100,000', 'small loans'), 'made up'),
    ('Amount to Businesses Under $1M Revenue (% of Total)', 'rev',
     ('businesses with revenue under $1 million', 'smaller businesses'), 'received'),
    ('Amount to Low Income Tracts (% of Classified Amount)', 'low',
     ('low-income census tracts', 'low-income neighborhoods'), 'held'),
    ('Amount to Moderate Income Tracts (% of Classified Amount)', 'moderate',
     ('moderate-income census tracts', 'moderate-income neighborhoods'), 'held'),
)

FOCUS = {
    'county_summary_number_discussion': (
        "What the kinds of loans in the table are, in everyday words (a loan under $100,000, a business with "
        "revenue under $1 million, a low- or moderate-income neighborhood), and how to read the share rows "
        "from one year to the next."),
    'county_summary_amount_discussion': (
        "Why the dollars can tell a different story from the number of loans: a few large loans can carry much "
        "of the money while most loans are small, so the two tables are read side by side."),
    'comparison_number_discussion': (
        "How to read the county beside the state and the nation, and that a county's own mix of businesses and "
        "neighborhoods shapes its shares, so a share above or below the state's describes the county; it "
        "does not grade it."),
    'comparison_amount_discussion': (
        "What it means for local businesses when the county's lending dollars lean toward small or large "
        "loans compared with the state."),
    'top_lenders_number_discussion': (
        "Why it matters which lenders make a county's small business loans: lenders differ in loan size and "
        "in which businesses and neighborhoods they reach, and a reader can set each lender's row beside the "
        "county as a whole."),
    'top_lenders_amount_discussion': (
        "Why the lenders that make the most loans are not always the ones that lend the most dollars: some "
        "make many small loans, such as business credit cards, and others make fewer, larger loans."),
    'hhi_trends_discussion': (
        "What market concentration means in plain words: whether small business lending is spread across many "
        "lenders or held by a few, and what that means for a business shopping for a loan."),
}


def _band(fs: FactSet) -> str:
    """The DOJ/FTC band in the last year with an HHI, for the concentration
    paragraph's check (2026-12-07)."""
    years = [y for y in fs.years if fs.get(f'hhi.{y}') is not None]
    v = fs.get(f'hhi.{years[-1]}').value if years else None
    return hhi_band(v) if isinstance(v, (int, float)) and 0 < float(v) <= 10000 else ''


def explain_items(fs: FactSet, sections: List[ClaimSection], texts: Dict[str, Composed],
                  state_name: str) -> List[ExplainItem]:
    """One plain-words paragraph request per section, with the directions code
    allows it to state: in the summary tables, which shares rose or fell; in
    the comparison tables, which county shares were above or below the
    state's."""
    by_key = {s.key: s for s in sections}
    last = fs.last_year
    state = state_name or 'the state'
    items = []

    def trend_dirs(sec, amount):
        changes = {c.id: c for c in sec.claims}
        out = []
        for label, token, words, verb in SUMMARY_GROUPS:
            if label.startswith('Amount') != amount:
                continue
            claim = changes.get(f'share.{slug(label)}.change')
            if claim is None:
                continue
            trend = 'up' if ' rose from ' in claim.variants[0] else 'down' if ' fell from ' in claim.variants[0] else ''
            if not trend:
                continue
            what = 'loan dollars' if amount else 'loans'
            out.append(Direction(words, '', trend, token=token, trend_text={
                'up': f"{verb} a larger share of {what} at the end of the period than at the start",
                'down': f"{verb} a smaller share of {what} at the end of the period than at the start"}))
        return out

    def level_dirs(amount):
        what = 'loan dollars' if amount else 'loans'
        out = []
        for label, token, words, verb in COMPARE_GROUPS:
            if label.startswith('Amount') != amount:
                continue
            c, s = fs.get(f'compare.county.{slug(label)}'), fs.get(f'compare.state.{slug(label)}')
            if c is None or s is None or c.small:
                continue
            level = {'above': 'above', 'below': 'below', 'about the same as': 'same'}.get(
                compare_word(c.value, s.value), '')
            if level:
                out.append(Direction(words, level, token=token, level_text={
                    'below': f"{verb} a smaller share of {what} in the county than across {state}",
                    'above': f"{verb} a larger share of {what} in the county than across {state}",
                    'same': f"{verb} about the same share of {what} in the county as across {state}"}))
        return out

    plan = (('county_summary_number_discussion', lambda sec: trend_dirs(sec, False)),
            ('county_summary_amount_discussion', lambda sec: trend_dirs(sec, True)),
            ('comparison_number_discussion', lambda sec: level_dirs(False)),
            ('comparison_amount_discussion', lambda sec: level_dirs(True)),
            ('top_lenders_number_discussion', lambda sec: []),
            ('top_lenders_amount_discussion', lambda sec: []),
            ('hhi_trends_discussion', lambda sec: []))
    for key, dirs in plan:
        sec, text = by_key.get(key), texts.get(key)
        if sec is None or text is None or not text.text.strip():
            continue
        mixed = False
        if key == 'top_lenders_number_discussion':
            below = [c for c in sec.claims if c.id.endswith('.below')]
            mixed = bool(below) and all('Every one of' not in c.variants[0] for c in below)
        items.append(ExplainItem(key, sec.heading, text.text, dirs(sec), focus=FOCUS[key], lenders_mixed=mixed,
                                 concentration=key == 'hhi_trends_discussion', band=_band(fs)))
    return items


WEAVE_DEFINITIONS = {
    "def_loan": ("a small business loan here is a business loan of $1 million or less reported under the "
                 "Community Reinvestment Act"),
    "def_revenue": "a business with revenue under $1 million is the smaller kind of firm the data singles out",
    "def_lmi_tract": ("a low- or moderate-income census tract is a neighborhood-sized area where the median "
                      "family income is below 80% of the area's"),
}
WEAVE_ABOUT = {
    'county_summary_number_discussion': "The table counts small business loans in the county by year, by loan "
                                        "size, by business revenue and by neighborhood income.",
    'county_summary_amount_discussion': "The table gives the dollars lent in small business loans by year, by "
                                        "loan size, by business revenue and by neighborhood income.",
    'comparison_number_discussion': "The table sets the county's loans beside the state's and the nation's for "
                                    "the latest year.",
    'comparison_amount_discussion': "The table sets the county's loan dollars beside the state's and the "
                                    "nation's for the latest year.",
    'top_lenders_number_discussion': "The table ranks lenders by the number of small business loans they made.",
    'top_lenders_amount_discussion': "The table ranks lenders by the dollars they lent in small business loans.",
    'hhi_trends_discussion': "The section measures how concentrated small business lending is among lenders, "
                             "with the HHI.",
}


def all_weave_sections(fs: FactSet, sections: List[ClaimSection], names: List[str],
                       state_name: str) -> List[WeaveSection]:
    """A woven-narrative request for every section of the report, each built
    from that section's code-written statements."""
    common = {'year': str(fs.last_year), 'first_year': str(fs.first_year), 'place': _place(fs, state_name)}
    out = []
    for sec in sections:
        if sec.key == 'overview':
            made = statements_section(sec, common, "This is the report's overview, read first: what the whole "
                                      "report found.", OVERVIEW_ANGLE, {}, names, 'overview.total', 12)
        else:
            defs = hhi_definitions('lender', 'lending') if sec.key == 'hhi_trends_discussion' else WEAVE_DEFINITIONS
            made = statements_section(sec, common, WEAVE_ABOUT.get(sec.key, ''), FOCUS.get(sec.key, ''), defs,
                                      names, '', 10)
        if made is not None:
            out.append(made)
    return out


def build_narratives(result: Dict[str, Any], county_name: str, state_name: str, years: List[int],
                     analyzer: Optional[BizSightAnalyzer] = None) -> Dict[str, Any]:
    """Every narrative key the page and PDF read. Code writes every factual
    sentence; the model, when available, chooses and orders them
    (section_sources "ai"), otherwise code's own selection is used ("template")."""
    # Lender names in proper case, as the tables show them (Jay, 2026-12-07:
    # the narrative printed "AMERICAN EXPRESS" where a stored result held the
    # filed name). proper_case leaves a name that is already mixed case alone.
    lenders = [dict(r, **{'Lender Name': proper_case(r.get('Lender Name'))}) if r.get('Lender Name') else r
               for r in _rows(result.get('top_lenders_table'))]
    result = dict(result, top_lenders_table=lenders)
    county_name, state_name = _text_names(county_name, state_name)
    fs = build_facts(result, county_name, state_name, years)
    sections = report_claims(fs, state_name, result)
    # Code's own selection of its sentences: what a section shows when the
    # model is unavailable or its narrative fails a check.
    texts = compose(sections, None, REPORT, fs.place, app='bizsight')
    if analyzer is not None:
        names = [str(r.get('Lender Name')) for r in _rows(result.get('top_lenders_table')) if r.get('Lender Name')]
        try:
            weave_into(texts, analyzer.weave(all_weave_sections(fs, sections, names, state_name)), Composed)
        except Exception as exc:
            # Code's sentences stand; say why, so a broken step is seen.
            print(f"[narrative-weave] bizsight failed: {exc!r}", flush=True)
    overview = texts.pop('overview')
    out = dict(overview_fields(overview_intro(fs, state_name), overview), section_sources=sources(texts),
               section_explanations={})
    out.update({key: r.text for key, r in texts.items()})
    return out
