#!/usr/bin/env python3
"""
LendSight report narrative (Jay, 2026-12-04).

Code writes every section narrative and the Key Findings from fixed
templates, using facts read from the tables the page shows (the display
strings in demographic_overview, income_borrowers, income_tracts,
minority_tracts, top_lenders_detailed and market_concentration). The data are
originated mortgage loans only, never applications, approvals or denials.

The model writes one overview paragraph (two at most) from a short fact
list, through justdata.shared.analysis.narrative.generate: it is validated,
retried once with the violations, and replaced by the template overview if
it still fails. The PDF-only "Trends Analysis" section is gone (its key is
kept, empty, so stored results still render).
"""

from typing import Any, Dict, List, Optional

import pandas as pd

from justdata.shared.analysis.ai_provider import AIAnalyzer, NCRC_STYLE_GUIDE
from justdata.shared.analysis.narrative import templates as T
from justdata.shared.analysis.narrative.facts import (
    Fact, FactSet, hhi_facts, parse_number, rank_facts, round_half_up, share_table_facts, slug)
from justdata.shared.analysis.narrative.generate import (
    OVERVIEW_MAX_TOKENS, OverviewResult, generate_overview, overview_or_template)

REPORT = "mortgage lending report (HMDA originated mortgage loans)"
TERMS = ("HMDA", "LMI", "LMI borrower", "LMI tract", "MMCT", "HHI", "DOJ", "FTC",
         "Bank or Affiliate", "Mortgage Company", "Credit Union")
# A real county's facts hold about 17 percentages (five race groups, three income
# and tract groups, each beside a population share), more than two readable
# paragraphs carry. The overview says above or below the population share and
# leaves the population figure to the tables, and the model follows a stated
# split far better than a count (live-model runs, 2026-12-04).
LAYOUT = ("Exactly two short paragraphs. First paragraph: the change in total loans, then each race and "
          "ethnicity group's share of loans in the last year, saying whether it is above or below that "
          "group's population share. Second paragraph: the shares of loans to LMI borrowers, in LMI census "
          "tracts and in majority-minority census tracts, each above or below its population share, then "
          "the top lenders and market concentration. Do not quote population share figures: the tables "
          "show them.")

# Lender types as the top lenders table shows them (formatting.map_lender_type).
LENDER_TYPES = {"Bank": "Bank or Affiliate", "Bank or Affiliate": "Bank or Affiliate",
                "Mortgage": "Mortgage Company", "Mortgage Company": "Mortgage Company",
                "Credit Union": "Credit Union"}

# Holder phrases for the share tables' row labels.
RACE_HOLDERS = {"Hispanic": "Hispanic borrowers", "Black": "Black borrowers", "White": "White borrowers",
                "Asian": "Asian borrowers", "Native American": "Native American borrowers",
                "Hawaiian/Pacific Islander": "Hawaiian and Pacific Islander borrowers",
                "Multi-Racial": "multiracial borrowers"}
LMI_BORROWERS = "Low to Moderate Income Borrowers"
LMI_TRACTS = "Low to Moderate Income Census Tracts"
MMCT = "Majority Minority Census Tracts"


class LendSightAnalyzer(AIAnalyzer):
    """The one model call LendSight makes: the overview."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('style_guide', NCRC_STYLE_GUIDE)
        kwargs.setdefault('app_name', 'lendsight')
        super().__init__(*args, **kwargs)

    def generate_overview(self, facts: FactSet, fallback) -> OverviewResult:
        return generate_overview(facts, fallback,
                                 lambda prompt: self._call_ai(prompt, max_tokens=OVERVIEW_MAX_TOKENS),
                                 REPORT, TERMS, layout=LAYOUT)


# ---- reading the report tables ---------------------------------------------

def _rows(value) -> List[Dict[str, Any]]:
    if isinstance(value, pd.DataFrame):
        return value.to_dict('records') if not value.empty else []
    return list(value or [])


def _place(counties: List[str]) -> str:
    counties = [str(c) for c in counties or []]
    if len(counties) == 1:
        return counties[0]
    if len(counties) <= 3:
        return T.join(counties)
    return f"the {len(counties)} selected counties"


def _label(row) -> str:
    return str(row.get('Metric', '')).rstrip('*').strip()


def build_facts(report_data: Dict[str, Any], counties: List[str], years: List[int]) -> FactSet:
    """Facts from the tables the page shows, with their display strings."""
    years = sorted(int(y) for y in years)
    fs = FactSet('lendsight', _place(counties), years)
    share_table_facts(fs, 'race', _rows(report_data.get('demographic_overview')), years)
    share_table_facts(fs, 'borrower_income', _rows(report_data.get('income_borrowers')), years)
    share_table_facts(fs, 'tract_income', _rows(report_data.get('income_tracts')), years)
    share_table_facts(fs, 'minority_tracts', _rows(report_data.get('minority_tracts')), years)

    lenders = _rows(report_data.get('top_lenders_detailed'))
    last = years[-1] if years else None
    total_last = fs.get(f'race.total.{last}')
    ranked = sorted(((r.get('Lender Name'), parse_number(r.get('Total Loans')), str(r.get('Total Loans')))
                     for r in lenders if parse_number(r.get('Total Loans')) is not None),
                    key=lambda t: -t[1])
    rank_facts(fs, 'lender', ranked, 'count', last, 'Loans made by lender',
               n=int(total_last.value) if total_last else None, top=5)
    for name, _, _ in ranked[:5]:
        fs.add_name(name)

    mc = _rows(report_data.get('market_concentration'))
    all_loans = next((r for r in mc if str(r.get('Loan Purpose', '')).lower() == 'all loans'), None)
    if all_loans:
        hhi_facts(fs, 'hhi', {y: parse_number(all_loans.get(str(y), all_loans.get(y))) for y in years},
                  'mortgage lending')
    for state in report_data.get('market_concentration_state') or []:
        row = next((r for r in state.get('rows', []) if str(r.get('Loan Purpose', '')).lower() == 'all loans'), None)
        value = parse_number(row.get(str(last), row.get(last))) if row and last else None
        if value is not None:
            whole = round_half_up(value)
            fs.add(Fact(f"hhi.state.{slug(state.get('state', ''))}.{last}",
                        f"Statewide HHI for {state.get('state', '')}, {last}", whole, f"{whole:,}", "hhi", (last,)))
    return fs


def _overview_subset(fs: FactSet) -> FactSet:
    """A short list for the model: totals and change, last-year shares beside
    their population shares, the top three lenders by loans and the HHI."""
    last, first = fs.last_year, fs.first_year
    keep_ids = {f'race.total.{first}', f'race.total.{last}', 'race.total.change',
                f'hhi.{last}', f'hhi.band.{last}'}
    keep_prefix = (f'borrower_income.{slug(LMI_BORROWERS)}', f'tract_income.{slug(LMI_TRACTS)}',
                   f'minority_tracts.{slug(MMCT)}')

    def keep(f):
        if f.id in keep_ids or (f.id.startswith('lender.count.') and (f.rank or 9) <= 3):
            return True
        # Population figures stay out of the overview (the tables show them); the
        # last-year share fact still says above or below.
        if f.id.startswith('race.') and f.id.endswith(f'.{last}'):
            return True
        return any(f.id == f'{p}.{last}' for p in keep_prefix)
    return fs.subset(keep)


# ---- section text ----------------------------------------------------------

def _group_paragraph(fs: FactSet, key: str, holder: str, base: str = 'loans', verb: str = 'went to',
                     population_noun: str = '') -> str:
    """Last-year share beside the population share, then the first-year share."""
    first, last = fs.first_year, fs.last_year
    share = fs.get(f'{key}.{last}')
    if share is None:
        return ''
    pop = fs.get(f'{key}.population')
    s1 = T.share_vs_population(last, share.display, base, holder, verb,
                               pop.display if pop else '', population_noun, share.compare, n=share.n,
                               subject=holder)
    if share.small:
        return s1
    change = fs.get(f'{key}.change')
    start = fs.get(f'{key}.{first}')
    s2 = ''
    if change is not None and start is not None and first != last:
        if change.small:
            s2 = T.small_sample(holder)
        else:
            a, b = start.value, share.value
            compared = 'higher than' if a > b else 'lower than' if a < b else 'the same as'
            s2 = f"The share was {start.display} in {first}, {compared} in {last}."
            if change.direction in ('up', 'down'):
                s2 += f" It {'rose' if change.direction == 'up' else 'fell'} every year."
    return T.paragraph([s1, s2])


def _total_sentence(fs: FactSet) -> str:
    first, last = fs.first_year, fs.last_year
    a, b, c = fs.get(f'race.total.{first}'), fs.get(f'race.total.{last}'), fs.get('race.total.change')
    if not (a and b):
        return ''
    return T.total_change('originated mortgage loans', fs.place, first, a.display, last, b.display,
                          c.display if c else '', c.direction if c else None, n=c.n if c else b.value)


def _rows_of(fs: FactSet, prefix: str) -> List[str]:
    """Share-row keys of one table, in table order."""
    keys = []
    for f in fs.facts:
        if f.id.startswith(prefix + '.') and not f.id.startswith(prefix + '.total.'):
            key = f.id.rsplit('.', 1)[0]
            if key not in keys:
                keys.append(key)
    return keys


def demographic_text(fs: FactSet) -> str:
    blocks = [_total_sentence(fs)]
    for key in _rows_of(fs, 'race'):
        label = fs.get(f'{key}.{fs.last_year}')
        if label is None:
            continue
        group = label.label.split(',')[0]
        holder = RACE_HOLDERS.get(group, f"{group} borrowers")
        blocks.append(_group_paragraph(fs, key, holder, population_noun=f"{group} share of the population"))
    blocks.append("Shares of loans by race and ethnicity use loans with race or ethnicity data as the base.")
    return T.paragraphs(blocks)


def _table_text(fs: FactSet, prefix: str, holders: Dict[str, str], verb: str, population_noun: str,
                note: str = '') -> str:
    blocks = []
    for key in _rows_of(fs, prefix):
        f = fs.get(f'{key}.{fs.last_year}')
        if f is None:
            continue
        label = f.label.split(',')[0]
        holder = holders.get(label)
        if holder is None:
            continue
        blocks.append(_group_paragraph(fs, key, holder, verb=verb, population_noun=population_noun))
    blocks.append(note)
    return T.paragraphs(blocks)


def income_borrowers_text(fs: FactSet) -> str:
    holders = {LMI_BORROWERS: "LMI borrowers", "Low Income Borrowers": "low-income borrowers",
               "Moderate Income Borrowers": "moderate-income borrowers"}
    return _table_text(fs, 'borrower_income', holders, 'went to', "share of the population in that income group")


def income_tracts_text(fs: FactSet) -> str:
    holders = {LMI_TRACTS: "LMI census tracts", "Low Income Census Tracts": "low-income census tracts",
               "Moderate Income Census Tracts": "moderate-income census tracts"}
    return _table_text(fs, 'tract_income', holders, 'were in', "share of the area's census tracts",
                       T.census_note(fs.years))


def minority_tracts_text(fs: FactSet) -> str:
    holders = {MMCT: "majority-minority census tracts"}
    for key in _rows_of(fs, 'minority_tracts'):
        f = fs.get(f'{key}.{fs.last_year}')
        if f and f.label.startswith('High Minority Census Tracts'):
            holders[f.label.split(',')[0]] = "the quarter of tracts with the highest minority shares"
    return _table_text(fs, 'minority_tracts', holders, 'were in', "share of the area's census tracts",
                       T.census_note(fs.years))


def neighborhood_text(fs: FactSet) -> str:
    last = fs.last_year
    parts = []
    for key, holder, verb in ((f'borrower_income.{slug(LMI_BORROWERS)}', 'LMI borrowers', 'went to'),
                              (f'tract_income.{slug(LMI_TRACTS)}', 'LMI census tracts', 'were in'),
                              (f'minority_tracts.{slug(MMCT)}', 'majority-minority census tracts', 'were in')):
        f = fs.get(f'{key}.{last}')
        if f is not None and not f.small:
            parts.append(f"{f.display} {verb} {holder}")
    if not parts:
        return ''
    return T.paragraphs([f"Of all loans in {last}, {T.join(parts)}.",
                         "These categories overlap: a loan to an LMI borrower can also be in an LMI tract or a "
                         "majority-minority tract.", T.census_note(fs.years)])


def lenders_text(fs: FactSet, report_data: Dict[str, Any]) -> str:
    last = fs.last_year
    top = [fs.get(f'lender.count.{i}') for i in range(1, 6)]
    top = [f for f in top if f is not None]
    if not top:
        return ''
    first = top[0]
    s1 = T.top_by('count', first.entity, f"{T.ap(first.display)} loans", last, place=fs.place, n=first.n)
    if first.small:
        return s1
    s2 = T.ranked_list([(f.entity, f"{T.ap(f.display)} loans") for f in top[1:]], 'count', last)
    lenders = _rows(report_data.get('top_lenders_detailed'))[:10]
    counts = {}
    for r in lenders:
        t = str(r.get('Lender Type') or '').strip()
        if t in LENDER_TYPES:
            counts[LENDER_TYPES[t]] = counts.get(LENDER_TYPES[t], 0) + 1
    s3 = ''
    if counts:
        items = [f"{T.ap(n)} {'was' if n == 1 else 'were'} {t}"
                 for t, n in sorted(counts.items(), key=lambda kv: -kv[1])]
        s3 = f"By lender type, of the {T.ap(len(lenders))} lenders with the most loans in {last}, {T.join(items)}."
    return T.paragraphs([T.paragraph([s1, s2]), s3])


def concentration_text(fs: FactSet, report_data: Dict[str, Any]) -> str:
    last, first = fs.last_year, fs.first_year
    latest = fs.get(f'hhi.{last}')
    if latest is None:
        return ''
    start = fs.get(f'hhi.{first}')
    direction = fs.get('hhi.direction')
    blocks = [T.paragraph([T.hhi(last, latest.value, fs.place, 'mortgage lending'), T.hhi_bands()]),
              T.hhi_change(first, start.value if start else None, last, latest.value,
                           direction.direction if direction else None)]
    for state in report_data.get('market_concentration_state') or []:
        row = next((r for r in state.get('rows', []) if str(r.get('Loan Purpose', '')).lower() == 'all loans'), None)
        if row:
            blocks.append(T.county_vs_state(last, latest.value, parse_number(row.get(str(last), row.get(last))),
                                            state.get('state', '')))
    return T.paragraphs(blocks)


def key_findings_text(fs: FactSet) -> str:
    """Bullets ("\u2022 **Title:** sentence") from the same facts as the sections."""
    last = fs.last_year
    items = [("Total loans", _total_sentence(fs))]
    lender = fs.get('lender.count.1')
    if lender:
        items.append(("Most loans", T.top_by('count', lender.entity, f"{T.ap(lender.display)} loans", last, n=lender.n)))
    for key, title, holder, verb, noun in (
            (f'borrower_income.{slug(LMI_BORROWERS)}', 'LMI borrowers', 'LMI borrowers', 'went to',
             'share of the population in that income group'),
            (f'tract_income.{slug(LMI_TRACTS)}', 'LMI tracts', 'LMI census tracts', 'were in',
             "share of the area's census tracts"),
            (f'minority_tracts.{slug(MMCT)}', 'Majority-minority tracts', 'majority-minority census tracts',
             'were in', "share of the area's census tracts")):
        f, pop = fs.get(f'{key}.{last}'), fs.get(f'{key}.population')
        if f:
            items.append((title, T.share_vs_population(last, f.display, 'loans', holder, verb,
                                                       pop.display if pop else '', noun, f.compare, n=f.n,
                                                       subject=holder)))
    hhi = fs.get(f'hhi.{last}')
    if hhi:
        items.append(("Market concentration", T.hhi(last, hhi.value, fs.place, 'mortgage lending')))
    return "\n".join(f"\u2022 **{title}:** {text}" for title, text in items if text)


def template_overview(fs: FactSet) -> str:
    last = fs.last_year
    parts = [_total_sentence(fs)]
    lender = fs.get('lender.count.1')
    if lender:
        parts.append(T.top_by('count', lender.entity, f"{T.ap(lender.display)} loans", last, n=lender.n))
    f = fs.get(f'borrower_income.{slug(LMI_BORROWERS)}.{last}')
    if f:
        parts.append(T.share_vs_population(last, f.display, 'loans', 'LMI borrowers', n=f.n,
                                           subject='LMI borrowers'))
    return T.paragraph(parts)


def build_narratives(report_data: Dict[str, Any], counties: List[str], years: List[int],
                     analyzer: Optional[LendSightAnalyzer] = None) -> Dict[str, Any]:
    """Every narrative key the page, PDF and stored results use. Only
    "overview" can come from the model; overview_source says which."""
    fs = build_facts(report_data, counties, years)
    result = overview_or_template(analyzer, _overview_subset(fs), lambda: template_overview(fs))
    return {
        'overview': result.text,
        'overview_source': result.source,
        'key_findings': key_findings_text(fs),
        'demographic_overview_discussion': demographic_text(fs),
        'income_borrowers_discussion': income_borrowers_text(fs),
        'income_tracts_discussion': income_tracts_text(fs),
        'minority_tracts_discussion': minority_tracts_text(fs),
        'income_neighborhood_discussion': neighborhood_text(fs),
        'top_lenders_detailed_discussion': lenders_text(fs, report_data),
        'market_concentration_discussion': concentration_text(fs, report_data),
        'trends_analysis': '',
        'table_introductions': {},
        'table_narratives': {},
    }
