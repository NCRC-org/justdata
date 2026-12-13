# EXPORT STORE: finished PDF, Excel and PowerPoint files are stored and served
# again (shared/reporting/export_store.py). Raise export_store.EXPORT_REVISION
# whenever a change here alters what a downloaded file holds.
"""LendSight's PowerPoint slides (Jay, 2026-12-10), built from the stored
result the PDF reads (pdf_report.py): report_data's demographic_overview,
income_borrowers, income_tracts, minority_tracts, comparison and
comparison_info, top_lenders_detailed, market_concentration,
market_concentration_state, income_exclusions and lmi_definition, and
metadata's counties, years, loan_purpose and census_data.

No AI text: notes come from build_facts and report_claims by code's own
selection. ai_insights is never read.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from justdata.apps.lendsight.method_notes import CONNECTICUT_LOANS, POPULATION_WHO
from justdata.shared.reporting.area_comparison import AREAS, ordered_rows, short_metric
from justdata.shared.reporting.pptx import notes as N
from justdata.shared.reporting.pptx import shared_slides as S
from justdata.shared.reporting.pptx import theme as T
from justdata.shared.reporting.pptx.places import describe
from justdata.shared.analysis.narrative.claims import ap
from justdata.shared.reporting.pptx.spec import DeckSpec, SlideSpec, join, mid, num, parse, pct, subtitle, years_text
from justdata.shared.utils.race_disclosure import disclosure_sentence
from justdata.shared.utils.report_time import analysis_date

LMI_BORROWERS = 'Low to Moderate Income Borrowers'
LMI_TRACTS = 'Low to Moderate Income Census Tracts'
MMCT = 'Majority Minority Census Tracts'
TOTAL = 'Total Loans'

# Series names for the subtitle; the notes and cover name them in full.
_SERIES = {('purchase',): 'Home purchase loans', ('refinance',): 'Refinance loans',
           ('equity',): 'Home equity loans', ('purchase', 'refinance'): 'Purchase and refinance loans',
           ('purchase', 'equity'): 'Purchase and home equity loans',
           ('equity', 'refinance'): 'Refinance and home equity loans'}
_ALL = ('equity', 'purchase', 'refinance')

# Census race keys (metadata census_data) and the names the tables use.
_CENSUS_GROUPS = (('white_percentage', 'White'), ('black_percentage', 'Black'),
                  ('hispanic_percentage', 'Hispanic'), ('asian_percentage', 'Asian'),
                  ('multi_racial_percentage', 'Multi-Racial'), ('native_american_percentage', 'Native American'),
                  ('hopi_percentage', 'Hawaiian/Pacific Islander'))
_GROUP_TEXT = {'Multi-Racial': 'Multiracial', 'Hawaiian/Pacific Islander': 'Pacific Islander'}

TRACT_CAVEAT_NOTE = 'Census tract shares are of all loans.'


def _rows(value) -> List[Dict[str, Any]]:
    try:
        import pandas as pd
        if isinstance(value, pd.DataFrame):
            return value.to_dict('records') if not value.empty else []
    except ImportError:  # pragma: no cover
        pass
    return [dict(r) for r in (value or []) if isinstance(r, dict)]


def _metric(row) -> str:
    return str(row.get('Metric', '')).rstrip('*').strip()


def _row(rows, label) -> Optional[Dict[str, Any]]:
    return next((r for r in rows if _metric(r) == label), None)


def _by_year(row, years) -> Dict[int, Optional[float]]:
    return {y: parse((row or {}).get(str(y), (row or {}).get(y))) for y in years}


def loan_series(loan_purpose) -> Tuple[str, str]:
    """(subtitle words, notes words) for the loan purposes chosen."""
    from justdata.apps.lendsight.comparison import _purposes
    chosen = tuple(sorted(p for p in (loan_purpose or []) if p in _ALL)) or _ALL
    full = _purposes(list(chosen))
    if chosen == _ALL:
        return 'All home loans', full
    return _SERIES.get(chosen, full[:1].upper() + full[1:]), full


def _population_source(metadata) -> Tuple[Dict[str, float], str]:
    """The county's ACS race shares and their vintage ("2024 ACS 5-year estimates")."""
    census = (metadata or {}).get('census_data') or {}
    if not isinstance(census, dict) or len(census) != 1:
        return {}, ''
    entry = next(iter(census.values())) or {}
    acs = ((entry.get('time_periods') or {}).get('acs') or {})
    demo = acs.get('demographics') or {}
    shares = {name: demo.get(k) for k, name in _CENSUS_GROUPS if isinstance(demo.get(k), (int, float))}
    vintage = str(acs.get('data_year') or '')
    # "2024 (ACS 1-year estimates)" -> "2024 ACS 1-year estimates": the product
    # actually used, 5-year or the 1-year fallback.
    vintage = re.sub(r'\((ACS \d-year estimates)\)', r'\1', vintage).strip()
    return shares, vintage


def acs_term(vintage: str) -> str:
    """'1-year' or '5-year', from a vintage such as "2024 ACS 1-year estimates"."""
    return '1-year' if '1-year' in (vintage or '') else '5-year'


def _claims(report_data, counties, years):
    """The report's claim sections, code's own selection (no model)."""
    from justdata.apps.lendsight.analysis import build_facts, report_claims
    try:
        fs = build_facts(report_data, counties, years)
        return report_claims(fs, report_data)
    except Exception as exc:  # the notes lose their sentences, never the deck
        print(f'[pptx] lendsight claims left out: {exc!r}', flush=True)
        return []


class _Builder:
    def __init__(self, result: Dict[str, Any]):
        self.rd = result.get('report_data') or {}
        self.md = result.get('metadata') or {}
        self.years = sorted({int(y) for y in (self.md.get('years') or [])})
        self.place = describe(self.md.get('counties') or self.md.get('county_name'))
        self.series, self.series_full = loan_series(self.md.get('loan_purpose'))
        self.pop_shares, self.pop_vintage = _population_source(self.md)
        self.lmi = self.rd.get('lmi_definition') if isinstance(self.rd.get('lmi_definition'), dict) else {}
        self.sections = _claims(self.rd, self.place.names, self.years)
        self.left_out: List[Tuple[str, str]] = []
        y0, y1 = (self.years[0], self.years[-1]) if self.years else ('', '')
        sub_latest, moved_l = subtitle(self.place.label, [y1] if y1 else [], self.series, self.place.short)
        sub_trend, moved_t = subtitle(self.place.label, self.years, self.series, self.place.short)
        self.moved = moved_l or moved_t
        caveats = [N.CONNECTICUT] if self.place.connecticut else []
        source_note = (f'Home Mortgage Disclosure Act (HMDA) data, {years_text(self.years)}, '
                       f'{self.series_full} on owner-occupied, site-built homes with 1 to 4 units. '
                       + (f'Population shares from the {self.pop_vintage}. ' if self.pop_vintage else '')
                       + 'Analysis by NCRC JustData (LendSight).')
        self.ctx = S.Context('LendSight', self.place.label, self.place.text, self.years, self.series, 'HMDA',
                             source_note, sub_latest, sub_trend, self.place.dc, self.place.state,
                             self.place.single, caveats=caveats)
        self.demo = _rows(self.rd.get('demographic_overview'))
        self.totals = _by_year(_row(self.demo, TOTAL), self.years)

    # ---- helpers ----
    def what(self, key) -> List[str]:
        return N.paragraphs(N.claims_text(self.sections, key))

    def small(self, title, base, unit='loans') -> bool:
        """True (and the slide is listed as left out) when the base is under 30."""
        if base is None or base < T.SMALL_BASE:
            self.left_out.append((title, f'fewer than {T.SMALL_BASE} {unit} in {self.ctx.last}'
                                  if base is not None else 'no data in this report'))
            return True
        return False

    def income_bases(self) -> Dict[int, Optional[float]]:
        base = {int(r.get('year')): r.get('base') for r in (self.rd.get('income_exclusions') or [])
                if isinstance(r, dict) and r.get('year') is not None}
        return {y: base.get(y, self.totals.get(y)) for y in self.years}

    def race_note(self) -> str:
        """Shares are of loans with race and ethnicity data, with the latest year's loans left out
        (the rule alone when this report holds no count)."""
        rows = [r for r in (self.rd.get('race_disclosure') or {}).get('rows') or []
                if isinstance(r, dict) and r.get('year') == self.ctx.last]
        if rows:
            return disclosure_sentence(rows[0].get('total_loans'), rows[0].get('loans_with_race_data'),
                                       'loans', f'in {self.ctx.last}')
        return disclosure_sentence(None, None)

    def income_note(self) -> str:
        rows = [r for r in (self.rd.get('income_exclusions') or []) if isinstance(r, dict)]
        last = next((r for r in rows if r.get('year') == self.ctx.last and r.get('note')), None)
        return last.get('note', '') if last else ''

    # ---- slides ----
    def race(self) -> Optional[SlideSpec]:
        title = 'Home loans vs. population, by race'
        last = self.ctx.last
        rows = [r for r in self.demo if _metric(r) != TOTAL]
        info = self.rd.get('comparison_info') or {}
        base = (info.get('county_n') or {}).get('White (% of Loans with Demographic Data)') \
            if self.place.single else None
        base = base if base is not None else self.totals.get(last)
        if not rows or self.small(title, base):
            return None
        groups = []
        for r in rows:
            name = _metric(r)
            loan = parse(r.get(str(last)))
            pop = parse(r.get('Population Share (%)'))
            if pop is None:
                pop = self.pop_shares.get(name)
            groups.append((name, loan, pop))
        # Groups the table leaves out (under its own floor), from the
        # comparison's county column and the ACS shares, for the notes only.
        have = {g[0] for g in groups}
        cmp_rows = {short_metric(r.get('Metric')): r for r in _rows(self.rd.get('comparison'))}
        extra = []
        for name, share in self.pop_shares.items():
            if name in have:
                continue
            crow = cmp_rows.get(name) or {}
            extra.append((name, parse(crow.get(f'County ({last})')), share))
        drawn = sorted([g for g in groups if g[2] is not None and g[2] >= T.RACE_MIN_POP_SHARE and g[1] is not None],
                       key=lambda g: -g[2])[:T.MAX_RACE_GROUPS]
        if not drawn:
            self.left_out.append((title, 'no group with both a loan share and a population share'))
            return None
        names = [_GROUP_TEXT.get(g[0], g[0]) for g in drawn]
        everyone = groups + extra
        numbers = [f'{_GROUP_TEXT.get(n, n)}: {pct(loan)} of loans, {pct(pop)} of population.'
                   for n, loan, pop in sorted(everyone, key=lambda g: -(g[2] or 0))]
        off = [_GROUP_TEXT.get(g[0], g[0]) for g in everyone if g[0] not in {d[0] for d in drawn}]
        what = self.what('demographic_overview_discussion')
        what.append(f'The chart shows the {ap(len(drawn))} largest groups that are at least 1% of the population.'
                    + (f' {join(off)} appear only below.' if off else ''))
        small = [_GROUP_TEXT.get(n, n) for n, loan, _ in drawn if loan is not None and base * loan / 100 < T.SMALL_BASE]
        caveats = [f'Loan shares use loans with race or ethnicity data ({num(base)} loans in {last}).',
                   self.race_note()]
        if self.pop_vintage:
            caveats.append(f'Population shares come from the {self.pop_vintage}.')
        if small:
            caveats.append(f'{join(small)}: fewer than 30 loans. ' + N.SMALL_CATEGORY)
        pop_year = self.pop_vintage.split()[0] if self.pop_vintage else ''
        source = (f'Sources: HMDA {last}, Census ACS {pop_year} {acs_term(self.pop_vintage)}. Analysis: NCRC JustData.'
                  if pop_year else self.ctx.source(latest=True))
        alt = (f'{title}. Bar chart comparing each group\'s share of {last} {self.series.lower()} with its '
               f'share of the population in {self.ctx.place_text}.')
        spec = S.paired_bars(self.ctx, 'race', title, names, ('Share of loans', [g[1] for g in drawn]),
                             ('Share of population', [g[2] for g in drawn]), what, numbers, alt,
                             caveats=caveats, source=source)
        spec.disclosure = self.race_note()   # on the slide face, for the year the slide covers
        return spec

    def loans_by_year(self) -> Optional[SlideSpec]:
        title = 'Home loans by year'
        if not any(v for v in self.totals.values()):
            self.left_out.append((title, 'no loans in this report'))
            return None
        what = []
        first, last = self.ctx.first, self.ctx.last
        a, b = self.totals.get(first), self.totals.get(last)
        if a is not None and b is not None and first != last:
            low = min((y for y in self.years if self.totals.get(y) is not None), key=lambda y: self.totals[y])
            what.append(f'{self.series} in {mid(self.ctx.place)} went from {num(a)} in {first} to {num(b)} in {last}. '
                        f'The lowest year was {low}, with {num(self.totals[low])}.')
        return S.by_year_columns(self.ctx, 'loans_by_year', title, self.totals, self.series, what,
                                 caveats=['Counts are of HMDA-reported loans. Lenders below the HMDA reporting '
                                          'thresholds are not included.'])

    def share_trend(self, key, title, table, label, series_name, claims_key, definitions, caveats,
                    bases=None) -> Optional[SlideSpec]:
        rows = _rows(self.rd.get(table))
        row = _row(rows, label)
        bases = bases or self.totals
        if row is None:
            self.left_out.append((title, 'not in this report'))
            return None
        if self.small(title, bases.get(self.ctx.last)):
            return None
        values = _by_year(row, self.years)
        ref = parse(row.get('Population Share (%)'))
        return S.trend_with_reference(self.ctx, key, title, values, ref, series_name,
                                      'Population share', self.what(claims_key), definitions, caveats)

    def tract_caveats(self) -> List[str]:
        from justdata.shared.analysis.narrative.templates import census_note
        return [TRACT_CAVEAT_NOTE] + ([N.TRACT_BOUNDARIES] if census_note(self.years) else [])

    def comparison(self) -> Optional[SlideSpec]:
        title = 'LMI and minority lending compared'
        rows = ordered_rows(_rows(self.rd.get('comparison')))
        info = self.rd.get('comparison_info') or {}
        if not self.place.single:
            return None
        if not rows:
            self.left_out.append((title, 'this stored report has no comparison table'))
            return None
        year = info.get('year') or self.ctx.last
        by = {short_metric(r.get('Metric')): r for r in rows}
        total = by.get('Total Loans') or {}
        if self.small(title, parse(total.get(f'County ({year})'))):
            return None
        measures = [('LMI Borrowers', 'LMI borrowers'), ('LMI Census Tracts', 'LMI census tracts'),
                    ('Majority-Minority Census Tracts', 'Majority-minority tracts')]
        values = {m: {a: parse((by.get(m) or {}).get(f'{a} ({year})')) for a in AREAS} for m, _ in measures}
        areas = S.area_names(self.ctx, info.get('metro'), [a for a in AREAS if any(v.get(a) is not None
                                                                                   for v in values.values())])
        extra = ['Total loans: ' + join([f'{n.lower() if a != "State" and n != "DC" else n} '
                                          f'{num(parse(total.get(f"{a} ({year})")))}' for a, n in areas]) + '.']
        race = [m for m in by if m not in {x for x, _ in measures} and m != 'Total Loans']
        for m in race:
            extra.append(f'{_GROUP_TEXT.get(m, m)} share of loans: ' + join(
                [f'{n.lower() if a != "State" and n != "DC" else n} {pct(parse(by[m].get(f"{a} ({year})")))}'
                 for a, n in areas]) + '.')
        definitions = N.lmi_lines(self.lmi, app='lendsight') + [
            'A majority-minority census tract is one where 50% or more of residents are people of color '
            '(anyone other than non-Hispanic White).'] + ([info['metro_note']] if info.get('metro_note') else []) \
            + ([info['scope_note']] if info.get('scope_note') else [])
        if self.place.dc:
            definitions.append('DC is its own state, so the chart has no state bar.')
        caveats = ['The LMI borrower share is of loans with reported income above zero. Census tract shares are '
                   'of all loans. Race and ethnicity shares, listed in the numbers, are of loans with race or '
                   'ethnicity data.']
        if info.get('race_text'):
            caveats.append(info['race_text'])
        return S.comparison(self.ctx, 'comparison', title, values, measures, info.get('metro'),
                            N.claims_about(self.sections, 'comparison_discussion',
                                           ('low_to_moderate', 'majority_minority')),
                            year, definitions, caveats, extra)

    def top_lenders(self) -> Optional[SlideSpec]:
        title = 'Top mortgage lenders'
        rows = _rows(self.rd.get('top_lenders_detailed'))
        ranked = []
        for r in rows:
            n = parse(r.get('Total Loans'))
            if n is None or not r.get('Lender Name'):
                continue
            kind = str(r.get('Lender Type') or '').strip()
            lmib = parse(r.get('LMIB (%)'))
            extra = (f' ({kind.lower()})' if kind else '') + (f', {pct(lmib)} to LMI borrowers'
                                                              if lmib is not None else '')
            ranked.append((str(r.get('Lender Name')), n, extra))
        ranked.sort(key=lambda t: -t[1])
        if not ranked:
            self.left_out.append((title, 'no lenders in this report'))
            return None
        if self.small(title, self.totals.get(self.ctx.last)):
            return None
        spec = S.top_bars(self.ctx, 'top_lenders', title, ranked, self.series, self.what(
            'top_lenders_detailed_discussion'), 'lenders',
            ['The LMI share for each lender is the share of its loans, among those with reported income above '
             'zero, made to low- and moderate-income (LMI) borrowers. It is left out for a lender with fewer '
             'than 30 such loans.'] + N.lmi_lines(self.lmi, tract=False, app='lendsight'),
            ['Lender names are as reported in HMDA.', self.race_note()])
        spec.disclosure = self.race_note()   # the lender table's race shares follow the same rule
        return spec

    def hhi(self) -> Optional[SlideSpec]:
        title = 'Market concentration (HHI)'
        mc = _rows(self.rd.get('market_concentration'))
        row = next((r for r in mc if str(r.get('Loan Purpose', '')).lower() == 'all loans'), None)
        county = _by_year(row, self.years)
        if not any(v is not None for v in county.values()):
            self.left_out.append((title, 'no market concentration figures in this report'))
            return None
        if self.small(title, self.totals.get(self.ctx.last)):
            return None
        states = self.rd.get('market_concentration_state') or []
        state = None
        if len(states) == 1 and not self.place.dc:
            srow = next((r for r in states[0].get('rows', []) if str(r.get('Loan Purpose', '')).lower() == 'all loans'),
                        None)
            state = _by_year(srow, self.years) if srow else None
            if state is not None and not self.ctx.state:
                self.ctx.state = str(states[0].get('state') or '')
        return S.hhi(self.ctx, 'hhi', title, county, state, self.what('market_concentration_discussion'),
                     'mortgage lending', caveats=['This HHI measures mortgage lending by loan dollars in HMDA. It '
                                                  'is not the deposit-based HHI used in bank merger review.'])

    # ---- the deck ----
    def deck(self) -> DeckSpec:
        ib = self.income_bases()
        slides = [
            self.race(),
            self.loans_by_year(),
            self.share_trend('lmi_borrowers', 'Home loans to LMI borrowers', 'income_borrowers', LMI_BORROWERS,
                             'Loans to LMI borrowers', 'income_borrowers_discussion', N.lmi_lines(self.lmi, tract=False, app='lendsight'),
                             ['The LMI borrower share is of loans with reported income above zero.',
                              self.income_note()], bases=ib),
            self.share_trend('lmi_tracts', 'Home loans in LMI tracts', 'income_tracts', LMI_TRACTS,
                             'Loans in LMI tracts', 'income_tracts_discussion', N.lmi_lines(self.lmi, borrower=False, app='lendsight'),
                             self.tract_caveats()),
            self.share_trend('mmct', 'Loans in majority-minority tracts', 'minority_tracts', MMCT,
                             'Loans in majority-minority tracts', 'minority_tracts_discussion',
                             ['A majority-minority census tract is one where 50% or more of residents are '
                              'people of color (anyone other than non-Hispanic White).'], self.tract_caveats()),
            self.comparison(),
            self.top_lenders(),
            self.hhi(),
        ]
        slides = [s for s in slides if s is not None]
        y = years_text(self.years)
        cover_lines = [f'Home lending in {self.place.label} from {y}, from the LendSight report in NCRC JustData: '
                       f'{self.series_full}.',
                       'Each slide\'s notes list every plotted figure, definitions, caveats and the source.']
        if not self.place.single:
            cover_lines.append(f'Counties in this report: {self.place.listing()}. Comparison slides are left out '
                               'for a report of more than one county.')
        bullets = [f'HMDA {self.series.lower()}, {y}',
                   *([f'Population shares from Census ACS {self.pop_vintage.split()[0]} {acs_term(self.pop_vintage)} estimates']
                     if self.pop_vintage else []),
                   'LMI means income at or below 80% of the area median',
                   f'No comparisons are drawn from fewer than {T.SMALL_BASE} loans',
                   'Notes on each slide explain the figures']
        methods = [N.block('Sources', [self.ctx.source_note]),
                   N.block(N.DEFINITIONS, N.lmi_lines(self.lmi, app='lendsight')),
                   N.block('Methods', [
                       f'No comparisons are drawn from fewer than {T.SMALL_BASE} loans. A slide whose base is '
                       f'under {T.SMALL_BASE} loans is left out.',
                       'Race and ethnicity shares use loans with race or ethnicity data. The low- and '
                       'moderate-income (LMI) borrower share uses loans with reported income above zero. Census '
                       'tract shares use all loans.',
                       POPULATION_WHO,
                       (self.lmi or {}).get('methods', ''),
                       *(self.tract_caveats()[1:]),
                       *([N.CONNECTICUT, CONNECTICUT_LOANS] if self.place.connecticut else [])])]
        if not self.place.single:
            methods.append(N.block('Counties', [self.place.listing()]))
        return DeckSpec('LendSight', f'Home lending in {self.place.short or self.place.label}',
                        f'{y} | {self.series}', analysis_date(self.md),
                        [N.block('What this deck covers', cover_lines), N.block(N.SOURCE, [self.ctx.source_note])],
                        slides, bullets, methods, self.left_out)


def deck_spec(result: Dict[str, Any]) -> DeckSpec:
    """The LendSight deck for a stored result (report_data, metadata)."""
    return _Builder(result).deck()
