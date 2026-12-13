# EXPORT STORE: finished PDF, Excel and PowerPoint files are stored and served
# again (shared/reporting/export_store.py). Raise export_store.EXPORT_REVISION
# whenever a change here alters what a downloaded file holds.
"""BranchSight's PowerPoint slides (Jay, 2026-12-10), built from the stored
result the PDF reads (pdf_report.py and comparison_pdf.py): report_data's
summary, comparison, by_bank, hhi_by_year and lmi_definition (or the
metadata's), and metadata's counties and years.

No AI text: notes come from build_facts and report_claims by code's own
selection. ai_insights is never read.
"""

from typing import Any, Dict, List, Optional, Tuple

from justdata.shared.reporting.area_comparison import AREAS, ordered_rows, short_metric
from justdata.shared.reporting.pptx import notes as N
from justdata.shared.reporting.pptx import shared_slides as S
from justdata.shared.reporting.pptx import theme as T
from justdata.shared.reporting.pptx.places import describe
from justdata.shared.reporting.pptx.spec import DeckSpec, SlideSpec, join, mid, num, parse, subtitle, years_text
from justdata.shared.utils.report_time import analysis_date

TOTAL = 'Total Branches'
SERIES = 'Bank branches'
DATA_NAME = 'FDIC Summary of Deposits'

# Table 1's three tract types: (summary row, series name, notes name).
TRACT_TYPES = (('LMI Only Branches', 'LMI only', 'LMI tracts that are not majority-minority'),
               ('MMCT Only Branches', 'Majority-minority only', 'majority-minority tracts that are not LMI'),
               ('Both LMICT/MMCT Branches', 'Both', 'tracts that are both LMI and majority-minority'))

# The comparison's share rows (comparison.py) and their category names.
COMPARE = (('Branches in LMI, Majority-White Tracts', 'LMI only'),
           ('Branches in Majority-Minority, Middle- and Upper-Income Tracts', 'Majority-minority only'),
           ('Branches in LMI and Majority-Minority Tracts', 'Both'))

TYPE_DEFINITIONS = [
    'LMI only: branches in low- or moderate-income (LMI) census tracts that are not majority-minority.',
    'Majority-minority only: branches in majority-minority census tracts that are middle- or upper-income.',
    'Both: branches in tracts that are both LMI and majority-minority.',
    'A majority-minority census tract is one where 50% or more of residents are people of color (anyone '
    'other than non-Hispanic White). The three groups do not overlap, and branches in other tracts are in '
    'the total only.',
]
UNCLASSIFIED = ('Branches in census tracts with no FFIEC income level are not counted as LMI, so they count in '
                'the total only, or in the majority-minority group when their tract is majority-minority.')
NO_DEPOSITS = ('Deposits are not compared across areas, because banks book deposits at the office they choose, '
               'often a main office, so deposits say little about a single branch.')
BOOKED = ('The HHI counts deposits at the office where each bank books them. In some cases a bank books an '
          'extraordinarily large amount of deposits at one office, often its main office, including deposits '
          'gathered far beyond the area, and that can throw off the HHI.')
CONNECTICUT = ('Connecticut replaced its eight counties with nine planning regions in 2022. This report assigns '
               'every branch to a planning region or an old county by the census tract it sits in, for every year, so '
               'both geographies have figures for all years.')
SMALL_EXCEPTION = 'The Bank branches by year slide is always kept.'
BANK_CHANGE = ("Net change counts all of a bank's branches from the first to the last year, matched on its FDIC "
               "RSSD ID.")


def _rows(value) -> List[Dict[str, Any]]:
    try:
        import pandas as pd
        if isinstance(value, pd.DataFrame):
            return value.to_dict('records') if not value.empty else []
    except ImportError:  # pragma: no cover
        pass
    return [dict(r) for r in (value or []) if isinstance(r, dict)]


def _by_year(row, years) -> Dict[int, Optional[float]]:
    return {y: parse((row or {}).get(str(y), (row or {}).get(y))) for y in years}


def _claims(report_data, counties, years):
    """The report's claim sections, code's own selection (no model)."""
    from justdata.apps.branchsight.analysis import build_facts, report_claims
    try:
        fs = build_facts(report_data, counties, years)
        return report_claims(fs, report_data)
    except Exception as exc:  # the notes lose their sentences, never the deck
        print(f'[pptx] branchsight claims left out: {exc!r}', flush=True)
        return []


def _lmi_texts(report_data, metadata) -> Dict[str, Any]:
    for source in (report_data, metadata):
        value = source.get('lmi_definition') if isinstance(source, dict) else None
        if isinstance(value, dict):
            return value
    return {}


def _signed(v) -> str:
    return 'no data' if v is None else (f'+{num(v)}' if v > 0 else num(v))


class _Builder:
    def __init__(self, result: Dict[str, Any]):
        self.rd = result.get('report_data') or {}
        self.md = result.get('metadata') or {}
        self.years = sorted({int(y) for y in (self.md.get('years') or [])})
        self.place = describe(self.md.get('counties') or self.md.get('county_name'))
        self.lmi = _lmi_texts(self.rd, self.md)
        self.sections = _claims(self.rd, self.place.names, self.years)
        self.left_out: List[Tuple[str, str]] = []
        self.summary = {str(r.get('Variable')): r for r in _rows(self.rd.get('summary'))}
        self.totals = _by_year(self.summary.get(TOTAL), self.years)
        y1 = self.years[-1] if self.years else None
        sub_latest, _ = subtitle(self.place.label, [y1] if y1 else [], SERIES, self.place.short)
        sub_trend, _ = subtitle(self.place.label, self.years, SERIES, self.place.short)
        caveats = [CONNECTICUT] if self.place.connecticut else []
        source_note = (f'FDIC Summary of Deposits (SOD), {years_text(self.years)}, every bank branch location, with '
                       'FFIEC census tract income and minority data. Analysis by NCRC JustData (BranchSight).')
        self.ctx = S.Context('BranchSight', self.place.label, self.place.text, self.years, SERIES, DATA_NAME,
                             source_note, sub_latest, sub_trend, self.place.dc, self.place.state,
                             self.place.single, unit_one='branch', unit_many='branches', caveats=caveats)

    # ---- helpers ----
    def what(self, key) -> List[str]:
        return N.paragraphs(N.claims_text(self.sections, key))

    def small(self, title, base) -> bool:
        """True (and the slide is listed as left out) when the base is under 30."""
        if base is None or base < T.SMALL_BASE:
            self.left_out.append((title, f'fewer than {T.SMALL_BASE} branches in {self.ctx.last}'
                                  if base is not None else 'no data in this report'))
            return True
        return False

    def latest_total(self) -> Optional[float]:
        return self.totals.get(self.ctx.last) if self.years else None

    # ---- slides ----
    def branches_by_year(self) -> Optional[SlideSpec]:
        title = 'Bank branches by year'
        if not any(v for v in self.totals.values()):
            self.left_out.append((title, 'no branches in this report'))
            return None
        what = []
        first, last = self.ctx.first, self.ctx.last
        a, b = self.totals.get(first), self.totals.get(last)
        if a is not None and b is not None and first != last:
            what.append(f'{mid(self.ctx.place)} had {num(a)} bank branches in {first} and {num(b)} in {last}.')
        return S.by_year_columns(self.ctx, 'branches_by_year', title, self.totals, 'Bank branches', what,
                                 caveats=['Counts are of branch locations in the FDIC Summary of Deposits, '
                                          'taken each June 30.'])

    def by_tract_type(self) -> Optional[SlideSpec]:
        title = 'Branches by tract type'
        rows = [(self.summary.get(label), name, words) for label, name, words in TRACT_TYPES]
        if not any(r for r, _, _ in rows):
            self.left_out.append((title, 'not in this report'))
            return None
        if self.small(title, self.latest_total()):
            return None
        ys = self.years
        groups = [(name, _by_year(r, ys)) for r, name, _ in rows]
        numbers = []
        for y in ys:
            parts = [f'{num(_by_year(r, ys).get(y))} in {words}' for r, _, words in rows]
            numbers.append(f'{y}: {join(parts)}, of {num(self.totals.get(y))} branches in all.')
        nets = [f'{name[:1].lower() + name[1:] if name != "LMI only" else name} {_signed(parse((r or {}).get("Net Change")))}'
                for r, name, _ in rows if parse((r or {}).get('Net Change')) is not None]
        if nets:
            numbers.append(f'Net change, {self.ctx.first} to {self.ctx.last}: {join(nets)}.')
        alt = (f'{title}. Column chart of the number of bank branches in each of three census tract types in '
               f'{self.ctx.place_text}, {years_text(ys)}.')
        return S.categories_by_year(self.ctx, 'by_tract_type', title, groups, self.what('table1'), numbers, alt,
                                    TYPE_DEFINITIONS + N.lmi_lines(self.lmi, borrower=False), [UNCLASSIFIED])

    def comparison(self) -> Optional[SlideSpec]:
        title = 'Branches by tract type compared'
        comp = self.rd.get('comparison') or {}
        rows = ordered_rows(comp.get('rows') or [])
        if not self.place.single:
            return None
        if not rows:
            self.left_out.append((title, 'this stored report has no comparison table'))
            return None
        year = comp.get('year') or self.ctx.last
        by = {short_metric(r.get('Metric')): r for r in rows}
        total = by.get(TOTAL) or {}
        if self.small(title, parse(total.get(f'County ({year})'))):
            return None
        metro = comp.get('metro') if any(str(k).startswith('Metro (') for k in rows[0]) else None
        values = {m: {a: parse((by.get(m) or {}).get(f'{a} ({year})')) for a in AREAS} for m, _ in COMPARE}
        areas = S.area_names(self.ctx, metro, [a for a in AREAS if f'{a} ({year})' in total])
        extra = ['Total branches: ' + join([f'{n.lower() if a != "State" and n != "DC" else n} '
                                            f'{num(parse(total.get(f"{a} ({year})")))}' for a, n in areas]) + '.']
        definitions = TYPE_DEFINITIONS + N.lmi_lines(self.lmi, borrower=False)
        from justdata.shared.reporting.area_comparison import comparison_wording
        words = comparison_wording(self.place.dc, metro, 'DC' if self.place.dc else 'this county')
        if metro:
            definitions.append(words['metro_note'])
        definitions.append(words['scope_note'])
        if self.place.dc:
            definitions.append('DC is its own state, so the chart has no state bar.')
        caveats = ['Each bar is a share of all branches in that area.', UNCLASSIFIED, NO_DEPOSITS]
        return S.comparison(self.ctx, 'comparison', title, values, list(COMPARE), metro, self.what('comparison'),
                            year, definitions, caveats, extra)

    def top_banks(self) -> Optional[SlideSpec]:
        title = 'Banks with the most branches'
        ranked = []
        for r in _rows(self.rd.get('by_bank')):
            n = parse(r.get('Total Branches'))
            if n is None or not r.get('Bank Name'):
                continue
            deposits = parse(r.get('Deposits ($ Millions)'))
            net = parse(r.get('Net Change'))
            extra = ((f', deposits ${num(deposits)} million' if deposits is not None else '')
                     + (f', net change {"+" if net > 0 else ""}{num(net)} since {self.ctx.first}'
                        if net is not None else ''))
            ranked.append((str(r.get('Bank Name')), n, extra))
        ranked.sort(key=lambda t: -t[1])
        if not ranked:
            self.left_out.append((title, 'no banks in this report'))
            return None
        if self.small(title, self.latest_total()):
            return None
        return S.top_bars(self.ctx, 'top_banks', title, ranked, 'Branches', self.what('table2'), 'banks',
                          [BANK_CHANGE, 'Deposits are in the bank\'s branches in this area, as the FDIC books '
                           'them, in millions of dollars.'],
                          ['Bank names are as reported to the FDIC.'])

    def hhi(self) -> Optional[SlideSpec]:
        title = 'Deposit market concentration'
        county = {}
        for r in _rows(self.rd.get('hhi_by_year')):
            if r.get('year') is not None:
                county[int(r['year'])] = parse(r.get('hhi_value'))
        county = {y: county.get(y) for y in self.years}
        if not any(v is not None for v in county.values()):
            self.left_out.append((title, 'no market concentration figures in this report'))
            return None
        if self.small(title, self.latest_total()):
            return None
        spec = S.hhi(self.ctx, 'hhi', title, county, None, self.what('hhi_trends_discussion'), 'bank deposits',
                     caveats=['This HHI measures deposits, as in bank merger review. It covers banks only. '
                              'Credit unions are not in the Summary of Deposits.'], firm='bank')
        return spec

    # ---- the deck ----
    def deck(self) -> DeckSpec:
        slides = [self.branches_by_year(), self.by_tract_type(), self.comparison(), self.top_banks(), self.hhi()]
        slides = [s for s in slides if s is not None]
        y = years_text(self.years)
        cover_lines = [f'Bank branches in {self.place.label} from {y}, from the BranchSight report in NCRC '
                       'JustData, using the FDIC Summary of Deposits.',
                       'Each slide\'s notes list every plotted figure, definitions, caveats and the source.']
        if not self.place.single:
            cover_lines.append(f'Counties in this report: {self.place.listing()}. Comparison slides are left out '
                               'for a report of more than one county.')
        bullets = [f'FDIC Summary of Deposits, {y}',
                   'Census tract income and minority status from the FFIEC',
                   'LMI means tract income below 80% of the area median',
                   f'No comparisons are drawn from fewer than {T.SMALL_BASE} branches',
                   'Notes on each slide explain the figures']
        methods = [N.block('Sources', [self.ctx.source_note]),
                   N.block(N.DEFINITIONS, TYPE_DEFINITIONS + N.lmi_lines(self.lmi, borrower=False)),
                   N.block('Methods', [
                       f'No comparisons are drawn from fewer than {T.SMALL_BASE} branches. A slide whose base is '
                       f'under {T.SMALL_BASE} branches is left out. ' + SMALL_EXCEPTION,
                       UNCLASSIFIED, NO_DEPOSITS, BOOKED,
                       (self.lmi or {}).get('methods', ''),
                       *([CONNECTICUT] if self.place.connecticut else [])])]
        if not self.place.single:
            methods.append(N.block('Counties', [self.place.listing()]))
        return DeckSpec('BranchSight', f'Bank branches in {self.place.short or self.place.label}',
                        f'{y} | {SERIES}', analysis_date(self.md),
                        [N.block('What this deck covers', cover_lines), N.block(N.SOURCE, [self.ctx.source_note])],
                        slides, bullets, methods, self.left_out)


def deck_spec(result: Dict[str, Any]) -> DeckSpec:
    """The BranchSight deck for a stored result (report_data, metadata)."""
    return _Builder(result).deck()
