"""Tables first, text after: storing a run in two steps (Jay, 2026-12-08).

LendSight, BizSight and BranchSight reports used to wait for every AI
narrative before the page could show anything. A run is now stored twice in the
same BigQuery tables the cache already uses, so any Cloud Run instance can
serve it:

1. store_partial_result, when the tables are ready: every section the run has
   (the narrative sections the model is still writing are absent), a
   NARRATIVE_JOB_SECTION with the inputs its narratives are written from, and
   an analysis_results row with status STATUS_TABLES_READY. No cache entry: a
   tables-only run is never served as a cache hit. /report-data serves it with
   narratives_pending, and the page shows each narrative slot as being written.
   While the narratives are written, heartbeat() adds a small section every
   NARRATIVE_HEARTBEAT_SECONDS.
2. complete_partial_result, when the narratives are done: the sections that are
   new or changed (the narratives, and BizSight's metadata section with the
   final stage timings), then the row is set to STATUS_COMPLETED, then the
   cache entry is written. Only from that point is the run a cache hit, and
   only with its narratives.

If the instance writing the narratives goes away, its row stays pending and
its heartbeats stop. After NARRATIVE_ORPHAN_SECONDS the next /report-data
request claims the run (claim_restart moves the row from the status it read
to the next restart status, ac.restart_status; only one request can) and
writes the narratives again from the stored inputs, with heartbeats
(backend/staged.restart_if_orphaned), finishing with complete_restarted. A
restarted writer that also goes away is claimed again the same way, up to
ac.MAX_NARRATIVE_RESTARTS restarts in all.

Rows are only ever added to analysis_result_sections; a section written again
is a newer row with the same name, and readers keep the newest
(analysis_cache.latest_sections).
"""
import json
from typing import Any, Dict, List, Optional

from google.cloud import bigquery

from justdata.shared.utils import analysis_cache as ac


def _key(section: Dict[str, Any]):
    return section['section_name'], section['section_type']


def _fingerprint(section: Dict[str, Any]) -> str:
    return ac._json_for_bigquery([section.get('section_data'), section.get('section_metadata', {})])


def changed_sections(before: List[Dict[str, Any]], after: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The sections in `after` that `before` does not hold with the same content."""
    stored = {_key(s): _fingerprint(s) for s in before}
    return [s for s in after if stored.get(_key(s)) != _fingerprint(s)]


def narrative_sections(app_name: str, ai_insights: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The narrative sections extract_sections writes for these ai_insights."""
    sections = ac.extract_sections(app_name, {'ai_insights': ai_insights, 'report_data': {}})
    return [s for s in sections if s.get('section_category') == 'ai_insights']


def _bookkeeping(name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    return {'section_name': name, 'section_type': name, 'section_category': 'narrative',
            'section_data': data, 'section_metadata': {}, 'display_order': 100000}


def store_partial_result(app_name: str, params: Dict[str, Any], job_id: str,
                         result_data: Dict[str, Any], user_type: str = 'public',
                         metadata: Optional[Dict[str, Any]] = None,
                         narrative_inputs: Optional[Dict[str, Any]] = None) -> None:
    """Step 1: the run's sections, its narrative inputs and a STATUS_TABLES_READY
    row, no cache entry."""
    client = ac.get_bigquery_client(ac.PROJECT_ID, app_name=app_name)
    sections = ac.extract_sections(app_name, result_data)
    job = _bookkeeping(ac.NARRATIVE_JOB_SECTION, {'app': app_name, 'params': params, 'user_type': user_type,
                                                  'metadata': metadata or {}, 'inputs': narrative_inputs})
    # Sections first, then the row that makes them visible to /report-data.
    ac._insert_sections(client, app_name, job_id, sections + [job])
    ac._insert_results_row(client, app_name, job_id, ac.generate_cache_key(app_name, params),
                           ac._result_summary(app_name, result_data, metadata), sections,
                           user_type, metadata, ac.STATUS_TABLES_READY)
    print(f"[OK] Stored tables for job_id {job_id}; narratives to follow", flush=True)


def heartbeat(app_name: str, job_id: str) -> None:
    """One sign that this run's narratives are still being written."""
    client = ac.get_bigquery_client(ac.PROJECT_ID, app_name=app_name)
    ac._insert_sections(client, app_name, job_id, [_bookkeeping(ac.NARRATIVE_HEARTBEAT_SECTION, {})])


COMPLETE_UPDATE = f"""
UPDATE `{ac.RESULTS_TABLE}`
SET status = @status,
    result_summary = COALESCE(PARSE_JSON(@result_summary), result_summary),
    sections_summary = COALESCE(PARSE_JSON(@sections_summary), sections_summary),
    analysis_duration_seconds = COALESCE(@duration, analysis_duration_seconds)
WHERE job_id = @job_id AND status IN UNNEST(@from_statuses)
"""


def _mark_completed(client, job_id: str, result_summary: Optional[str], sections_summary: Optional[str],
                    duration: Optional[float]) -> bool:
    """Set a pending row to STATUS_COMPLETED. False when no row changed (another
    writer of the same run finished first)."""
    job = client.query(COMPLETE_UPDATE, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("job_id", "STRING", job_id),
        bigquery.ScalarQueryParameter("status", "STRING", ac.STATUS_COMPLETED),
        bigquery.ArrayQueryParameter("from_statuses", "STRING", list(ac.PENDING_STATUSES)),
        bigquery.ScalarQueryParameter("result_summary", "STRING", result_summary),
        bigquery.ScalarQueryParameter("sections_summary", "STRING", sections_summary),
        bigquery.ScalarQueryParameter("duration", "FLOAT64", duration),
    ]))
    job.result()
    return getattr(job, 'num_dml_affected_rows', None) != 0


def complete_partial_result(app_name: str, params: Dict[str, Any], job_id: str,
                            partial_data: Dict[str, Any], result_data: Dict[str, Any],
                            user_type: str = 'public',
                            metadata: Optional[Dict[str, Any]] = None) -> None:
    """Step 2: the new or changed sections, the row marked STATUS_COMPLETED,
    then the cache entry (replacing an older entry for the same request)."""
    client = ac.get_bigquery_client(ac.PROJECT_ID, app_name=app_name)
    sections = ac.extract_sections(app_name, result_data)
    new = changed_sections(ac.extract_sections(app_name, partial_data), sections)
    if new:
        ac._insert_sections(client, app_name, job_id, new)
    first = _mark_completed(client, job_id,
                            ac._json_for_bigquery(ac._result_summary(app_name, result_data, metadata)),
                            json.dumps(ac._sections_summary(sections)), (metadata or {}).get('duration_seconds'))
    if first:
        _write_cache_entry(client, app_name, params, job_id, result_data, user_type)
    print(f"[OK] Stored {len(new)} narrative sections for job_id {job_id}", flush=True)


def _write_cache_entry(client, app_name, params, job_id, result_data, user_type) -> None:
    # A force refresh replaces the older run for the same request only now,
    # so that run stays available while this one writes its narratives.
    ac._delete_previous_entry(client, ac.generate_cache_key(app_name, params))
    ac._insert_cache_entry(client, app_name, params, job_id, result_data, user_type, None)


# ---- restarting the narratives of a run whose writer went away ------------------------

CLAIM_UPDATE = f"""
UPDATE `{ac.RESULTS_TABLE}`
SET status = @to_status
WHERE job_id = @job_id AND status = @from_status
"""


def claim_restart(app_name: str, job_id: str, restarts: int) -> bool:
    """Claim restart number restarts + 1 of a run whose status records
    `restarts` restarts (as the caller read it). True for exactly one caller:
    the one whose update moved the row from ac.restart_status(restarts) to
    ac.restart_status(restarts + 1). BigQuery applies concurrent statements
    one after the other (or fails one of them), so a second caller at the same
    count changes no row, and a caller holding a stale count matches nothing.
    Always False once MAX_NARRATIVE_RESTARTS restarts have been claimed."""
    if not 0 <= restarts < ac.MAX_NARRATIVE_RESTARTS:
        return False
    client = ac.get_bigquery_client(ac.PROJECT_ID, app_name=app_name)
    try:
        job = client.query(CLAIM_UPDATE, job_config=bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("job_id", "STRING", job_id),
            bigquery.ScalarQueryParameter("from_status", "STRING", ac.restart_status(restarts)),
            bigquery.ScalarQueryParameter("to_status", "STRING", ac.restart_status(restarts + 1)),
        ]))
        job.result()
    except Exception as exc:  # a concurrent claim can fail the statement: not ours
        print(f"[narrative-restart] claim for {job_id} refused: {exc!r}", flush=True)
        return False
    return getattr(job, 'num_dml_affected_rows', 0) == 1


JOB_QUERY = f"""
SELECT section_data FROM `{ac.SECTIONS_TABLE}`
WHERE job_id = @job_id AND section_type = '{ac.NARRATIVE_JOB_SECTION}'
ORDER BY created_at DESC
LIMIT 1
"""


def load_narrative_job(app_name: str, job_id: str) -> Optional[Dict[str, Any]]:
    """{app, params, user_type, metadata, inputs} stored with the run's tables."""
    client = ac.get_bigquery_client(ac.PROJECT_ID, app_name=app_name)
    rows = list(client.query(JOB_QUERY, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("job_id", "STRING", job_id)])).result())
    if not rows:
        return None
    data = rows[0].section_data
    return json.loads(data) if isinstance(data, str) else data


def complete_restarted(app_name: str, job_id: str, job: Dict[str, Any], ai_insights: Dict[str, Any]) -> None:
    """Store a restarted run's narratives, mark it completed, write its cache entry."""
    client = ac.get_bigquery_client(ac.PROJECT_ID, app_name=app_name)
    ac._insert_sections(client, app_name, job_id, narrative_sections(app_name, ai_insights))
    if _mark_completed(client, job_id, None, None, None):
        _write_cache_entry(client, app_name, job.get('params') or {}, job_id, {'ai_insights': ai_insights},
                           job.get('user_type') or 'public')
    print(f"[OK] Stored restarted narratives for job_id {job_id}", flush=True)
