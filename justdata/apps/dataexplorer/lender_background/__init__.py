"""Tier 1 lender background for the DataExplorer Lender Report.

Every figure comes from a public, structured federal record:
  FDIC BankFind (institution profile, structural change history, Call Reports),
  FDIC Summary of Deposits (branches), FFIEC HMDA (lending and loan features),
  and federal CRA exam ratings. No AI, no news, no inference. Each part is
  collected independently, so one failed source never blocks the others or
  the report.
"""
import logging
from typing import Any, Dict, List, Optional

from justdata.apps.dataexplorer.lender_background import fdic, records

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


def build_lender_background(client, lender_info: Dict[str, Any], years: List[int]) -> Dict[str, Any]:
    lei = lender_info.get('lei')
    rssd_raw = lender_info.get('rssd')
    rssd = str(rssd_raw).lstrip('0') if rssd_raw else None
    years = sorted(int(y) for y in years)
    latest_year = years[-1]
    out: Dict[str, Any] = {'years': years, 'years_label': _years_label(years), 'notes': []}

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

    # Loan features (needs dataexplorer.lender_loan_features, created by Jad)
    if lei:
        features, err = _safe('Loan features', records.loan_features, client, lei, latest_year)
        if err:
            features = {'available': False}
        out['loan_features'] = features
        if features and features.get('available'):
            purposes, _ = _safe('Loan purpose mix', records.purpose_mix, client, lei, latest_year)
            out['purpose_mix'] = purposes or []

    return out
