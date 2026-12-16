"""Peers chosen separately for each loan purpose.

The 50% to 200% volume rule applies only to the default "peers" group with no custom
list. It compares lenders on one purpose's loan dollars at a time, so a lender can have
different peers for purchase, refinance and home equity. All lenders, banks, credit
unions, mortgage companies and custom lists are used as selected, for every purpose.
"""
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Iterable, List, Optional

STATUS_OK = 'ok'
STATUS_NO_PEERS = 'no_peers'
STATUS_NO_SUBJECT = 'no_subject_loans'

PURPOSE_LABELS = {'purchase': 'Home purchase', 'refinance': 'Refinance', 'equity': 'Home equity'}
EXPANDED_MIN, EXPANDED_MAX, EXPANDED_LIMIT = 0.25, 4.0, 20


def peer_selection_text(strategy, min_pct, max_pct):
    """Describe the peer rule that was used. With no lender in the requested band the code
    widens to 25% to 400% (largest 20). If still none, the purpose has no peers."""
    if strategy == 'expanded':
        return ('25% to 400% of subject lender volume, the 20 largest '
                f'(no lenders fell in the requested {int(min_pct * 100)}% to {int(max_pct * 100)}% range)')
    if strategy == 'none':
        return (f'No peers (no lenders fell within {int(min_pct * 100)}% to {int(max_pct * 100)}% '
                'or 25% to 400% of subject lender volume)')
    return f'{int(min_pct * 100)}% to {int(max_pct * 100)}% of subject lender volume'


def _same_lei(a, b) -> bool:
    return bool(a) and bool(b) and str(a).upper() == str(b).upper()


def find_subject_lei(volumes: Dict[str, Dict[str, Dict[str, Any]]], subject_lei: str) -> Optional[str]:
    """The subject's LEI as it appears in the volume rows (case may differ), or None."""
    for by_lei in volumes.values():
        for lei in by_lei:
            if _same_lei(lei, subject_lei):
                return lei
    return None


def subject_loans_by_purpose(volumes, subject_lei, purposes) -> Dict[str, int]:
    return {p: int((volumes.get(p, {}).get(subject_lei) or {}).get('loans') or 0) for p in purposes}


def select_peers_by_purpose(volumes: Dict[str, Dict[str, Dict[str, Any]]], subject_lei: str,
                            purposes: List[str], comparison_group: str, custom_peers: Optional[Iterable[str]],
                            min_pct: float, max_pct: float, fixed_method: str = '') -> Dict[str, Dict[str, Any]]:
    """{purpose: {'leis', 'count', 'strategy', 'method', 'subject_loans', 'status'}}.

    volumes is {purpose: {lei: {'total_volume', 'loans', 'type_name'}}} for the chosen
    purposes, the subject included. fixed_method is the method text for custom lists and
    fixed groups (they use the same peers for every purpose).
    """
    subject_loans = subject_loans_by_purpose(volumes, subject_lei, purposes)
    out = {}
    use_rule = comparison_group == 'peers' and not custom_peers
    if custom_peers:
        fixed_leis, fixed_strategy = list(custom_peers), 'custom'
    else:
        seen = {}
        for p in purposes:
            for lei in volumes.get(p, {}):
                if not _same_lei(lei, subject_lei):
                    seen[lei] = True
        fixed_leis, fixed_strategy = list(seen), 'standard'

    for p in purposes:
        by_lei = volumes.get(p, {})
        entry = {'leis': [], 'count': 0, 'strategy': 'standard', 'method': '',
                 'subject_loans': subject_loans[p], 'status': STATUS_OK}
        if not use_rule:
            entry.update(leis=list(fixed_leis), strategy=fixed_strategy, method=fixed_method)
        elif subject_loans[p] <= 0:
            entry.update(strategy='none', method='The lender has no loans in this purpose')
        else:
            subject_volume = float((by_lei.get(subject_lei) or {}).get('total_volume') or 0)
            others = [(lei, float(v.get('total_volume') or 0)) for lei, v in by_lei.items()
                      if not _same_lei(lei, subject_lei)]
            band = [lei for lei, vol in others
                    if subject_volume * min_pct <= vol <= subject_volume * max_pct]
            strategy = 'standard'
            if not band:
                wide = sorted(((lei, vol) for lei, vol in others
                               if subject_volume * EXPANDED_MIN <= vol <= subject_volume * EXPANDED_MAX),
                              key=lambda t: -t[1])[:EXPANDED_LIMIT]
                band = [lei for lei, _ in wide]
                strategy = 'expanded' if band else 'none'
            entry.update(leis=band, strategy=strategy, method=peer_selection_text(strategy, min_pct, max_pct))
        entry['count'] = len(entry['leis'])
        if subject_loans[p] <= 0:
            entry['status'] = STATUS_NO_SUBJECT
        elif not entry['leis']:
            entry['status'] = STATUS_NO_PEERS
        out[p] = entry
    return out


def peer_groups(selection: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Purposes that share the same peers, one entry each: {'purposes', 'leis'}.
    Purposes with no peers are left out. One entry means one peer query."""
    groups: Dict[tuple, Dict[str, Any]] = {}
    for p, entry in selection.items():
        if not entry['leis']:
            continue
        key = tuple(sorted(str(x) for x in entry['leis']))
        groups.setdefault(key, {'purposes': [], 'leis': list(entry['leis'])})['purposes'].append(p)
    return list(groups.values())


def fetch_peer_rows(groups: List[Dict[str, Any]], run_group) -> List[Dict[str, Any]]:
    """Run run_group(group) for each peer group, in parallel when there are several, and
    concatenate the rows. Each group's rows hold only its own purposes' peers."""
    if not groups:
        return []
    if len(groups) == 1:
        return list(run_group(groups[0]))
    with ThreadPoolExecutor(max_workers=len(groups)) as pool:
        results = list(pool.map(run_group, groups))
    return [row for rows in results for row in rows]


def summary_text(selection: Dict[str, Dict[str, Any]], purposes: List[str]) -> str:
    """One readable line for metadata.peer_selection_method."""
    methods = [(p, selection[p]['method']) for p in purposes if selection[p]['status'] != STATUS_NO_SUBJECT]
    if not methods:
        return selection[purposes[0]]['method'] if purposes else ''
    if len({m for _, m in methods}) == 1:
        return methods[0][1]
    return '. '.join(f"{PURPOSE_LABELS[p]}: {m}" for p, m in methods)


def summary_strategy(selection: Dict[str, Dict[str, Any]], purposes: List[str]) -> str:
    kinds = {selection[p]['strategy'] for p in purposes if selection[p]['status'] != STATUS_NO_SUBJECT}
    if not kinds:
        return 'standard'
    return kinds.pop() if len(kinds) == 1 else 'mixed'


def public_metadata(selection: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """metadata.peers_by_purpose: the selection without the LEI lists."""
    return {p: {k: e[k] for k in ('count', 'strategy', 'method', 'subject_loans', 'status')}
            for p, e in selection.items()}
