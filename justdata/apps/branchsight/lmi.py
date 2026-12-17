"""Low- and moderate-income in plain dollars for BranchSight (Jay,
2026-12-10), from the shared lmi_definition module: the FFIEC area figure for
the county in the report's latest SOD year, its LMI cutoffs, the Methods
paragraph and the comparison metro's counties.

The query runs in a thread beside the branch query and never stops the
report: on failure the text is left out. The texts are stored in
report_data['lmi_definition'] (lmi_texts) and in the metadata (which the
analysis cache stores for every app), so the page, the PDF and Excel print the
same words from a stored report.
"""

from typing import Any, Dict, List, Optional

from justdata.shared.reporting.lmi_definition import finish_lmi_info, fetch_lmi_info, lmi_texts

KEY = 'lmi_definition'


def start(counties: List[str], years: List[int]):
    """Start the query for a one-county report: a future or None."""
    if len(counties or []) != 1 or not years:
        return None
    try:
        from concurrent.futures import ThreadPoolExecutor
        from justdata.shared.utils.bigquery_client import get_bigquery_client
        from .data_utils import APP_NAME, PROJECT_ID, geoid5_for_county

        def run():
            geoid5 = geoid5_for_county(counties[0])
            if not geoid5:
                return None
            return fetch_lmi_info(get_bigquery_client(PROJECT_ID, app_name=APP_NAME), PROJECT_ID, geoid5,
                                  max(int(y) for y in years))
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(run)
        pool.shutdown(wait=False)
        return future
    except Exception as e:
        print(f"[WARNING] LMI definition not started: {type(e).__name__}: {e}", flush=True)
        return None


def finish(job, years: List[int]) -> Optional[Dict[str, Any]]:
    """The stored texts, or None when the query failed or found nothing."""
    info = finish_lmi_info(job)
    if not info:
        return None
    return lmi_texts(info, several_years=len(set(years or [])) > 1)


def texts(report_data, metadata=None) -> Dict[str, Any]:
    """The stored texts of a report: report_data's, else the metadata's ({}
    when it has none)."""
    for source in (report_data, metadata):
        value = source.get(KEY) if isinstance(source, dict) else None
        if isinstance(value, dict):
            return value
    return {}


def pdf_text(text: str) -> str:
    """Text made safe for a reportlab Paragraph (&, < and >)."""
    from xml.sax.saxutils import escape
    return escape(text or '')


def tract_sentence(report_data, metadata=None) -> str:
    return texts(report_data, metadata).get('tract') or ''


def methods_texts(report_data, metadata=None) -> List[str]:
    """The Methods paragraph, then the metro's counties, each when present."""
    t = texts(report_data, metadata)
    return [s for s in (t.get('methods'), t.get('metro_counties')) if s]


def methods_rows(report_data, metadata=None) -> List[tuple]:
    """(label, text) rows for the Excel Methods sheet."""
    t = texts(report_data, metadata)
    rows = []
    if t.get('tract'):
        rows.append(('LMI Census Tract (in dollars)', t['tract']))
    if t.get('methods'):
        rows.append(('Low- and Moderate-Income Definition', t['methods']))
    if t.get('metro_counties'):
        rows.append(('Metro Area Counties', t['metro_counties']))
    return rows
