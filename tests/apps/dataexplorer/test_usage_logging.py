"""DataExplorer usage rows: what is written, and that deletion removes them."""
from types import SimpleNamespace

from justdata.apps.dataexplorer import usage


def test_write_logs_who_what_and_no_ip(monkeypatch):
    calls = []
    from justdata.shared.utils import analysis_cache
    monkeypatch.setattr(analysis_cache, "log_usage", lambda **kw: calls.append(kw))
    monkeypatch.setattr(usage, "_organization", lambda uid: "Fair Housing Council")
    caller = SimpleNamespace(user_type="staff", user_id="u1", user_email="a@fhc.org",
                             ip_address="1.2.3.4", user_agent="Chrome")
    usage._write("lender", {"lender": {"name": "X", "lei": "L1"}, "filters": {}}, caller, "job-1", 0.0, None)
    kw = calls[0]
    assert kw["app_name"] == "dataexplorer" and kw["user_id"] == "u1" and kw["user_email"] == "a@fhc.org"
    assert kw["ip_address"] is None and kw["user_agent"] is None
    assert kw["credentials_app"] == "" and kw["params"]["organization"] == "Fair Housing Council"
    assert kw["params"]["lender"]["lei"] == "L1" and kw["error_message"] is None


def test_a_logging_failure_never_raises(monkeypatch):
    from justdata.shared.utils import analysis_cache

    def boom(**kw):
        raise RuntimeError("no table")
    monkeypatch.setattr(analysis_cache, "log_usage", boom)
    monkeypatch.setattr(usage, "_organization", lambda uid: None)
    caller = SimpleNamespace(user_type="staff", user_id="u1", user_email="e", ip_address=None, user_agent=None)
    usage._write("area", {"geography": {"counties": ["55079"]}}, caller, "job-2", 0.0, None)


# --- Cost of each report (Jay, 2026-12-07) ---

def _caller():
    return SimpleNamespace(user_type="staff", user_id="u1", user_email="a@fhc.org", ip_address=None, user_agent=None)


def test_write_logs_the_runs_measured_cost(monkeypatch):
    calls = []
    from justdata.shared.utils import analysis_cache, query_context
    monkeypatch.setattr(analysis_cache, "log_usage", lambda **kw: calls.append(kw))
    monkeypatch.setattr(usage, "_organization", lambda uid: None)
    seen = []
    cost = {"bigquery": 0.25, "ai": 0.0, "total": 0.25, "bytes_billed": 40_000_000_000, "queries": 61}
    monkeypatch.setattr(query_context, "take_run_cost", lambda job_id: seen.append(job_id) or cost)
    usage._write("lender", {"lender": {"name": "X", "lei": "L1"}, "filters": {}}, _caller(), "job-9", 0.0, None)
    kw = calls[0]
    assert seen == ["job-9"]
    assert kw["costs"] == cost
    assert kw["params"]["measured"] == {"bytes_billed": 40_000_000_000, "queries": 61}


def test_a_run_with_no_metered_queries_is_logged_as_not_measured(monkeypatch):
    calls = []
    from justdata.shared.utils import analysis_cache, query_context
    monkeypatch.setattr(analysis_cache, "log_usage", lambda **kw: calls.append(kw))
    monkeypatch.setattr(usage, "_organization", lambda uid: None)
    monkeypatch.setattr(query_context, "take_run_cost", lambda job_id: None)
    usage._write("area", {"geography": {"counties": ["55079"]}}, _caller(), "job-10", 0.0, "failed")
    assert "measured" not in calls[0]["params"] and calls[0]["costs"] is None
    assert calls[0]["error_message"] == "failed"   # a failed run is still logged


def test_each_worker_thread_labels_its_queries_with_the_job(monkeypatch):
    """The area and lender jobs set the query context first, or their queries are not metered."""
    import inspect
    from justdata.apps.dataexplorer import blueprint
    source = inspect.getsource(blueprint)
    assert source.count("set_query_context(app='dataexplorer', job_id=job_id)") == 2
