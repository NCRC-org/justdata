"""The list of peers a Lender Report compared the lender with.

One row per peer: name, LEI, type, loans in the report scope and whether the
user chose the peer or the default rule did. The list is stored with the report
(top-level ``peer_list``), shown on the page and written to the Excel Peers sheet.
"""
from typing import Any, Dict, Iterable, List, Optional

CHOSEN_BY_USER = 'user'
CHOSEN_BY_RULE = 'rule'


def build_peer_list(peer_leis: Iterable[str], volumes: Dict[str, Dict[str, Any]],
                    lenders: Iterable[Dict[str, Any]], chosen_by: str,
                    purpose: Optional[str] = None, year: Optional[int] = None) -> List[Dict[str, Any]]:
    """Rows for the peers, largest first (then name). ``volumes`` maps LEI to
    {'loans', 'type_name'} from the report-scope query; a peer with no loans in the
    scope is listed with 0. ``purpose`` names the loan purpose of a per-purpose row
    (None for the other groups) and ``year`` the year of a per-year row (None when the peers are
    the same in every year). ``lenders`` is the HMDA lender list, used for names and types."""
    by_lei = {}
    for row in lenders or []:
        lei = row.get('lei') or row.get('lender_id')
        if lei:
            by_lei[str(lei).upper()] = row
    out = []
    seen = set()
    for lei in peer_leis:
        key = str(lei).upper()
        if key in seen:
            continue
        seen.add(key)
        info = by_lei.get(key, {})
        vol = volumes.get(lei) or volumes.get(key) or {}
        out.append({
            'name': info.get('name') or info.get('lender_name') or str(lei),
            'lei': str(lei),
            'type': info.get('type_name') or info.get('type') or vol.get('type_name') or '',
            'loans': int(vol.get('loans') or 0),
            'chosen_by': chosen_by,
            'purpose': purpose,
            'year': year,
        })
    out.sort(key=lambda p: (-p['loans'], p['name']))
    return out


def lenders_for_names() -> List[Dict[str, Any]]:
    """The cached HMDA lender list; [] when it cannot be read (names then fall back to the LEI)."""
    try:
        from justdata.apps.dataexplorer import data_utils
        return data_utils.load_all_lenders18()
    except Exception:
        return []
