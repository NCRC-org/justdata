"""Peers chosen by the user for a Lender Report.

The setup form can send a list of LEIs in ``custom_peers``. This module checks the
list on the server (the browser is never trusted), puts it in one fixed form so two
requests for the same peers match, and sets the comparison group to ``custom``.

Rules: 1 to 50 distinct LEIs, each one in the HMDA lender list, none of them the
subject lender. Repeats are ignored. A list that is present but empty is an error
(custom peers were switched on with nobody chosen).
"""
import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Set

logger = logging.getLogger(__name__)

MIN_CUSTOM_PEERS = 1
MAX_CUSTOM_PEERS = 50
CUSTOM_GROUP = 'custom'
_LEI_SHAPE = re.compile(r'^[A-Z0-9]{18,20}$')


class CustomPeerError(ValueError):
    """A request whose custom peers are not acceptable. The message is plain and safe to show."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def known_lender_leis() -> Set[str]:
    """Every LEI in the HMDA lender list (upper case). The list is cached for an hour."""
    from justdata.apps.dataexplorer import data_utils
    leis = set()
    for row in data_utils.load_all_lenders18():
        lei = row.get('lei') or row.get('lender_id')
        if lei:
            leis.add(str(lei).strip().upper())
    return leis


def normalize_custom_peers(raw: Any, subject_lei: Optional[str],
                           known: Optional[Iterable[str]] = None) -> List[str]:
    """The cleaned list: upper case, no repeats, sorted. Raises CustomPeerError.

    ``known`` is the set of LEIs in the HMDA lender list; when None it is read from the
    lender list (a failure to read it is a 503, never a pass).
    """
    if not isinstance(raw, (list, tuple)):
        raise CustomPeerError('The peer list was not understood. Choose your peers again.')
    if not raw:
        raise CustomPeerError(f'Choose at least {MIN_CUSTOM_PEERS} peer, or turn off "Choose your own peers".')
    cleaned: List[str] = []
    seen = set()
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise CustomPeerError('The peer list was not understood. Choose your peers again.')
        lei = item.strip().upper()
        if lei not in seen:
            seen.add(lei)
            cleaned.append(lei)
    subject = str(subject_lei or '').strip().upper()
    if subject and subject in seen:
        raise CustomPeerError('The lender cannot be its own peer. Remove it from the peer list.')
    if len(cleaned) > MAX_CUSTOM_PEERS:
        raise CustomPeerError(f'You can choose at most {MAX_CUSTOM_PEERS} peers. You chose {len(cleaned)}.')
    shaped = [lei for lei in cleaned if not _LEI_SHAPE.match(lei)]
    if known is None:
        try:
            known = known_lender_leis()
        except Exception as e:
            logger.warning(f"Could not read the lender list to check custom peers: {e}", exc_info=True)
            raise CustomPeerError('The lender list could not be checked right now. Please try again in a moment.', 503)
    known = {str(k).strip().upper() for k in known}
    unknown = shaped + [lei for lei in cleaned if lei not in shaped and lei not in known]
    if unknown:
        shown = ', '.join(unknown[:5]) + (f' and {len(unknown) - 5} more' if len(unknown) > 5 else '')
        raise CustomPeerError(f'These peers are not in the HMDA lender list: {shown}. Remove them and try again.')
    return sorted(cleaned)


def apply_custom_peers(data: Dict[str, Any], known: Optional[Iterable[str]] = None) -> Optional[List[str]]:
    """Check and fix the form of ``data['custom_peers']`` in place.

    No ``custom_peers`` key (or None) means the default rule: the key is removed and
    the request stays exactly as it was. Otherwise the list is replaced by the cleaned
    one and ``comparison_group`` is set to ``custom``, so the request (and its stored
    report) differs from every other peer choice. Returns the list, or None.
    """
    group = data.get('comparison_group')
    if data.get('custom_peers') is None:
        data.pop('custom_peers', None)
        if group == CUSTOM_GROUP:
            raise CustomPeerError(f'Choose at least {MIN_CUSTOM_PEERS} peer, or turn off "Choose your own peers".')
        return None
    peers = normalize_custom_peers(data['custom_peers'], (data.get('lender') or {}).get('lei'), known)
    data['custom_peers'] = peers
    data['comparison_group'] = CUSTOM_GROUP
    return peers


def custom_method_text(count: int) -> str:
    """The peer rule line for a report with chosen peers."""
    return f'Peers chosen by the user ({count} {"lender" if count == 1 else "lenders"})'
