# EXPORT STORE: finished PDF, Excel and PowerPoint files are stored and served
# again (shared/reporting/export_store.py). Raise export_store.EXPORT_REVISION
# whenever a change here alters what a downloaded file holds.
"""BizSight's PowerPoint slides (Jay, 2026-12-10), built from the stored
result the PDF reads (pdf_report.py and blueprint._export_metadata): the
top-level county_summary_table, comparison_table, top_lenders_table,
hhi_by_year and summary_table, and metadata's counties, county_name,
state_name, years, comparison_metro, lmi_definition and ct_note.

No AI text: notes come from build_facts and report_claims by code's own
selection. ai_insights is never read.
"""

from typing import Any, Dict, List, Optional, Tuple

from justdata.shared.analysis.narrative.templates import census_note
from justdata.shared.reporting.area_comparison import AREAS, comparison_wording, ordered_rows
from justdata.shared.reporting.pptx import notes as N
from justdata.shared.reporting.pptx import shared_slides as S
from justdata.shared.reporting.pptx import theme as T
from justdata.shared.reporting.pptx.places import describe
from justdata.shared.reporting.pptx.spec import DeckSpec, SlideSpec, join, money, num, parse, pct, subtitle, years_text
from justdata.shared.utils.report_time import analysis_date

TOTAL_LOANS = 'Total Loans'
TOTAL_AMOUNT = 'Total loan amount'
UNDER_1M = 'Loans to Businesses Under $1M Revenue (% of Total)'
LMI_TRACTS = 'Loans to LMI Tracts (% of Classified Loans)'
SERIES = 'Small business loans'

# The comparison chart's clusters (by number of loans; amounts go in the notes).
COMPARE = (('Loans to Businesses Under $1M Revenue (% of Total)', 'Under $1M revenue'),
           ('Loans to Low Income Tracts (% of Classified Loans)', 'Low-income tracts'),
           ('Loans to Moderate Income Tracts (% of Classified Loans)', 'Moderate-income tracts'))
# Rows the comparison notes list beside the drawn ones.
NOTES_ROWS = (('Loans to Middle- or Upper-Income Tracts (% of Classified Loans)', 'Middle- or upper-income tracts',
               'pct'),
              ('Loans Under $100K (% of Total)', 'Loans under $100,000', 'pct'),
              ('Loans $100K-$250K (% of Total)', 'Loans of $100,000 to $250,000', 'pct'),
              ('Loans $250K-$1M (% of Total)', 'Loans of $250,000 to $1 million', 'pct'),
              ('Total loan amount', 'Loan dollars', 'money'),
              ('Amount to Businesses Under $1M Revenue (% of Total)', 'Share of loan dollars to businesses under '
               '$1M revenue', 'pct'),
              ('Amount to Low Income Tracts (% of Classified Amount)', 'Share of loan dollars in low-income tracts',
               'pct'),
              ('Amount to Moderate Income Tracts (% of Classified Amount)', 'Share of loan dollars in '
               'moderate-income tracts', 'pct'),
              ('Amount Under $100K (% of Total)', 'Share of loan dollars in loans under $100,000', 'pct'),
              ('Amount $100K-$250K (% of Total)', 'Share of loan dollars in loans of $100,000 to $250,000', 'pct'),
              ('Amount $250K-$1M (% of Total)', 'Share of loan dollars in loans of $250,000 to $1 million', 'pct'))

# The page's wording (bizsight_report_template.html).
SECTION_1071 = ('Section 1071 of the Dodd-Frank Act has still not been implemented. This report does not include '
                'borrower demographics such as the race, ethnicity or gender of business owners.')
CRA_DATA = ('CRA small business data cover loans of $1 million or less that large banks report under the '
            'Community Reinvestment Act. Smaller banks, credit unions and lenders that are not banks do not '
            'report them.')
# Where the displayed area median family income and dollar cutoffs come from.
INCOME_SOURCE = ('The area median family income and the dollar cutoffs shown for tract income groups come from '
                 'the FFIEC census tract file, and the metro counties come from the CBSA crosswalk.')
# The PDF's wording (pdf_report.py, Section 1).
PPP = ('In 2020 and 2021, the Paycheck Protection Program (PPP) affected small business lending. Loan counts '
       'and amounts may be elevated in those years.')
REVENUE = ('A business under $1 million in revenue is one with gross annual revenue of $1 million or less, as '
           'the reporting bank recorded it. Loans with no revenue reported count in the total only.')


def _rows(value) -> List[Dict[str, Any]]:
    try:
        import pandas as pd
        if isinstance(value, pd.DataFrame):
            return value.to_dict('records') if not value.empty else []
    except ImportError:  # pragma: no cover
        pass
    return [dict(r) for r in (value or []) if isinstance(r, dict)]


def _cell(row, y):
    return parse((row or {}).get(str(y), (row or {}).get(y)))


def _claims(result, county_name, state_name, years):
    """The report's claim sections, code's own selection (no model), from the
    stored tables in the shape core.py gives build_narratives."""
    from justdata.apps.bizsight.ai_analysis import build_facts, report_claims
    md = result.get('metadata') or {}
    lmi = md.get('lmi_definition') if isinstance(md.get('lmi_definition'), dict) else {}
    narrative_input = {
        'county_summary_table': _rows(result.get('county_summary_table')),
        'comparison_table': _rows(result.get('comparison_table')),
        'comparison_metro': md.get('comparison_metro'),
        'lmi_info': lmi.get('info'),
        'top_lenders_table': _rows(result.get('top_lenders_table')),
        'hhi_by_year': list(result.get('hhi_by_year') or []),
    }
    try:
        fs = build_facts(narrative_input, county_name, state_name, years)
        return report_claims(fs, state_name, narrative_input)
    except Exception as exc:  # the notes lose their sentences, never the deck
        print(f'[pptx] bizsight claims left out: {exc!r}', flush=True)
        return []


class _Builder:
    def __init__(self, result: Dict[str, Any]):
        self.r = result
        self.md = result.get('metadata') or {}
        self.years = sorted({int(y) for y in (self.md.get('years') or [])})
        self.place = describe(self.md.get('counties') or self.md.get('county_name'))
        self.state_name = '' if self.place.dc else (self.md.get('state_name') or self.place.state or '')
        lmi = self.md.get('lmi_definition')
        self.lmi = lmi if isinstance(lmi, dict) else {}
        county_name = self.place.names[0] if self.place.names else (self.md.get('county_name') or '')
        self.sections = _claims(result, county_name, self.state_name, self.years) if self.years else []
        self.left_out: List[Tuple[str, str]] = []
        y1 = self.years[-1] if self.years else None
        sub_latest, _ = subtitle(self.place.label, [y1] if y1 else [], SERIES, self.place.short)
        sub_trend, _ = subtitle(self.place.label, self.years, SERIES, self.place.short)
        ct = self.md.get('ct_note') or ''
        caveats = [ct] if ct else ([N.CONNECTICUT] if self.place.connecticut else [])
        source_note = (f'FFIEC Community Reinvestment Act (CRA) small business data, {years_text(self.years)}: '
                       'loans of $1 million or less reported by covered banks, with state and national '
                       'comparisons from the same data. Analysis by NCRC JustData (BizSight).')
        self.ctx = S.Context('BizSight', self.place.label, self.place.text, self.years, SERIES, 'FFIEC CRA data',
                             source_note, sub_latest, sub_trend, self.place.dc, self.state_name,
                             self.place.single, caveats=caveats)
        self.county = {str(r.get('Variable', '')).strip(): r for r in _rows(result.get('county_summary_table'))}
        self.loans = {y: _cell(self.county.get(TOTAL_LOANS), y) for y in self.years}
        self.summary = result.get('summary_table') if isinstance(result.get('summary_table'), dict) else {}

    # ---- helpers ----
    def small(self, title, base, unit='loans') -> bool:
        if base is None or base < T.SMALL_BASE:
            self.left_out.append((title, f'fewer than {T.SMALL_BASE} {unit} in {self.ctx.last}'
                                  if base is not None else 'no data in this report'))
            return True
        return False

    def last_loans(self) -> Optional[float]:
        return self.loans.get(self.ctx.last)

    def common_caveats(self) -> List[str]:
        # The PDF states the PPP note on every report; so do the notes.
        return [CRA_DATA, SECTION_1071, PPP]

    # ---- slides ----
    def loans_by_year(self) -> Optional[SlideSpec]:
        title = 'Small business loans by year'
        if not any(v for v in self.loans.values()):
            self.left_out.append((title, 'no loans in this report'))
            return None
        what = N.claims_about(self.sections, 'county_summary_number_discussion', ('loans.total',))
        return S.by_year_columns(self.ctx, 'loans_by_year', title, self.loans, SERIES, what,
                                 caveats=self.common_caveats())

    def dollars_by_year(self) -> Optional[SlideSpec]:
        title = 'Loan dollars by year'
        values = {y: _cell(self.county.get(TOTAL_AMOUNT), y) for y in self.years}
        if not any(v for v in values.values()):
            self.left_out.append((title, 'no loan amounts in this report'))
            return None
        what = N.claims_about(self.sections, 'county_summary_amount_discussion', ('amount.total', 'average'))
        what.append('The chart labels round each year\'s dollars. The figures below are exact.')
        return S.by_year_columns(self.ctx, 'dollars_by_year', title, values, 'Loan dollars', what, unit='money',
                                 caveats=self.common_caveats())

    def under_1m(self) -> Optional[SlideSpec]:
        title = 'Loans to businesses under $1M'
        row = self.county.get(UNDER_1M)
        if row is None:
            self.left_out.append((title, 'not in this report'))
            return None
        if self.small(title, self.last_loans()):
            return None
        values = {y: _cell(row, y) for y in self.years}
        what = N.claims_about(self.sections, 'county_summary_number_discussion', ('revenue',))
        return S.trend_with_reference(self.ctx, 'under_1m', title, values, None,
                                      'Loans to businesses under $1M revenue', '', what, [REVENUE],
                                      self.common_caveats(), unit_noun='loans')

    def lmi_tracts(self) -> Optional[SlideSpec]:
        title = 'Small business loans in LMI tracts'
        row = self.county.get(LMI_TRACTS)
        if row is None:
            self.left_out.append((title, 'not in this report'))
            return None
        unclassified = parse(self.summary.get('unclassified_loans'))
        last = self.last_loans()
        base = None if last is None else last - (unclassified or 0)
        if self.small(title, base, 'loans with a tract income level'):
            return None
        values = {y: _cell(row, y) for y in self.years}
        what = N.claims_about(self.sections, 'county_summary_number_discussion', ('lmi',), note=True)
        cmp = {str(r.get('Metric', '')): r for r in _rows(self.r.get('comparison_table'))}
        col = f'County ({self.ctx.last})'
        extra = []
        for metric, label in (('Loans to Low Income Tracts (% of Classified Loans)', 'low-income tracts'),
                              ('Loans to Moderate Income Tracts (% of Classified Loans)', 'moderate-income tracts'),
                              ('Loans to Middle- or Upper-Income Tracts (% of Classified Loans)',
                               'middle- or upper-income tracts')):
            v = parse((cmp.get(metric) or {}).get(col))
            if v is not None:
                extra.append(f'{label} {pct(v)}')
        if extra:
            what.append(f'In {self.ctx.last}, loans by tract income level: {join(extra)}.')
        caveats = ['Tract shares are of loans with a census tract income level.']
        if unclassified:
            caveats.append(f'In {self.ctx.last}, {num(unclassified)} loans had no tract income level and are left '
                           'out of the tract shares.')
        if census_note(self.years):
            caveats.append(N.TRACT_BOUNDARIES)
        spec = S.trend_with_reference(self.ctx, 'lmi_tracts', title, values, None, 'Loans in LMI tracts', '',
                                      what, N.lmi_lines(self.lmi, borrower=False),
                                      caveats + self.common_caveats(), unit_noun='loans with a tract income level')
        return spec

    def comparison(self) -> Optional[SlideSpec]:
        title = 'Small business lending compared'
        rows = ordered_rows(_rows(self.r.get('comparison_table')))
        if not self.place.single:
            return None
        if not rows:
            self.left_out.append((title, 'this stored report has no comparison table'))
            return None
        year = self.ctx.last
        by = {str(r.get('Metric', '')).strip(): r for r in rows}
        total = by.get(TOTAL_LOANS) or {}
        if self.small(title, parse(total.get(f'County ({year})'))):
            return None
        metro = self.md.get('comparison_metro')
        values = {m: {a: parse((by.get(m) or {}).get(f'{a} ({year})')) for a in AREAS} for m, _ in COMPARE}
        present = [a for a in AREAS if any(v.get(a) is not None for v in values.values())]
        areas = S.area_names(self.ctx, metro, present)

        def line(label, row, unit):
            parts = []
            for a, n in areas:
                v = parse((row or {}).get(f'{a} ({year})'))
                shown = money(v) if unit == 'money' else num(v) if unit == 'count' else pct(v)
                parts.append(f'{n.lower() if a in ("County", "Metro", "National") and n != "DC" else n} {shown}')
            return f'{label}: {join(parts)}.'

        extra = [line('Total loans', total, 'count')]
        extra += [line(label, by[m], unit) for m, label, unit in NOTES_ROWS if m in by]
        definitions = [REVENUE] + N.lmi_lines(self.lmi, borrower=False)
        words = comparison_wording(self.place.dc, metro, 'DC' if self.place.dc else 'this county')
        if words['metro_note']:
            definitions.append(words['metro_note'])
        definitions.append(words['scope_note'])
        if self.place.dc:
            definitions.append('DC is its own state, so the chart has no state bar.')
        what = self.what_compare()
        caveats = ['The chart compares shares by number of loans. Loan dollars and the loan size mix are listed '
                   'in the numbers.', 'Tract shares are of loans with a census tract income level.']
        return S.comparison(self.ctx, 'comparison', title, values, list(COMPARE), metro, what, year, definitions,
                            caveats + self.common_caveats(), extra)

    def what_compare(self) -> List[str]:
        return N.paragraphs(N.claims_text(self.sections, 'comparison_number_discussion'))

    def top_lenders(self) -> Optional[SlideSpec]:
        title = 'Top small business lenders'
        ranked = []
        for r in _rows(self.r.get('top_lenders_table')):
            n = parse(r.get('Num Total'))
            if n is None or not r.get('Lender Name'):
                continue
            parts = []
            amt = parse(r.get('Amt Total'))
            if amt is not None:
                parts.append(money(amt))
            rev = parse(r.get('Numsb Under 1M %'))
            if rev is not None:
                parts.append(f'{pct(rev)} to businesses under $1M revenue')
            lmi = parse(r.get('Lmi Tract'))
            if lmi is not None:
                parts.append(f'{pct(lmi)} in LMI tracts')
            ranked.append((str(r.get('Lender Name')), n, (', ' + ', '.join(parts)) if parts else ''))
        ranked.sort(key=lambda t: (-t[1], t[0]))
        if not ranked:
            self.left_out.append((title, 'no lenders in this report'))
            return None
        if self.small(title, self.last_loans()):
            return None
        what = N.paragraphs(N.claims_text(self.sections, 'top_lenders_number_discussion'))
        return S.top_bars(self.ctx, 'top_lenders', title, ranked, SERIES, what, 'lenders',
                          ['The share to businesses under $1M revenue and the LMI tract share are of each '
                           'lender\'s loans in the county.'],
                          ['Lender names are as the CRA data report them.'] + self.common_caveats())

    def hhi(self) -> Optional[SlideSpec]:
        title = 'Market concentration (HHI)'
        rows = [r for r in self.r.get('hhi_by_year') or [] if isinstance(r, dict) and r.get('year') is not None]
        county = {int(float(r['year'])): parse(r.get('hhi_value')) for r in rows}
        county = {y: county.get(y) for y in self.years}
        if not any(v is not None for v in county.values()):
            self.left_out.append((title, 'no market concentration figures in this report'))
            return None
        if self.small(title, self.last_loans()):
            return None
        state = None
        if not self.place.dc:
            sv = {int(float(r['year'])): parse(r.get('state_hhi_value')) for r in rows}
            if any(v is not None for v in sv.values()):
                state = {y: sv.get(y) for y in self.years}
                name = next((r.get('state_name') for r in rows if r.get('state_name')), '')
                if name and not self.ctx.state:
                    self.ctx.state = str(name)
        what = N.paragraphs(N.claims_text(self.sections, 'hhi_trends_discussion'))
        return S.hhi(self.ctx, 'hhi', title, county, state, what, 'small business lending',
                     caveats=['This HHI measures small business lending by loan dollars in the CRA data. It is not '
                              'the deposit-based HHI used in bank merger review.'])

    # ---- the deck ----
    def deck(self) -> DeckSpec:
        slides = [self.loans_by_year(), self.dollars_by_year(), self.under_1m(), self.lmi_tracts(),
                  self.comparison(), self.top_lenders(), self.hhi()]
        slides = [s for s in slides if s is not None]
        y = years_text(self.years)
        cover_lines = [f'Small business lending in {self.place.label} from {y}, from the BizSight report in NCRC '
                       'JustData.',
                       'Each slide\'s notes list every plotted figure, definitions, caveats and the source.']
        if not self.place.single:
            cover_lines.append(f'Counties in this report: {self.place.listing()}. Comparison slides are left out '
                               'for a report of more than one county.')
        bullets = [f'FFIEC CRA small business data, {y}',
                   'Loans of $1 million or less reported by large banks',
                   'LMI means tract income below 80% of the area median',
                   f'No comparisons are drawn from fewer than {T.SMALL_BASE} loans',
                   'No borrower demographics (Section 1071 is not in effect)']
        methods = [N.block('Sources', [self.ctx.source_note, INCOME_SOURCE]),
                   N.block(N.DEFINITIONS, [REVENUE] + N.lmi_lines(self.lmi, borrower=False)),
                   N.block('Methods', [
                       f'No comparisons are drawn from fewer than {T.SMALL_BASE} loans. A slide whose base is '
                       f'under {T.SMALL_BASE} loans is left out.',
                       'Tract income shares use loans with a census tract income level. Revenue and loan size '
                       'shares use all loans.',
                       (self.lmi or {}).get('methods', ''),
                       *([N.TRACT_BOUNDARIES] if census_note(self.years) else []),
                       *self.common_caveats(),
                       *self.ctx.caveats])]
        if not self.place.single:
            methods.append(N.block('Counties', [self.place.listing()]))
        return DeckSpec('BizSight', f'Small business lending in {self.place.short or self.place.label}',
                        f'{y} | {SERIES}', analysis_date(self.md),
                        [N.block('What this deck covers', cover_lines), N.block(N.SOURCE, [self.ctx.source_note])],
                        slides, bullets, methods, self.left_out)


def deck_spec(result: Dict[str, Any]) -> DeckSpec:
    """The BizSight deck for a stored result (top-level tables, metadata)."""
    return _Builder(result).deck()

