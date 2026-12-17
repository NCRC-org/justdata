"""Guided tours (js/tour.js, js/tours/*.js): who gets them, what ships, and that their targets exist."""
import hashlib
import re
from pathlib import Path

import pytest

from tests.core.test_support_chat import sign_in
from tests.core.test_support_contact import client, doors  # noqa: F401  (fixtures)

REPO = Path(__file__).resolve().parents[2]
STATIC = REPO / "justdata" / "shared" / "web" / "static"
TOURS = STATIC / "js" / "tours"
VENDOR = STATIC / "vendor" / "driver"

PAGES = {
    "home": ("/", "tours/home.js"),
    "lendsight": ("/lendsight/", "tours/lendsight.js"),
    "bizsight": ("/bizsight/", "tours/bizsight.js"),
    "branchsight": ("/branchsight/", "tours/branchsight.js"),
    "dataexplorer": ("/dataexplorer/", "tours/dataexplorer.js"),
}


def get(client, path):
    return client.get(path).get_data(as_text=True)


@pytest.mark.parametrize("name", list(PAGES))
def test_each_page_loads_its_tour_for_a_signed_in_user_on_testing(client, doors, name):
    path, script = PAGES[name]
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    sign_in(client, user_type="tester")
    html = get(client, path)
    assert "vendor/driver/driver.js.iife.js" in html and "vendor/driver/driver.css" in html
    assert "js/tour.js" in html and "css/tour.css" in html
    assert script in html
    assert "data-tour-start" in html                     # the Tour link in the header


def test_staff_get_the_same_tours(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    sign_in(client, user_type="admin")
    assert "tours/home.js" in get(client, "/")


@pytest.mark.parametrize("env_value", [None, "staging", "production"])
def test_no_tours_outside_the_testing_deploy(client, doors, env_value):
    if env_value:
        doors.patch.setenv("JUSTDATA_ENV", env_value)
    sign_in(client, user_type="admin")
    html = get(client, "/")
    for marker in ("tour.js", "tour.css", "driver.js.iife.js", "data-tour-start", "tours/home.js"):
        assert marker not in html


def test_signed_out_visitors_get_no_tours(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    html = get(client, "/")
    for marker in ("tour.js", "driver.js.iife.js", "data-tour-start"):
        assert marker not in html


def test_home_page_has_the_hooks_the_home_tour_points_at(client, doors):
    doors.patch.setenv("JUSTDATA_ENV", "testing")
    sign_in(client, user_type="tester")
    html = get(client, "/")
    for hook in ('data-tour="home-reports"', 'id="menuToggle"', 'id="userMenuToggle"', 'id="eaBadge"'):
        assert hook in html


@pytest.mark.parametrize("asset", ["js/tour.js", "css/tour.css", "vendor/driver/driver.js.iife.js", "vendor/driver/driver.css"]
                         + ["js/tours/%s.js" % n for n in ("home", "lendsight", "bizsight", "branchsight", "dataexplorer", "dataexplorer-report")])
def test_assets_are_served(client, doors, asset):
    assert client.get("/static/" + asset).status_code == 200


def test_vendored_library_is_the_pinned_version_unchanged():
    # driver.js 1.14.0, MIT (vendor/driver/README.md). A different file means someone edited or upgraded it.
    js = (VENDOR / "driver.js.iife.js").read_bytes()
    css = (VENDOR / "driver.css").read_bytes()
    assert (len(js), len(css)) == (47077, 7539)
    assert hashlib.sha256(js).hexdigest().startswith("9ef0eb2b57694145")
    assert hashlib.sha256(css).hexdigest().startswith("9b47907a54c76290")


def test_scripts_stay_under_the_ci_size_limit():
    for path in [STATIC / "js" / "tour.js", STATIC / "js" / "early-access.js", *TOURS.glob("*.js")]:
        assert len(path.read_text(encoding="utf-8").splitlines()) < 500, path.name


def _steps(path):
    text = path.read_text(encoding="utf-8")
    return re.findall(r"target:\s*'((?:[^'\\]|\\.)*)'", text), re.findall(r"title:\s*'((?:[^'\\]|\\.)*)'", text), text


@pytest.mark.parametrize("path", sorted(TOURS.glob("*.js")), ids=lambda p: p.name)
def test_tours_are_short_and_follow_the_house_style(path):
    targets, titles, text = _steps(path)
    tours = text.count("JustDataTour.register")
    assert tours >= 1 and targets
    assert len(targets) <= 6 * tours                     # five or six steps at most per tour
    for bad in ("—", "–"):
        assert bad not in text                           # no dashes in the wording
    for held_back in ("90 days", "free during", "what you pull"):
        assert held_back not in text.lower()
    assert all(t for t in titles)


# Every step's target must still exist in the templates or scripts that draw the page, so a redesign that
# renames an id or class fails here instead of silently skipping a tour step.
SOURCES = {
    "home": ["justdata/shared/web/templates/partials/home_apps.html", "justdata/shared/web/templates/partials/_header.html",
             "justdata/shared/web/templates/partials/_early_access.html"],
    "lendsight": ["justdata/apps/lendsight/templates", "justdata/shared/web/templates/app_page.html",
                  "justdata/shared/web/templates/partials", "justdata/shared/web/static/js"],
    "bizsight": ["justdata/apps/bizsight/templates", "justdata/shared/web/templates/app_page.html",
                 "justdata/shared/web/templates/partials", "justdata/shared/web/static/js"],
    "branchsight": ["justdata/apps/branchsight/templates", "justdata/shared/web/templates/app_page.html",
                    "justdata/shared/web/templates/partials", "justdata/shared/web/static/js"],
    "dataexplorer": ["justdata/apps/dataexplorer/templates", "justdata/shared/web/templates/app_page.html",
                     "justdata/shared/web/templates/partials", "justdata/shared/web/static/js"],
    "dataexplorer-report": ["justdata/apps/dataexplorer/templates"],
}


def _corpus(parts):
    out = []
    for part in parts:
        p = REPO / part
        files = [p] if p.is_file() else [f for f in p.rglob("*") if f.suffix in (".html", ".js")]
        out.extend(f.read_text(encoding="utf-8", errors="replace") for f in files)
    return "\n".join(out)


@pytest.mark.parametrize("name", list(SOURCES))
def test_every_tour_target_still_exists_in_the_page_source(name):
    targets, _, _ = _steps(TOURS / (name + ".js"))
    corpus = _corpus(SOURCES[name])
    for target in targets:
        for token in re.findall(r"(?:#|\.)[A-Za-z][\w-]*|\[data-tour=\"[\w-]+\"\]", target):
            if token.startswith("#"):
                assert re.search(r'id="%s"' % re.escape(token[1:]), corpus) or ("'%s'" % token[1:]) in corpus, (name, target)
            elif token.startswith("."):
                assert token[1:] in corpus, (name, target)
            else:
                assert token.strip("[]") in corpus, (name, target)
