"""Extra search names for the report panel's lender picker.

The picker searches a list the browser loads once (GET /api/lenders). That list
carries the lender's display name, for example "NAVY FCU", so a search for
"Navy Federal" found nothing. This module adds, for each lender, the names a
person is likely to type:

  * the GLEIF legal name (shared.lender_names_gleif.gleif_legal_name), and
  * the display name with common abbreviations written out
    (FCU to Federal Credit Union, CU to Credit Union and so on).

The legal names come from one small query (about 870 KB) that is cached for an
hour. Nothing runs per keystroke: matching happens in the browser.
"""
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Whole-word abbreviations in lender names and what they stand for.
EXPANSIONS = {
    'FCU': 'Federal Credit Union',
    'CU': 'Credit Union',
    'FSB': 'Federal Savings Bank',
    'SSB': 'State Savings Bank',
    'NA': 'National Association',
    'N.A.': 'National Association',
    'BK': 'Bank',
    'NATL': 'National',
    'SVGS': 'Savings',
}

_TTL_SECONDS = 3600
# When the GLEIF query fails, remember that for a short time so page opens do not each retry BigQuery.
_FAILURE_TTL_SECONDS = 300
_cache: Dict[str, Any] = {'at': None, 'names': {}, 'ttl': _TTL_SECONDS}
_lock = threading.Lock()
# The finished list (display names plus aliases). One thread loads it while the others wait.
_list_cache: Dict[str, Any] = {'at': None, 'data': None, 'ttl': _TTL_SECONDS}
_list_lock = threading.Lock()


def reset_caches() -> None:
    """Forget both caches (tests)."""
    with _lock:
        _cache.update(at=None, names={}, ttl=_TTL_SECONDS)
    with _list_lock:
        _list_cache.update(at=None, data=None, ttl=_TTL_SECONDS)


def expand_abbreviations(name: Optional[str]) -> str:
    """Write out the abbreviations in a name. Returns '' for an empty name."""
    if not name:
        return ''
    words = []
    for word in str(name).split():
        key = word.strip(',').upper()
        words.append(EXPANSIONS.get(key, word))
    return ' '.join(words)


def _same(a: str, b: str) -> bool:
    norm = lambda s: re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()
    return norm(a) == norm(b)


def aliases_for(name: Optional[str], legal_name: Optional[str]) -> List[str]:
    """Search names for one lender, leaving out any that repeat its display name."""
    out: List[str] = []
    for candidate in (legal_name, expand_abbreviations(name)):
        if candidate and not _same(candidate, name or '') and not any(_same(candidate, o) for o in out):
            out.append(str(candidate))
    return out


def load_legal_names() -> Dict[str, str]:
    """GLEIF legal name by LEI, cached for an hour. Empty if the table cannot be read."""
    with _lock:
        if _cache['at'] is not None and time.time() - _cache['at'] < _cache['ttl']:
            return _cache['names']
    try:
        from justdata.shared.utils.bigquery_client import get_bigquery_client, execute_query
        from justdata.apps.dataexplorer.config import PROJECT_ID
        client = get_bigquery_client(PROJECT_ID, app_name='DATAEXPLORER')
        rows = execute_query(client, f"""
            SELECT lei, gleif_legal_name
            FROM `{PROJECT_ID}.shared.lender_names_gleif`
            WHERE gleif_legal_name IS NOT NULL AND lei IS NOT NULL
        """)
        names = {r['lei']: r['gleif_legal_name'] for r in rows}
    except Exception as e:
        # Search still works on the display name without them.
        logger.warning(f"Could not load GLEIF legal names for lender search: {e}")
        with _lock:
            _cache.update(at=time.time(), names={}, ttl=_FAILURE_TTL_SECONDS)
        return {}
    with _lock:
        _cache.update(at=time.time(), names=names, ttl=_TTL_SECONDS)
    return names


def with_aliases(lenders: List[Dict[str, Any]], legal_names: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Copies of the lender dicts with an 'aliases' list added where there is one."""
    legal_names = load_legal_names() if legal_names is None else legal_names
    out = []
    for l in lenders:
        aliases = aliases_for(l.get('name'), legal_names.get(l.get('lei')))
        out.append(dict(l, aliases=aliases) if aliases else l)
    return out


def get_lenders_with_aliases() -> List[Dict[str, Any]]:
    """The picker's lender list with aliases, cached for an hour.

    data_utils.load_all_lenders18 keeps its own cache without a lock, and a cold load scans about 3 GB.
    The lock here lets one thread run the load while concurrent requests wait for its result. If the
    GLEIF names could not be loaded the list is kept for 5 minutes only, so aliases come back soon.
    """
    with _list_lock:
        if _list_cache['data'] is not None and time.time() - _list_cache['at'] < _list_cache['ttl']:
            return _list_cache['data']
        from justdata.apps.dataexplorer import data_utils
        lenders = data_utils.load_all_lenders18()
        names = load_legal_names()
        data = with_aliases(lenders, names)
        _list_cache.update(at=time.time(), data=data, ttl=_TTL_SECONDS if names else _FAILURE_TTL_SECONDS)
        return data
