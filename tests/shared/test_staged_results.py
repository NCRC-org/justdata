"""Tables first, text after: two-step storage and what readers see
(shared/utils/staged_results.py, analysis_cache readers, narrative/deferred.py)."""

import json
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest


from justdata.shared.analysis.narrative import deferred as D
from justdata.shared.utils import analysis_cache as ac
from justdata.shared.utils import staged_results as sr

PARAMS = {"counties": "Lowndes County, Alabama", "years": "2020,2021,2022,2023,2024"}


class RecordingClient:
    """Keeps every statement and its parameters; answers SELECTs with `rows`."""

    def __init__(self, rows=None):
        self.calls = []
        self.rows = rows or []

    def query(self, sql, job_config=None):
        params = {p.name: p for p in getattr(job_config, "query_parameters", None) or []}
        self.calls.append((sql, params))
        rows = self.rows if sql.lstrip().upper().startswith("SELECT") else []
        return SimpleNamespace(result=lambda *a, **k: list(rows))

    def statements(self, word):
        return [i for i, (sql, _) in enumerate(self.calls) if word in sql]


def _stored_section_names(client):
    return [dict(s.struct_values)["section_name"]
            for sql, p in client.calls if "analysis_result_sections" in sql and "INSERT" in sql
            for s in p["sections"].values]


def _branch_result(ai):
    return {"success": True,
            "report_data": {"summary": [{"Variable": "Total Branches", "2024": 3}], "by_bank": [],
                            "hhi_by_year": [{"year": 2024, "hhi_value": 1800}]},
            "ai_insights": ai,
            "metadata": {"perf": [{"stage": "bq:branch_report", "ms": 900}], "perf_ref": "r1"}}


CODE_ONLY = {"key_findings": "Code's findings.", "section_sources": {}, "section_explanations": {},
             "table_narratives": {}}
FULL = {"key_findings": "Code's findings.", "overview": "Intro.\n\nWoven overview.", "overview_source": "woven",
        "overview_intro": "Intro.", "overview_woven": "Woven overview.",
        "section_sources": {"table1": "woven", "table2": "template", "hhi_trends_discussion": "woven"},
        "section_explanations": {}, "table_narratives": {"table1": "Woven table 1.", "table2": "Code table 2."},
        "hhi_trends_discussion": "Woven HHI."}


# ---- what the page shows while the model writes --------------------------------------

def test_pending_view_keeps_code_only_text_and_leaves_out_what_the_model_writes():
    code = dict(FULL, overview_source="template", overview_woven="",
                section_sources={"table1": "template", "table2": "template", "hhi_trends_discussion": "template"})
    view = D.pending_view(code)
    assert view["key_findings"] == "Code's findings."
    assert view["table_narratives"] == {}
    assert view["section_sources"] == {}
    for gone in ("overview", "overview_intro", "overview_woven", "overview_source", "hhi_trends_discussion"):
        assert gone not in view


def test_narratives_written_at_once_without_a_model_or_when_not_deferred():
    calls = []

    def build(analyzer):
        calls.append(analyzer)
        return {"overview": "x", "section_sources": {}}
    assert D.narratives_now_or_later(build, None, "narrative:all", defer=True) == ({"overview": "x", "section_sources": {}}, None)
    assert D.narratives_now_or_later(build, "model", "narrative:all", defer=False)[1] is None
    assert calls == [None, "model"]


def test_deferred_narratives_return_the_pending_view_then_the_full_text():
    def build(analyzer):
        return FULL if analyzer else dict(FULL, section_sources={k: "template" for k in FULL["section_sources"]})
    now, later = D.narratives_now_or_later(build, "model", "narrative:all", defer=True)
    assert "overview" not in now and now["key_findings"] == "Code's findings."
    result = D.attach_deferred(_branch_result(now), later)
    taken = D.take_deferred(result)
    assert taken is later and D.LATER_KEY not in result
    full = D.finish_result(result, taken)
    assert full["ai_insights"] == FULL
    assert result["ai_insights"] is now          # the stored tables-only result is unchanged


def test_a_failure_while_writing_keeps_codes_own_text():
    code = {"overview": "Code overview.", "section_sources": {"table1": "template"}}

    def build(analyzer):
        if analyzer:
            raise RuntimeError("API down")
        return code
    _, later = D.narratives_now_or_later(build, "model", "narrative:all", defer=True)
    assert later.finish() == code


# ---- storage --------------------------------------------------------------------------

def test_tables_are_stored_without_a_cache_entry(monkeypatch):
    client = RecordingClient()
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    sr.store_partial_result("branchsight", PARAMS, "job-1", _branch_result(CODE_ONLY), metadata={},
                            narrative_inputs={"report_data": {"summary": []}, "counties": ["x"], "years": [2024]})
    assert not client.statements("analysis_cache`"), "a tables-only run must never be a cache hit"
    results = [p for sql, p in client.calls if "INSERT INTO" in sql and "analysis_results`" in sql]
    assert len(results) == 1 and results[0]["status"].value == ac.STATUS_TABLES_READY
    # Sections before the row that makes them visible.
    assert client.statements("analysis_result_sections")[0] < client.statements("analysis_results`")[0]
    assert "key_findings" in _stored_section_names(client)
    job = next(dict(st.struct_values) for sql, p in client.calls if "analysis_result_sections" in sql
               for st in p["sections"].values if dict(st.struct_values)["section_type"] == ac.NARRATIVE_JOB_SECTION)
    stored = json.loads(job["section_data"])
    assert stored["inputs"]["counties"] == ["x"] and stored["params"] == PARAMS and stored["app"] == "branchsight"


def test_completion_adds_the_narratives_marks_the_row_done_then_writes_the_cache_entry(monkeypatch):
    client = RecordingClient()
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    partial = _branch_result(CODE_ONLY)
    full = dict(partial, ai_insights=FULL)
    sr.complete_partial_result("branchsight", PARAMS, "job-1", partial, full, metadata={"duration_seconds": 30.0})
    names = _stored_section_names(client)
    assert {"overview", "hhi_trends_discussion", "table_narrative_table1", "section_sources"} <= set(names)
    # Unchanged sections (tables, Key Findings) are not written again.
    assert "summary" not in names and "key_findings" not in names
    update = next(i for i, (sql, _) in enumerate(client.calls) if sql.lstrip().startswith("UPDATE"))
    _, up = client.calls[update]
    assert up["status"].value == ac.STATUS_COMPLETED
    # Completion (and so the cache entry) is reached from every pending status, never from 'completed'.
    assert set(up["from_statuses"].values) == {"tables_ready", "narratives_restarted", "narratives_restarted_2",
                                               "narratives_restarted_3"}
    cache_insert = next(i for i, (sql, _) in enumerate(client.calls)
                        if "INSERT INTO" in sql and "analysis_cache`" in sql)
    sections_insert = client.statements("analysis_result_sections")[0]
    assert sections_insert < update < cache_insert


def test_changed_sections_compares_content():
    a = [{"section_name": "x", "section_type": "t", "section_data": {"v": 1}, "section_metadata": {}}]
    b = [{"section_name": "x", "section_type": "t", "section_data": {"v": 2}, "section_metadata": {}},
         {"section_name": "y", "section_type": "t", "section_data": {}, "section_metadata": {}}]
    assert [s["section_name"] for s in sr.changed_sections(a, b)] == ["x", "y"]
    assert sr.changed_sections(b, b) == []


# ---- readers ---------------------------------------------------------------------------

T0 = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)


def _row(name, kind, data, created, status="completed", result_created=T0, order=0):
    return SimpleNamespace(result_summary=json.dumps({"app_name": "branchsight", "counties": ["Lowndes County, Alabama"]}),
                           sections_summary=None, status=status, result_created_at=result_created,
                           section_name=name, section_type=kind, section_category=None,
                           section_data=json.dumps(data), section_metadata="{}", display_order=order,
                           created_at=created)


def test_the_newest_row_of_a_section_wins():
    old = _row("metadata", "metadata", {"perf": "tables"}, T0)
    new = _row("metadata", "metadata", {"perf": "full"}, T0 + timedelta(seconds=40))
    other = _row("summary", "data_table", [], T0)
    assert ac.latest_sections([old, other, new]) == [other, new]
    assert ac.latest_sections([new, other, old]) == [new, other]


def test_narrative_state_is_pending_and_orphaned_only_without_a_heartbeat():
    row = SimpleNamespace(status=ac.STATUS_TABLES_READY, result_created_at=T0)
    soon = T0 + timedelta(seconds=30)
    assert ac.narrative_state([row], now=soon) == {"narratives_pending": True, "narratives_orphaned": False,
                                                   "narrative_restarts": 0}
    late = T0 + timedelta(seconds=ac.NARRATIVE_ORPHAN_SECONDS + 1)
    # Still pending (the page keeps waiting); the run is now orphaned.
    assert ac.narrative_state([row], now=late) == {"narratives_pending": True, "narratives_orphaned": True,
                                                   "narrative_restarts": 0}
    beat = _row(ac.NARRATIVE_HEARTBEAT_SECTION, ac.NARRATIVE_HEARTBEAT_SECTION, {}, late - timedelta(seconds=60),
                status="tables_ready")
    assert ac.narrative_state([beat], now=late)["narratives_orphaned"] is False   # a recent heartbeat
    done = SimpleNamespace(status=ac.STATUS_COMPLETED, result_created_at=T0)
    assert ac.narrative_state([done], now=late) == {"narratives_pending": False, "narratives_orphaned": False,
                                                    "narrative_restarts": 0}


def test_restart_statuses_encode_the_count():
    assert ac.MAX_NARRATIVE_RESTARTS == 3
    # Restart 1 keeps the value rows already in flight carry.
    assert [ac.restart_status(n) for n in range(4)] == [
        "tables_ready", "narratives_restarted", "narratives_restarted_2", "narratives_restarted_3"]
    assert ac.PENDING_STATUSES == ("tables_ready", "narratives_restarted", "narratives_restarted_2",
                                   "narratives_restarted_3")
    assert [ac.restart_count(s) for s in ac.PENDING_STATUSES] == [0, 1, 2, 3]
    assert ac.restart_count("completed") is None and ac.restart_count(None) is None


@pytest.mark.parametrize("restarts", [1, 2, 3])
def test_every_restart_status_is_pending_and_orphaned_only_without_a_heartbeat(restarts):
    status = ac.restart_status(restarts)
    late = T0 + timedelta(seconds=ac.NARRATIVE_ORPHAN_SECONDS + 1)
    stale = SimpleNamespace(status=status, result_created_at=T0)
    assert ac.narrative_state([stale], now=late) == {"narratives_pending": True, "narratives_orphaned": True,
                                                     "narrative_restarts": restarts}
    # A live restart heartbeats like the first writer, so it is never taken for orphaned.
    live = _row(ac.NARRATIVE_HEARTBEAT_SECTION, ac.NARRATIVE_HEARTBEAT_SECTION, {}, late - timedelta(seconds=60),
                status=status)
    assert ac.narrative_state([live], now=late) == {"narratives_pending": True, "narratives_orphaned": False,
                                                    "narrative_restarts": restarts}


def test_report_data_reader_serves_tables_ready_runs_as_pending(monkeypatch):
    now = datetime.now(timezone.utc)
    rows = [_row("summary", "data_table", [{"Variable": "Total Branches"}], T0, status="tables_ready", result_created=now),
            _row("key_findings", "ai_summary", {"text": "Code's findings."}, T0, status="tables_ready", result_created=now),
            _row(ac.NARRATIVE_HEARTBEAT_SECTION, ac.NARRATIVE_HEARTBEAT_SECTION, {}, now, status="tables_ready",
                 result_created=now)]
    client = RecordingClient(rows)
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    out = ac.get_analysis_result_by_job_id("job-1")
    assert out["narratives_pending"] is True and out["narratives_orphaned"] is False
    assert out["ai_insights"] == {"key_findings": "Code's findings."}
    sql = client.calls[0][0]
    for status in ("completed", "tables_ready", "narratives_restarted", "narratives_restarted_2",
                   "narratives_restarted_3"):
        assert f"'{status}'" in sql
    assert "section_type != 'narrative_job'" in sql     # the stored inputs are never read for the page


@pytest.mark.parametrize("restarts", [1, 2, 3])
def test_report_data_reader_serves_every_restart_status_as_pending(monkeypatch, restarts):
    status = ac.restart_status(restarts)
    now = datetime.now(timezone.utc)
    rows = [_row("summary", "data_table", [{"Variable": "Total Branches"}], T0, status=status, result_created=T0),
            _row("key_findings", "ai_summary", {"text": "Code's findings."}, T0, status=status, result_created=T0),
            _row(ac.NARRATIVE_HEARTBEAT_SECTION, ac.NARRATIVE_HEARTBEAT_SECTION, {}, now, status=status,
                 result_created=T0)]
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: RecordingClient(rows))
    out = ac.get_analysis_result_by_job_id("job-1")
    assert out["narratives_pending"] is True and out["narratives_orphaned"] is False
    assert out["narrative_restarts"] == restarts
    assert out["ai_insights"] == {"key_findings": "Code's findings."}


# ---- restarting a run whose writer went away ----------------------------------------------

class DmlClient(RecordingClient):
    def __init__(self, affected, rows=None):
        super().__init__(rows)
        self.affected = affected

    def query(self, sql, job_config=None):
        job = super().query(sql, job_config)
        job.num_dml_affected_rows = self.affected if sql.lstrip().startswith("UPDATE") else None
        return job


def test_only_the_caller_that_moves_the_row_wins_the_restart(monkeypatch):
    client = DmlClient(affected=1)
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    assert sr.claim_restart("lendsight", "job-1", 0) is True
    _, p = client.calls[-1]
    assert p["from_status"].value == ac.STATUS_TABLES_READY and p["to_status"].value == ac.STATUS_NARRATIVES_RESTARTED
    client.affected = 0          # a second instance finds the row already moved
    assert sr.claim_restart("lendsight", "job-1", 0) is False

    class Refusing(RecordingClient):
        def query(self, sql, job_config=None):
            raise RuntimeError("Could not serialize access to table due to concurrent update")
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: Refusing())
    assert sr.claim_restart("lendsight", "job-1", 0) is False


@pytest.mark.parametrize("restarts, before, after", [
    (1, "narratives_restarted", "narratives_restarted_2"),
    (2, "narratives_restarted_2", "narratives_restarted_3")])
def test_a_restarted_run_can_be_claimed_again(monkeypatch, restarts, before, after):
    client = DmlClient(affected=1)
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    assert sr.claim_restart("bizsight", "job-1", restarts) is True
    sql, p = client.calls[-1]
    # One conditional UPDATE that matches the exact status (and so the count) the caller read.
    assert sql.lstrip().startswith("UPDATE") and "status = @from_status" in sql
    assert p["from_status"].value == before and p["to_status"].value == after


def test_a_fourth_restart_is_refused_without_touching_the_row(monkeypatch):
    client = DmlClient(affected=1)
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    assert sr.claim_restart("branchsight", "job-1", ac.MAX_NARRATIVE_RESTARTS) is False
    assert sr.claim_restart("branchsight", "job-1", -1) is False
    assert client.calls == []


class RowStore:
    """One analysis_results row; a conditional UPDATE is applied atomically, as
    BigQuery serializes DML on a table (the loser changes no row or fails)."""

    def __init__(self, status):
        self.status = status
        self.lock = threading.Lock()

    def query(self, sql, job_config=None):
        p = {q.name: q.value for q in job_config.query_parameters}
        with self.lock:
            moved = int(self.status == p["from_status"])
            if moved:
                self.status = p["to_status"]
        return SimpleNamespace(result=lambda *a, **k: [], num_dml_affected_rows=moved)


def test_concurrent_claims_only_one_wins_at_each_level(monkeypatch):
    store = RowStore(ac.STATUS_TABLES_READY)
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: store)
    for level in range(ac.MAX_NARRATIVE_RESTARTS):
        # Every instance read the same status (count `level`) and claims at once.
        barrier = threading.Barrier(8)
        wins = []

        def claim():
            barrier.wait()
            wins.append(sr.claim_restart("lendsight", "job-1", level))
        threads = [threading.Thread(target=claim) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert wins.count(True) == 1, level
        assert store.status == ac.restart_status(level + 1)
        # A caller still holding an older count matches nothing.
        assert sr.claim_restart("lendsight", "job-1", level) is False
    assert store.status == "narratives_restarted_3"
    assert sr.claim_restart("lendsight", "job-1", 3) is False and store.status == "narratives_restarted_3"


def test_a_restarted_run_stores_its_narratives_then_completes_and_caches(monkeypatch):
    client = DmlClient(affected=1)
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    sr.complete_restarted("branchsight", "job-1", {"params": PARAMS, "user_type": "staff"}, FULL)
    names = _stored_section_names(client)
    assert {"overview", "hhi_trends_discussion", "table_narrative_table1"} <= set(names)
    assert "summary" not in names                       # tables are not written again
    update = next(i for i, (sql, _) in enumerate(client.calls) if sql.lstrip().startswith("UPDATE"))
    cache = next(i for i, (sql, _) in enumerate(client.calls) if "INSERT INTO" in sql and "analysis_cache`" in sql)
    assert client.statements("analysis_result_sections")[0] < update < cache


def test_a_second_finisher_writes_no_second_cache_entry(monkeypatch):
    client = DmlClient(affected=0)   # the other writer already completed the row
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    sr.complete_restarted("branchsight", "job-1", {"params": PARAMS}, FULL)
    assert not [sql for sql, _ in client.calls if "INSERT INTO" in sql and "analysis_cache`" in sql]


def test_stored_job_is_read_back(monkeypatch):
    stored = {"app": "lendsight", "params": PARAMS, "inputs": {"years": [2024]}}
    client = RecordingClient([SimpleNamespace(section_data=json.dumps(stored))])
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    assert sr.load_narrative_job("lendsight", "job-1") == stored
    assert "section_type = 'narrative_job'" in client.calls[0][0]


@pytest.mark.parametrize("app", ["lendsight", "bizsight", "branchsight"])
def test_narratives_from_stored_inputs_match_the_original_run(app, monkeypatch):
    """A restart writes the narratives from the inputs as they read back from
    BigQuery JSON; code's text from them is the same as from the live tables."""
    from tests.shared import test_narrative_apps as fx
    if app == "lendsight":
        from justdata.apps.lendsight import core
        from justdata.apps.lendsight.analysis import build_narratives
        live = build_narratives(fx.lendsight_report(), ["Hillsborough County, Florida"], fx.LS_YEARS, None)
        inputs = D.json_inputs({"report_data": fx.lendsight_report(), "counties": ["Hillsborough County, Florida"],
                                "years": fx.LS_YEARS})
        monkeypatch.setattr("justdata.apps.lendsight.analysis.LendSightAnalyzer", lambda: None)
    elif app == "bizsight":
        from justdata.apps.bizsight import core
        from justdata.apps.bizsight.ai_analysis import build_narratives
        live = build_narratives(fx.bizsight_result(), "Cook County, Illinois", "Illinois", fx.BS_YEARS, None)
        inputs = D.json_inputs({"input": fx.bizsight_result(), "county_name": "Cook County, Illinois",
                                "state_name": "Illinois", "years": fx.BS_YEARS})
        monkeypatch.setattr(core, "BizSightAnalyzer", lambda: None)
    else:
        from justdata.apps.branchsight import core
        from justdata.apps.branchsight.analysis import build_narratives
        live = build_narratives(fx.branchsight_report(), ["Lowndes County, Alabama"], fx.LS_YEARS, None)
        inputs = D.json_inputs({"report_data": fx.branchsight_report(), "counties": ["Lowndes County, Alabama"],
                                "years": fx.LS_YEARS})
        monkeypatch.setattr("justdata.apps.branchsight.analysis.BranchSightAnalyzer", lambda: None)
    inputs = json.loads(json.dumps(inputs))            # as BigQuery hands it back
    assert core.rebuild_narratives(inputs) == live


def test_report_data_reader_returns_the_narratives_once_complete(monkeypatch):
    later = T0 + timedelta(seconds=45)
    rows = [_row("summary", "data_table", [{"Variable": "Total Branches"}], T0),
            _row("key_findings", "ai_summary", {"text": "Code's findings."}, T0),
            _row("overview", "ai_narrative", {"text": "Woven overview."}, later),
            _row("metadata", "metadata", {"perf": "tables"}, T0),
            _row("metadata", "metadata", {"perf": "full"}, later)]
    client = RecordingClient(rows)
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    out = ac.get_analysis_result_by_job_id("job-1")
    assert out["narratives_pending"] is False
    assert out["ai_insights"]["overview"] == "Woven overview."
    assert out["metadata"]["perf"] == "full"


def test_a_cache_hit_is_only_a_completed_run_with_its_narratives(monkeypatch):
    later = T0 + timedelta(seconds=45)
    cache_row = SimpleNamespace(job_id="job-1", cache_key="k", access_count=0, status="completed")
    section_rows = [_row(n, "data_table", [], T0) for n in ("summary", "by_bank", "hhi_by_year")] + [
        _row("overview", "ai_narrative", {"text": "Woven overview."}, later)]

    class Client(RecordingClient):
        def query(self, sql, job_config=None):
            self.rows = [cache_row] if "analysis_cache`" in sql and "JOIN" in sql else section_rows
            return super().query(sql, job_config)
    client = Client()
    monkeypatch.setattr(ac, "get_bigquery_client", lambda *a, **k: client)
    hit = ac.get_cached_result("branchsight", PARAMS)
    assert hit["result_data"]["ai_insights"]["overview"] == "Woven overview."
    lookup = client.calls[0][0]
    assert "r.status = 'completed'" in lookup and "tables_ready" not in lookup
