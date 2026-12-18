"""Per-run cost metering (shared/utils/query_context.py).

Reports used to log a flat $2.30 for every build. They now log what the run
measurably cost: BigQuery bytes billed at the on-demand price plus AI spend.
No BigQuery is needed; jobs are stand-ins with the one attribute that matters.
"""
import contextvars
import threading

import pytest

from justdata.shared.utils import query_context as qc

TIB = 1024 ** 4


class FakeJob:
    def __init__(self, billed, done=True):
        self.total_bytes_billed = billed
        self._done = done

    def done(self):
        return self._done

    def reload(self):
        self._done = True
        self.total_bytes_billed = self.total_bytes_billed or 0


class FakeClient:
    def __init__(self, billed):
        self.billed = billed
        self.configs = []

    def query(self, sql, job_config=None, *a, **k):
        self.configs.append(job_config)
        return FakeJob(self.billed)


@pytest.fixture(autouse=True)
def clean_meter():
    qc.run_costs._runs.clear()
    yield
    qc.run_costs._runs.clear()
    qc.set_query_context()


def test_bigquery_cost_is_bytes_billed_at_on_demand_price():
    qc.set_query_context(app="lendsight", job_id="job-1")
    client = qc.instrument_client(FakeClient(billed=TIB // 2))
    client.query("select 1")
    client.query("select 2")
    cost = qc.take_run_cost("job-1")
    assert cost["bytes_billed"] == TIB
    assert cost["bigquery"] == pytest.approx(6.25)
    assert cost["ai"] == 0 and cost["total"] == pytest.approx(6.25)


def test_a_county_report_scale_run_costs_cents_not_dollars():
    qc.set_query_context(app="lendsight", job_id="job-2")
    client = qc.instrument_client(FakeClient(billed=3 * 1024 ** 3))   # 3 GiB
    client.query("select 1")
    assert qc.take_run_cost("job-2")["bigquery"] == pytest.approx(3 / 1024 * 6.25, abs=1e-5)
    assert qc.take_run_cost("job-2") is None   # taken once


def test_a_query_served_from_bigquerys_cache_bills_nothing():
    qc.set_query_context(app="bizsight", job_id="job-3")
    qc.instrument_client(FakeClient(billed=0)).query("select 1")
    assert qc.take_run_cost("job-3")["bigquery"] == 0


def test_ai_cost_joins_the_run_in_this_thread():
    qc.set_query_context(app="lendsight", job_id="job-4")
    qc.add_ai_cost(0.04)
    qc.add_ai_cost(0.02)
    cost = qc.take_run_cost("job-4")
    assert cost["ai"] == pytest.approx(0.06) and cost["total"] == pytest.approx(0.06)


def test_ai_cost_from_a_copied_context_thread_joins_the_run():
    qc.set_query_context(app="bizsight", job_id="job-5")
    t = threading.Thread(target=contextvars.copy_context().run, args=(qc.add_ai_cost, 0.1))
    t.start()
    t.join()
    assert qc.take_run_cost("job-5")["ai"] == pytest.approx(0.1)


def test_work_outside_an_analysis_is_not_metered():
    qc.set_query_context()
    qc.instrument_client(FakeClient(billed=TIB)).query("select 1")
    qc.add_ai_cost(1.0)
    assert qc.take_run_cost(None) is None
    assert qc.run_costs._runs == {}


def test_runs_do_not_share_costs():
    qc.set_query_context(app="lendsight", job_id="a")
    qc.instrument_client(FakeClient(billed=TIB)).query("select 1")
    qc.set_query_context(app="lendsight", job_id="b")
    qc.add_ai_cost(0.5)
    assert qc.take_run_cost("a")["ai"] == 0
    assert qc.take_run_cost("b")["bigquery"] == 0


def test_a_job_that_cannot_be_read_does_not_break_logging():
    class Broken:
        @property
        def total_bytes_billed(self):
            raise RuntimeError("boom")

    qc.run_costs.add_bq_job("job-6", Broken())
    qc.run_costs.add_bq_job("job-6", FakeJob(TIB))
    assert qc.take_run_cost("job-6")["bytes_billed"] == TIB


def test_stale_entries_are_dropped(monkeypatch):
    qc.run_costs.add_ai_cost("old", 1.0)
    qc.run_costs._runs["old"]["started"] -= qc._ENTRY_TTL_SECONDS + 1
    qc.run_costs.add_ai_cost("new", 1.0)
    assert "old" not in qc.run_costs._runs


def test_record_completion_logs_the_measured_cost(monkeypatch):
    from justdata.backend import reports

    logged = {}
    monkeypatch.setattr(reports, "log_usage", lambda **kw: logged.update(kw))
    caller = reports.Caller(user_type="tester", user_id="u", user_email="e", ip_address=None, user_agent=None)         if hasattr(reports, "Caller") else None
    if caller is None:
        pytest.skip("Caller not importable here")
    qc.set_query_context(app="lendsight", job_id="job-7")
    qc.instrument_client(FakeClient(billed=TIB)).query("select 1")
    qc.add_ai_cost(0.05)
    reports.record_completion("lendsight", {"a": 1}, caller, "job-7", 0.0)
    assert logged["costs"]["bigquery"] == pytest.approx(6.25)
    assert logged["costs"]["ai"] == pytest.approx(0.05)
    # An explicit costs argument still wins and leaves the meter alone.
    qc.add_ai_cost(0.05)
    reports.record_completion("lendsight", {"a": 1}, caller, "job-7", 0.0, costs={"bigquery": 9.0})
    assert logged["costs"] == {"bigquery": 9.0}


def test_run_cost_counts_the_queries_it_sent():
    qc.set_query_context(app="dataexplorer", job_id="job-q")
    client = qc.instrument_client(FakeClient(billed=1))
    for sql in ("select 1", "select 2", "select 3"):
        client.query(sql)
    assert qc.take_run_cost("job-q")["queries"] == 3


# ---- failed or cut-short runs, and worker pools (cost audit) -----------------

class SlowJob:
    """A query still running when the run is logged; it finishes when result() is called."""
    def __init__(self, billed):
        self._billed = billed
        self.total_bytes_billed = None
        self._done = False

    def done(self):
        return self._done

    def result(self, timeout=None):
        self._done = True
        self.total_bytes_billed = self._billed

    def reload(self):
        pass


class StuckJob(SlowJob):
    def result(self, timeout=None):
        raise TimeoutError("still running")


def test_a_run_logged_while_queries_are_still_running_waits_for_their_bytes():
    qc.run_costs.add_bq_job("job-slow", SlowJob(TIB))
    cost = qc.take_run_cost("job-slow")
    assert cost["bytes_billed"] == TIB
    assert cost["unsettled_queries"] == 0


def test_a_query_that_never_finishes_is_counted_as_unsettled_not_hidden():
    qc.run_costs.add_bq_job("job-stuck", StuckJob(TIB))
    qc.run_costs.add_bq_job("job-stuck", FakeJob(TIB // 2))
    cost = qc.take_run_cost("job-stuck")
    assert cost["bytes_billed"] == TIB // 2
    assert cost["queries"] == 2 and cost["unsettled_queries"] == 1


def test_unsettled_queries_reach_the_usage_row():
    row = qc.measured_params({}, {"bytes_billed": 1, "queries": 2, "unsettled_queries": 1,
                                  "ai_calls": 0, "input_tokens": 0, "output_tokens": 0})
    assert row["measured"]["unsettled_queries"] == 1


def test_peer_group_pool_keeps_the_runs_labels_and_meter():
    """DataExplorer's peer queries run in a pool; their jobs must carry the run's labels."""
    from justdata.apps.dataexplorer.lender_analysis import peers_by_purpose as pbp
    qc.set_query_context(app="dataexplorer", job_id="job-pool")
    client = qc.instrument_client(FakeClient(billed=TIB // 4))

    def run_group(group):
        client.query("select 1")
        return [{"group": group}]

    rows = pbp.fetch_peer_rows([{"n": 1}, {"n": 2}, {"n": 3}], run_group)
    assert len(rows) == 3
    assert all(c.labels["app"] == "dataexplorer" and c.labels["job"] == "job-pool" for c in client.configs)
    cost = qc.take_run_cost("job-pool")
    assert cost["queries"] == 3 and cost["bytes_billed"] == 3 * (TIB // 4)


def test_the_settle_wait_is_bounded_in_total_not_per_job(monkeypatch):
    """Many unfinished jobs must not each get their own wait once the budget is spent."""
    monkeypatch.setattr(qc, "SETTLE_SECONDS", 0)
    waited = []

    class Never(StuckJob):
        def result(self, timeout=None):
            waited.append(timeout)
            raise TimeoutError

    for _ in range(5):
        qc.run_costs.add_bq_job("job-many", Never(TIB))
    cost = qc.take_run_cost("job-many")
    assert waited == [] and cost["unsettled_queries"] == 5


def test_work_still_running_when_the_run_is_logged_is_marked_unsettled():
    """A failing report whose worker has not finished says so on the row instead of looking complete."""
    qc.set_query_context(app="dataexplorer", job_id="job-worker")
    qc.run_costs.add_bq_job("job-worker", FakeJob(TIB // 2))
    qc.mark_unsettled_work()
    cost = qc.take_run_cost("job-worker")
    assert cost["bytes_billed"] == TIB // 2 and cost["unsettled_queries"] == 1
