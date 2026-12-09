"""Tier 1 lender background for the DataExplorer Lender Report.

Every figure comes from a public, structured federal record:
  FDIC BankFind (institution profile, structural change history, Call Reports),
  FDIC Summary of Deposits (branches), FFIEC HMDA (lending and loan features),
  and federal CRA exam ratings. For credit unions the FDIC parts are replaced by
  NCUA call report data (profile, financials, offices) and an offices-versus-lending
  table. No AI, no news, no inference. Each part is collected independently, so one
  failed source never blocks the others or the report.
"""
import logging
from typing import Any, Dict, List, Optional

from justdata.apps.dataexplorer.lender_background import fdic, ncua, profile, records

logger = logging.getLogger(__name__)

__all__ = ['build_lender_background']


def _safe(label: str, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs), None
    except Exception as e:  # each source fails on its own
        logger.warning(f'[lender_background] {label} unavailable: {e}')
        return None, f'{label} could not be retrieved.'


def _years_label(years: List[int]) -> str:
    ys = sorted(years)
    return f'{ys[0]} to {ys[-1]}' if len(ys) > 1 else str(ys[0])


def _lender_kind(lender_info: Dict[str, Any]) -> str:
    """'credit_union', 'mortgage_company' or 'bank' (any other or unknown type keeps the bank path),
    from the HMDA lender type (lenders18 type_name)."""
    t = str(lender_info.get('type_name') or lender_info.get('type') or '').strip().lower()
    return {'credit union': 'credit_union', 'mortgage company': 'mortgage_company'}.get(t, 'bank')


MORTGAGE_COMPANY_NOTE = (
    'This lender is a mortgage company. Mortgage companies are not FDIC-insured banks or NCUA-insured credit unions, '
    'do not appear in the Summary of Deposits and are not covered by federal CRA exams, so no institution, '
    'financial, branch or exam tables can be shown. The loan features and application outcomes below come from HMDA.')

CU_NO_MATCH_NOTES = {
    'no_rssd': 'No RSSD ID is on file for this lender, so it could not be matched to NCUA call report data. '
               'Institution, financial, office and exam tables are not shown. The loan features below come from HMDA.',
    'not_found': 'No NCUA call report record was found for this lender\'s RSSD ID, so the NCUA institution, '
                 'financial and office tables cannot be shown. The loan features below come from HMDA.',
    'error': 'NCUA call report data could not be retrieved for this lender, so institution, financial and office '
             'tables are not shown. The loan features below come from HMDA.',
}


def _no_tables(out: Dict[str, Any], kind: str, note: str, **extra) -> None:
    out.update({'lender_kind': kind, 'kind_note': note, 'institution': None, 'history': [],
                'acquisitions_in_window': [], 'financials': [], 'branches': [], 'cra_ratings': []}, **extra)


def _credit_union_background(client, lender_info: Dict[str, Any], years: List[int],
                             out: Dict[str, Any], cu: Dict[str, Any]) -> None:
    """Credit union version: NCUA profile, financials and offices, in place of the FDIC and SOD parts."""
    latest_year = years[-1]
    lei = lender_info.get('lei')
    out.update({'lender_kind': 'credit_union', 'institution': None, 'history': [],
                'acquisitions_in_window': [], 'financials': [], 'branches': [], 'cra_ratings': [],
                'credit_union': cu, 'not_available': ncua.NOT_AVAILABLE, 'units': 'dollars'})
    if cu.get('not_latest_cycle'):
        out['notes'].append(
            f'The most recent NCUA record for this credit union is {cu["as_of"]}, earlier than the latest data loaded '
            f'({cu["latest_cycle_all"]}). It may have merged or closed since.')
    rssd = cu['rssd']

    fin, err = _safe('NCUA call report financials', ncua.year_end_financials, client, rssd, years)
    if err:
        out['notes'].append(err)
    out['cu_financials'] = fin or []
    have = {f['report_date'] for f in (fin or [])}
    missing = [y for y in years if f'{y}-12-31' not in have]
    if fin and missing:
        out['notes'].append('NCUA has no year-end record for this credit union for ' +
                            ', '.join(str(y) for y in missing) + '.')
    change = ncua.charter_change_note(fin or [])
    if change:
        out['notes'].append(change)

    # The census lookup is its own source: if it fails, office counts still show without tract shares.
    tract_years, err = _safe('Census tract income data', ncua.census_years, client)
    if err:
        out['notes'].append(err + ' Office counts are shown without LMI and majority-minority shares.')
    offices, err = _safe('NCUA office data', ncua.office_trend, client, rssd, years, cu.get('as_of'),
                         tract_years if tract_years is not None else [])
    if err:
        out['notes'].append(err)
    out['cu_offices'] = offices or []
    no_data = [r['year'] for r in (offices or []) if not r['tract_data_available']]
    if no_data and tract_years is not None:
        out['notes'].append('Tract income and minority data is not available in NCRC\'s database for ' +
                            ', '.join(str(y) for y in no_data) + ', so those years show office counts only.')

    # The markets table needs only its own queries, not the office trend.
    cycle_date = cu.get('as_of')
    hmda_year = min(latest_year, int(str(cycle_date)[:4]))
    mix, err = _safe('Offices and lending by market', ncua.offices_vs_lending, client, rssd, lei, cycle_date, hmda_year)
    if err:
        out['notes'].append(err)
    out['cu_markets'] = {'cycle_date': cycle_date, 'hmda_year': hmda_year, 'rows': mix or []}


def _add_loan_features(client, lei, latest_year: int, out: Dict[str, Any]) -> None:
    """Loan features (needs dataexplorer.lender_loan_features, created by Jad). Same for every lender type."""
    if lei:
        features, err = _safe('Loan features', records.loan_features, client, lei, latest_year)
        if err:
            features = {'available': False}
        out['loan_features'] = features
        if features and features.get('available'):
            purposes, _ = _safe('Loan purpose mix', records.purpose_mix, client, lei, latest_year)
            out['purpose_mix'] = purposes or []


def build_lender_background(client, lender_info: Dict[str, Any], years: List[int]) -> Dict[str, Any]:
    lei = lender_info.get('lei')
    rssd_raw = lender_info.get('rssd')
    rssd = str(rssd_raw).lstrip('0') if rssd_raw else None
    years = sorted(int(y) for y in years)
    latest_year = years[-1]
    out: Dict[str, Any] = {'years': years, 'years_label': _years_label(years), 'notes': []}

    # Shared top of Table A for every lender type: GLEIF legal entity facts and HMDA volume.
    activity, err = _safe('HMDA lender volume and rank', profile.hmda_activity, client, lei, latest_year) if lei else (None, None)
    if err:
        out['notes'].append(err)
    out['profile'] = profile.shared_profile(lender_info, activity)

    # Credit unions and mortgage companies are not in FDIC records. Credit unions get the NCUA
    # version when their RSSD matches an NCUA record; otherwise an honest note replaces the tables.
    kind = _lender_kind(lender_info)
    if kind == 'mortgage_company':
        _no_tables(out, kind, MORTGAGE_COMPANY_NOTE)
        _add_loan_features(client, lei, latest_year, out)
        return out
    if kind == 'credit_union':
        # HMDA files use -1 or 0 when a lender has no RSSD ID; that is "none on file", not an ID to look up.
        cu_rssd = ncua._clean_rssd(rssd_raw)
        cu, err = _safe('NCUA credit union record', ncua.find_credit_union, client, cu_rssd) if cu_rssd else (None, None)
        if cu:
            _credit_union_background(client, lender_info, years, out, cu)
        else:
            reason = 'error' if err else ('not_found' if cu_rssd else 'no_rssd')
            _no_tables(out, 'credit_union_no_match', CU_NO_MATCH_NOTES[reason], no_match_reason=reason)
        _add_loan_features(client, lei, latest_year, out)
        return out

    # FDIC record: profile, history, financials
    institution, err = _safe('FDIC institution record', fdic.find_institution, rssd) if rssd else (None, None)
    if err:
        out['notes'].append(err)
    out['institution'] = institution

    if institution and institution.get('cert'):
        cert = institution['cert']
        history, err = _safe('FDIC structural history', fdic.structural_history, cert)
        if err:
            out['notes'].append(err)
        out['history'] = history or []
        in_window = [e for e in (history or [])
                     if e.get('is_acquisition') and e.get('year') and years[0] <= e['year'] <= latest_year]
        out['acquisitions_in_window'] = sorted(in_window, key=lambda e: e['date'] or '')
        fin, err = _safe('FDIC Call Report financials', fdic.year_end_financials, cert, years)
        if err:
            out['notes'].append(err)
        out['financials'] = fin or []
    else:
        out['history'] = []
        out['acquisitions_in_window'] = []
        out['financials'] = []
        out['not_fdic_insured'] = True

    # Branches (SOD) and deposits versus lending
    if rssd and institution:
        trend, err = _safe('Summary of Deposits branch data', records.branch_trend, client, rssd, years)
        if err:
            out['notes'].append(err)
        out['branches'] = trend or []
        if trend:
            sod_year = max(r['year'] for r in trend)
            hmda_year = min(latest_year, sod_year)
            mix, err = _safe('Deposits and lending by market', records.deposits_vs_lending,
                             client, rssd, lei, sod_year, hmda_year)
            if err:
                out['notes'].append(err)
            out['markets'] = {'sod_year': sod_year, 'hmda_year': hmda_year, 'rows': mix or []}
    else:
        out['branches'] = []

    # CRA ratings
    if institution:
        ratings, err = _safe('CRA exam ratings', records.cra_ratings, client,
                             rssd, institution.get('cert'), institution.get('occ_charter'))
        if err:
            out['notes'].append(err)
        out['cra_ratings'] = ratings or []

    _add_loan_features(client, lei, latest_year, out)
    return out
