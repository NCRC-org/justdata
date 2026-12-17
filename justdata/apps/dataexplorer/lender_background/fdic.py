"""FDIC BankFind Suite lookups for the Lender Report background sections.

Public, keyless API at https://api.fdic.gov/banks. Every value shown in the
report comes straight from an FDIC record (institution profile, structural
change history, quarterly Call Report financials). Nothing here is inferred.
"""
import logging
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

FDIC_API = 'https://api.fdic.gov/banks'
TIMEOUT = 20

# Institution-level structural events that are administrative noise for a
# history timeline: interim (phantom) reorganizations and address moves.
EXCLUDED_CHANGE_CODES = {520, 820}

# Events in which this institution took on another institution or its
# branches. Used for the "merger inside the analysis window" notice.
ACQUISITION_CHANGE_CODES = {810, 811, 712}

# Plain labels for the FDIC change codes seen most often at the institution
# level. Any other code falls back to FDIC's own description.
CHANGE_LABELS = {
    1: 'Institution established (start of FDIC record)',
    310: 'Became a member of the Federal Reserve System',
    420: 'Change in chartering agency',
    430: 'Change in charter class',
    440: 'Change in organization type',
    470: 'Change in primary federal regulator',
    510: 'Change in legal name',
    610: 'Trust powers granted',
    712: 'Purchased branches',
    810: 'Merger: absorbed another institution',
    811: 'FDIC-assisted merger: absorbed a failed institution',
}

BANK_CLASS_LABELS = {
    'N': 'National bank (OCC charter)',
    'NM': 'State-chartered bank, not a Federal Reserve member',
    'SM': 'State-chartered bank, Federal Reserve member',
    'SB': 'Savings bank',
    'SA': 'Savings association',
    'SL': 'State savings and loan association',
    'SI': 'State-chartered savings institution',
    'OI': 'Insured U.S. branch of a foreign bank',
}

REGULATOR_LABELS = {
    'OCC': 'Office of the Comptroller of the Currency',
    'FED': 'Federal Reserve',
    'FDIC': 'Federal Deposit Insurance Corporation',
    'OTS': 'Office of Thrift Supervision',
}


def _title(v):
    from justdata.shared.utils.lender_names import proper_case
    return proper_case(v) if isinstance(v, str) and v.isupper() else v


def _agency(code: Any) -> str:
    """FDIC agency codes as written in the history table; STATE means a state charter."""
    # Spelled out as on the profile (OCC, Federal Reserve, FDIC), never the raw code (QA 2026-12-09: "FDIC to FED").
    return {'STATE': 'State', **REGULATOR_LABELS}.get(str(code), str(code))


def _get(endpoint: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
    resp = requests.get(f'{FDIC_API}/{endpoint}', params=params, timeout=TIMEOUT)
    resp.raise_for_status()
    return [row.get('data', {}) for row in resp.json().get('data', [])]


def _clean_rssd(rssd: Any) -> Optional[str]:
    if rssd is None:
        return None
    text = str(rssd).strip().lstrip('0')
    return text if text.isdigit() else None


def _date(value: Any) -> Optional[str]:
    """FDIC dates arrive as MM/DD/YYYY, YYYYMMDD or ISO. Return YYYY-MM-DD."""
    if not value:
        return None
    text = str(value)
    if 'T' in text:
        return text.split('T')[0]
    if '/' in text and len(text) == 10:
        mm, dd, yyyy = text.split('/')
        return f'{yyyy}-{mm}-{dd}'
    if len(text) == 8 and text.isdigit():
        return f'{text[:4]}-{text[4:6]}-{text[6:]}'
    return text


def find_institution(rssd: Any) -> Optional[Dict[str, Any]]:
    """Look up the FDIC institution record by Federal Reserve RSSD ID."""
    clean = _clean_rssd(rssd)
    if not clean:
        return None
    fields = ('NAME,CERT,FED_RSSD,CITY,STALP,ESTYMD,INSDATE,BKCLASS,CHRTAGNT,REGAGNT,'
              'CHARTER,ASSET,DEP,OFFDOM,NAMEHCR,RSSDHCR,ACTIVE,REPDTE')
    rows = _get('institutions', {'filters': f'FED_RSSD:{clean}', 'fields': fields, 'limit': 5})
    if not rows:
        return None
    # Prefer the active record if more than one comes back.
    rows.sort(key=lambda r: r.get('ACTIVE', 0), reverse=True)
    r = rows[0]
    return {
        'name': r.get('NAME'),
        'cert': r.get('CERT'),
        'rssd': r.get('FED_RSSD'),
        'occ_charter': r.get('CHARTER') if str(r.get('CHARTER') or '0') != '0' else None,
        'city': r.get('CITY'),
        'state': r.get('STALP'),
        'established': _date(r.get('ESTYMD')),
        'insured_since': _date(r.get('INSDATE')),
        'bank_class': r.get('BKCLASS'),
        'bank_class_label': BANK_CLASS_LABELS.get(r.get('BKCLASS'), r.get('BKCLASS')),
        'regulator': r.get('REGAGNT'),
        'regulator_label': REGULATOR_LABELS.get(r.get('REGAGNT'), r.get('REGAGNT')),
        'chartering_agency': r.get('CHRTAGNT'),
        'holding_company': _title(r.get('NAMEHCR')),   # FDIC stores holding company names in capitals
        'holding_company_rssd': r.get('RSSDHCR'),
        'total_assets_000s': r.get('ASSET'),
        'total_deposits_000s': r.get('DEP'),
        'domestic_offices': r.get('OFFDOM'),
        'active': bool(r.get('ACTIVE')),
        'as_of': _date(r.get('REPDTE')),
    }


def structural_history(cert: Any) -> List[Dict[str, Any]]:
    """Institution-level structural events from FDIC's history records, newest first."""
    fields = ('EFFDATE,CHANGECODE,CHANGECODE_DESC,INSTNAME,FRM_INSTNAME,'
              'OUT_INSTNAME,OUT_CERT,ACQ_INSTNAME,ACQ_CERT,'
              'FRM_CLASS,CLASS,FRM_REGAGENT,REGAGENT,FRM_CHARTAGENT,CHARTAGENT')
    rows = _get('history', {
        'filters': f'CERT:{cert} AND ORG_ROLE_CDE:FI',
        'fields': fields, 'limit': 500,
        'sort_by': 'EFFDATE', 'sort_order': 'DESC',
    })
    events, seen = [], set()
    for r in rows:
        code = r.get('CHANGECODE')
        if code in EXCLUDED_CHANGE_CODES:
            continue
        date = _date(r.get('EFFDATE'))
        other, other_cert = None, None
        if code in ACQUISITION_CHANGE_CODES:
            other, other_cert = r.get('OUT_INSTNAME'), r.get('OUT_CERT')
        detail = None
        if code == 510 and r.get('FRM_INSTNAME') and r.get('INSTNAME'):
            detail = f"{r.get('FRM_INSTNAME')} renamed {r.get('INSTNAME')}"
        elif code == 430 and r.get('FRM_CLASS') and r.get('CLASS'):
            detail = (f"{BANK_CLASS_LABELS.get(r.get('FRM_CLASS'), r.get('FRM_CLASS'))} to "
                      f"{BANK_CLASS_LABELS.get(r.get('CLASS'), r.get('CLASS'))}")
        elif code == 470 and r.get('FRM_REGAGENT') and r.get('REGAGENT'):
            detail = f"{_agency(r.get('FRM_REGAGENT'))} to {_agency(r.get('REGAGENT'))}"
        elif code == 420 and r.get('FRM_CHARTAGENT') and r.get('CHARTAGENT'):
            detail = f"{_agency(r.get('FRM_CHARTAGENT'))} to {_agency(r.get('CHARTAGENT'))}"
        key = (date, code, other, detail)
        if key in seen:
            continue
        seen.add(key)
        events.append({
            'date': date,
            'year': int(date[:4]) if date and date[:4].isdigit() else None,
            'code': code,
            'event': CHANGE_LABELS.get(code, r.get('CHANGECODE_DESC')),
            'fdic_description': r.get('CHANGECODE_DESC'),
            'other_institution': other,
            'other_cert': other_cert,
            'detail': detail,
            'is_acquisition': code in ACQUISITION_CHANGE_CODES,
        })
    return events


# 2006 interagency guidance on concentrations in commercial real estate lending
# (OCC, Federal Reserve, FDIC; 71 FR 74580). Supervisors look more closely when
# total CRE is 300% or more of total risk-based capital and the CRE portfolio
# grew 50% or more over the prior 36 months, or when construction and land
# loans are 100% or more of total risk-based capital. A screen, not a limit.
CRE_SCREEN_PCT = 300.0
CRE_GROWTH_SCREEN_PCT = 50.0
CONSTRUCTION_SCREEN_PCT = 100.0
CRE_DEFINITION = 'interagency_2006'

# Call Report fields (FDIC BankFind financials) for the guidance's CRE total:
#   LNRECONS construction, land development and other land loans
#   LNREMULT multifamily (5 or more) residential
#   LNRENROT nonfarm nonresidential, NOT owner-occupied
#   LNCOMRE  loans to finance commercial real estate not secured by real estate
# Owner-occupied nonfarm nonresidential (LNRENROW) is left out, as the guidance does.
CRE_FIELDS = ('LNRECONS', 'LNREMULT', 'LNRENROT', 'LNCOMRE')


def _cre_total(r: Dict[str, Any]) -> float:
    return float(sum((r.get(k) or 0) for k in CRE_FIELDS))


def _risk_based_capital(r: Dict[str, Any]):
    """(capital, basis). Total risk-based capital (RBC) when reported. Banks that use the
    community bank leverage ratio do not report it, so Tier 1 capital plus the allowance
    for loan and lease losses stands in for them."""
    rbc = r.get('RBC') or 0
    if rbc > 0:
        return float(rbc), 'total_risk_based_capital'
    alt = (r.get('RBCT1') or 0) + (r.get('LNATRES') or 0)
    return (float(alt), 'tier1_plus_allowance') if alt > 0 else (None, None)


_QUARTER_END_DAY = {3: '31', 6: '30', 9: '30', 12: '31'}


def _quarters_back(repdte: str, quarters: int) -> str:
    """'20260930', 12 -> '20230930'. Quarter-end dates only."""
    year, month = int(repdte[:4]), int(repdte[4:6]) - 3 * quarters
    while month <= 0:
        month += 12
        year -= 1
    return f'{year}{month:02d}{_QUARTER_END_DAY.get(month, repdte[6:])}'


def cre_measures(r: Dict[str, Any], earlier: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """CRE concentration on the 2006 guidance definition, with the two supervisory screens."""
    capital, basis = _risk_based_capital(r)
    cre = _cre_total(r)
    cre_pct = round(cre / capital * 100, 1) if capital else None
    cons_pct = round((r.get('LNRECONS') or 0) / capital * 100, 1) if capital else None
    growth = None
    if earlier is not None:
        before = _cre_total(earlier)
        growth = round((cre - before) / before * 100, 1) if before > 0 else None
    return {
        'cre_definition': CRE_DEFINITION,
        'cre_capital_basis': basis,
        'cre_to_capital_pct': cre_pct,
        'construction_to_capital_pct': cons_pct,
        'cre_growth_36m_pct': growth,
        # At or above 300% of capital, whatever the growth. The page marks these cells.
        'cre_at_or_above_300': cre_pct is not None and cre_pct >= CRE_SCREEN_PCT,
        # Both parts of the CRE screen: 300% or more AND 50% or more growth over 36 months.
        'cre_screen_met': (cre_pct is not None and cre_pct >= CRE_SCREEN_PCT
                           and growth is not None and growth >= CRE_GROWTH_SCREEN_PCT),
        'construction_screen_met': cons_pct is not None and cons_pct >= CONSTRUCTION_SCREEN_PCT,
    }


def year_end_financials(cert: Any, years: List[int]) -> List[Dict[str, Any]]:
    """Year-end Call Report figures for each analysis year, plus the latest quarter.

    Dollar amounts are in thousands, as FDIC reports them.
    """
    fields = ('REPDTE,ASSET,DEP,LNLSGR,LNLSNET,LNRE,LNRERES,LNRECONS,LNREMULT,'
              'LNRENRES,LNRENROT,LNCOMRE,RBC,RBCT1,LNATRES')
    # 80 quarters: every analysis year plus the 12 quarters before it for CRE growth.
    rows = _get('financials', {
        'filters': f'CERT:{cert}', 'fields': fields, 'limit': 80,
        'sort_by': 'REPDTE', 'sort_order': 'DESC',
    })
    if not rows:
        return []
    by_date = {str(r.get('REPDTE')): r for r in rows}
    wanted = {f'{y}1231' for y in years}
    picked = [r for r in rows if str(r.get('REPDTE')) in wanted]
    latest = rows[0]
    if str(latest.get('REPDTE')) not in {str(r.get('REPDTE')) for r in picked}:
        picked.append(latest)
    out = []
    for r in sorted(picked, key=lambda x: str(x.get('REPDTE'))):
        dep = r.get('DEP') or 0
        loans = r.get('LNLSGR') or 0
        repdte = str(r.get('REPDTE'))
        earlier = by_date.get(_quarters_back(repdte, 12)) if len(repdte) == 8 and repdte.isdigit() else None
        row = {
            'report_date': _date(r.get('REPDTE')),
            'total_assets_000s': r.get('ASSET'),
            'total_deposits_000s': r.get('DEP'),
            'gross_loans_000s': r.get('LNLSGR'),
            'residential_1_4_loans_000s': r.get('LNRERES'),
            'loans_to_deposits_pct': round(loans / dep * 100, 1) if dep else None,
            'residential_share_of_loans_pct': round((r.get('LNRERES') or 0) / loans * 100, 1) if loans else None,
        }
        row.update(cre_measures(r, earlier))
        out.append(row)
    return out
