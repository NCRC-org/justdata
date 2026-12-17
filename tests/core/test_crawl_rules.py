"""robots.txt, sitemap.xml, X-Robots-Tag and the 401 for signed-out visitors."""
import pytest

from tests.core.test_support_chat import sign_in
from tests.core.test_support_contact import client, doors  # noqa: F401  (fixtures)

ENVS = [None, "staging", "testing", "production"]
NOINDEX = "noindex, nofollow"


def set_env(doors, env, request_flow=False):
    doors.patch.delenv("JUSTDATA_ENV", raising=False)
    if env:
        doors.patch.setenv("JUSTDATA_ENV", env)
    if not request_flow:   # request_flow=True tests take the access_flow_on fixture (tests/conftest.py)
        doors.patch.delenv("ACCESS_REQUEST_ENABLED", raising=False)
    doors.patch.delenv("PUBLIC_BASE_URL", raising=False)


# ---------------------------------------------------------------- robots.txt

@pytest.mark.parametrize("env", [None, "staging", "testing"])
def test_robots_blocks_everything_outside_production(client, doors, env, access_flow_on):
    set_env(doors, env, request_flow=True)
    r = client.get("/robots.txt")
    assert r.status_code == 200 and r.mimetype == "text/plain"
    preview, everyone = r.get_data(as_text=True).split("\n\n")
    assert everyone == "User-agent: *\nDisallow: /\n"
    # Link preview bots may draw a card for a shared report and read nothing else.
    assert [ln for ln in preview.splitlines() if not ln.startswith("User-agent")] == [
        "Allow: /s/", "Allow: /static/img/", "Disallow: /"]
    assert "User-agent: LinkedInBot" in preview and "User-agent: Twitterbot" in preview


def test_only_preview_bots_may_read_share_links(client, doors):
    set_env(doors, "production")
    preview, everyone = client.get("/robots.txt").get_data(as_text=True).split("\n\n", 1)
    assert "Allow: /s/" in preview and "/s/" not in everyone


def test_robots_production_allows_only_home_and_assets(client, doors):
    set_env(doors, "production")
    r = client.get("/robots.txt")
    text = r.get_data(as_text=True)
    assert r.status_code == 200 and r.mimetype == "text/plain"
    lines = text.splitlines()
    assert lines.count("User-agent: *") == 1
    assert "Allow: /$" in lines and "Disallow: /" in lines
    for p in ("/static/css/", "/static/js/", "/static/img/", "/static/vendor/"):
        assert f"Allow: {p}" in lines
    assert not any("request-access" in line for line in lines)
    assert "Sitemap: https://justdata.org/sitemap.xml" in lines


def test_robots_production_adds_request_access_only_when_enabled(client, doors, access_flow_on):
    set_env(doors, "production", request_flow=True)
    lines = client.get("/robots.txt").get_data(as_text=True).splitlines()
    assert "Allow: /request-access$" in lines and "Disallow: /" in lines


def test_robots_uses_public_base_url(client, doors):
    set_env(doors, "production")
    doors.patch.setenv("PUBLIC_BASE_URL", "https://example.org/")
    assert "Sitemap: https://example.org/sitemap.xml" in client.get("/robots.txt").get_data(as_text=True)


# ---------------------------------------------------------------- sitemap.xml

@pytest.mark.parametrize("env", [None, "staging", "testing"])
def test_sitemap_is_404_outside_production(client, doors, env, access_flow_on):
    set_env(doors, env, request_flow=True)
    assert client.get("/sitemap.xml").status_code == 404


def test_sitemap_production_lists_home_only_by_default(client, doors):
    set_env(doors, "production")
    r = client.get("/sitemap.xml")
    body = r.get_data(as_text=True)
    assert r.status_code == 200 and "xml" in r.mimetype
    assert "<loc>https://justdata.org/</loc>" in body and "request-access" not in body


def test_sitemap_production_lists_request_access_when_enabled(client, doors, access_flow_on):
    set_env(doors, "production", request_flow=True)
    body = client.get("/sitemap.xml").get_data(as_text=True)
    assert "<loc>https://justdata.org/</loc>" in body
    assert "<loc>https://justdata.org/request-access</loc>" in body


# ---------------------------------------------------------------- X-Robots-Tag

@pytest.mark.parametrize("env", [None, "staging", "testing"])
@pytest.mark.parametrize("path", ["/", "/about", "/health", "/robots.txt", "/static/css/app.css", "/lendsight/"])
def test_noindex_on_every_response_outside_production(client, doors, env, path):
    set_env(doors, env)
    assert client.get(path).headers.get("X-Robots-Tag") == NOINDEX


def test_production_gated_pages_are_noindex(client, doors):
    set_env(doors, "production")
    for path in ("/about", "/lendsight/", "/apps", "/health", "/api/access-info"):
        assert client.get(path).headers.get("X-Robots-Tag") == NOINDEX, path
    sign_in(client, user_type="admin")
    assert client.get("/apps").headers.get("X-Robots-Tag") == NOINDEX


def test_production_home_is_indexable_when_it_renders(client, doors):
    """A 200 on / (a staff visitor today) carries no noindex."""
    set_env(doors, "production")
    sign_in(client, user_type="admin")
    r = client.get("/")
    assert r.status_code == 200 and "X-Robots-Tag" not in r.headers


def test_production_static_and_crawl_files_carry_no_noindex(client, doors):
    set_env(doors, "production")
    for path in ("/static/css/app.css", "/robots.txt", "/sitemap.xml"):
        r = client.get(path)
        assert r.status_code == 200 and "X-Robots-Tag" not in r.headers, path


def test_share_link_header_is_at_least_as_strict(client, doors):
    set_env(doors, "production")
    r = client.get("/s/not-a-real-token")
    assert r.status_code in (404, 410, 503)
    assert r.headers["X-Robots-Tag"].startswith("noindex")   # the share route's own header is kept


# ---------------------------------------------------------------- 401 for signed-out

@pytest.mark.parametrize("env", [None, "staging", "production"])
def test_signed_out_gets_401_with_the_restricted_page(client, doors, env):
    set_env(doors, env)
    for path in ("/", "/about", "/lendsight/", "/apps"):
        r = client.get(path)
        assert r.status_code == 401, (env, path)
        assert 'alt="NCRC - National Community Reinvestment Coalition"' in r.get_data(as_text=True)


def test_signed_in_without_access_keeps_200(client, doors):
    set_env(doors, "production")
    sign_in(client, user_type="public_registered")
    r = client.get("/lendsight/")
    assert r.status_code == 200
    assert 'alt="NCRC - National Community Reinvestment Coalition"' in r.get_data(as_text=True)


def test_api_json_keeps_403(client, doors):
    set_env(doors, "production")
    assert client.get("/api/some-gated-endpoint").status_code == 403
    assert client.post("/lendsight/analyze", json={}).status_code == 403


@pytest.mark.parametrize("env", [None, "staging", "testing", "production"])
def test_open_paths_behave_as_before(client, doors, env):
    set_env(doors, env)
    assert client.get("/health").status_code == 200
    assert client.get("/verify-email").status_code == 200
    assert client.get("/static/css/app.css").status_code == 200
    assert client.get("/s/not-a-real-token").status_code != 401
    assert client.get("/support/slack/events").status_code != 401
    assert client.get("/robots.txt").status_code == 200


def test_testing_deploy_public_pages_stay_200_signed_out(client, doors):
    set_env(doors, "testing")
    for path in ("/", "/about", "/contact", "/access-refused", "/email-verified"):
        assert client.get(path).status_code == 200, path
    assert client.get("/lendsight/").status_code == 401


def test_sitemap_escapes_and_validates_base_url(client, doors, caplog):
    from justdata.main import crawl_rules
    doors.patch.setattr(crawl_rules, "_warned_base", False)
    doors.patch.setenv("JUSTDATA_ENV", "production")
    for bad in ("http://example.org", "https://example.org/app", "https://a.org/?x=1&y=2", "example.org", "", "https://a&b.org"):
        doors.patch.setenv("PUBLIC_BASE_URL", bad)
        body = client.get("/sitemap.xml").get_data(as_text=True)
        assert "<loc>https://justdata.org/</loc>" in body, bad
    assert sum("PUBLIC_BASE_URL" in r.getMessage() for r in caplog.records) == 1
    doors.patch.setenv("PUBLIC_BASE_URL", "https://example.org/")
    assert "<loc>https://example.org/</loc>" in client.get("/sitemap.xml").get_data(as_text=True)
    assert crawl_rules.escape("a&b") == "a&amp;b"
