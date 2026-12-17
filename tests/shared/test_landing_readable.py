"""Homepage text for search engines and AI assistants (2026-12-17).

People and machines read the same visible text: the statement, the tool
sentences and the JSON-LD all come from main/landing_content.py."""

import html as html_lib
import json
import re

import pytest

from justdata.main.access_request import config as access_config
from justdata.main import landing_content as lc


@pytest.fixture
def platform_app():
    from justdata.main.app import create_app
    app = create_app()
    app.config["TESTING"] = True
    return app


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("ACCESS_REQUEST_ENABLED", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("JUSTDATA_ENV", "testing")


def _signed_out(app):
    resp = app.test_client().get("/")
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _ld(html):
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert m, "no JSON-LD block"
    assert html.count('application/ld+json') == 1
    return json.loads(m.group(1))


def test_access_statement_uses_only_approved_facts():
    assert lc.ACCESS_STATEMENT == (
        "JustData is available to NCRC members and select partners. "
        "Access is also available on request to journalists, regulators and financial industry professionals. "
        "Creating reports requires an account.")


def test_signed_out_html_has_statement_and_tool_sentences(platform_app):
    html = html_lib.unescape(_signed_out(platform_app))
    assert lc.ACCESS_STATEMENT in html
    tools = lc.public_tools()
    assert [t["key"] for t in tools] == ["lendsight", "bizsight", "branchsight", "dataexplorer"]
    for tool in tools:
        assert tool["sentence"] in html
        assert tool["question"] in html
    assert lc.data_sentence() in html
    # The example questions show once, on the tool cards above; the about section no longer repeats them.
    # The JSON-LD may keep them, so look at the page without its script block.
    visible = re.sub(r'<script type="application/ld\+json">.*?</script>', "", html, flags=re.S)
    assert "Example question" not in visible
    for tool in tools:
        assert visible.count(tool["question"]) == 1


def test_tool_sentences_follow_style():
    for tool in lc.public_tools():
        text = tool["sentence"]
        assert "\u2014" not in text and "small-business" not in text


def test_people_who_can_open_the_tools_do_not_get_the_section_twice(platform_app, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "production")
    client = platform_app.test_client()
    with client.session_transaction() as s:
        s["firebase_user"] = {"uid": "u1", "email": "staff@ncrc.org", "email_verified": True}
        s["user_type"] = "staff"
    html = client.get("/").get_data(as_text=True)
    assert 'id="apps"' in html and 'id="about"' not in html


def test_disabled_state_has_no_request_link_or_address(platform_app):
    html = _signed_out(platform_app)
    assert "/request-access" not in html
    assert "Request access at" not in html
    assert "significantLink" not in html
    assert "Create an account" in html  # today's call to action stays


def test_enabled_state_shows_link_and_full_address(platform_app, access_flow_on):
    html = _signed_out(platform_app)
    assert 'href="https://justdata.org/request-access"' not in html   # links stay on this site (testing, staging)
    assert ">Request access<" in html
    assert f'class="home-access-url">{access_config.confirm_base_url()}/request-access<' in html   # this site's own form
    assert _ld(html)["@graph"][2]["significantLink"] == "https://justdata.org/request-access"
    assert "Create an account" not in html  # request access comes first; the owner's decision, 2026-12-17


def test_staging_names_its_own_form_not_the_one_on_justdata_org(platform_app, access_flow_on, monkeypatch):
    monkeypatch.setenv("JUSTDATA_ENV", "staging")
    monkeypatch.setenv("EARLY_ACCESS_SITE", "true")
    monkeypatch.setenv("ACCESS_REQUEST_BASE_URL", "https://staging.example")
    html = _signed_out(platform_app)
    assert 'class="home-access-url">https://staging.example/request-access<' in html
    assert "Request access at <span class=\"home-access-url\">https://justdata.org" not in html


def test_public_base_url_is_used(platform_app, monkeypatch, access_flow_on):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test/")
    html = _signed_out(platform_app)
    assert 'rel="canonical" href="https://example.test/"' in html
    assert "https://example.test/request-access" in html


def test_title_description_canonical_and_open_graph(platform_app):
    html = _signed_out(platform_app)
    assert f"<title>{lc.PAGE_TITLE}</title>" in html
    assert "NCRC Data Analysis Platform" not in html
    assert html.count('name="description"') == 1
    assert f'name="description" content="{lc.META_DESCRIPTION}"' in html
    assert '<link rel="canonical" href="https://justdata.org/">' in html
    assert f'property="og:title" content="{lc.PAGE_TITLE}"' in html
    assert f'property="og:description" content="{lc.META_DESCRIPTION}"' in html
    assert 'property="og:url" content="https://justdata.org/"' in html


def test_other_pages_keep_their_titles(platform_app):
    resp = platform_app.test_client().get("/apps")
    assert lc.PAGE_TITLE not in resp.get_data(as_text=True)


def test_json_ld_parses_and_matches_content_file(platform_app):
    data = _ld(_signed_out(platform_app))
    graph = data["@graph"]
    assert data["@context"] == "https://schema.org"
    org, site, page = graph[:3]
    assert org["name"] == "National Community Reinvestment Coalition" and org["alternateName"] == "NCRC"
    assert site["publisher"] == org and site["url"] == "https://justdata.org/"
    assert page["description"] == lc.META_DESCRIPTION
    apps = [n for n in graph if n["@type"] == "SoftwareApplication"]
    assert [a["name"] for a in apps] == [t["name"] for t in lc.public_tools()]
    for app_node, tool in zip(apps, lc.public_tools()):
        assert tool["sentence"] in app_node["description"]
        assert app_node["url"] == "https://justdata.org" + tool["url"]
    assert "request-access" not in json.dumps(data)


def test_json_ld_is_safe_inside_a_script_tag():
    out = lc.json_ld("https://justdata.org</script><b>&", "")
    assert "</script" not in out and "<" not in out and ">" not in out and "&" not in out
    assert json.loads(out)["@graph"][1]["url"] == "https://justdata.org</script><b>&/"


def test_no_hidden_text(platform_app):
    html = _signed_out(platform_app)
    for section in ("about", "access"):
        start = html.index(f'id="{section}"')
        text = html[start:html.index("</section>", start)]
        assert "display:none" not in text.replace(" ", "") and "hidden" not in text


def test_who_can_use_it_is_high_and_what_it_shows_is_near_the_bottom(platform_app):
    html = _signed_out(platform_app)
    assert html.index('id="apps"') < html.index('id="access"') < html.index('id="cited"') < html.index('id="about"')
