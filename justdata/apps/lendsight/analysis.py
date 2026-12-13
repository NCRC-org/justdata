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

from justdata.shared.utils.geo_data import place_in_text
from typing import Any, Dict, List, Optional

import re

import pandas as pd

from justdata.shared.analysis.ai_provider import AIAnalyzer, NCRC_STYLE_GUIDE
from justdata.shared.analysis.narrative import templates as T
from justdata.shared.analysis.narrative.facts import (
    SMALL_SAMPLE, Fact, FactSet, hhi_facts, keywords, parse_number, rank_facts, round_half_up, share_table_facts,
    slug)
from justdata.apps.lendsight.minority_borrowers import MINORITY_KEY, minority_facts
from justdata.shared.analysis.narrative.claims import (
    CLAIMS_MAX_TOKENS, Claim, ClaimSection, Composed, ap, compose, hhi_claims, plural, rank_claims,
    share_claims, sources, total_claim)
from justdata.shared.analysis.narrative.glossary import hhi_band
from justdata.shared.analysis.narrative.claims import TRACT_BOUNDARY_YEAR, crosses_tract_boundary
from justdata.shared.analysis.narrative.weave import (
    OVERVIEW_ANGLE, VERIFY_EFFORT, VERIFY_MAX_TOKENS, VERIFY_MODEL, WEAVE_EFFORT, WEAVE_LAST_EFFORT, WEAVE_MAX_TOKENS, WEAVE_MODEL, Group, WeaveSection,
    hhi_definitions, overview_fields, statements_section, weave, weave_into)
from justdata.shared.analysis.narrative.explain import (
    EXPLAIN_MAX_TOKENS, ExplainItem, directions_from, explain)
from justdata.shared.analysis.narrative.compare import (
    Measure, lender_market_claims, lender_rows, lender_type_share_claims, ratio_claims, top_share_claim)
from justdata.apps.lendsight import comparison_narrative as CN

REPORT = "mortgage lending report (HMDA originated mortgage loans)"
TERMS = ("HMDA", "LMI", "LMI borrower", "LMI tract", "MMCT", "HHI", "DOJ", "FTC",
         "Bank or Affiliate", "Mortgage Company", "Credit Union")
# A real county's facts hold about 17 percentages (five race groups, three income
# and tract groups, each beside a population share), more than two readable
# paragraphs carry. The overview says above or below the population share and
# leaves the population figure to the tables, and the model follows a stated
# split far better than a count (live-model runs, 2026-12-04).
LAYOUT = ("Exactly two short paragraphs. First paragraph: the change in total loans, then the race and "
          "ethnicity groups named under Lead with, saying whether each is above or below its population "
          "share; do not list every group. Second paragraph: the shares of loans to LMI borrowers, in LMI "
          "census tracts and in majority-minority census tracts, each above or below its population share "
          "where the fact says so, then the lender with the most loans and the market concentration band. "
          "Do not quote population share figures: the tables show them.")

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
    """LendSight's one model call: choosing and ordering the report's claims."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('style_guide', NCRC_STYLE_GUIDE)
        kwargs.setdefault('app_name', 'lendsight')
        super().__init__(*args, **kwargs)

    def compose(self, sections: List[ClaimSection], place: str) -> Dict[str, Composed]:
        """The one model call: choose and order code-written claims."""
        return compose(sections, lambda prompt: self._call_ai(prompt, max_tokens=CLAIMS_MAX_TOKENS),
                       REPORT, place, app='lendsight')

    def weave(self, sections: List[WeaveSection]) -> Dict[str, str]:
        """The woven narratives: Claude Opus 5.5 at low effort writes each
        section's prose with slots; code fills and checks them (2026-12-07)."""
        def write(prompt, effort):
            return self._call_ai(prompt, max_tokens=WEAVE_MAX_TOKENS, model=WEAVE_MODEL, effort=effort)

        def verify(prompt):
            return self._call_ai(prompt, max_tokens=VERIFY_MAX_TOKENS, model=VERIFY_MODEL, effort=VERIFY_EFFORT)
        return weave(sections, write, app='lendsight', verify=verify)

    def explain(self, items: List[ExplainItem], place: str, names: List[str]) -> Dict[str, str]:
        """The second model call: a plain-words paragraph per section, checked."""
        return explain(items, lambda prompt: self._call_ai(prompt, max_tokens=EXPLAIN_MAX_TOKENS),
                       REPORT, place, names)


# ---- reading the report tables ---------------------------------------------

def _rows(value) -> List[Dict[str, Any]]:
    if isinstance(value, pd.DataFrame):
        return value.to_dict('records') if not value.empty else []
    return list(value or [])


def _place(counties: List[str]) -> str:
    # The Census Bureau writes independent cities "Baltimore city"; readers
    # know them as "Baltimore City" (Jay, 2026-12-07).
    counties = [re.sub(r"\b city(?=,|$)", " City", place_in_text(c)) for c in counties or []]
    if len(counties) == 1:
        return counties[0]
    if len(counties) <= 3:
        return T.join(counties)
    return f"the {len(counties)} selected counties"


def _label(row) -> str:
    return str(row.get('Metric', '')).rstrip('*').strip()


def _income_rows(report_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The borrower income table's rows, with its total row's counts set to
    the loans with reported income, the base of its shares (2026-12-07), so
    each share's loan count and the small-sample rule use the right base."""
    rows = [dict(r) for r in _rows(report_data.get('income_borrowers'))]
    base = {str(r.get('year')): r.get('base') for r in (report_data.get('income_exclusions') or [])
            if isinstance(r, dict)}
    for r in rows:
        if _label(r) == 'Total Loans':
            for y, n in base.items():
                if y in r and n is not None:
                    r[y] = f"{int(n):,}"
    return rows


def build_facts(report_data: Dict[str, Any], counties: List[str], years: List[int]) -> FactSet:
    """Facts from the tables the page shows, with their display strings."""
    years = sorted(int(y) for y in years)
    fs = FactSet('lendsight', _place(counties), years)
    share_table_facts(fs, 'race', _rows(report_data.get('demographic_overview')), years)
    share_table_facts(fs, 'borrower_income', _income_rows(report_data), years)
    minority_facts(fs, report_data, years)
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
    # Lender types for the lender section: each top lender's type and how many
    # of the ten largest are each type, as the table's Lender Type column shows.
    type_of = {str(r.get('Lender Name')): LENDER_TYPES.get(str(r.get('Lender Type') or '').strip())
               for r in lenders}
    types = {str(name): type_of.get(str(name)) for name, _, _ in ranked[:10]}
    for i, (name, _, _) in enumerate(ranked[:5], 1):
        if types.get(str(name)):
            fs.add(Fact(f'lender.type.{i}', f'Lender type of {name}', types[str(name)], types[str(name)],
                        'text', entity=str(name)))
    if types:
        fs.add(Fact('lender.table_size', f'Number of lenders in the top lenders table, {last}', len(types),
                    str(len(types)), 'count', (last,) if last else ()))
    counts = {}
    for t in types.values():
        if t:
            counts[t] = counts.get(t, 0) + 1
    for t, n in counts.items():
        fs.add(Fact(f'lender.types.{slug(t)}', f'Lenders of type {t} among the {len(types)} with the most '
                    f'loans in {last}', n, str(n), 'count', (last,) if last else ()))

    # Quartile rows carry their breakpoints in the label ("(34.8%-54.5%)"); the
    # model quoted them as figures. The table shows them; the facts do not.
    for f in fs.facts:
        if f.id.startswith('minority_tracts.'):
            f.label = re.sub(r'\s*\([^)]*\)', '', f.label)
            f.keywords = keywords(f.label)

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
    # Section 3: the county beside the rest of its metro, its state and the nation.
    if len(counties or []) == 1:
        try:
            CN.add_comparison_facts(fs, report_data, counties[0])
        except Exception as exc:
            print(f"[narrative] lendsight comparison facts left out: {exc!r}", flush=True)
    # The FFIEC area figure low- and moderate-income levels compare with.
    from justdata.apps.lendsight.lmi_text import info as lmi_info
    from justdata.shared.reporting.lmi_definition import add_lmi_fact
    add_lmi_fact(fs, lmi_info(report_data))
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
            return f.id in lead or f.id == f'race.total.{last}'
        return any(f.id == f'{p}.{last}' for p in keep_prefix)
    lead = set([i for i in gap_leaders(fs, 'race', last, top=7) if narrated_race(fs, i.split('.')[1])][:2])
    return fs.subset(keep)


def gap_leaders(fs: FactSet, prefix: str, last: int, top: int = 2, min_gap: float = 2.0) -> List[str]:
    """Ids of the last-year share facts furthest from their population share
    (at least min_gap points, with an above or below verdict), largest first."""
    out = []
    for f in fs.usable():
        if not (f.id.startswith(prefix + '.') and f.id.endswith(f'.{last}') and f.unit == 'pct'):
            continue
        pop = fs.get(f.id.rsplit('.', 1)[0] + '.population')
        if pop is not None and f.compare in ('above', 'below') and abs(f.value - pop.value) >= min_gap:
            out.append((abs(f.value - pop.value), f.id))
    return [i for _, i in sorted(out, reverse=True)[:top]]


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
        if label is None or not narrated_race(fs, key[len('race.'):]):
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
    return _table_text(fs, 'tract_income', holders, 'were in', "share of the area's population living in those tracts",
                       T.census_note(fs.years))


def minority_tracts_text(fs: FactSet) -> str:
    holders = {MMCT: "majority-minority census tracts"}
    for key in _rows_of(fs, 'minority_tracts'):
        f = fs.get(f'{key}.{fs.last_year}')
        if f and f.label.startswith('High Minority Census Tracts'):
            holders[f.label.split(',')[0]] = "the quarter of tracts with the highest minority shares"
    return _table_text(fs, 'minority_tracts', holders, 'were in', "share of the area's population living in those tracts",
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
            (f'{MINORITY_KEY}', 'Minority borrowers', 'minority borrowers', 'went to',
             'share of the population who are people of color'),
            (f'tract_income.{slug(LMI_TRACTS)}', 'LMI tracts', 'LMI census tracts', 'were in',
             "share of the area's population living in those tracts"),
            (f'minority_tracts.{slug(MMCT)}', 'Majority-minority tracts', 'majority-minority census tracts',
             'were in', "share of the area's population living in those tracts")):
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


# ---- claims (Jay, 2026-12-06) -------------------------------------------------

RACE_NOUNS = {"White": "White borrowers", "Black": "Black borrowers", "Hispanic": "Hispanic borrowers",
              "Asian": "Asian borrowers", "Native American": "Native American borrowers",
              "Hawaiian/Pacific Islander": "Hawaiian and Pacific Islander borrowers",
              "Multi-Racial": "multiracial borrowers"}
INCOME_NOUNS = {"Low to Moderate Income Borrowers": "low- and moderate-income borrowers",
                "Low Income Borrowers": "low-income borrowers", "Moderate Income Borrowers": "moderate-income borrowers",
                "Middle Income Borrowers": "middle-income borrowers", "Upper Income Borrowers": "upper-income borrowers"}
TRACT_NOUNS = {"Low to Moderate Income Census Tracts": "low- and moderate-income census tracts",
               "Low Income Census Tracts": "low-income census tracts",
               "Moderate Income Census Tracts": "moderate-income census tracts",
               "Middle Income Census Tracts": "middle-income census tracts",
               "Upper Income Census Tracts": "upper-income census tracts"}
MINORITY_NOUNS = {"Majority Minority Census Tracts": "majority-minority census tracts",
                  "Low Minority Census Tracts": "tracts in the lowest minority-share quartile",
                  "Moderate Minority Census Tracts": "tracts in the second minority-share quartile",
                  "Middle Minority Census Tracts": "tracts in the third minority-share quartile",
                  "High Minority Census Tracts": "tracts in the highest minority-share quartile"}
# Quartile cutoffs are set across the whole metro area (CBSA), so a county need
# not have a quarter of its tracts in each (Codex, 2026-12-06).
QUARTILE_NOTE = ("Minority-share quartiles are set from all census tracts in the metro area, so a county "
                 "need not have a quarter of its tracts in each quartile.")
LENDER_TYPE_PLURAL = {"Mortgage Company": ("mortgage company", "mortgage companies"),
                      "Bank or Affiliate": ("bank or bank affiliate", "banks or bank affiliates"),
                      "Credit Union": ("credit union", "credit unions")}


# The narrative names a racial or ethnic group only when it is at least 1% of the
# county's population, from the census figures the report already pulls (Jay,
# 2026-12-10). The tables still show every group.
MIN_NARRATIVE_POPULATION = 1.0


def narrated_race(fs: FactSet, group_slug: str) -> bool:
    """Whether the narrative may name a race group (its slug, e.g. "black")."""
    pop = fs.get(f'race.{group_slug}.population')
    return pop is not None and (parse_number(pop.value) or 0) >= MIN_NARRATIVE_POPULATION


def _groups(fs: FactSet, prefix: str, nouns: Dict[str, str]) -> Dict[str, str]:
    """{fact slug: row name} for a share table's rows that have a noun."""
    out = {}
    for f in fs.facts:
        if f.id.startswith(prefix + '.') and f.id.endswith('.population'):
            name = f.label.split(',')[0].strip()
            if name in nouns:
                out[f.id[len(prefix) + 1:].rsplit('.', 1)[0]] = name
    return out


def _lender_type_claim(fs: FactSet) -> List[Claim]:
    size = fs.get('lender.table_size')
    counts = [(f.label.split('type ')[1].split(' among')[0], int(f.value)) for f in fs.facts
              if f.id.startswith('lender.types.')]
    counts = [(t, n) for t, n in counts if t in LENDER_TYPE_PLURAL]
    if not size or not counts:
        return []
    counts.sort(key=lambda tn: -tn[1])
    parts = [f"{plural(n, *LENDER_TYPE_PLURAL[t])}" for t, n in counts]
    parts = [p.replace("one ", "one was a ", 1) if p.startswith("one ") else p for p in parts]
    verb_parts = [p if " was a " in p else p.replace(" ", " were ", 1) for p in parts]
    return [Claim('lender.types', (
        f"Of the {plural(size.value, 'lender', 'lenders')} with the most loans in {fs.last_year}, "
        f"{T.join(verb_parts)}.",
    ), priority=6, kind='lender')]


# Lenders the comparisons cover: the rows the report's lender table shows.
LENDER_TABLE_ROWS = 20


def lender_measures(fs: FactSet) -> List[Measure]:
    """The lender table's columns that have a market figure to set them
    against. Race groups: those of 5% or more of the population, whose base is
    loans with race or ethnicity data on both sides; income and tract columns:
    a share of all loans on both sides."""
    last = fs.last_year
    out = []
    for group, holder in (('Black', 'Black borrowers'), ('Hispanic', 'Hispanic borrowers'),
                          ('Asian', 'Asian borrowers')):
        share, pop = fs.get(f'race.{slug(group)}.{last}'), fs.get(f'race.{slug(group)}.population')
        if share is None or pop is None or (parse_number(pop.value) or 0) < 5:
            continue
        out.append(Measure(slug(group), f'{group} (%)', float(share.value), share.display,
                           f'loans with race or ethnicity data going to {holder}',
                           f'loans with race or ethnicity data to {holder}', exact=False))
    for key, column, fact, phrase in (
            ('lmib', 'LMIB (%)', f'borrower_income.{slug(LMI_BORROWERS)}', 'loans to low- and moderate-income borrowers'),
            ('lmict', 'LMICT (%)', f'tract_income.{slug(LMI_TRACTS)}', 'loans in low- and moderate-income census tracts'),
            ('mmct', 'MMCT (%)', f'minority_tracts.{slug(MMCT)}', 'loans in majority-minority census tracts')):
        f = fs.get(f'{fact}.{last}')
        if f is not None and not f.small:
            out.append(Measure(key, column, float(f.value), f.display, phrase, phrase))
    return out


def lender_comparison_claims(fs: FactSet, report_data: Optional[Dict[str, Any]]) -> List[Claim]:
    """How the lenders in the table compare with the market and with each
    other, from the table's own columns (2026-12-06)."""
    if not report_data:
        return []
    measures = lender_measures(fs)
    rows = lender_rows(_rows(report_data.get('top_lenders_detailed')), measures)
    rows = sorted(rows, key=lambda r: -r.total)[:LENDER_TABLE_ROWS]
    last = fs.last_year
    among = f"the {len(rows)} lenders with the most loans"
    total = fs.get(f'race.total.{last}')
    for r in rows:
        r.kind = LENDER_TYPES.get(r.kind, r.kind)
    return (top_share_claim(rows, total.value if total else None, last)
            + lender_market_claims(rows, measures, among, last)
            + lender_type_share_claims(rows, measures, among, last))


def too_few_claims(fs: FactSet, prefix: str, whose: str, against: str, tract: bool = False) -> List[Claim]:
    """The statement for a table whose groups all fall under the report's
    30-loan floor: how many loans there were and that no comparison is made."""
    last = fs.last_year
    total = fs.get(f'race.total.{last}')
    if total is None or total.value is None or int(total.value) == 0:
        # No loans at all in the last year (Oglala Lakota County, SD, 2025):
        # say so, so the table's dashes are explained (2026-12-07).
        if not fs.years:
            return []
        return [Claim(f'{prefix}.too_few', (
            f"Lenders reported no home loans in {fs.place} in {last}, so the report makes no comparison of "
            f"{whose}'s share of loans with {against}.",
        ), priority=20, lead=True)]
    n = int(total.value)
    # Only a table with fewer loans than the floor says so. A table left
    # without comparisons for another reason (no population shares) gets no
    # statement: "32,088 loans, too few" would be false (2026-12-07).
    if n >= SMALL_SAMPLE:
        return []
    what = 'home loan' if n == 1 else 'home loans'
    return [Claim(f'{prefix}.too_few', (
        f"In {last}, lenders made {ap(n) if n < 10 else f'{n:,}'} {what} in {fs.place}, too few to compare "
        f"{whose}'s share of loans with {against}. The report makes no comparison on fewer than {SMALL_SAMPLE} "
        f"loans, because a share of so few loans can change sharply with a handful of loans.",
    ), priority=20, lead=True)]


def report_claims(fs: FactSet, report_data: Optional[Dict[str, Any]] = None) -> List[ClaimSection]:
    """Every section's claim pool. Code writes each sentence; the model picks."""
    last = fs.last_year
    note = T.census_note(fs.years)
    race_groups = {k: v for k, v in _groups(fs, 'race', RACE_NOUNS).items() if narrated_race(fs, k)}
    race = (share_claims(fs, 'race', race_groups, RACE_NOUNS.get, base='loans with race or ethnicity data')
            + ratio_claims(fs, 'race', race_groups, RACE_NOUNS.get))
    income_groups = _groups(fs, 'borrower_income', INCOME_NOUNS)
    income = (share_claims(fs, 'borrower_income', income_groups, INCOME_NOUNS.get, headline=[slug(LMI_BORROWERS)])
              + ratio_claims(fs, 'borrower_income', income_groups, INCOME_NOUNS.get))
    tract_groups = _groups(fs, 'tract_income', TRACT_NOUNS)
    tracts = (share_claims(fs, 'tract_income', tract_groups, TRACT_NOUNS.get, tract=True,
                           headline=[slug(LMI_TRACTS)])
              + ratio_claims(fs, 'tract_income', tract_groups, TRACT_NOUNS.get, tract=True))
    minority_groups = _groups(fs, 'minority_tracts', MINORITY_NOUNS)
    minority = (share_claims(fs, 'minority_tracts', minority_groups, MINORITY_NOUNS.get, tract=True,
                             headline=[slug(MMCT)])
                + ratio_claims(fs, 'minority_tracts', minority_groups, MINORITY_NOUNS.get, tract=True))
    # A table with nothing that clears the 30-loan floor gets one statement
    # saying so, so its narrative explains the gap instead of leaving it blank.
    race = race or too_few_claims(fs, 'race', 'each racial and ethnic group', 'its share of the population')
    income = income or too_few_claims(fs, 'borrower_income', 'each income group', 'its share of the population')
    tracts = tracts or too_few_claims(fs, 'tract_income', 'each kind of neighborhood',
                                      'the share of people who live there', tract=True)
    minority = minority or too_few_claims(fs, 'minority_tracts', 'each kind of neighborhood',
                                          'the share of people who live there', tract=True)
    lenders = (rank_claims('lender', [fs.get(f'lender.count.{i}') for i in range(1, 6)], last,
                           'loan', 'loans', 'made', 'made the most loans') + _lender_type_claim(fs)
               + lender_comparison_claims(fs, report_data))
    hhi = hhi_claims(fs, 'mortgage lending')
    sections = [
        ClaimSection('demographic_overview_discussion', 'Table 1: loans by race and ethnicity', race, default=4,
                     max_claims=5),
        ClaimSection('income_borrowers_discussion', 'Table: loans by borrower income', income, default=4,
                     max_claims=5),
        ClaimSection('income_tracts_discussion', 'Table: loans by census tract income', tracts, note=note,
                     default=4, max_claims=5),
        ClaimSection('minority_tracts_discussion', 'Table: loans by census tract minority share', minority,
                     note=' '.join(t for t in (QUARTILE_NOTE, note) if t), default=4, max_claims=5),
        *CN.comparison_section(fs),
        ClaimSection('top_lenders_detailed_discussion', f'Table: lenders with the most loans in {last}', lenders,
                     default=6, max_claims=8, paragraphs=3),
        ClaimSection('market_concentration_discussion', 'Table: market concentration (HHI)', hhi),
    ]
    overview = ClaimSection('overview', 'the report overview, read first', overview_claims(fs, sections),
                            paragraphs=3, default=9, max_claims=9, min_claims=7,
                            must='overview.total')
    return [overview] + sections


# ---- overview (Jay, 2026-12-07) -----------------------------------------------
# The overview is the part a reader finishes and says "that's what this report
# is about": what it covers and where the figures come from (fixed text), the
# headline change as a plain percentage, then the broad findings in the plainest
# of code's sentences, "about 7 loans for every 10", rather than paired shares.

def overview_intro(fs: FactSet) -> str:
    """What the report covers and its sources. Fixed text, so always true."""
    first, last = fs.first_year, fs.last_year
    span = f"from {first} through {last}" if first != last else f"in {last}"
    place = fs.place + ("," if "," in fs.place else "")
    return (f"This report describes home mortgage lending in {place} {span}. It counts the loans lenders "
            "made, called originations, not applications that were denied or withdrawn. The loan figures come "
            "from records that lenders file each year under the Home Mortgage Disclosure Act (HMDA), which "
            "cover most home loans made in the US, and the population figures come from the Census Bureau. "
            "The report compares who received loans with who lives here, by race and ethnicity, by income and "
            "by neighborhood. " + (CN.compared_areas(fs) + " " if CN.compared_areas(fs) else "")
            + "It also shows which lenders made the most loans and whether a few lenders hold most of the market.")


def overview_total_claim(fs: FactSet) -> Optional[Claim]:
    """The headline change as a whole percentage, computed from the endpoints."""
    first, last = fs.first_year, fs.last_year
    a, b = fs.get(f'race.total.{first}'), fs.get(f'race.total.{last}')
    if not (a and b) or first == last:
        return None
    x, y = parse_number(a.value), parse_number(b.value)
    if not x or y is None:
        return None
    if x == y:
        return Claim('overview.total', (
            f"Mortgage loan originations in {fs.place} were the same in {last} as in {first}, "
            f"{b.display} loans.",), priority=20, lead=True)
    word = 'fell' if y < x else 'rose'
    pct = round_half_up(abs(y - x) / x * 100)
    amount = f"{pct}%" if pct >= 1 else "less than 1%"
    change = fs.get('race.total.change')
    steady = change is not None and change.direction == ('down' if y < x else 'up')
    every = f" The number {'dropped' if y < x else 'grew'} every year." if steady else ""
    # AP: a comma closes "City, Maryland," mid-sentence.
    place = fs.place + ("," if "," in fs.place else "")
    then = (f"The rest of this report looks at who received the loans that were made, and where those loans "
            f"went, as the total {word}.")
    return Claim('overview.total', (
        f"Between {first} and {last}, mortgage loan originations in {place} {word} {amount}.{every} {then}",
        f"Mortgage loan originations in {place} {word} {amount} between {first} and {last}.{every} {then}",
    ), priority=20, lead=True)


HHI_PLAIN = {
    "unconcentrated": "Mortgage lending here was spread across many lenders rather than held by a few.",
    "moderately concentrated": "Mortgage lending here had moderate concentration: a few large lenders held a "
                               "sizable part of the market.",
    "highly concentrated": "Mortgage lending here had high concentration: a few lenders held most of the market.",
}


def overview_claims(fs: FactSet, sections: List[ClaimSection]) -> List[Claim]:
    """The overview's pool: the headline change, then for each group the
    report leads with, its ratio claim (or its share claim when lending is
    close to the population), the lender with the most loans, the top five
    lenders' share and the market's concentration in plain words."""
    by_id = {c.id: c for sec in sections for c in sec.claims}
    out = []
    total = overview_total_claim(fs)
    if total:
        out.append(total)
    last = fs.last_year
    race = sorted((c for c in by_id.values() if c.id.startswith('race.') and c.id.endswith('.share')),
                  key=lambda c: -c.priority)[:2]
    keys = [c.id[:-len('.share')] for c in race] + [
        f'borrower_income.{slug(LMI_BORROWERS)}', f'tract_income.{slug(LMI_TRACTS)}', f'minority_tracts.{slug(MMCT)}']
    for key in keys:
        c = by_id.get(f'{key}.ratio') or by_id.get(f'{key}.share')
        if c is not None:
            out.append(c)
    for cid in ('lender.leader', 'lender.top_share'):
        if by_id.get(cid) is not None:
            out.append(by_id[cid])
    hhi = fs.get(f'hhi.{last}')
    if hhi is not None and isinstance(hhi.value, (int, float)) and 0 < float(hhi.value) <= 10000:
        out.append(Claim('overview.hhi', (
            # Its year, so it may stand anywhere in a paragraph (2026-12-07).
            f"In {last}, " + HHI_PLAIN[hhi_band(hhi.value)][0].lower() + HHI_PLAIN[hhi_band(hhi.value)][1:],),
            priority=8))
    return out


# The words a plain paragraph may use for each group, so the check can find the
# group and hold it to code's direction (2026-12-06).
GROUP_WORDS = {
    "White": ("White borrowers", "White"), "Black": ("Black borrowers", "Black"),
    "Hispanic": ("Hispanic borrowers", "Hispanic", "Latino borrowers", "Latino"),
    "Asian": ("Asian borrowers", "Asian"), "Multi-Racial": ("multiracial borrowers", "multiracial"),
    "Native American": ("Native American borrowers", "Native American"),
    "Hawaiian/Pacific Islander": ("Hawaiian and Pacific Islander borrowers",),
    LMI_BORROWERS: ("low- and moderate-income borrowers", "LMI borrowers", "low- and moderate-income"),
    "Low Income Borrowers": ("low-income borrowers", "low-income"),
    "Moderate Income Borrowers": ("moderate-income borrowers", "moderate-income"),
    "Middle Income Borrowers": ("middle-income borrowers", "middle-income"),
    "Upper Income Borrowers": ("upper-income borrowers", "upper-income"),
    LMI_TRACTS: ("low- and moderate-income census tracts", "low- and moderate-income tracts",
                 "low- and moderate-income neighborhoods", "LMI tracts", "low- and moderate-income"),
    "Low Income Census Tracts": ("low-income census tracts", "low-income tracts", "low-income neighborhoods",
                                 "low-income"),
    "Moderate Income Census Tracts": ("moderate-income census tracts", "moderate-income tracts",
                                      "moderate-income neighborhoods", "moderate-income"),
    "Middle Income Census Tracts": ("middle-income census tracts", "middle-income tracts",
                                    "middle-income neighborhoods", "middle-income"),
    "Upper Income Census Tracts": ("upper-income census tracts", "upper-income tracts", "upper-income neighborhoods",
                                   "upper-income"),
    MMCT: ("majority-minority census tracts", "majority-minority tracts", "majority-minority neighborhoods",
           "majority-minority"),
}

# Short placeholder names the model can write without garbling them.
GROUP_TOKENS = {
    "White": "white", "Black": "black", "Hispanic": "hispanic", "Asian": "asian", "Multi-Racial": "multiracial",
    "Native American": "native", "Hawaiian/Pacific Islander": "pacific",
    LMI_BORROWERS: "lmi", "Low Income Borrowers": "low", "Moderate Income Borrowers": "moderate",
    "Middle Income Borrowers": "middle", "Upper Income Borrowers": "upper",
    LMI_TRACTS: "lmi", "Low Income Census Tracts": "low", "Moderate Income Census Tracts": "moderate",
    "Middle Income Census Tracts": "middle", "Upper Income Census Tracts": "upper",
    MMCT: "mmct", "Low Minority Census Tracts": "q1", "Moderate Minority Census Tracts": "q2",
    "Middle Minority Census Tracts": "q3", "High Minority Census Tracts": "q4",
}

FOCUS = {
    'demographic_overview_discussion': (
        "What it means for the people here when a racial or ethnic group gets a smaller or larger share of "
        "home loans than its share of the population, using the one or two groups that matter most for this "
        "county as the example, and how to read the comparison of loans for every ten."),
    'income_borrowers_discussion': (
        "Who counts as a low- or moderate-income borrower, in everyday words (a household earning well below the "
        "area's median family income), and what it means "
        "for them here that their share of loans is where it is."),
    'income_tracts_discussion': (
        "What a low- or moderate-income census tract is, in everyday words (a neighborhood whose median "
        "family income is well below the area's), and what it "
        "means for those neighborhoods here that their share of loans is where it is."),
    'minority_tracts_discussion': (
        "What a majority-minority census tract is (a neighborhood where people of color are 50% or more of "
        "residents), and what it means for those neighborhoods here that their share of loans is where it is."),
    'top_lenders_detailed_discussion': (
        "Why it matters which lenders do the lending: lenders differ in which borrowers and neighborhoods they "
        "serve, so the table lets a reader see which lenders lend in which neighborhoods and to which "
        "borrowers, and compare each lender's row with the market as a whole."),
    'market_concentration_discussion': (
        "What market concentration means in plain words: whether lending is spread across many lenders or "
        "held by a few, and what the HHI band says about that for this area."),
}


def _band(fs: FactSet) -> str:
    """The DOJ/FTC band in the last year with an HHI, for the concentration
    paragraph's check (2026-12-07)."""
    years = [y for y in fs.years if fs.get(f'hhi.{y}') is not None]
    v = fs.get(f'hhi.{years[-1]}').value if years else None
    return hhi_band(v) if isinstance(v, (int, float)) and 0 < float(v) <= 10000 else ''


def explain_items(fs: FactSet, sections: List[ClaimSection], texts: Dict[str, Composed]) -> List[ExplainItem]:
    """One plain-words paragraph request per table section, with the
    directions code allows it to state."""
    by_key = {s.key: s for s in sections}
    def words_for(nouns):
        # The placeholder fills in the group's name as code's sentences write it.
        return lambda name: GROUP_WORDS.get(name, (nouns.get(name, name.lower()),))
    tables = (('demographic_overview_discussion', 'race', RACE_NOUNS),
              ('income_borrowers_discussion', 'borrower_income', INCOME_NOUNS),
              ('income_tracts_discussion', 'tract_income', TRACT_NOUNS),
              ('minority_tracts_discussion', 'minority_tracts', MINORITY_NOUNS))
    items = []
    for key, prefix, nouns in tables:
        sec, text = by_key.get(key), texts.get(key)
        if sec is None or text is None or not text.text.strip():
            continue
        groups = _groups(fs, prefix, nouns)
        items.append(ExplainItem(key, sec.heading, text.text,
                                 directions_from(fs, prefix, groups, words_for(nouns), sec.claims,
                                                 tract=prefix != 'race' and prefix != 'borrower_income',
                                                 token_of=lambda n: GROUP_TOKENS.get(re.sub(r"\s*\(.*", "", n), "")),
                                 focus=FOCUS[key]))
    for key in ('top_lenders_detailed_discussion', 'market_concentration_discussion'):
        sec, text = by_key.get(key), texts.get(key)
        if sec is None or text is None or not text.text.strip():
            continue
        mixed = False
        if key == 'top_lenders_detailed_discussion':
            below = [c for c in sec.claims if c.id.endswith('.below')]
            mixed = bool(below) and all('Every one of' not in c.variants[0] for c in below)
        items.append(ExplainItem(key, sec.heading, text.text, [], focus=FOCUS[key], lenders_mixed=mixed,
                                 concentration=key == 'market_concentration_discussion', band=_band(fs)))
    return items


# ---- the woven narrative (Jay, 2026-12-07) -----------------------------------
# The four share tables: the model writes each section's prose with slots, and
# code fills in and checks every figure, year, name and definition.

WEAVE_DEFINITIONS = {
    "def_tract": "a census tract is a neighborhood-sized area drawn by the Census Bureau",
    "def_lmi_borrower": ("a low- or moderate-income borrower has an income at or below 80% of the area's median "
                         "family income"),
    "def_lmi_tract": ("a low- or moderate-income census tract is one where the median family income is at or "
                      "below 80% of the area's"),
    "def_mmct": "a majority-minority census tract is one where people of color are 50% or more of residents",
    "def_quartile": ("the minority-share quartiles sort every census tract in the metro area into four groups by "
                     "the share of residents who are people of color"),
}
# (section key, title, what the table sets side by side, fact prefix, nouns, tract table, definition slots)
WEAVE_TABLES = (
    ('demographic_overview_discussion', 'Table 1: loans by race and ethnicity',
     "The table sets each group's share of home loans (among loans with race or ethnicity data) beside its "
     "share of the population.", 'race', RACE_NOUNS, False, ()),
    ('income_borrowers_discussion', 'Table: loans by borrower income',
     "The table sets each income group's share of home loans beside its share of the population.",
     'borrower_income', INCOME_NOUNS, False, ('def_lmi_borrower',)),
    ('income_tracts_discussion', 'Table: loans by census tract income',
     "The table sets the share of home loans made in each kind of census tract beside the share of the "
     "population living there.", 'tract_income', TRACT_NOUNS, True, ('def_tract', 'def_lmi_tract')),
    ('minority_tracts_discussion', 'Table: loans by census tract minority share',
     "The table sets the share of home loans made in each kind of census tract beside the share of the "
     "population living there.", 'minority_tracts', MINORITY_NOUNS, True,
     ('def_tract', 'def_mmct', 'def_quartile')),
)


TOO_FEW_ANGLE = ("there were too few loans here for a meaningful comparison, so say that plainly, explain in "
                 "general terms why a share of a handful of loans can mislead, and tell the reader what the table "
                 "can still show them. Do not suggest any pattern in the figures.")

# What each section's "why it matters" is about, so the sections do not all
# make the same point.
WEAVE_ANGLES = {
    'race': ("what it means for a community when a group's share of home loans does not match its share of residents, given that owning a home is how many families build savings."),
    'borrower_income': ('a mortgage is how a household without much wealth comes to own a home, so the income groups that get loans are the ones becoming owners.'),
    'tract_income': ('home loans bring buyers, repairs and new owners into a neighborhood, so where loans are made shapes which neighborhoods see that activity.'),
    'minority_tracts': ('lending follows neighborhoods as well as borrowers, so the share of loans made in a kind of neighborhood shows whether home buying there keeps pace with the people who live there.'),
}


def weave_sections(fs: FactSet, notes: Dict[str, str], names: List[str]) -> List[WeaveSection]:
    """One woven-narrative request per share table that has rows to write about."""
    last = fs.last_year
    out = []
    for key, title, about, prefix, nouns, tract, defs in WEAVE_TABLES:
        first = TRACT_BOUNDARY_YEAR if tract and crosses_tract_boundary(fs.first_year, last) else fs.first_year
        groups = []
        for slug_, name in _groups(fs, prefix, nouns).items():
            share, pop, start = (fs.get(f'{prefix}.{slug_}.{k}') for k in (last, 'population', first))
            if share is None or pop is None or share.small:
                continue
            s, p = parse_number(share.value), parse_number(pop.value)
            if s is None or p is None:
                continue
            slots = {'share': (share.display, float(s)), 'pop': (pop.display, float(p))}
            # The same floors as code's own ratio and change sentences.
            n = share.n or 0
            if p >= 2 and round(s / p * 10) != 10 and min(s, p) * n / 100 >= 5:
                verb = 'held' if tract else 'received'
                slots['per10'] = (f"about {round(s / p * 10)} loans for every 10 they would have {verb} if lending "
                                  + ("matched where people live" if tract else "matched the population"),
                                  float(round(s / p * 10)))
            a = parse_number(start.value) if start is not None and not start.small and first != last else None
            if a is not None and abs(s - a) >= 2 and min(a * (start.n or 0), s * n) / 100 >= 30:
                slots['first'] = (start.display, float(a))
            token = GROUP_TOKENS.get(re.sub(r"\s*\(.*", "", name), slug_[:16])
            groups.append(Group(token, nouns[name], slots))
        if len(groups) < 2:
            continue
        out.append(WeaveSection(key, title, about + " The report counts loans made, not applications.", groups,
                                {'year': str(last), 'first_year': str(first), 'place': fs.place},
                                {k: WEAVE_DEFINITIONS[k] for k in defs}, note=notes.get(key, ''), names=names,
                                angle=WEAVE_ANGLES[prefix], no_applications=True))
    return out


def all_weave_sections(fs: FactSet, sections: List[ClaimSection], names: List[str]) -> List[WeaveSection]:
    """A woven-narrative request for every section of the report: the four
    share tables by figure slots, the lenders, market concentration and the
    overview by statement slots."""
    by_key = {s.key: s for s in sections}
    common = {'year': str(fs.last_year), 'first_year': str(fs.first_year), 'place': fs.place}
    out = weave_sections(fs, {s.key: s.note for s in sections}, names)
    counted = "The report counts loans made, not applications."
    # A share table with too few loans to compare is woven from its one
    # statement (too_few_claims), like the other statement sections.
    figured = {w.key for w in out}
    for key, title, about, prefix, nouns, tract, defs in WEAVE_TABLES:
        sec = by_key.get(key)
        if key in figured or sec is None or not any(c.id.endswith('.too_few') for c in sec.claims):
            continue
        made = statements_section(sec, common, about + " " + counted, TOO_FEW_ANGLE,
                                  {k: WEAVE_DEFINITIONS[k] for k in defs}, names, sec.claims[0].id, 6, True)
        if made is not None:
            out.append(made)
    plan = ((CN.KEY, CN.about(fs) + " " + counted, {}, CN.FOCUS, '', 8),
            ('top_lenders_detailed_discussion', f"The table lists the lenders that made the most home loans and "
             f"what share of each lender's loans went to each group and kind of neighborhood. {counted}", {},
             FOCUS['top_lenders_detailed_discussion'], '', 10),
            ('market_concentration_discussion', "The section measures how concentrated mortgage lending is among "
             "lenders, with the HHI.", hhi_definitions('lender', 'lending'),
             FOCUS['market_concentration_discussion'], '', 8),
            ('overview', f"This is the report's overview, read first: what the whole report found. {counted}", {},
             OVERVIEW_ANGLE, 'overview.total', 12))
    for key, about, defs, angle, must, most in plan:
        sec = by_key.get(key)
        made = statements_section(sec, common, about, angle, defs, names, must, most, True) if sec else None
        if made is not None:
            out.append(made)
    return out


def build_narratives(report_data: Dict[str, Any], counties: List[str], years: List[int],
                     analyzer: Optional[LendSightAnalyzer] = None) -> Dict[str, Any]:
    """Every narrative key the page, PDF and stored results use. Code writes
    every factual sentence; the model, when available, chooses and orders them
    (section_sources "ai"), otherwise code's own selection is used
    ("template"). Key Findings and the neighborhood summary are code only."""
    fs = build_facts(report_data, counties, years)
    sections = report_claims(fs, report_data)
    # Code's own selection of its sentences: what a section shows when the
    # model is unavailable or its narrative fails a check.
    texts = compose(sections, None, REPORT, fs.place, app='lendsight')
    if analyzer is not None:
        names = [str(r.get('Lender Name')) for r in _rows(report_data.get('top_lenders_detailed'))
                 if r.get('Lender Name')]
        try:
            weave_into(texts, analyzer.weave(all_weave_sections(fs, sections, names)), Composed)
        except Exception as exc:
            # Code's sentences stand; say why, so a broken step is seen.
            print(f"[narrative-weave] lendsight failed: {exc!r}", flush=True)
    overview = texts.pop('overview')
    return {
        **overview_fields(T.paragraph([overview_intro(fs)]), overview),
        'section_sources': sources(texts),
        'section_explanations': {},              # the two-block layout is gone; kept for stored results
        'key_findings': key_findings_text(fs),
        'demographic_overview_discussion': texts['demographic_overview_discussion'].text,
        'income_borrowers_discussion': texts['income_borrowers_discussion'].text,
        'income_tracts_discussion': texts['income_tracts_discussion'].text,
        'minority_tracts_discussion': texts['minority_tracts_discussion'].text,
        'income_neighborhood_discussion': neighborhood_text(fs),
        # Section 3, only when the report has the comparison (one county).
        **({CN.KEY: texts[CN.KEY].text} if CN.KEY in texts else {}),
        'top_lenders_detailed_discussion': texts['top_lenders_detailed_discussion'].text,
        'market_concentration_discussion': texts['market_concentration_discussion'].text,
        'trends_analysis': '',
        'table_introductions': {},
        'table_narratives': {},
    }
