"""Tables first, text after: the blueprint side (backend/staged.py, the
narrative stream in backend/jobs.py, /report-data and /download)."""

import itertools
import json
import time
from unittest.mock import patch

import pytest
from flask import Flask

import justdata.backend.staged as staged
from justdata.backend.jobs import narrative_stream_response
from justdata.shared.analysis.narrative.deferred import LATER_KEY, Deferred


class Tracker:
    def __init__(self, log):
        self.log = log

    def complete(self, success=True, error=None):
        self.log.append(("complete", success))

    def tables_ready(self):
        self.log.append(("tables_ready",))

    def narratives_finished(self, stored=True):
        self.log.append(("narratives_finished", stored))


def _result(log):
    def write():
        log.append(("model writes",))
        return {"overview": "Woven overview.", "key_findings": "Code."}
    result = {"success": True, "report_data": {"summary": []}, "ai_insights": {"key_findings": "Code."},
              "metadata": {"perf": []}}
    result[LATER_KEY] = Deferred(write, {"overview": "Code overview.", "key_findings": "Code."}, "narrative:all",
                                 inputs={"report_data": {"summary": []}, "counties": ["x"], "years": [2024]})
    return result


@pytest.fixture
def log(monkeypatch):
    log = []
    monkeypatch.setattr(staged, "store_partial_result",
                        lambda app, params, job, result, user_type, metadata, narrative_inputs=None:
                        log.append(("partial", dict(result, stored_inputs=narrative_inputs))))
    monkeypatch.setattr(staged, "complete_partial_result",
                        lambda app, params, job, partial, full, user_type, metadata: log.append(("complete_store", full)))
    monkeypatch.setattr(staged, "store_cached_result", lambda **kw: log.append(("whole", kw["result_data"])))
    return log


def _store(result, log, fallback=None):
    return staged.store_report("branchsight", {"counties": "x"}, "job-1", result, user_type="staff",
                               metadata_for=lambda r: {"duration_seconds": 1.0}, progress_tracker=Tracker(log),
                               fallback={} if fallback is None else fallback, sleep=lambda s: None)


def test_tables_are_stored_and_shown_before_the_model_writes(log):
    full = _store(_result(log), log)
    steps = [entry[0] for entry in log]
    assert steps == ["partial", "tables_ready", "model writes", "complete_store", "narratives_finished"]
    partial = log[0][1]
    assert LATER_KEY not in partial and "overview" not in partial["ai_insights"]
    assert partial["stored_inputs"]["counties"] == ["x"]   # kept so another instance can restart
    assert log[3][1]["ai_insights"]["overview"] == "Woven overview."
    assert full["ai_insights"]["overview"] == "Woven overview."
    assert log[-1] == ("narratives_finished", True)


def test_a_result_without_deferred_narratives_is_stored_whole(log):
    result = {"success": True, "ai_insights": {"overview": "Code overview."}}
    _store(result, log)
    assert [e[0] for e in log] == ["whole", "complete"]


def test_if_the_tables_cannot_be_stored_first_the_whole_report_is_stored_when_done(log, monkeypatch):
    def refuse(*a, **k):
        raise RuntimeError("BigQuery busy")
    monkeypatch.setattr(staged, "store_partial_result", refuse)
    _store(_result(log), log)
    assert [e[0] for e in log] == ["model writes", "whole", "complete"]
    assert log[1][1]["ai_insights"]["overview"] == "Woven overview."
    assert LATER_KEY not in log[1][1]


def test_a_failed_final_write_is_retried_then_reported(log, monkeypatch):
    attempts = []

    def flaky(*a, **k):
        attempts.append(1)
        raise RuntimeError("DML conflict")
    monkeypatch.setattr(staged, "complete_partial_result", flaky)
    _store(_result(log), log)
    assert len(attempts) == staged.COMPLETE_ATTEMPTS
    assert log[-1] == ("narratives_finished", False)


def test_a_failed_whole_write_falls_back_to_memory(log, monkeypatch):
    def refuse(**kw):
        raise RuntimeError("BigQuery down")
    monkeypatch.setattr(staged, "store_cached_result", refuse)
    fallback = {}
    _store({"success": True, "ai_insights": {}}, log, fallback)
    assert "job-1" in fallback and log[-1] == ("complete", True)


def test_a_heartbeat_is_written_while_the_narratives_take_long(log, monkeypatch):
    beats = []
    monkeypatch.setattr(staged.staged_results, "heartbeat", lambda app, job: beats.append(job))
    monkeypatch.setattr(staged, "NARRATIVE_HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(staged._Heartbeat.__init__, "__defaults__", (0.05,))
    result = _result(log)
    slow = result[LATER_KEY]
    slow.write = (lambda w: lambda: (time.sleep(0.3), w())[1])(slow.write)
    full = _store(result, log)
    assert full["ai_insights"]["overview"] == "Woven overview."    # no time limit: the text arrives
    assert len(beats) >= 3 and set(beats) == {"job-1"}


# ---- restarting a run whose writer went away ---------------------------------------

ORPHAN = {"narratives_pending": True, "narratives_orphaned": True}


@pytest.fixture
def restart(monkeypatch):
    calls = {"claims": 0, "claimed_at": [], "rebuilt": [], "completed": [], "beats": [], "won": set()}

    def claim(app, job, restarts):
        calls["claims"] += 1
        calls["claimed_at"].append(restarts)
        if (job, restarts) in calls["won"]:
            return False                             # only the first claim at a count moves the row
        calls["won"].add((job, restarts))
        return True
    monkeypatch.setattr(staged.staged_results, "claim_restart", claim)
    monkeypatch.setattr(staged.staged_results, "heartbeat",
                        lambda app, job: calls["beats"].append((job, calls["claims"])))
    staged._restarting.clear()
    staged._exhausted_logged.clear()
    monkeypatch.setattr(staged.staged_results, "load_narrative_job", lambda app, job: {
        "app": app, "params": {"counties": "x"}, "user_type": "staff", "inputs": {"years": [2024]}})
    monkeypatch.setattr(staged.staged_results, "complete_restarted",
                        lambda app, job, stored, ai: calls["completed"].append((app, job, ai)))

    class Core:
        @staticmethod
        def rebuild_narratives(inputs):
            calls["rebuilt"].append(inputs)
            return {"overview": "Woven overview."}
    monkeypatch.setattr(staged.importlib, "import_module", lambda name: Core)
    return calls


def test_an_orphaned_run_has_its_narratives_written_again(restart):
    assert staged.restart_if_orphaned("lendsight", "job-9", dict(ORPHAN), start=lambda work: work())
    assert restart["rebuilt"] == [{"years": [2024]}]
    assert restart["completed"] == [("lendsight", "job-9", {"overview": "Woven overview."})]


def test_only_one_restart_per_run(restart):
    started = []
    assert staged.restart_if_orphaned("bizsight", "job-9", dict(ORPHAN), start=started.append)
    # The same instance, while its restart runs, and another instance (claim lost).
    assert not staged.restart_if_orphaned("bizsight", "job-9", dict(ORPHAN), start=started.append)
    staged._restarting.discard("job-9")
    assert not staged.restart_if_orphaned("bizsight", "job-9", dict(ORPHAN), start=started.append)
    assert len(started) == 1 and restart["claims"] == 2


def test_a_run_still_being_written_is_not_restarted(restart):
    assert not staged.restart_if_orphaned("branchsight", "job-9", {"narratives_pending": True,
                                                                  "narratives_orphaned": False})
    assert not staged.restart_if_orphaned("branchsight", "job-9", None)
    # A completed run is never pending, so never orphaned.
    assert not staged.restart_if_orphaned("branchsight", "job-9", {"narratives_pending": False,
                                                                  "narratives_orphaned": False,
                                                                  "narrative_restarts": 0})
    assert restart["claims"] == 0


@pytest.mark.parametrize("restarts", [1, 2])
def test_a_restart_whose_writer_also_went_away_is_restarted_again(restart, restarts):
    """Second and third restarts: the claim carries the count the reader saw."""
    orphan = dict(ORPHAN, narrative_restarts=restarts)
    assert staged.restart_if_orphaned("lendsight", "job-9", orphan, start=lambda work: work())
    assert restart["claimed_at"] == [restarts]
    assert restart["completed"] == [("lendsight", "job-9", {"overview": "Woven overview."})]


def test_three_restarts_in_a_row_then_a_fourth_is_refused(restart, capsys):
    for restarts in range(3):
        assert staged.restart_if_orphaned("bizsight", "job-9", dict(ORPHAN, narrative_restarts=restarts),
                                          start=lambda work: None)          # each writer "dies"
        staged._restarting.discard("job-9")       # its instance went away
    assert restart["claimed_at"] == [0, 1, 2]
    capsys.readouterr()
    exhausted = dict(ORPHAN, narrative_restarts=3)
    assert not staged.restart_if_orphaned("bizsight", "job-9", exhausted, start=lambda work: work())
    assert not staged.restart_if_orphaned("bizsight", "job-9", exhausted, start=lambda work: work())
    assert restart["claims"] == 3 and restart["rebuilt"] == []
    # One structured ERROR line per run per instance, findable in Cloud Logging.
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert len(lines) == 1
    assert lines[0]["severity"] == "ERROR" and lines[0]["event"] == "narrative_restarts_exhausted"
    assert (lines[0]["app"], lines[0]["job_id"], lines[0]["restart_count"]) == ("bizsight", "job-9", 3)


def test_concurrent_restarts_at_each_level_start_one_writer(restart):
    started = []
    for restarts in range(3):
        orphan = dict(ORPHAN, narrative_restarts=restarts)
        assert staged.restart_if_orphaned("branchsight", "job-9", orphan, start=started.append)
        staged._restarting.discard("job-9")       # another instance, same stale read
        assert not staged.restart_if_orphaned("branchsight", "job-9", orphan, start=started.append)
    assert len(started) == 3


def test_a_heartbeat_is_written_before_the_claim(restart):
    assert staged.restart_if_orphaned("lendsight", "job-9", dict(ORPHAN), start=lambda work: None)
    # The beat landed while no claim had been made yet.
    assert restart["beats"] == [("job-9", 0)]


def test_no_claim_when_the_first_heartbeat_cannot_be_written(restart, monkeypatch):
    def fail(app, job):
        raise RuntimeError("BigQuery down")
    monkeypatch.setattr(staged.staged_results, "heartbeat", fail)
    assert not staged.restart_if_orphaned("lendsight", "job-9", dict(ORPHAN), start=lambda work: work())
    assert restart["claims"] == 0 and "job-9" not in staged._restarting


def test_a_restarted_writer_heartbeats_while_it_writes(restart, monkeypatch):
    """A live restart keeps beating, so readers never take it for orphaned."""
    beats = []
    monkeypatch.setattr(staged.staged_results, "heartbeat", lambda app, job: beats.append(job))
    real = staged._Heartbeat
    monkeypatch.setattr(staged, "_Heartbeat", lambda app, job: real(app, job, every=0.01))

    class SlowCore:
        @staticmethod
        def rebuild_narratives(inputs):
            time.sleep(0.2)
            return {"overview": "Woven overview."}
    monkeypatch.setattr(staged.importlib, "import_module", lambda name: SlowCore)
    assert staged.restart_if_orphaned("lendsight", "job-9", dict(ORPHAN, narrative_restarts=1),
                                      start=lambda work: work())
    # One beat before the claim, then the writer's own beats while it wrote.
    assert len(beats) >= 3
    assert restart["completed"] == [("lendsight", "job-9", {"overview": "Woven overview."})]


@pytest.mark.parametrize("app_name", ["lendsight", "branchsight", "bizsight"])
def test_report_data_restarts_an_orphaned_run(monkeypatch, app_name):
    import importlib
    bp = importlib.import_module(f"justdata.apps.{app_name}.blueprint")
    seen = []
    monkeypatch.setattr(bp, "get_analysis_result_by_job_id", lambda job_id: dict(PENDING, narratives_orphaned=True))
    monkeypatch.setattr(bp, "restart_if_orphaned", lambda app, job, result: seen.append((app, job)))
    body = _client().get(f"/{app_name}/report-data?job_id=x").get_json()
    assert seen == [(app_name, "x")] and body["narratives_pending"] is True


# ---- the narrative stream ---------------------------------------------------------

def _events(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def _stream(progress_values, clock=None):
    app = Flask(__name__)
    with patch("justdata.backend.jobs.find_progress", side_effect=progress_values), \
         patch("justdata.backend.jobs.time.sleep"), \
         patch("justdata.backend.jobs._clock", side_effect=clock or itertools.repeat(0.0)):
        with app.test_request_context():
            resp = narrative_stream_response("job-1")
            return "".join(c.decode() if isinstance(c, bytes) else c for c in resp.response)


def test_stream_waits_while_writing_then_says_done():
    writing = {"done": True, "narratives": "writing"}
    assert _events(_stream([writing, writing, {"done": True, "narratives": "done"}])) == [{"narratives": "done"}]


def test_stream_passes_on_a_failure():
    assert _events(_stream([{"done": True, "narratives": "failed"}])) == [{"narratives": "failed"}]


def test_stream_says_unknown_for_a_job_this_instance_did_not_run():
    assert _events(_stream([None])) == [{"narratives": "unknown"}]


def test_stream_ends_on_its_own_cap():
    writing = {"done": True, "narratives": "writing"}
    body = _stream(itertools.repeat(writing), clock=itertools.chain([0.0], itertools.repeat(10_000.0)))
    assert _events(body) == [{"narratives": "unknown"}]


def test_a_run_that_wrote_its_narratives_at_once_is_done():
    assert _events(_stream([{"done": True, "percent": 100}])) == [{"narratives": "done"}]


# ---- the routes -------------------------------------------------------------------

PENDING = {"report_data": {"summary": [], "by_bank": [], "hhi_by_year": []},
           "metadata": {"counties": ["Lowndes County, Alabama"], "years": [2024]},
           "ai_insights": {"key_findings": "Code."}, "narratives_pending": True, "narratives_orphaned": False}


def _client():
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_type"] = "staff"
        s["firebase_user"] = {"uid": "t", "email": "t@example.org", "email_verified": True}
    return c


@pytest.mark.parametrize("app_name", ["lendsight", "branchsight", "bizsight"])
def test_report_data_says_the_narratives_are_pending(monkeypatch, app_name):
    import importlib
    bp = importlib.import_module(f"justdata.apps.{app_name}.blueprint")
    monkeypatch.setattr(bp, "get_analysis_result_by_job_id", lambda job_id: dict(PENDING))
    body = _client().get(f"/{app_name}/report-data?job_id=x").get_json()
    assert body["success"] is True
    assert body["narratives_pending"] is True


@pytest.mark.parametrize("app_name", ["lendsight", "branchsight", "bizsight"])
def test_export_waits_for_the_narratives(monkeypatch, app_name):
    import importlib
    bp = importlib.import_module(f"justdata.apps.{app_name}.blueprint")
    monkeypatch.setattr(bp, "get_analysis_result_by_job_id", lambda job_id: dict(PENDING))
    resp = _client().get(f"/{app_name}/download?format=excel&job_id=x")
    assert resp.status_code == 409
    assert resp.get_json()["error"] == staged.NARRATIVES_PENDING_EXPORT


@pytest.mark.parametrize("app_name", ["lendsight", "branchsight", "bizsight"])
def test_progress_route_serves_the_narrative_stream(monkeypatch, app_name):
    with patch("justdata.backend.jobs.find_progress", return_value={"done": True, "narratives": "done"}):
        resp = _client().get(f"/{app_name}/progress/job-1?narratives=1")
        assert _events(resp.get_data(as_text=True)) == [{"narratives": "done"}]
