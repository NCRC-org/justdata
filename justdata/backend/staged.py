"""Storing a finished report run, tables first and text after (Jay, 2026-12-08).

The LendSight, BizSight and BranchSight blueprints call store_report from
their background job once run_analysis returns a successful result.

- A result whose narratives were written at once (no model, or not deferred)
  is stored whole, as before, and the job is marked complete.
- A result carrying a Deferred (shared/analysis/narrative/deferred.py) is
  stored tables first (staged_results.store_partial_result, with the inputs
  its narratives are written from) and the job is marked done with narratives
  "writing", so the page opens the report. The narratives are then written,
  with a heartbeat row every NARRATIVE_HEARTBEAT_SECONDS, stored
  (complete_partial_result, which also writes the cache entry) and the job's
  narratives marked "done".
- If the tables cannot be stored first, the narratives are written and the
  whole result stored as before, so nothing is lost.

If this instance goes away while it writes, the heartbeats stop and the next
/report-data request for the run calls restart_if_orphaned, which writes the
narratives again on that instance, with heartbeats of its own
(staged_results.claim_restart). A restarted writer that also goes away is
restarted again, up to MAX_NARRATIVE_RESTARTS restarts in all; after that the
page keeps its "being written" placeholders and an error is logged.

`fallback` is the blueprint's in-memory store for a result BigQuery would not
take; it keeps the last `fallback_limit` results on this instance.
"""
import importlib
import json
import threading
import time
import traceback
from typing import Any, Callable, Dict

from justdata.shared.analysis.narrative.deferred import finish_result, take_deferred
from justdata.shared.utils import staged_results
from justdata.shared.utils.analysis_cache import (MAX_NARRATIVE_RESTARTS, NARRATIVE_HEARTBEAT_SECONDS,
                                                  store_cached_result)
from justdata.shared.utils.progress_tracker import update_progress
from justdata.shared.utils.staged_results import complete_partial_result, store_partial_result

# Attempts at the final write; BigQuery DML can fail on a transient error. If
# every attempt fails the heartbeats have stopped, so the run is restarted
# later from its stored inputs and still gets its text.
COMPLETE_ATTEMPTS = 3
_RETRY_PAUSE_S = 2.0

# Where each app writes a stored run's narratives again (core.rebuild_narratives).
REBUILDERS = {
    'lendsight': 'justdata.apps.lendsight.core',
    'bizsight': 'justdata.apps.bizsight.core',
    'branchsight': 'justdata.apps.branchsight.core',
}


def _store_whole(app_name, params, job_id, result, user_type, metadata, fallback, fallback_limit) -> None:
    try:
        store_cached_result(app_name=app_name, params=params, job_id=job_id, result_data=result,
                            user_type=user_type, metadata=metadata)
    except Exception as cache_error:
        print(f"WARNING: Failed to store in BigQuery cache: {cache_error}")
        traceback.print_exc()
        # Kept in memory so the user can still see the report on this instance.
        fallback[job_id] = result
        while len(fallback) > fallback_limit:
            fallback.pop(next(iter(fallback)))


class _Heartbeat:
    """Adds a heartbeat row every `every` seconds until stopped."""

    def __init__(self, app_name: str, job_id: str, every: float = NARRATIVE_HEARTBEAT_SECONDS):
        self.app_name, self.job_id, self.every = app_name, job_id, every
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name=f"heartbeat-{job_id[:8]}")

    def _run(self):
        while not self.stopped.wait(self.every):
            try:
                staged_results.heartbeat(self.app_name, self.job_id)
            except Exception as exc:  # a missed beat is not an error; the next one may land
                print(f"[narrative] heartbeat for {self.job_id} failed: {exc!r}", flush=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stopped.set()


def store_report(app_name: str, params: Dict[str, Any], job_id: str, result: Dict[str, Any], *,
                 user_type: str, metadata_for: Callable[[Dict[str, Any]], Dict[str, Any]],
                 progress_tracker, fallback: Dict[str, Any], fallback_limit: int = 20,
                 sleep: Callable[[float], None] = time.sleep) -> Dict[str, Any]:
    """Store `result` and mark the job; returns the final result.
    metadata_for(result) gives the metadata to store with it (called at each
    write, so its duration is current)."""
    deferred = take_deferred(result)
    if deferred is None:
        _store_whole(app_name, params, job_id, result, user_type, metadata_for(result), fallback, fallback_limit)
        progress_tracker.complete(success=True)
        return result

    try:
        store_partial_result(app_name, params, job_id, result, user_type, metadata_for(result),
                             narrative_inputs=deferred.inputs)
        partial = result
        progress_tracker.tables_ready()
    except Exception as exc:
        print(f"WARNING: Could not store the tables first ({exc!r}); storing the whole report when done")
        traceback.print_exc()
        partial = None

    if partial is None:
        full = finish_result(result, deferred)
        _store_whole(app_name, params, job_id, full, user_type, metadata_for(full), fallback, fallback_limit)
        progress_tracker.complete(success=True)
        return full

    with _Heartbeat(app_name, job_id):
        full = finish_result(result, deferred)
        for attempt in range(1, COMPLETE_ATTEMPTS + 1):
            try:
                complete_partial_result(app_name, params, job_id, partial, full, user_type, metadata_for(full))
                progress_tracker.narratives_finished(True)
                return full
            except Exception as exc:
                print(f"WARNING: Could not store the narratives for job {job_id} (attempt {attempt}): {exc!r}")
                traceback.print_exc()
                if attempt < COMPLETE_ATTEMPTS:
                    sleep(_RETRY_PAUSE_S * attempt)
    # Not stored: the page keeps waiting and reading the shared record; with
    # the heartbeats stopped, the run is restarted from its stored inputs.
    progress_tracker.narratives_finished(False)
    return full


# ---- a run whose writer went away -----------------------------------------------------

_restarting = set()
_restarting_lock = threading.Lock()
# Runs whose restarts ran out, already logged by this instance (the page reads
# /report-data every few seconds; one error line per run per instance is enough).
_exhausted_logged = set()


def _log_exhausted(app_name: str, job_id: str, restarts: int) -> None:
    """One structured ERROR line (a JSON line on stdout is a structured entry
    in Cloud Logging): jsonPayload.event = "narrative_restarts_exhausted"."""
    with _restarting_lock:
        if job_id in _exhausted_logged:
            return
        _exhausted_logged.add(job_id)
    print(json.dumps({
        'severity': 'ERROR',
        'event': 'narrative_restarts_exhausted',
        'message': (f"[narrative-restart] {app_name} {job_id}: the narratives' writer went away after "
                    f"{restarts} restarts; not restarting again, the report keeps its placeholders"),
        'app': app_name, 'job_id': job_id, 'restart_count': restarts,
        'max_restarts': MAX_NARRATIVE_RESTARTS,
    }), flush=True)


def _rewrite(app_name: str, job_id: str) -> None:
    """Write a claimed run's narratives again from its stored inputs, with a
    heartbeat like the first writer's, so a live restart is never claimed again.

    The first writer logged the run's usage row when it finished, so what this
    second writing costs is added to that row afterwards (record_late_cost)."""
    from justdata.shared.utils.query_context import set_query_context, take_run_cost
    set_query_context(app=app_name, job_id=job_id)
    try:
        with _Heartbeat(app_name, job_id):
            job = staged_results.load_narrative_job(app_name, job_id)
            if not job or job.get('inputs') is None:
                print(f"[narrative-restart] {job_id}: no stored inputs; cannot write its narratives", flush=True)
                return
            update_progress(job_id, {'step': 'Writing the summaries', 'percent': 100, 'done': True,
                                     'error': None, 'narratives': 'writing'})
            rebuild = importlib.import_module(REBUILDERS[app_name]).rebuild_narratives
            ai_insights = rebuild(job['inputs'])
            staged_results.complete_restarted(app_name, job_id, job, ai_insights)
        update_progress(job_id, {'step': 'Analysis completed!', 'percent': 100, 'done': True,
                                 'error': None, 'narratives': 'done'})
    except Exception as exc:
        print(f"[narrative-restart] {job_id} failed: {exc!r}", flush=True)
        traceback.print_exc()
    finally:
        try:
            from justdata.backend.reports import record_late_cost
            record_late_cost(app_name, job_id, take_run_cost(job_id))
        except Exception as exc:  # usage logging never fails a narrative
            print(f"[narrative-restart] {job_id}: could not log its cost: {exc!r}", flush=True)
        set_query_context()
        with _restarting_lock:
            _restarting.discard(job_id)


def restart_if_orphaned(app_name: str, job_id: str, analysis_result: Dict[str, Any],
                        start: Callable[[Callable[[], None]], None] = None) -> bool:
    """For a run whose narratives lost their writer (narratives_orphaned from
    get_analysis_result_by_job_id): claim it and write its narratives again in
    the background. True when this call started the restart. Only the caller
    whose claim moves the row from the restart count it read
    (narrative_restarts) to the next wins, across all instances. After
    MAX_NARRATIVE_RESTARTS restarts nothing is claimed and an error is logged;
    the page keeps its placeholders."""
    if not (isinstance(analysis_result, dict) and analysis_result.get('narratives_orphaned')):
        return False
    if app_name not in REBUILDERS:
        return False
    restarts = int(analysis_result.get('narrative_restarts') or 0)
    if restarts >= MAX_NARRATIVE_RESTARTS:
        _log_exhausted(app_name, job_id, restarts)
        return False
    with _restarting_lock:
        if job_id in _restarting:
            return False
        _restarting.add(job_id)
    try:
        # A heartbeat before the claim: once the row shows the new restart
        # status, a reader also sees a fresh sign of its writer, so the restart
        # is not taken for orphaned before its own heartbeats begin.
        staged_results.heartbeat(app_name, job_id)
        claimed = staged_results.claim_restart(app_name, job_id, restarts)
    except Exception as exc:
        print(f"[narrative-restart] {job_id}: could not claim restart {restarts + 1}: {exc!r}", flush=True)
        claimed = False
    if not claimed:
        with _restarting_lock:
            _restarting.discard(job_id)
        return False
    print(f"[narrative-restart] {app_name} {job_id}: writer gone, writing its narratives again "
          f"(restart {restarts + 1} of {MAX_NARRATIVE_RESTARTS})", flush=True)
    (start or (lambda work: threading.Thread(target=work, daemon=True).start()))(lambda: _rewrite(app_name, job_id))
    return True


# Export before the narratives are stored (Jay, 2026-12-08): the download is
# refused with this message rather than held open, and the page keeps its
# export buttons from starting a download until the text is in (app_run.js).
NARRATIVES_PENDING_EXPORT = ("The written summaries for this report are still being prepared. "
                             "Try the download again in a minute.")


def narratives_pending_refusal(analysis_result):
    """(response, 409) while the run's narratives are still being written, else None."""
    from flask import jsonify
    if isinstance(analysis_result, dict) and analysis_result.get('narratives_pending'):
        return jsonify({'error': NARRATIVES_PENDING_EXPORT, 'narratives_pending': True}), 409
    return None
