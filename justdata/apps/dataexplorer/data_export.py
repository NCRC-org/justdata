"""Data download for R and Stata users (DataExplorer Lender Report and Area Report).

The Excel workbook is laid out for reading. This download is tidy data for analysis: one zip
holding data.csv and data.dta (one row per geography, year, loan purpose, role, topic, category and
measure), comparisons.csv and comparisons.dta and peers.csv and peers.dta (Lender Reports only), a
data dictionary and a README.

Everything is built from the stored report result. No query is run, nothing is recomputed that the
report did not already compute, and a count or denominator that is not stored is left blank:
shares are never turned back into counts. A share is count / denominator * 100 from the stored
counts, or, in a report stored before counts were kept, the share the report displayed.
Significance results are the ones already stored in the report.

Only the selected geography is exported. Nationwide figures (the page's Top Metros, the
Section 1 national loan purpose chart) are left out.
"""
import io
import logging
import math
import re
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)

PURPOSE_ORDER = ('purchase', 'refinance', 'equity')
PURPOSE_WORDS = {'purchase': 'home purchase', 'refinance': 'refinance', 'equity': 'home equity'}
_WIZARD_PURPOSES = {'home-purchase': 'purchase', 'refinance': 'refinance', 'home-equity': 'equity',
                    'purchase': 'purchase', 'equity': 'equity'}
_PURPOSE_NAME_COLUMNS = {'purchase': 'Home Purchase', 'refinance': 'Refinance', 'equity': 'Home Equity'}

TOPIC_ORDER = ('total', 'race_ethnicity', 'borrower_income', 'tract_income', 'tract_minority', 'loan_costs',
               'loan_dollars', 'market_concentration')
ROLE_ORDER = ('subject', 'peers', 'market', 'population', 'lender')

LENDER_TABLES = (('loans_by_race_ethnicity', 'race_ethnicity'), ('loans_by_borrower_income', 'borrower_income'),
                 ('loans_by_neighborhood_income', 'tract_income'),
                 ('loans_by_neighborhood_demographics', 'tract_minority'), ('loans_by_loan_costs', 'loan_costs'))
AREA_TABLES = LENDER_TABLES

# The base each kind of area share is taken over, as the loan_counts rows label it.
AREA_BASE_LABELS = {'race_ethnicity': 'Loans with race and ethnicity data',
                    'borrower_income': 'Loans with reported income'}

# A displayed share and a share worked out from stored counts may differ by rounding only.
ROUNDING_TOLERANCE = 0.06

DATA_COLUMNS = ['geography_type', 'geography_id', 'geography_name', 'year', 'period', 'loan_purpose', 'role',
                'lender_name', 'lei', 'lender_type', 'topic', 'category', 'category_label', 'measure', 'unit',
                'count', 'denominator', 'share', 'value']
COMPARISON_COLUMNS = ['geography_type', 'geography_id', 'geography_name', 'year', 'loan_purpose', 'topic',
                      'category', 'category_label', 'measure', 'unit', 'subject_value', 'peer_value', 'difference',
                      'subject_count', 'subject_denominator', 'peer_count', 'peer_denominator', 'tested',
                      'significant']
PEER_COLUMNS = ['lei', 'name', 'type', 'loans', 'purpose', 'year', 'chosen_by']
CUTOFF_COLUMNS = ['area_name', 'area_code', 'year', 'populated_tracts', 'p25_minority_share', 'p50_minority_share',
                  'p75_minority_share']

STRING_COLUMNS = {'geography_type', 'geography_id', 'geography_name', 'period', 'loan_purpose', 'role',
                  'lender_name', 'lei', 'lender_type', 'topic', 'category', 'category_label', 'measure', 'unit',
                  'name', 'type', 'purpose', 'chosen_by', 'file', 'variable', 'label', 'definition', 'units',
                  'allowed_values', 'area_name', 'area_code'}
COUNT_COLUMNS = {'year', 'count', 'denominator', 'tested', 'significant', 'subject_count', 'subject_denominator',
                 'peer_count', 'peer_denominator', 'loans', 'populated_tracts', 'p25_minority_share',
                 'p50_minority_share', 'p75_minority_share'}
DECIMAL_PLACES = {'share': 6, 'value': 4, 'subject_value': 6, 'peer_value': 6, 'difference': 6}


# ---- reading stored values -------------------------------------------------------------------

def parse_number(v: Any) -> Optional[float]:
    """A number from a stored number or display string ("1,234", "85.1%", "$554,232", "-$59,929", "$-1,200",
    "+1.4pp*"). None for blank, N/A, a dash or anything else, never 0."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if (isinstance(v, float) and not math.isfinite(v)) else float(v)
    s = str(v).strip().replace('−', '-')
    s = re.sub(r'(pp|[$,%*+\s])', '', s)
    if not re.fullmatch(r'-?(\d+\.?\d*|\.\d+)', s):
        return None
    return float(s)


def parse_count(v: Any) -> Optional[int]:
    n = parse_number(v)
    return None if n is None or n < 0 else int(round(n))


def _int_or_none(v: Any) -> Optional[int]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(round(f)) if math.isfinite(f) else None


def reconcile_share(displayed: Any, count: Optional[int], base: Optional[int]) -> Tuple[Optional[float], Optional[int]]:
    """(share 0 to 100, denominator) for one stored cell.

    With a stored count and a positive base the share is count / base * 100, but only when it agrees with the
    share the report displayed (to rounding). If it does not, the base is not what that share was taken over, so
    the displayed share is kept and the denominator is left blank. With no usable base the displayed share is kept
    (it may be None). A zero base gives no share."""
    shown = parse_number(displayed)
    if count is not None and base is not None:
        if base <= 0:
            return None, int(base)
        calc = count / base * 100
        if shown is None or abs(calc - shown) <= ROUNDING_TOLERANCE:
            return calc, int(base)
        return shown, None
    return shown, None


_CATEGORY_RULES = {
    'race_ethnicity': (('white', 'white'), ('hispanic', 'hispanic'), ('black', 'black'), ('asian', 'asian'),
                       ('native american', 'native_american'), ('hawaiian', 'hawaiian_pacific_islander'),
                       ('multi', 'multi_racial')),
    'income': (('low to moderate', 'low_to_moderate'), ('low income', 'low'), ('moderate income', 'moderate'),
               ('middle income', 'middle'), ('upper income', 'upper'), ('income not reported', 'not_reported')),
    'tract_minority': (('majority minority', 'majority_minority'), ('low minority', 'low_minority'),
                       ('moderate minority', 'moderate_minority'), ('middle minority', 'middle_minority'),
                       ('high minority', 'high_minority')),
    'loan_costs': (('property value', 'property_value'), ('loan amount', 'loan_amount'),
                   ('downpayment', 'downpayment_equity'), ('interest rate', 'interest_rate'),
                   ('closing costs', 'closing_costs'), ('origination fees', 'origination_fees')),
}


def category_for(topic: str, label: str) -> str:
    key = 'income' if topic in ('borrower_income', 'tract_income') else topic
    low = str(label).strip().lower()
    for start, slug in _CATEGORY_RULES.get(key, ()):
        if low.startswith(start):
            return slug
    return re.sub(r'_+', '_', re.sub(r'[^a-z0-9]+', '_', re.sub(r'\(%\)', '', low))).strip('_') or 'other'


def clean_label(label: Any) -> str:
    return re.sub(r'\s+', ' ', str(label).replace(' (%)', '').replace('(%)', '')).strip()


def cost_unit(category: str) -> str:
    return 'percent' if category == 'interest_rate' else 'dollars'


def _year_keys(row: Dict[str, Any], suffix: str = '') -> List[int]:
    pat = re.compile(r'^(\d{4})' + re.escape(suffix) + '$')
    return sorted({int(m.group(1)) for k in row for m in [pat.match(str(k))] if m})


def _rows(value: Any) -> List[Dict[str, Any]]:
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


# ---- context: purposes, geography, applications ---------------------------------------------

def chosen_purposes(metadata: Dict[str, Any]) -> List[str]:
    """The loan purposes the report was run for, from the stored metadata (empty when not recorded)."""
    raw = ((metadata.get('hmda_filters') or {}).get('loan_purpose')
           or (metadata.get('filters') or {}).get('loanPurpose') or [])
    if isinstance(raw, str):
        raw = [raw]
    out = [_WIZARD_PURPOSES[p] for p in raw if p in _WIZARD_PURPOSES]
    return [p for p in PURPOSE_ORDER if p in out]


def purpose_views(by_purpose: Dict[str, Any], chosen: List[str]) -> List[Tuple[str, str]]:
    """[(stored key, purpose label)]. Keys named for a purpose are used and 'all' is skipped. A report stored
    before purposes were kept apart holds only 'all': it is labelled with the one purpose chosen, else 'all'."""
    keys = [k for k in (by_purpose or {}) if k != 'all']
    if keys:
        order = {p: i for i, p in enumerate(PURPOSE_ORDER)}
        return [(k, k) for k in sorted(keys, key=lambda k: (order.get(k, 99), str(k)))]
    if 'all' in (by_purpose or {}):
        return [('all', chosen[0] if len(chosen) == 1 else 'all')]
    return []


def is_applications(report_data: Dict[str, Any], metadata: Dict[str, Any]) -> bool:
    if (report_data or {}).get('data_type') == 'applications' or (metadata or {}).get('data_type') == 'applications':
        return True
    taken = ((metadata or {}).get('hmda_filters') or {}).get('action_taken')
    if isinstance(taken, list) and taken:
        return set(str(t) for t in taken) != {'1'}
    return (metadata or {}).get('filters', {}).get('actionTaken') == 'application'


def geography_for(report_type: str, metadata: Dict[str, Any], report_data: Dict[str, Any]) -> Dict[str, str]:
    """geography_type, geography_id (a code, as text) and geography_name for the selected geography."""
    if report_type == 'lender':
        scope = str(metadata.get('geography_scope') or '')
        method = str(metadata.get('geographic_selection_method') or scope or 'Selected geography')
        counties = str(metadata.get('geography') or '').strip()
        name = f'{method} ({counties})' if counties else method
        # One metro picked by the user: name its counties, with the FIPS code when there is one.
        top = report_data.get('top_counties') if isinstance(report_data, dict) else None
        rows = [r for r in ((top or {}).get('rows') or []) if r.get('row_type') == 'county']
        markets = metadata.get('markets_analyzed') or []
        if scope == 'custom' and len(rows) == 1 and len(markets) == 1 and markets[0].get('counties') == 1:
            return {'geography_type': 'county', 'geography_id': str(rows[0].get('geoid5') or '').zfill(5),
                    'geography_name': str(rows[0].get('name') or name)}
        if scope == 'custom' and len(markets) == 1:
            m = markets[0]
            n, total = m.get('counties'), m.get('total_counties')
            part = f' ({n} of {total} counties)' if n and total and n != total else ''
            return {'geography_type': 'metro' if n and n == total else 'counties', 'geography_id': 'multiple',
                    'geography_name': str(m.get('name') or name) + part}
        return {'geography_type': scope or 'lender_market', 'geography_id': scope, 'geography_name': name}
    counties = [str(c).zfill(5) for c in (metadata.get('counties') or [])]
    cbsa = str(metadata.get('cbsa') or '')
    total = metadata.get('cbsa_total_counties')
    whole_metro = bool(cbsa) and (not total or len(counties) >= int(total))
    names = [str(n) for n in (metadata.get('county_names') or [])]
    if whole_metro:
        gtype, gid = 'metro', cbsa
    elif len(counties) == 1:
        gtype, gid = 'county', counties[0]
    else:
        gtype, gid = 'counties', 'multiple'
    name = str(metadata.get('cbsa_name') or '') or (', '.join(names) if 0 < len(names) <= 3 else f'{len(counties)} counties')
    if cbsa and not whole_metro and total:
        name += f' ({len(counties)} of {total} counties)'
    return {'geography_type': gtype, 'geography_id': gid, 'geography_name': name}


# ---- the builder ----------------------------------------------------------------------------

class _Build:
    def __init__(self, result: Dict[str, Any], report_data: Dict[str, Any], report_type: str):
        self.result = result or {}
        self.full = (self.result.get('report_data') or {})
        self.rd = report_data or {}
        self.type = report_type
        self.md = self.result.get('metadata') or {}
        self.apps = is_applications(self.rd, self.md)
        self.word = 'applications' if self.apps else 'loans'
        self.chosen = chosen_purposes(self.md)
        self.geo = geography_for(report_type, self.md, self.rd)
        self.data: List[Dict[str, Any]] = []
        self.comparisons: List[Dict[str, Any]] = []
        self._seen_totals = set()
        lender = self.md.get('lender') or {}
        self.lender_name = str(lender.get('name') or '') if report_type == 'lender' else ''
        self.lei = str(lender.get('lei') or '') if report_type == 'lender' else ''
        self.lender_type = str(lender.get('type') or '') if report_type == 'lender' else ''

    # -- row helpers
    def add(self, **f):
        row = {c: None for c in DATA_COLUMNS}
        row.update(self.geo)
        row.update(f)
        self.data.append(row)

    def _total(self, purpose, year, role, count):
        key = (purpose, year, role)
        if count is None or key in self._seen_totals:
            return
        self._seen_totals.add(key)
        who = {}
        if role == 'subject':
            who = {'lender_name': self.lender_name, 'lei': self.lei, 'lender_type': self.lender_type}
        self.add(year=year, loan_purpose=purpose, role=role, topic='total', category='all',
                 category_label='All ' + self.word, measure='total_' + self.word, unit=self.word, count=count, **who)

    # -- Lender Report
    def lender(self):
        s2 = self.rd.get('section2') or {}
        for key, purpose in purpose_views(s2.get('by_purpose') or {}, self.chosen):
            tables = (s2.get('by_purpose') or {}).get(key) or {}
            for table_key, topic in LENDER_TABLES:
                for row in _rows(tables.get(table_key)):
                    self._lender_row(purpose, topic, row)
        self._dollars('subject')

    def _lender_row(self, purpose, topic, r):
        metric = str(r.get('Metric') or '')
        label = clean_label(metric)
        who = {'lender_name': self.lender_name, 'lei': self.lei, 'lender_type': self.lender_type}
        for y in sorted(set(_year_keys(r, '_Subject')) | set(_year_keys(r, '_Peer'))):
            sub, peer = r.get(f'{y}_Subject'), r.get(f'{y}_Peer')
            if metric.lower().startswith('total loans'):
                self._total(purpose, y, 'subject', parse_count(sub))
                self._total(purpose, y, 'peers', parse_count(peer))
                continue
            cat = category_for(topic, metric)
            if topic == 'loan_costs':
                unit = cost_unit(cat)
                sv, pv = parse_number(sub), parse_number(peer)
                for role, val, extra in (('subject', sv, who), ('peers', pv, {})):
                    if val is not None:
                        self.add(year=y, loan_purpose=purpose, role=role, topic=topic, category=cat,
                                 category_label=label, measure='average', unit=unit, value=val, **extra)
                diff = parse_number(r.get(f'{y}_Diff'))
                if sv is not None and pv is not None and diff is not None:
                    self._comparison(y, purpose, topic, cat, label, 'average', unit, sv, pv, diff, (None,) * 4, 0, None)
                continue
            parts = {}
            for role, shown in (('subject', sub), ('peers', peer)):
                n, base = _int_or_none(r.get(f'{y}_{"Subject" if role == "subject" else "Peer"}_n')), \
                    _int_or_none(r.get(f'{y}_{"Subject" if role == "subject" else "Peer"}_base'))
                share, den = reconcile_share(shown, n, base)
                parts[role] = (share, n, den)
                if share is not None or n is not None or den is not None:
                    self.add(year=y, loan_purpose=purpose, role=role, topic=topic, category=cat, category_label=label,
                             measure='share', unit='percent', count=n, denominator=den, share=share,
                             **(who if role == 'subject' else {}))
            (ss, sn, sd), (ps, pn, pd_) = parts['subject'], parts['peers']
            if ss is None and ps is None:
                continue
            diff = ss - ps if ss is not None and ps is not None else parse_number(r.get(f'{y}_Diff'))
            tested, sig = self._test_result(r, y)
            self._comparison(y, purpose, topic, cat, label, 'share', 'percent', ss, ps, diff, (sn, sd, pn, pd_), tested, sig)

    @staticmethod
    def _test_result(r, y):
        """(tested, significant) as the report stored them. Never recomputed. A report stored before
        'tested' was kept says tested only when it recorded a significant result; otherwise both are unknown."""
        if f'{y}_Diff_Tested' in r:
            tested = bool(r.get(f'{y}_Diff_Tested'))
            sig = r.get(f'{y}_Diff_Significant')
            return (1, None if sig is None else int(bool(sig))) if tested else (0, None)
        if r.get(f'{y}_Diff_Significant') is True:
            return 1, 1
        return None, None

    def _comparison(self, y, purpose, topic, cat, label, measure, unit, sv, pv, diff, counts, tested, sig):
        sn, sd, pn, pd_ = counts
        row = {c: None for c in COMPARISON_COLUMNS}
        row.update(self.geo)
        row.update(year=y, loan_purpose=purpose, topic=topic, category=cat, category_label=label, measure=measure,
                   unit=unit, subject_value=sv, peer_value=pv, difference=diff, subject_count=sn,
                   subject_denominator=sd, peer_count=pn, peer_denominator=pd_, tested=tested,
                   significant=sig if tested else None)
        self.comparisons.append(row)

    # -- Area Report
    def area(self):
        s2 = self.rd.get('section2') or {}
        by_purpose = s2.get('by_purpose') or {}
        for key, purpose in purpose_views(by_purpose, self.chosen):
            tables = by_purpose.get(key) or {}
            counts = tables.get('loan_counts') or {}
            for table_key, topic in AREA_TABLES:
                rows = _rows(tables.get(table_key + '_all')) or _rows(tables.get(table_key))
                self._area_table(purpose, topic, rows, {clean_label(r.get('Metric')): r for r in _rows(counts.get(table_key))})
        self._dollars('market')
        self._hhi(by_purpose)
        self._section3()

    def _area_table(self, purpose, topic, rows, count_rows):
        base_label = AREA_BASE_LABELS.get(topic, 'Total Loans')
        for r in rows:
            metric = str(r.get('Metric') or '')
            label = clean_label(metric)
            years = _year_keys(r)
            if metric.lower().startswith('total loans'):
                for y in years:
                    self._total(purpose, y, 'market', parse_count(r.get(str(y))))
                continue
            cat = category_for(topic, metric)
            if topic == 'loan_costs':
                for y in years:
                    val = parse_number(r.get(str(y)))
                    if val is not None:
                        self.add(year=y, loan_purpose=purpose, role='market', topic=topic, category=cat,
                                 category_label=label, measure='average', unit=cost_unit(cat), value=val)
                continue
            counted = count_rows.get(label) or {}
            base_row = count_rows.get(base_label) or {}
            for y in years:
                n, base = parse_count(counted.get(str(y))), parse_count(base_row.get(str(y)))
                share, den = reconcile_share(r.get(str(y)), n, base)
                if share is not None or n is not None or den is not None:
                    self.add(year=y, loan_purpose=purpose, role='market', topic=topic, category=cat, category_label=label,
                             measure='share', unit='percent', count=n, denominator=den, share=share)
            pop = parse_number(r.get('Population Share (%)'))
            if pop is not None:
                self.add(loan_purpose=purpose, role='population', topic=topic, category=cat, category_label=label,
                         measure='population_share', unit='percent', share=pop)

    def _section3(self):
        """Every lender in the area (the stored all-lenders tables, else the page's top lenders), over the report's
        years together. The tables hold no LEI, so lei is blank."""
        s3 = self.full.get('section3') or {}
        all_lenders = self.full.get('section3_all_lenders') or {}
        years = [int(y) for y in (s3.get('years') or self.rd.get('years') or []) if str(y).isdigit()]
        period = f'{min(years)}-{max(years)}' if len(years) > 1 else (str(years[0]) if years else None)
        by_purpose = s3.get('by_purpose') or {}
        for key, purpose in purpose_views(all_lenders or by_purpose, self.chosen):
            source = (all_lenders.get(key) if all_lenders else None) or by_purpose.get(key) or {}
            seen = set()
            for table_key, topic in AREA_TABLES:
                rows = source.get(table_key)
                if topic == 'loan_costs' and isinstance(rows, dict):
                    rows = rows.get('All')
                for r in _rows(rows):
                    self._lender_in_area(purpose, topic, r, period, years, seen)

    def _lender_in_area(self, purpose, topic, r, period, years, seen):
        name = str(r.get('Lender') or '')
        who = {'role': 'lender', 'lender_name': name, 'lender_type': str(r.get('Lender Type') or '') or None,
               'loan_purpose': purpose}
        total = parse_count(r.get('Total Loans'))
        if topic == 'loan_costs':
            latest = max(years) if years else None
            for col in ('Property Value', 'Loan Amount', 'Downpayment/Equity', 'Interest Rate', 'Closing Costs',
                        'Origination Fees'):
                val = parse_number(r.get(col))
                if val is not None:
                    cat = category_for(topic, col)
                    self.add(year=latest, period=str(latest) if latest else None, topic=topic, category=cat,
                             category_label=col, measure='average', unit=cost_unit(cat), value=val, **who)
            return
        if name not in seen and total is not None:
            seen.add(name)
            self.add(period=period, topic='total', category='all', category_label='All ' + self.word,
                     measure='total_' + self.word, unit=self.word, count=total, **who)
        base = _int_or_none(r.get('_share_base')) if topic == 'race_ethnicity' else \
            _int_or_none(r.get('_income_base')) if topic == 'borrower_income' else total
        for col, shown in r.items():
            col = str(col)
            if col.startswith('_') or not col.endswith('(%)') or col.startswith('Income Not Reported'):
                continue
            n = _int_or_none(r.get('_n:' + col))
            share, den = reconcile_share(shown, n, base)
            if share is None and n is None:
                continue
            self.add(period=period, topic=topic, category=category_for(topic, col), category_label=clean_label(col),
                     measure='share', unit='percent', count=n, denominator=den, share=share, **who)

    # -- Section 1 dollars and Section 4 HHI (both selected geography)
    def _by_purpose_values(self, rows, role, topic, measure, unit):
        s2 = self.rd.get('section2') or {}
        views = purpose_views(s2.get('by_purpose') or {}, self.chosen)
        for key, purpose in views:
            col = _PURPOSE_NAME_COLUMNS.get(purpose)
            if not col:
                continue   # a combined 'all' view has no purpose to read
            for r in _rows(rows):
                y, val = _int_or_none(r.get('year')), parse_number(r.get(col))
                if y is None or val is None:
                    continue
                extra = {'lender_name': self.lender_name, 'lei': self.lei, 'lender_type': self.lender_type} \
                    if role == 'subject' else {}
                self.add(year=y, loan_purpose=purpose, role=role, topic=topic, category='all',
                         category_label='All ' + self.word, measure=measure, unit=unit, value=val, **extra)

    def _dollars(self, role):
        self._by_purpose_values(self.rd.get('loan_amount_purpose_over_time'), role, 'loan_dollars', 'total_amount', 'dollars')

    def _hhi(self, by_purpose):
        excel = (self.full.get('excel_years') or {}).get('section4') or {}
        rows = excel.get('hhi_by_year_purpose') or (self.rd.get('section4') or {}).get('hhi_by_year_purpose') or []
        self._by_purpose_values(rows, 'market', 'market_concentration', 'hhi', 'index')


# ---- tables and files -----------------------------------------------------------------------

def _frame(rows: List[Dict[str, Any]], columns: List[str]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=columns)
    for c in columns:
        if c in STRING_COLUMNS:
            df[c] = df[c].map(lambda v: '' if v is None or (isinstance(v, float) and math.isnan(v)) else str(v)).astype(object)
        elif c in COUNT_COLUMNS:
            df[c] = pd.to_numeric(df[c], errors='coerce').round().astype('Int64')
        else:
            df[c] = pd.to_numeric(df[c], errors='coerce').astype('float64')
            if c in DECIMAL_PLACES:
                df[c] = df[c].round(DECIMAL_PLACES[c])
    return df


def _sort_data(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    key = pd.DataFrame({
        'p': df['loan_purpose'].map(lambda p: PURPOSE_ORDER.index(p) if p in PURPOSE_ORDER else 9),
        'y': df['year'].fillna(9999) if 'year' in df else 0,
        'r': df['role'].map(lambda r: ROLE_ORDER.index(r) if r in ROLE_ORDER else 9) if 'role' in df else 0,
        't': df['topic'].map(lambda t: TOPIC_ORDER.index(t) if t in TOPIC_ORDER else 9),
    })
    order = key.assign(n=range(len(df))).sort_values(['p', 'y', 'r', 't', 'n']).index
    return df.loc[order].reset_index(drop=True)


def _sort_comparisons(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    key = pd.DataFrame({
        'p': df['loan_purpose'].map(lambda p: PURPOSE_ORDER.index(p) if p in PURPOSE_ORDER else 9),
        'y': df['year'].fillna(9999),
        't': df['topic'].map(lambda t: TOPIC_ORDER.index(t) if t in TOPIC_ORDER else 9),
    })
    order = key.assign(n=range(len(df))).sort_values(['p', 'y', 't', 'n']).index
    return df.loc[order].reset_index(drop=True)


def peers_frame(result: Dict[str, Any]) -> pd.DataFrame:
    rows = []
    for p in _rows((result or {}).get('peer_list')):
        rows.append({'lei': p.get('lei'), 'name': p.get('name'), 'type': p.get('type'), 'loans': p.get('loans'),
                     'purpose': p.get('purpose') or 'all', 'year': p.get('year'), 'chosen_by': p.get('chosen_by')})
    return _frame(rows, PEER_COLUMNS)


def cutoffs_frame(report_data: Dict[str, Any]) -> pd.DataFrame:
    """The minority share cutoffs behind the neighborhood demographics groups (Lender Reports), one row per
    area and year, from the report's Excel data (lender_analysis/pushdown.minority_cutoff_rows)."""
    rows = []
    for r in _rows((report_data or {}).get('minority_cutoffs')):
        rows.append({'area_name': r.get('Area'), 'area_code': r.get('Area code'), 'year': r.get('Year'),
                     'populated_tracts': r.get('Populated tracts'),
                     'p25_minority_share': r.get('25th percentile minority share (%)'),
                     'p50_minority_share': r.get('50th percentile minority share (%)'),
                     'p75_minority_share': r.get('75th percentile minority share (%)')})
    return _frame(rows, CUTOFF_COLUMNS)


def csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False, na_rep='', lineterminator='\n').encode('utf-8')


def stata_bytes(df: pd.DataFrame, labels: Dict[str, str]) -> bytes:
    """A Stata 118 file. Strings stay strings (LEIs and FIPS codes keep their zeros), counts are integers when
    nothing is missing, else numbers with missing as '.', and an all-missing number column stays numeric."""
    out = pd.DataFrame(index=df.index)
    for c in df.columns:
        s = df[c]
        if c in STRING_COLUMNS:
            out[c] = s.astype(object).where(s.notna(), '').astype(str)
        elif str(s.dtype) == 'Int64':
            out[c] = s.astype('float64') if s.isna().any() or (len(s) and int(s.max()) > 2_000_000_000) \
                else s.astype('int32')
        else:
            out[c] = s.astype('float64')
    buf = io.BytesIO()
    out.to_stata(buf, write_index=False, version=118, variable_labels={k: v[:80] for k, v in labels.items() if k in out.columns})
    return buf.getvalue()


# ---- dictionary and README ------------------------------------------------------------------

def dictionary_rows(word: str, report_type: str) -> List[Dict[str, str]]:
    geo = [('geography_type', 'Kind of geography', 'metro, county, counties (part of a metro), or the lender market option (all_cbsas, loan_cbsas, branch_cbsas, custom).', '', ''),
           ('geography_id', 'Geography code', 'CBSA code, county FIPS, or the lender market option. Text, so leading zeros are kept. "multiple" means several counties listed in the README.', '', ''),
           ('geography_name', 'Geography name', 'The selected geography as named on the report.', '', '')]
    data = geo + [
        ('year', 'HMDA year', 'Calendar year of the loans. Blank for rows that cover all report years together (area lender rows) and for population shares.', 'year', ''),
        ('period', 'Years covered', 'Years the row covers when it is not one year, such as 2023-2025. Used for area lender rows.', '', ''),
        ('loan_purpose', 'Loan purpose', 'Loan purpose the row is for. "all" appears only for an older stored report whose purposes were not kept apart.', '', 'purchase, refinance, equity, all'),
        ('role', 'Who the row describes', 'subject = the lender (Lender Report). peers = the lender\'s peer group together. market = all lenders in the area (Area Report). population = the area\'s population shares. lender = one lender in an Area Report lender table.', '', 'subject, peers, market, population, lender'),
        ('lender_name', 'Lender name', 'Name of the lender the row describes. Blank for peers, market and population.', '', ''),
        ('lei', 'Lender LEI', 'Legal Entity Identifier, as text. Blank where the stored report does not hold it (Area Report lender rows).', '', ''),
        ('lender_type', 'Lender type', 'Lender type as shown on the report.', '', ''),
        ('topic', 'Table the row comes from', 'total = ' + word + ' counted. race_ethnicity, borrower_income, tract_income (neighborhood income), tract_minority (neighborhood minority share), loan_costs (averages), loan_dollars (total loan dollars), market_concentration (HHI).', '', ', '.join(TOPIC_ORDER)),
        ('category', 'Group within the topic', 'Short code for the group, such as white, low, high_minority, property_value.', '', ''),
        ('category_label', 'Group label', 'The group as the report labels it, including income or minority bands.', '', ''),
        ('measure', 'What the numbers are', 'share = percent of the denominator. average = average cost. total_' + word + ' = count. total_amount = loan dollars. hhi = Herfindahl-Hirschman Index. population_share = share of the area\'s people.', '', ''),
        ('unit', 'Unit of value or share', 'percent, dollars, ' + word + ', or index.', '', 'percent, dollars, ' + word + ', index'),
        ('count', 'Count', 'Number of ' + word + ' in the group. Blank when the stored report does not hold it.', word, ''),
        ('denominator', 'Denominator', 'Number of ' + word + ' the share is taken over. For race shares this counts only ' + word + ' with race and ethnicity data. For borrower income it counts only ' + word + ' with reported income. Blank when not stored.', word, ''),
        ('share', 'Share, 0 to 100', 'Percent of the denominator, on a 0 to 100 scale (25 means 25 percent). count / denominator * 100 when both are stored. Blank when there is no denominator.', 'percent', '0 to 100'),
        ('value', 'Value', 'Average cost in dollars (interest rate in percent), total loan dollars, or HHI. Blank for shares and counts.', 'dollars, percent or index', ''),
    ]
    comp = geo + [
        ('year', 'HMDA year', 'Calendar year compared.', 'year', ''),
        ('loan_purpose', 'Loan purpose', 'Loan purpose compared.', '', 'purchase, refinance, equity, all'),
        ('topic', 'Table', 'Same codes as data.csv.', '', ', '.join(t for t in TOPIC_ORDER if t not in ('total', 'loan_dollars', 'market_concentration'))),
        ('category', 'Group', 'Same codes as data.csv.', '', ''),
        ('category_label', 'Group label', 'The group as the report labels it.', '', ''),
        ('measure', 'What is compared', 'share or average.', '', 'share, average'),
        ('unit', 'Unit', 'percent or dollars.', '', 'percent, dollars'),
        ('subject_value', 'Lender value', 'The lender\'s share (0 to 100) or average.', 'percent or dollars', ''),
        ('peer_value', 'Peer value', 'The peer group\'s share (0 to 100) or average.', 'percent or dollars', ''),
        ('difference', 'Lender minus peers', 'Lender value minus peer value, in percentage points for shares or in dollars (percentage points for the interest rate).', 'percentage points or dollars', ''),
        ('subject_count', 'Lender count', 'Lender ' + word + ' in the group. Blank when not stored.', word, ''),
        ('subject_denominator', 'Lender denominator', 'Lender ' + word + ' the share is taken over. Blank when not stored.', word, ''),
        ('peer_count', 'Peer count', 'Peer ' + word + ' in the group. Blank when not stored.', word, ''),
        ('peer_denominator', 'Peer denominator', 'Peer ' + word + ' the share is taken over. Blank when not stored.', word, ''),
        ('tested', 'Was the difference tested', '1 if the report tested the difference, 0 if it did not (too few ' + word + ', or averages, which are not tested). Blank in older stored reports that did not record it.', '', '0, 1'),
        ('significant', 'Significant result', '1 if the stored test found a significant difference at the 5 percent level, 0 if not. Blank when tested is 0 or blank. This is the result the report stored, not recomputed.', '', '0, 1, blank'),
    ]
    peers = [
        ('lei', 'Peer LEI', 'Legal Entity Identifier, as text.', '', ''),
        ('name', 'Peer name', 'Lender name.', '', ''),
        ('type', 'Peer type', 'Lender type.', '', ''),
        ('loans', 'Peer ' + word, 'Peer ' + word + ' in the report scope (the selected geography and filters). When year is filled, they are the ' + word + ' in that year only.', word, ''),
        ('purpose', 'Loan purpose of the peer group', 'The loan purpose this peer was chosen for. "all" means the same peers were used for every purpose.', '', 'purchase, refinance, equity, all'),
        ('year', 'Year the peer was chosen for', 'The HMDA year this peer was chosen for. The default rule picks peers for each year on its own, so a lender can be a peer in some years and not others. Blank when the same peers were used in every year (a list the user chose, or a group such as all banks).', 'year', ''),
        ('chosen_by', 'Who chose the peer', 'user = picked by the person running the report. rule = picked by the report\'s volume rule.', '', 'user, rule'),
    ]
    out = [('data.csv / data.dta',) + r for r in data]
    if report_type == 'lender':
        out += [('comparisons.csv / comparisons.dta',) + r for r in comp]
        out += [('peers.csv / peers.dta',) + r for r in peers]
        out += [('minority_cutoffs.csv / minority_cutoffs.dta',) + r for r in CUTOFF_DICTIONARY]
    return [dict(zip(['file', 'variable', 'label', 'definition', 'units', 'allowed_values'], r)) for r in out]


CUTOFF_DICTIONARY = [
    ('area_name', 'Area', 'FFIEC metropolitan area or division, or a state\'s nonmetropolitan area, for that year. Where '
     'the FFIEC code is not one of today\'s metros, the name says which of today\'s metros its tracts lie in.', '', ''),
    ('area_code', 'FFIEC area code', 'MSA/MD code, or the state FIPS code followed by -99999 for a nonmetropolitan area. Text.', '', ''),
    ('year', 'Year', 'HMDA year. The cutoffs use that year\'s FFIEC census file.', 'year', ''),
    ('populated_tracts', 'Populated tracts', 'Census tracts in the area with people, all counted whether or not they had loans.', 'tracts', ''),
    ('p25_minority_share', '25th percentile minority share', 'Tracts at or below this share are low minority. '
     'Rounded to a whole percent; the groups use the exact value.', 'percent', ''),
    ('p50_minority_share', '50th percentile minority share', 'Tracts above the 25th percentile and at or below this '
     'are moderate minority. Rounded to a whole percent.', 'percent', ''),
    ('p75_minority_share', '75th percentile minority share', 'Tracts above the 50th percentile and at or below this '
     'are middle minority; above it, high minority. Rounded to a whole percent.', 'percent', ''),
]


def labels_from_dictionary(rows: List[Dict[str, str]], file_prefix: str) -> Dict[str, str]:
    return {r['variable']: r['label'] for r in rows if r['file'].startswith(file_prefix)}


_FILTER_NAMES = {'action_taken': 'Action taken', 'occupancy_type': 'Occupancy', 'total_units': 'Total units',
                 'construction_method': 'Construction method', 'loan_type': 'Loan type',
                 'reverse_mortgage': 'Reverse mortgages', 'lien_status': 'Lien status', 'loan_purpose': 'Loan purpose'}


_CODE_WORDS = {
    'action_taken': {'1': 'originated', '2': 'approved but not accepted', '3': 'denied', '4': 'withdrawn',
                     '5': 'closed for incompleteness'},
    'occupancy_type': {'1': 'owner-occupied', '2': 'second home', '3': 'investment property'},
    'construction_method': {'1': 'site-built', '2': 'manufactured'},
    'loan_type': {'1': 'conventional', '2': 'FHA', '3': 'VA', '4': 'USDA (RHS or FSA)'},
    'lien_status': {'first': 'first lien for home purchase and refinance, all liens for home equity', 'all': 'all liens'},
    'loan_purpose': {'purchase': 'home purchase', 'refinance': 'refinance', 'equity': 'home equity'},
}
_GROUP_WORDS = {'peers': 'lenders with similar loan volume', 'all': 'all lenders', 'banks': 'all banks',
                'mortgage': 'all mortgage companies', 'credit_unions': 'all credit unions', 'custom': 'lenders chosen by the user'}


def _words(key: str, value: Any) -> str:
    names = _CODE_WORDS.get(key, {})
    return ', '.join(names.get(str(v), str(v)) for v in (value if isinstance(value, list) else [value]))


def _filter_lines(b: _Build) -> List[str]:
    lines = []
    if b.type == 'lender':
        f = b.md.get('hmda_filters') or {}
        for k, name in _FILTER_NAMES.items():
            if k in f:
                lines.append(f"{name}: {_words(k, f[k])}")
        if b.md.get('comparison_group'):
            g = str(b.md['comparison_group'])
            lines.append(f"Comparison group: {_GROUP_WORDS.get(g, g)}")
    else:
        f = b.md.get('filters') or {}
        for k in sorted(f):
            v = f[k]
            lines.append(f"{k}: {', '.join(map(str, v)) if isinstance(v, list) else v}")
    return lines or ['No filters were recorded with this report.']


def _lien_line(b: _Build) -> str:
    lien = ((b.md.get('hmda_filters') or {}).get('lien_status') if b.type == 'lender'
            else ('all' if (b.md.get('filters') or {}).get('lienStatus') == 'all' else 'first'))
    if lien == 'all':
        return 'Lien status: all liens were included.'
    return ('Lien status: first lien only for home purchase and refinance. Home equity loans keep all liens, '
            'because many home equity loans are second liens.')


def _peer_lines(b: _Build) -> List[str]:
    md = b.md
    by_p = md.get('peers_by_purpose')
    if isinstance(by_p, dict) and by_p:
        lines = []
        for p in PURPOSE_ORDER:
            e = by_p.get(p)
            if not isinstance(e, dict):
                continue
            status = {'ok': 'peers found', 'no_peers': 'no valid peers, so no comparison', 'no_subject_loans':
                      'the lender had no loans in this purpose, so no comparison'}.get(e.get('status'), str(e.get('status') or ''))
            by_year = e.get('by_year') if isinstance(e.get('by_year'), dict) else None
            if by_year:
                counts = ', '.join(f"{y}: {by_year[y].get('count', 0)}" for y in sorted(by_year))
                lines.append(f"{PURPOSE_WORDS[p].capitalize()}: {e.get('method') or md.get('peer_selection_method') or 'not recorded'}"
                             f" Peers each year: {counts}. The lender's loans in all years: {e.get('subject_loans', 'not recorded')}; {status}.")
                continue
            lines.append(f"{PURPOSE_WORDS[p].capitalize()}: {e.get('method') or md.get('peer_selection_method') or 'not recorded'}"
                         f" ({e.get('count', 0)} peers; the lender's loans: {e.get('subject_loans', 'not recorded')}; {status}).")
        if lines:
            return lines
    method = md.get('peer_selection_method') or 'not recorded'
    n = md.get('peer_count')
    return [f"Same peers for every purpose: {method}" + (f" ({n} peers)." if n is not None else '.')]


def readme_text(b: _Build, years: List[int], files: List[str]) -> str:
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    unit = 'applications' if b.apps else 'loans'
    out = ['DataExplorer data download for R and Stata', '=' * 41, '',
           f'Generated: {now} (UTC)', f"Report: {'Lender Report' if b.type == 'lender' else 'Area Report'}"]
    if b.type == 'lender':
        out.append(f"Lender: {b.lender_name} (LEI {b.lei})")
    out.append(f"Years: {', '.join(str(y) for y in years) if years else 'not recorded'}")
    out += ['', 'GEOGRAPHY']
    g = b.geo
    out.append(f"{g['geography_name']} (type {g['geography_type']}, id {g['geography_id']})")
    if b.type == 'lender':
        for m in b.md.get('markets_analyzed') or []:
            if isinstance(m, dict) and m.get('name'):
                out.append(f"- {m['name']}" + (f" ({m['counties']} counties)" if m.get('counties') is not None else ''))
        for c in _rows((b.full.get('top_counties') or {}).get('rows') if isinstance(b.full.get('top_counties'), dict)
                       else b.full.get('top_counties')):
            if c.get('name') or c.get('County'):
                out.append(f"- {c.get('name') or c.get('County')}")
    else:
        names = b.md.get('county_names') or []
        codes = b.md.get('counties') or []
        if names:
            out.append('Counties: ' + '; '.join(str(n) for n in names))
        if codes:
            out.append('County FIPS: ' + ', '.join(str(c).zfill(5) for c in codes))
    out += ['Only the selected geography is included. Nationwide figures are not in this download.', '',
            'FILTERS APPLIED'] + _filter_lines(b) + ['']
    if b.apps:
        out += ['This report counts applications, not originations. Every count, denominator and share in these files is '
                'a number of applications.', '']
    if b.chosen:
        out.append('Loan purposes: ' + ', '.join(PURPOSE_WORDS[p] for p in b.chosen) + '.')
    out.append('Each loan purpose is compared on its own. There is no combined "all purposes" view, unless an older '
               'stored report only held one (then its rows carry the purpose that was chosen).')
    if b.type == 'lender':
        out += ['', 'PEER METHOD, BY LOAN PURPOSE AND YEAR'] + _peer_lines(b)
        out.append('Custom lists and the all lenders, banks, credit unions and mortgage companies groups are used as '
                   'chosen, for every purpose and year. Only the volume rule picks peers one purpose and one year at a time. '
                   'It counts loans (applications, when the report counts applications) over the selected geography. '
                   'peers.csv lists the peers of each purpose and year.')
        if 'minority_cutoffs.csv' in files:   # reports stored before 2026-12-17 have no cutoffs file
            out.append('minority_cutoffs.csv gives, for every area and year, the minority share cutoffs that place each '
                       'tract in the low, moderate, middle or high minority group of its own area.')
    out += ['', 'DEFINITIONS AND RULES',
            f'- Race and ethnicity: {unit} with no race and ethnicity data are left out of the race shares. The race '
            'denominator counts only the ' + unit + ' that have that data.',
            '- Borrower income shares count only ' + unit + ' with reported income.',
            '- ' + _lien_line(b),
            '- Significance: a difference is tested only when the lender has at least 30 ' + unit + ' in the year and '
            'every expected cell in the 2 by 2 table is at least 5. Otherwise there is no claim: tested is 0 and '
            'significant is blank. Results are the ones the report stored. P-values are not stored, so they are not here.'
            if b.type == 'lender' else
            '- This is an area report. It compares nothing with a peer group, so there is no comparisons file.',
            '- Shares are on a 0 to 100 scale. Missing values are blank in the CSV files and . in Stata, never 0.',
            '- This is aggregated data. It is not loan-level data and holds no borrower information.',
            '- Where a report was stored without counts, a share is the share the report displayed and count and '
            'denominator are blank. Shares are never turned back into counts.',
            '', 'DATA SOURCE',
            'Home Mortgage Disclosure Act (HMDA) data as processed by NCRC JustData, DataExplorer. Built from the stored '
            'report, with no new queries.', '', 'FILES'] + [f'- {f}' for f in files] + [
            'dictionary.csv lists every variable in every file.', '',
            'LOADING THE DATA',
            'R:', '  library(readr); library(haven)',
            '  d <- read_csv("data.csv", col_types = cols(.default = col_guess(), lei = col_character(), geography_id = col_character()))',
            '  d <- read_dta("data.dta")', '',
            'Stata:', '  use "data.dta", clear',
            '  import delimited "data.csv", clear stringcols(2 5 9)   // geography_id, period and lei as text', '']
    return '\n'.join(out)


# ---- entry points ---------------------------------------------------------------------------

def _slug(text: str) -> str:
    s = re.sub(r'[^a-z0-9]+', '_', str(text or '').lower()).strip('_')
    return s[:50] or 'report'


def build_export(result: Dict[str, Any], report_data: Dict[str, Any], report_type: str) -> Dict[str, Any]:
    """The tables and text of the download: {'data', 'comparisons', 'peers', 'dictionary', 'readme', 'name'}.
    result is the stored result; report_data is its report data with the Excel years applied
    (blueprint._excel_report_data)."""
    if report_type not in ('lender', 'area'):
        raise ValueError('report_type must be lender or area')
    b = _Build(result, report_data, report_type)
    (b.lender if report_type == 'lender' else b.area)()
    data = _sort_data(_frame(b.data, DATA_COLUMNS))
    years = sorted({int(y) for y in data['year'].dropna()}) if not data.empty else []
    years = years or [int(y) for y in (b.md.get('years') or [])]
    dictionary = dictionary_rows(b.word, report_type)
    out = {'data': data, 'dictionary': pd.DataFrame(dictionary), 'build': b, 'years': years, 'word': b.word}
    if report_type == 'lender':
        out['comparisons'] = _sort_comparisons(_frame(b.comparisons, COMPARISON_COLUMNS))
        out['peers'] = peers_frame(result)
        out['cutoffs'] = cutoffs_frame(report_data)
    base = b.lender_name if report_type == 'lender' else (b.geo['geography_name'] or 'area')
    out['name'] = f"dataexplorer_{report_type}_{_slug(base)}_data_{datetime.now(timezone.utc).strftime('%Y%m%d')}"
    return out


def build_zip(result: Dict[str, Any], report_data: Dict[str, Any], report_type: str) -> Tuple[bytes, str]:
    """(zip bytes, file name) for a stored report."""
    ex = build_export(result, report_data, report_type)
    if report_type == 'lender' and ex['cutoffs'].empty:   # no cutoffs file, so the dictionary does not describe one
        ex['dictionary'] = ex['dictionary'][~ex['dictionary']['file'].str.startswith('minority_cutoffs')]
    dictionary = ex['dictionary'].to_dict('records')
    files = [('data.csv', csv_bytes(ex['data'])),
             ('data.dta', stata_bytes(ex['data'], labels_from_dictionary(dictionary, 'data')))]
    if report_type == 'lender':
        files += [('comparisons.csv', csv_bytes(ex['comparisons'])),
                  ('comparisons.dta', stata_bytes(ex['comparisons'], labels_from_dictionary(dictionary, 'comparisons'))),
                  ('peers.csv', csv_bytes(ex['peers'])),
                  ('peers.dta', stata_bytes(ex['peers'], labels_from_dictionary(dictionary, 'peers')))]
        if not ex['cutoffs'].empty:   # reports stored before 2026-12-17 have no cutoffs
            files += [('minority_cutoffs.csv', csv_bytes(ex['cutoffs'])),
                      ('minority_cutoffs.dta', stata_bytes(ex['cutoffs'], labels_from_dictionary(dictionary, 'minority_cutoffs')))]
    files.append(('dictionary.csv', csv_bytes(ex['dictionary'])))
    readme = readme_text(ex['build'], ex['years'], [n for n, _ in files])
    files.append(('README.txt', readme.encode('utf-8')))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, content in files:
            z.writestr(name, content)
    return buf.getvalue(), ex['name'] + '.zip'
