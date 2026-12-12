"""One name per lender, keyed by its identifier, never by the name.

Reports aggregate by an identifier (RSSD, LEI, agency code plus respondent
ID) and show the lender's name from the latest year it appears. Where two
different identifiers in one report would show the same name, each gets its
headquarters city and state, "Citizens Bank (Olathe, KS)", or its identifier
when the headquarters lookup has no answer. Two same-named lenders in the
same city get the identifier too. Mirrors BranchSight's bank_display_names
(Workflow 13627806628).
"""
from typing import Callable, Dict, Iterable, List, Optional

import pandas as pd

from justdata.shared.utils.lender_names import proper_case

Headquarters = Callable[[Iterable[str]], Dict[str, str]]


def display_names(df: pd.DataFrame, key: str, name_col: str = 'lender_name',
                  headquarters: Optional[Headquarters] = None,
                  id_label: Optional[str] = 'ID') -> Dict[str, str]:
    """{identifier: name to show} for every identifier in df.

    id_label names the identifier shown when a headquarters place is not
    available. None shows a number instead ("First Bank (2)") so the page never
    prints an identifier such as an LEI (2026-12-12).
    """
    if df is None or df.empty or key not in df.columns or name_col not in df.columns:
        return {}
    rows = df[[c for c in ('year', key, name_col) if c in df.columns]].copy()
    rows[key] = rows[key].astype(str)
    rows[name_col] = rows[name_col].fillna('').astype(str)
    if 'year' in rows.columns:
        rows = rows.sort_values(['year', name_col], kind='stable')
    latest = rows.drop_duplicates(key, keep='last')
    # HMDA and CRA names arrive in capitals; reports show proper case (2026-12-06).
    names = {k: proper_case(v) for k, v in zip(latest[key], latest[name_col])}

    by_name: Dict[str, List[str]] = {}
    for ident, name in names.items():
        by_name.setdefault(name.casefold().strip(), []).append(ident)
    shared = sorted(i for group in by_name.values() if len(group) > 1 for i in group)
    if not shared:
        return names
    hq: Dict[str, str] = {}
    if headquarters is not None:
        try:
            hq = headquarters(shared) or {}
        except Exception:  # the identifier is shown instead
            hq = {}
    ordinal: Dict[str, int] = {}
    for group in by_name.values():
        for number, ident in enumerate(sorted(group), start=1):
            ordinal[ident] = number

    def fallback(ident: str) -> str:
        return f'{id_label} {ident}' if id_label else str(ordinal[ident])

    for ident in shared:
        names[ident] = f"{names[ident]} ({hq.get(ident) or fallback(ident)})"
    seen: Dict[str, List[str]] = {}
    for ident in shared:
        seen.setdefault(names[ident].casefold(), []).append(ident)
    for group in seen.values():
        if len(group) > 1:
            for ident in group:
                names[ident] = f"{names[ident][:-1]}; {fallback(ident)})"
    return names


def place(city: Optional[str], state: Optional[str]) -> Optional[str]:
    """"City, ST" from a panel row; all-caps cities are title-cased."""
    # A missing value can arrive as None or as pandas' NaN (a float).
    city = city.strip() if isinstance(city, str) else ''
    state = state.strip().upper() if isinstance(state, str) else ''
    if not city or not state:
        return None
    if city.isupper():
        city = city.title()
    return f"{city}, {state}"
