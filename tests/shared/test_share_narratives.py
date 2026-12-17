"""Share links with the Sight apps' tables-first loading (PR #379): a share copies only a
finished report, the public data always says the narratives are done, the public progress
route is a stub, and no public route can start, restart or wait for narrative writing.
Also: a DataExplorer share across a REPORT_REVISIONS bump."""
import json
from unittest.mock import MagicMock

import pytest

from tests.shared.test_share_links import (  # noqa: F401  (env is a fixture)
    _client, _create, _lendsight_result, _store_de_report, env)

PENDING = "This report is still being written. Try sharing again when it finishes."


@pytest.fixture
def quiet_restart(monkeypatch):
    """The admin's report-data read may call the app's orphan restart; keep it from
    starting a thread in tests and record any call."""
    m = MagicMock(return_value=False)
    for app in ("lendsight", "bizsight", "branchsight"):
        monkeypatch.setattr(f"justdata.apps.{app}.blueprint.restart_if_orphaned", m)
    return m


@pytest.mark.parametrize("flag", ["narratives_pending", "narratives_orphaned"])
def test_share_refused_while_narratives_are_written(env, monkeypatch, quiet_restart, flag):
    from justdata.shared.sharing.store import get_share_store
    result = {**_lendsight_result(), flag: True, "narratives_pending": True}
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id", lambda j: result)
    resp = _create(_client(env["app"], "admin"), "lendsight", "ls-pending")
    assert resp.status_code == 409
    assert resp.get_json()["error"] == PENDING and resp.get_json()["narratives_pending"] is True
    assert get_share_store().find("lendsight:ls-pending") == []
    # Once the narratives are in, the same report shares normally.
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id", lambda j: _lendsight_result())
    assert _create(_client(env["app"], "admin"), "lendsight", "ls-pending").status_code == 200


def test_public_report_data_always_says_narratives_done(env, monkeypatch, quiet_restart):
    from justdata.shared.sharing import service
    from justdata.shared.sharing.store import get_share_store, pack
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id", lambda j: _lendsight_result())
    token = _create(_client(env["app"], "admin"), "lendsight", "ls-1").get_json()["token"]
    body = _client(env["app"]).get(f"/s/{token}/report-data").get_json()
    assert body["narratives_pending"] is False and body["narratives_orphaned"] is False
    # Even a copy that somehow held a pending flag is served as finished.
    rec = get_share_store().get(token)
    snap = {"report": {**body, "narratives_pending": True, "narratives_orphaned": True}}
    chunks, meta = pack(snap)
    get_share_store().put_snapshot(token, chunks, rec["expires_at"])
    get_share_store().update(token, {"snapshot": meta})
    service.clear_cache()
    body = _client(env["app"]).get(f"/s/{token}/report-data").get_json()
    assert body["narratives_pending"] is False and body["narratives_orphaned"] is False


def test_public_progress_stub_answers_done_at_once(env, monkeypatch):
    calls = MagicMock(side_effect=AssertionError("progress read"))
    for target in ("justdata.backend.jobs.find_progress", "justdata.backend.jobs.narrative_stream_response",
                   "justdata.apps.lendsight.blueprint.narrative_stream_response",
                   "justdata.apps.lendsight.blueprint.sse_response"):
        monkeypatch.setattr(target, calls)
    visitor = _client(env["app"])
    resp = visitor.get("/s/" + "a" * 32 + "/progress/anything?narratives=1")
    assert resp.status_code == 200 and resp.headers["Content-Type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in resp.get_data(as_text=True).splitlines() if line.startswith("data: ")]
    assert events == [{"narratives": "done"}]
    resp = visitor.get("/s/" + "a" * 32 + "/progress/anything")
    events = [json.loads(line[6:]) for line in resp.get_data(as_text=True).splitlines() if line.startswith("data: ")]
    assert events == [{"percent": 100, "step": "Analysis completed!", "done": True, "error": None}]
    assert not calls.called


def test_public_routes_never_restart_or_rebuild_narratives(env, monkeypatch, quiet_restart):
    monkeypatch.setattr("justdata.apps.branchsight.blueprint.get_analysis_result_by_job_id", lambda j: {
        "report_data": {"summary": [{"Variable": "Total Branches", "2023": 5, "2024": 6, "Net Change": 1}],
                        "raw_data": [{"geoid5": "28049"}]},
        "ai_insights": {}, "metadata": {"counties": ["Hinds County, Mississippi"], "app_name": "branchsight"}})
    monkeypatch.setattr("justdata.apps.branchsight.data_utils.tract_context", lambda g: {"groups": {}})
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id", lambda j: _lendsight_result())
    admin = _client(env["app"], "admin")
    tokens = [_create(admin, "lendsight", "ls-r").get_json()["token"],
              _create(admin, "branchsight", "br-r").get_json()["token"]]
    quiet_restart.reset_mock()

    guards = {}
    for name, target in (
            ("claim_restart", "justdata.shared.utils.staged_results.claim_restart"),
            ("restart_if_orphaned", "justdata.backend.staged.restart_if_orphaned"),
            ("rewrite", "justdata.backend.staged._rewrite"),
            ("ls_rebuild", "justdata.apps.lendsight.core.rebuild_narratives"),
            ("bs_rebuild", "justdata.apps.bizsight.core.rebuild_narratives"),
            ("br_rebuild", "justdata.apps.branchsight.core.rebuild_narratives"),
            ("ls_result", "justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id"),
            ("br_result", "justdata.apps.branchsight.blueprint.get_analysis_result_by_job_id"),
            ("cache_read", "justdata.shared.utils.analysis_cache.get_analysis_result_by_job_id")):
        guards[name] = MagicMock(side_effect=AssertionError(name))
        monkeypatch.setattr(target, guards[name], raising=False)

    visitor = _client(env["app"])
    for token in tokens:
        for path in ("", "/report-data", f"/report-data?job_id={token}", f"/progress/{token}?narratives=1",
                     f"/progress/{token}", "/preview.png", "/geography-context/28049"):
            assert visitor.get(f"/s/{token}{path}").status_code in (200, 302, 404), path
    used = [n for n, m in guards.items() if m.called] + (["app restart_if_orphaned"] if quiet_restart.called else [])
    assert not used, used


@pytest.mark.parametrize("app", ["lendsight", "bizsight", "branchsight"])
def test_visitors_cannot_reach_the_apps_own_progress_or_report_data(env, monkeypatch, app):
    calls = MagicMock(side_effect=AssertionError("reached"))
    monkeypatch.setattr(f"justdata.apps.{app}.blueprint.narrative_stream_response", calls)
    monkeypatch.setattr(f"justdata.apps.{app}.blueprint.restart_if_orphaned", calls)
    monkeypatch.setattr(f"justdata.apps.{app}.blueprint.get_analysis_result_by_job_id", calls)
    visitor = _client(env["app"])
    for path in (f"/{app}/progress/job1?narratives=1", f"/{app}/report-data?job_id=job1"):
        # The staff gate answers first: its restricted page (or a sign-in redirect), never the app.
        resp = visitor.get(path)
        assert not resp.headers.get("Content-Type", "").startswith(("text/event-stream", "application/json")) \
            or resp.status_code in (401, 403), (path, resp.status_code)
        assert b"data: " not in resp.data and b"report_data" not in resp.data
    assert not calls.called


# ---- DataExplorer across a REPORT_REVISIONS bump -------------------------------------

def test_dataexplorer_share_after_revision_bump(env, monkeypatch):
    """A share made from a report on the old revision shows the unavailable page (never the
    old figures) until the report is rebuilt; once rebuilt under the same job id it shows
    the rebuilt report, and the preview image drawn from the old figures is dropped for the
    logo, so the page and its card never mix old and new data."""
    from justdata.apps.dataexplorer.job_service import get_job_service, pack_result
    from justdata.shared.sharing import service
    from tests.shared.test_share_links import _lender_result
    job_id, expires = _store_de_report()
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    visitor = _client(env["app"])
    assert visitor.get(f"/s/{token}/preview.png").status_code == 200

    from justdata.shared.utils import analysis_cache
    current = analysis_cache.REPORT_REVISIONS["dataexplorer"]
    monkeypatch.setitem(analysis_cache.REPORT_REVISIONS, "dataexplorer", current + 1)   # the bump
    service.clear_cache()
    resp = visitor.get(f"/s/{token}")
    assert resp.status_code == 410 and "no longer available" in resp.get_data(as_text=True)
    assert get_job_service().store.get(job_id)["status"] == "done"                     # nothing rerun

    # The owner opens it; the job is rebuilt on the new revision with new figures.
    svc = get_job_service()
    rebuilt = _lender_result()
    rebuilt["report_data"]["section2"]["by_purpose"]["all"]["loans_by_race_ethnicity"][2]["2024_Subject"] = "35.0%"
    chunks, meta = pack_result(rebuilt)
    svc.store.put_result(job_id, "run2", chunks, expires)
    meta.update({"stored_at": svc.now(), "expires_at": expires, "token": "run2"})
    svc.store.update(job_id, {"result": meta, "report_version": current + 1, "run_token": "run2"})
    svc._forget(job_id)
    service.clear_cache()

    html = visitor.get(f"/s/{token}").get_data(as_text=True)
    assert "35.0%" in html                                                             # the rebuilt figures
    head = html.split("</head>")[0]
    assert "justdata-logo-black.png" in head and "preview.png" not in head
    assert visitor.get(f"/s/{token}/preview.png").status_code == 404
