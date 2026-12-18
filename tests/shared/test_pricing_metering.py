"""Cost metering gaps found while building the Pricing tab (2026-12-12).

1. BigQuery jobs started on worker threads carried no labels and never reached
   the run's meter (DataExplorer's lender report, the LMI text, census fetches).
2. The per-call AI log wrote every call more than once.
3. BranchMapper wrote no usage rows at all.
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from justdata.shared.utils import query_context as qc

TIB = 1024 ** 4


class FakeJob:
    def __init__(self, billed):
        self.total_bytes_billed = billed

    def done(self):
        return True


class FakeClient:
    def __init__(self, billed=TIB // 4):
        self.billed, self.labels = billed, []

    def query(self, sql, job_config=None, *a, **k):
        self.labels.append(dict(job_config.labels))
        return FakeJob(self.billed)


@pytest.fixture(autouse=True)
def clean():
    qc.run_costs._runs.clear()
    yield
    qc.run_costs._runs.clear()
    qc.set_query_context()


def run_with_context(job_id="job-x"):
    qc.set_query_context(app="dataexplorer", job_id=job_id)
    return qc.instrument_client(FakeClient())


def test_a_plain_worker_thread_loses_the_run_the_fix_keeps_it():
    client = run_with_context("job-a")
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(client.query, "select 1").result()                          # the old way
        pool.submit(qc.in_current_context(client.query), "select 2").result()   # the fix
    assert "app" not in client.labels[0] and "job" not in client.labels[0]
    assert client.labels[1]["app"] == "dataexplorer" and client.labels[1]["job"] == "job-a"
    cost = qc.take_run_cost("job-a")
    assert cost["queries"] == 1 and cost["bytes_billed"] == TIB // 4      # only the fixed one was metered


def test_one_wrapper_can_be_submitted_many_times():
    client = run_with_context("job-b")
    task = qc.in_current_context(client.query)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for f in [pool.submit(task, f"select {i}") for i in range(6)]:
            f.result()
    assert qc.take_run_cost("job-b")["queries"] == 6


def test_census_map_in_order_keeps_the_run(monkeypatch):
    from justdata.shared.utils import census_parallel
    client = run_with_context("job-c")
    census_parallel.map_in_order(lambda i: client.query(f"select {i}"), [1, 2, 3, 4],
                                 max_workers=3, min_start_gap=0)
    assert qc.take_run_cost("job-c")["queries"] == 4


def test_lmi_text_query_keeps_the_run(monkeypatch):
    from justdata.shared.reporting import lmi_definition
    client = run_with_context("job-d")
    monkeypatch.setattr(lmi_definition, "fetch_lmi_info",
                        lambda c, project, geoid5, year: c.query("select lmi"))
    job = lmi_definition.start_lmi_info(lambda: client, "justdata-ncrc", "24031", 2024)
    job.result(timeout=5)
    assert qc.take_run_cost("job-d")["queries"] == 1


def test_dataexplorer_lender_threads_keep_the_run(monkeypatch):
    """The lender report's peer and subject queries run on thread pools."""
    from justdata.apps.dataexplorer import lender_analysis_processor as lap
    client = run_with_context("job-e")

    def query(*args, **kwargs):
        client.query("select peers")
        return []

    monkeypatch.setattr(lap, "execute_hmda_query", query)
    monkeypatch.setattr(lap, "get_peer_lenders", query)
    monkeypatch.setattr(lap, "_query_peer_hmda", lambda *a, **k: client.query("select peer") and None)
    try:
        lap.process_lender_hmda("LEI123", [2024], ["24031"], enable_peer_comparison=True)
    except Exception:
        pass   # what the processor does with empty results is not under test
    cost = qc.take_run_cost("job-e")
    assert cost is not None and cost["queries"] >= 1
    assert all(l.get("app") == "dataexplorer" for l in client.labels)


def test_housing_prefetch_thread_keeps_the_run():
    from justdata.apps.dataexplorer.report_builder.housing_overlap import start_housing_prefetch
    client = run_with_context("job-f")
    prefetch = start_housing_prefetch(["24031"], fetch=lambda geoids: {"n": client.query("select 1") and 1})
    assert prefetch.result(5) == {"n": 1}
    assert qc.take_run_cost("job-f")["queries"] == 1


# ---------------------------------------------------------------- the per-call AI log

def test_concurrent_flushes_write_each_call_once(monkeypatch):
    from justdata.shared.analysis import ai_provider
    import google.cloud.bigquery as bq

    inserted, gate = [], threading.Barrier(2, timeout=5)

    class Client:
        def __init__(self, *a, **k):
            pass

        def get_table(self, t):
            return object()

        def insert_rows_json(self, table, rows):
            try:
                gate.wait()     # make two flushes overlap inside the insert
            except threading.BrokenBarrierError:
                pass
            inserted.extend(rows)
            return []

    monkeypatch.setattr(bq, "Client", Client)
    monkeypatch.setattr(ai_provider, "ai_disabled", lambda: False)
    monkeypatch.setattr(ai_provider, "_ai_usage_buffer", [])
    for i in range(10):
        with ai_provider._ai_usage_lock:
            ai_provider._ai_usage_buffer.append({"timestamp": f"t{i}", "model": "m"})
    threads = [threading.Thread(target=ai_provider._flush_ai_usage_to_bigquery) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert sorted(r["timestamp"] for r in inserted) == sorted(f"t{i}" for i in range(10))   # no duplicates
    assert ai_provider._ai_usage_buffer == []


def test_a_failed_insert_keeps_only_the_unwritten_rows(monkeypatch):
    from justdata.shared.analysis import ai_provider
    import google.cloud.bigquery as bq

    class Client:
        def __init__(self, *a, **k):
            pass

        def get_table(self, t):
            return object()

        def insert_rows_json(self, table, rows):
            return [{"index": 1, "errors": ["bad"]}]       # row 1 failed, row 0 was written

    monkeypatch.setattr(bq, "Client", Client)
    monkeypatch.setattr(ai_provider, "ai_disabled", lambda: False)
    monkeypatch.setattr(ai_provider, "_ai_usage_buffer", [{"timestamp": "a"}, {"timestamp": "b"}])
    ai_provider._flush_ai_usage_to_bigquery()
    assert [r["timestamp"] for r in ai_provider._ai_usage_buffer] == ["b"]


def test_a_raised_insert_puts_every_row_back(monkeypatch):
    from justdata.shared.analysis import ai_provider
    import google.cloud.bigquery as bq

    class Client:
        def __init__(self, *a, **k):
            raise RuntimeError("down")

    monkeypatch.setattr(bq, "Client", Client)
    monkeypatch.setattr(ai_provider, "ai_disabled", lambda: False)
    monkeypatch.setattr(ai_provider, "_ai_usage_buffer", [{"timestamp": "a"}, {"timestamp": "b"}])
    ai_provider._flush_ai_usage_to_bigquery()
    assert [r["timestamp"] for r in ai_provider._ai_usage_buffer] == ["a", "b"]


def test_log_ai_usage_credits_the_run_with_tokens_and_section(monkeypatch):
    from justdata.shared.analysis import ai_provider
    monkeypatch.setattr(ai_provider, "_flush_ai_usage_to_bigquery", lambda: None)
    monkeypatch.setattr(ai_provider, "_ai_usage_buffer", [])
    qc.set_query_context(app="LendSight", job_id="job-g")
    rec = ai_provider.log_ai_usage("claude", "claude-opus-5-5", 1000, 200, app_name=None, report_type="key_findings")
    ai_provider.log_ai_usage("claude", "claude-opus-5-5", 500, 100)
    cost = qc.take_run_cost("job-g")
    assert cost["ai_calls"] == 2 and cost["input_tokens"] == 1500 and cost["output_tokens"] == 300
    assert cost["ai"] == pytest.approx((1000 * 4 + 200 * 20 + 500 * 4 + 100 * 20) / 1e6)
    assert rec["app_name"] == "lendsight" and rec["report_type"] == "key_findings"


# ---------------------------------------------------------------- BranchMapper and request metering

def test_metered_request_logs_one_measured_row_and_labels_the_jobs(monkeypatch):
    from flask import Flask, jsonify, request
    from justdata.shared.utils import request_metering as rm

    rows, client = [], qc.instrument_client(FakeClient(billed=TIB // 2))
    app = Flask(__name__)

    @app.route("/branches")
    @rm.metered_request("branchmapper", lambda: {"counties": request.args["county"], "years": [2025]},
                        writer=lambda *a: rows.append(a), background=False)
    def branches():
        client.query("select branches")
        return jsonify({"success": True})

    @app.route("/broken")
    @rm.metered_request("branchmapper", lambda: {}, writer=lambda *a: rows.append(a), background=False)
    def broken():
        client.query("select 1")
        return jsonify({"success": False}), 500

    @app.route("/nothing")
    @rm.metered_request("branchmapper", lambda: {}, writer=lambda *a: rows.append(a), background=False)
    def nothing():
        return jsonify({"success": True})

    import justdata.backend.reports as reports
    monkeypatch.setattr(reports, "identify_caller", lambda: SimpleNamespace(
        user_type="staff", user_id="u", user_email="e", ip_address=None, user_agent=None))
    http = app.test_client()
    assert http.get("/branches?county=Wake County, NC").status_code == 200
    assert http.get("/broken").status_code == 500
    assert http.get("/nothing").status_code == 200

    assert len(rows) == 2                                   # the request with no query writes no row
    name, params, caller, job_id, started, costs, error = rows[0]
    assert name == "branchmapper" and params["counties"] == "Wake County, NC" and error is None
    assert costs["bigquery"] == pytest.approx(TIB // 2 / TIB * 6.25) and costs["queries"] == 1
    assert client.labels[0]["app"] == "branchmapper" and client.labels[0]["job"] == job_id
    assert rows[1][-1] == "HTTP 500"                        # a failed request is logged as a failed run
    assert qc.current_job() is None                         # the thread is clean for the next request


def test_branchmapper_routes_are_metered_and_labelled():
    from justdata.apps.branchmapper import blueprint
    for view in (blueprint.api_branches, blueprint.api_branches_by_bank):
        assert view.__wrapped__ is not None                 # wrapped by metered_request
    names = {f.__name__ for f in blueprint.branchmapper_bp.before_request_funcs[None]}
    assert "_label_bigquery_jobs" in names


def test_usage_row_carries_measured_detail():
    costs = {"bigquery": 0.1, "ai": 0.2, "total": 0.3, "bytes_billed": 5, "queries": 2,
             "ai_calls": 3, "input_tokens": 10, "output_tokens": 4}
    p = qc.measured_params({"a": 1}, costs)
    assert p["measured"] == {"bytes_billed": 5, "queries": 2, "unsettled_queries": 0, "ai_calls": 3,
                             "input_tokens": 10, "output_tokens": 4}
    assert qc.measured_params({"a": 1}, None) == {"a": 1}


def test_late_cost_is_one_update_of_the_runs_own_row(monkeypatch):
    from justdata.backend import reports
    from justdata.shared.utils import analysis_cache
    sent = []

    class Client:
        def query(self, sql, job_config=None):
            sent.append((sql, {p.name: p.value for p in job_config.query_parameters}))
            return SimpleNamespace(result=lambda: None)

    monkeypatch.setattr(analysis_cache, "get_bigquery_client", lambda *a, **k: Client())
    reports.record_late_cost("MergerMeter", "job-1", {"bigquery": 0.0, "ai": 0.07})
    reports.record_late_cost("mergermeter", "job-2", None)          # nothing to add: no query
    assert len(sent) == 1
    sql, params = sent[0]
    assert sql.lstrip().startswith("UPDATE") and "usage_log" in sql and "cache_hit = FALSE" in sql
    assert params == {"bq": 0.0, "ai": 0.07, "job_id": "job-1", "app": "mergermeter"}
