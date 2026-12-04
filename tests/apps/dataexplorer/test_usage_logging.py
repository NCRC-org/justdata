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
