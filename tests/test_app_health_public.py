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
