"""The uptime monitor reads each app's health page without signing in."""
import pytest

from justdata.main.app import create_app

APPS = ["lendsight", "bizsight", "branchsight", "dataexplorer", "mergermeter", "branchmapper"]


@pytest.fixture
def anonymous():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


@pytest.mark.parametrize("name", APPS)
def test_health_page_answers_without_sign_in(anonymous, name):
    response = anonymous.get(f"/{name}/health")
    assert response.status_code == 200
    body = response.get_json()
    assert body is not None, "got a web page where the health reply was expected"
    assert body["status"] == "healthy"
    assert body["app"] == name


@pytest.mark.parametrize("name", APPS)
def test_app_pages_still_need_sign_in(anonymous, name):
    """A signed-out visitor to an app gets exactly what any unknown address gets."""
    app_page = anonymous.get(f"/{name}/")
    closed_page = anonymous.get("/not-a-real-page")
    assert app_page.status_code == closed_page.status_code
    assert app_page.data == closed_page.data


@pytest.mark.parametrize("path", ["/lendsight/healthy", "/mergermeter/health/extra", "/bizsight/health-check"])
def test_nothing_beside_a_health_page_is_opened(anonymous, path):
    closed_page = anonymous.get("/not-a-real-page")
    response = anonymous.get(path)
    assert response.status_code == closed_page.status_code
    assert response.data == closed_page.data


@pytest.mark.parametrize("path", ["/health"] + [f"/{name}/health" for name in APPS])
def test_health_checks_do_not_start_analytics(anonymous, monkeypatch, path):
    from justdata.shared.services import analytics_aggregator
    calls = []
    monkeypatch.setattr(analytics_aggregator, "check_and_trigger_aggregation", lambda *a, **k: calls.append(1))
    monkeypatch.setenv("JUSTDATA_ENV", "production")
    assert anonymous.get(path).status_code == 200
    assert calls == []
