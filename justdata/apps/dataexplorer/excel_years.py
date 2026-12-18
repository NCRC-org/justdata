"""Years for the DataExplorer Excel downloads (Jay, 2026-12-08).

The Lender and Area Report pages show the most recent 3 HMDA years. Their Excel
downloads cover the most recent 5 years, to match LendSight. The report's HMDA
queries are widened once to the export years; the page is built from the page
years only, so it is unchanged, and the extra years are stored with the result
under EXCEL_KEY. The page never embeds that key (blueprint._page_report_data);
the Excel buttons read it.

Lender Report peers are chosen on all five years, so the page and the download use
one peer group. The page shows only the page years to keep the columns readable.
"""
from typing import Any, Dict, Iterable, List

import pandas as pd

from justdata.shared.core.hmda_years import recent_hmda_years

EXCEL_YEAR_SPAN = 5
EXCEL_KEY = 'excel_years'
# Keys of the Excel copy that replace the page's keys in the download (blueprint._excel_report_data).
# The Lender Report copy covers the selected geography only; section1_scope says so.
EXCEL_MERGE_KEYS = ('years', 'loan_purpose_over_time', 'loan_amount_purpose_over_time',
                    'section1_scope', 'section2', 'minority_cutoffs')


def export_years_for(page_years: Iterable[int]) -> List[int]:
    """The page years plus the most recent EXCEL_YEAR_SPAN HMDA years, ascending."""
    return sorted({int(y) for y in page_years} | set(recent_hmda_years(EXCEL_YEAR_SPAN)))


def _year(row: Dict[str, Any]):
    try:
        return int(row.get('year'))
    except (TypeError, ValueError):
        return None


def rows_for_years(rows: List[Dict[str, Any]], years: Iterable[int]) -> List[Dict[str, Any]]:
    """The query rows whose year is in years (every query groups by year)."""
    keep = {int(y) for y in years}
    return [r for r in (rows or []) if _year(r) in keep]


def page_rows_frame(df: pd.DataFrame, years: Iterable[int]) -> pd.DataFrame:
    """df restricted to years. A frame without a year column is returned as it is."""
    if df.empty or 'year' not in df.columns:
        return df
    keep = [int(y) for y in years]
    return df[df['year'].isin(keep)].reset_index(drop=True)
