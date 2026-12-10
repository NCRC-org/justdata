"""LendSight's plain-dollar LMI definition (Jay, 2026-12-10), from the shared
module (shared/reporting/lmi_definition.py) that BizSight and BranchSight use.

The query runs in the background beside the comparison query, for the
report's latest year and a one-county report only. The texts are stored as
report_data['lmi_definition'] (lmi_texts), so the page, the PDF and Excel
print the same words: the borrower sentence leads Section 2 Table 1, the
tract sentence Table 2, and Methods gets the paragraph and the metro's
counties. A failed query leaves the text out, never the report.
"""

from typing import Any, Dict, List, Optional

from justdata.shared.reporting.lmi_definition import finish_lmi_info, lmi_texts, start_lmi_info

KEY = 'lmi_definition'


def start(counties: List[str], rows: List[Dict[str, Any]], year: int):
    """Start the query, or None for a report of more than one county."""
    if len(counties or []) != 1:
        return None
    from justdata.apps.lendsight.comparison import _county_geoid
    from justdata.apps.lendsight.config import PROJECT_ID
    from justdata.apps.lendsight.data_utils import APP_NAME
    from justdata.shared.utils.bigquery_client import get_bigquery_client
    return start_lmi_info(lambda: get_bigquery_client(PROJECT_ID, app_name=APP_NAME), PROJECT_ID,
                          _county_geoid(rows), year)


def finish(job, years) -> Dict[str, Any]:
    """{KEY: texts} for report_data, or {} without a figure."""
    info = finish_lmi_info(job)
    if not info:
        return {}
    # inclusive: LendSight counts loans with de_hmda's income flags, which put a
    # value exactly at 50%, 80% or 120% in the lower group (checked 2026-12-10).
    return {KEY: lmi_texts(info, borrower=True, several_years=len(set(years or [])) > 1, inclusive=True)}


def texts(report_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The stored texts, or empty strings for a report built without them."""
    stored = (report_data or {}).get(KEY)
    return stored if isinstance(stored, dict) else lmi_texts(None)


def info(report_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    return texts(report_data).get('info')
