"""The least data a report needs before it is run (Jay, 2026-12-07).

LendSight and BizSight need at least MIN_LOANS loans in
the latest year: below that every comparison in them is withheld (the same
30-loan rule the narratives use), so a full report would be empty tables.
BranchSight runs for any county with a branch in at least one year of
its period; a county that has had no branch at all gets a message instead.

Each function returns the message the progress page shows, or None when the
report can run.
"""
from typing import Optional, Tuple

MIN_LOANS = 30


def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def too_few_loans(place: str, year, n: int, kind: Tuple[str, str], report: str) -> Optional[str]:
    """kind is singular and plural, e.g. ("home loan", "home loans")."""
    one, many = kind
    n = int(n or 0)
    if n >= MIN_LOANS:
        return None
    if n == 0:
        return f"Lenders reported no {many} in {place} in {year}, so the {report} cannot be run for it."
    return (f"Lenders reported {_count(n, one, many)} in {place} in {year}. The {report} needs at least "
            f"{MIN_LOANS} in the latest year to compare lending, so it is not run for a county with fewer.")


def no_branches(place: str, first, last) -> str:
    return (f"FDIC records show no bank branches in {place} in any year from {first} to {last}, "
            f"so the BranchSight report cannot be run for it.")
