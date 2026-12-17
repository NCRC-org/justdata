"""The shared top of Table A (Lender profile) for every lender type.

Every lender gets the same facts, from records that exist for every HMDA filer:
  - legal name and headquarters from GLEIF (the global LEI register), when GLEIF's
    record for this LEI is recognizably the same lender as the HMDA filer;
  - parent company and top-tier parent from GLEIF relationship records;
  - the lender's HMDA originations and applications in the latest year analyzed, and
    its national rank by originations among all HMDA lenders that year.

The type-specific rows (FDIC for banks, NCUA for credit unions) are added on the page
from the existing institution and credit union records. Nothing is filled in for a
lender type that has no such record (NCRC rule, 2026-12-09: no invented equivalents).
"""
import logging
import re
from typing import Any, Dict, Optional

from justdata.apps.dataexplorer.config import PROJECT_ID
from justdata.shared.utils.lender_names import proper_case

logger = logging.getLogger(__name__)

LOAN_FEATURES = f'{PROJECT_ID}.dataexplorer.lender_loan_features'

# Words that say what kind of lender something is, not which one. Two names that share
# none of their other words are not treated as the same lender.
_GENERIC = {
    'bank', 'banks', 'federal', 'credit', 'union', 'mortgage', 'national', 'financial', 'company',
    'savings', 'trust', 'home', 'group', 'services', 'service', 'lending', 'funding', 'corporation',
    'association', 'capital', 'loans', 'loan', 'community', 'first', 'state', 'the', 'and', 'inc',
    'llc', 'corp', 'limited', 'ltd', 'company', 'america', 'american', 'united', 'bancorp',
}

ACTIVITY_SQL = f"""
WITH t AS (
  SELECT lei, SUM(originations) AS originations, SUM(applications) AS applications
  FROM `{LOAN_FEATURES}`
  WHERE activity_year = @year
    AND loan_purpose IN ('1', '31', '32', '2', '4')  -- loan purpose 5 is never counted, as in records.py
  GROUP BY lei
),
r AS (
  SELECT lei, originations, applications,
         RANK() OVER (ORDER BY originations DESC) AS national_rank,
         COUNTIF(originations > 0) OVER () AS lenders_with_originations
  FROM t
)
SELECT originations, applications, national_rank, lenders_with_originations
FROM r WHERE lei = @lei
"""


def _words(name: Optional[str]) -> set:
    return {w for w in re.findall(r'[a-z0-9]{3,}', str(name or '').lower()) if w not in _GENERIC}


def same_lender(hmda_name: Optional[str], gleif_name: Optional[str]) -> bool:
    """True when the GLEIF legal name shares a distinctive word with the HMDA name.
    An LEI reported for the wrong entity (Allentown FCU filed under Goldtech Fortune
    Consultancy's LEI in 2024 and 2025) fails this, and GLEIF's facts are then not shown.
    Names made only of generic words cannot be checked and are accepted."""
    a, b = _words(hmda_name), _words(gleif_name)
    if not a or not b:
        return True
    if a & b:
        return True
    # Run-together or abbreviated forms: "Commerceonebank" / "Commerceone Bank".
    flat_a, flat_b = ''.join(sorted(a)), ' '.join(sorted(b))
    return any(w in flat_a for w in b) or any(w in flat_b for w in a)


def _display(name: Optional[str]) -> Optional[str]:
    """GLEIF names are as registered; all-caps ones are put in title case for the page."""
    if not name:
        return None
    name = str(name).strip()
    words = re.findall(r"[A-Za-z][A-Za-z'.]*", name)
    caps = [w for w in words if len(w) > 3 and w.isupper()]
    # All caps, or partly in capitals ("HORIZON UTAH Federal Credit Union"): title case.
    return proper_case(name.upper()) if name.isupper() or (caps and len(caps) * 2 >= len(words) - len(caps)) else name


def hmda_activity(client, lei: str, year: int) -> Optional[Dict[str, Any]]:
    from google.cloud import bigquery
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter('lei', 'STRING', lei),
        bigquery.ScalarQueryParameter('year', 'INT64', int(year)),
    ])
    rows = [dict(r) for r in client.query(ACTIVITY_SQL, job_config=cfg).result()]
    if not rows:
        return None
    r = rows[0]
    orig = int(r.get('originations') or 0)
    return {
        'year': int(year),
        'originations': orig,
        'applications': int(r.get('applications') or 0),
        # A rank among lenders that made loans means nothing for a lender that made none.
        'national_rank': int(r['national_rank']) if orig > 0 and r.get('national_rank') else None,
        'lenders_ranked': int(r.get('lenders_with_originations') or 0),
    }


def shared_profile(lender_info: Dict[str, Any], activity: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    gleif = lender_info.get('gleif_data') or {}
    hmda_name = lender_info.get('name')
    gleif_name = gleif.get('gleif_legal_name')
    matched = bool(gleif) and same_lender(hmda_name, gleif_name)
    hq = (gleif.get('headquarters_address') or {}) if matched else {}
    direct = (gleif.get('direct_parent') or {}) if matched else {}
    ultimate = (gleif.get('ultimate_parent') or {}) if matched else {}
    direct_name = _display(direct.get('name'))
    ultimate_name = _display(ultimate.get('name'))
    if ultimate_name and direct_name and ultimate_name.lower() == direct_name.lower():
        ultimate_name = None
    hq_state = str(hq.get('state') or '').replace('US-', '') or None
    rssd = str(lender_info.get('rssd') or '').lstrip('0')
    return {
        'legal_name': _display(gleif_name) if matched else None,
        'hmda_name': hmda_name,
        'gleif_matched': matched,
        'gleif_mismatch': bool(gleif) and not matched,
        # The entity GLEIF registers this LEI to, named only when it is not this lender.
        'gleif_other_name': _display(gleif_name) if gleif and not matched else None,
        'type_name': lender_info.get('type_name') or lender_info.get('type'),
        'hq_city': _display(hq.get('city')) if hq.get('city') else None,
        'hq_state': hq_state,
        'hmda_city': _display(lender_info.get('city')) if lender_info.get('city') else None,
        'hmda_state': lender_info.get('state') or None,
        'parent_name': direct_name,
        'ultimate_parent_name': ultimate_name,
        'lei': lender_info.get('lei'),
        'rssd': rssd if rssd.isdigit() and int(rssd) > 0 else None,
        'hmda': activity,
    }
