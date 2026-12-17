"""Tests for the access request company matching. Invented names only; no network."""
import logging
import time

import pytest

from justdata.main.access_request import matching as m

ROWS = [
    {"id": "1", "name": "Community Development Corporation of Plainfield", "domain": "plainfieldcdc.example", "city": "Plainfield", "state": "ZZ"},
    {"id": "2", "name": "Community Development Corporation of Brookdale", "domain": "https://www.Brookdalecdc.example/about", "city": "Brookdale", "state": "ZZ"},
    {"id": "3", "name": "Northfield Neighborhood Housing Services, Inc.", "domain": "nhsnorthfield.example", "city": "Northfield", "state": "ZZ"},
    {"id": "4", "name": "Saint Aldric Federal Credit Union", "domain": "aldricfcu.example", "city": "Aldric", "state": "ZZ"},
    {"id": "5", "name": "Fairmont Housing Authority", "domain": "fairmontha.example", "city": "Fairmont", "state": "ZZ"},
    {"id": "6", "name": "Hollis & Reyes Legal Aid", "domain": "shared.example", "city": "Hollis", "state": "ZZ"},
    {"id": "7", "name": "Hollis and Reyes Legal Aid Society", "domain": "SHARED.example.", "city": "Hollis", "state": "ZZ"},
    {"id": "8", "name": "County Schools Network", "domain": "k12.fl.us", "city": "Fairmont", "state": "ZZ"},
    {"id": "9", "name": "Café Résumé Workforce Center", "domain": None, "city": "Plainfield", "state": "ZZ"},
    {"id": "10", "name": "Riverbend Bank, N.A.", "domain": "riverbend.example", "city": "Riverbend", "state": "ZZ"},
    {"id": "11", "name": "", "domain": "blank.example", "city": "", "state": ""},
]


@pytest.fixture(autouse=True)
def loaded(monkeypatch):
    m.reset_cache()
    monkeypatch.setattr(m, "_fetch_rows", lambda: list(ROWS))
    yield
    m.reset_cache()


def ids(companies):
    return [c.id for c in companies]


def test_clean_domain_variants():
    assert m.clean_domain("  HTTP://WWW.Example.ORG/path?x=1 ") == "example.org"
    assert m.clean_domain("www.example.org.") == "example.org"
    assert m.clean_domain("example.org:8080/a") == "example.org"
    assert m.clean_domain("nodots") is None
    assert m.clean_domain("") is None and m.clean_domain(None) is None


def test_public_suffixes():
    for d in ("com", "co.uk", "k12.fl.us", "state.md.us", "md.us", "github.io"):
        assert m.is_public_suffix(d), d
    assert not m.is_public_suffix("example.co.uk")
    assert not m.is_public_suffix("tampa.fl.us")


def test_personal_email():
    assert m.is_personal_email("a@Gmail.com")
    assert m.is_personal_email("a@yahoo.co.uk")
    assert not m.is_personal_email("a@plainfieldcdc.example")
    assert not m.is_personal_email("not an email")


def test_email_exact_www_and_subdomain():
    assert ids(m.suggest_by_email("pat@brookdalecdc.example")) == ["2"]
    assert ids(m.suggest_by_email("pat@WWW.plainfieldcdc.example")) == ["1"]
    assert ids(m.suggest_by_email("pat@mail.east.plainfieldcdc.example")) == ["1"]


def test_email_never_matches_personal_or_public_suffix():
    assert m.suggest_by_email("pat@gmail.com") == []
    assert m.suggest_by_email("pat@state.md.us") == []
    # the company holding k12.fl.us as its domain is a public suffix and is not indexed
    assert m.suggest_by_email("pat@k12.fl.us") == []
    assert m.suggest_by_email("pat@school.k12.fl.us") == []


def test_email_shared_domain_returns_all_in_stable_order():
    first = ids(m.suggest_by_email("x@shared.example"))
    assert first == ["6", "7"]
    assert ids(m.suggest_by_email("x@shared.example", limit=1)) == ["6"]
    assert ids(m.suggest_by_email("x@shared.example")) == first


def test_name_short_forms_both_directions():
    assert ids(m.suggest_by_name("CDC of Plainfield"))[0] == "1"
    assert ids(m.suggest_by_name("Community Development Corp of Brookdale"))[0] == "2"
    assert ids(m.suggest_by_name("NHS of Northfield"))[0] == "3"
    assert ids(m.suggest_by_name("St. Aldric FCU"))[0] == "4"
    assert ids(m.suggest_by_name("Fairmont HA"))[0] == "5"
    assert ids(m.suggest_by_name("Hollis & Reyes Legal Aid"))[0] in ("6", "7")


def test_name_ignores_case_punctuation_accents_the_and_endings():
    assert ids(m.suggest_by_name("THE RIVERBEND BANK NA"))[0] == "10"
    assert ids(m.suggest_by_name("cafe resume workforce center"))[0] == "9"
    assert ids(m.suggest_by_name("Northfield Neighborhood Housing Services"))[0] == "3"


def test_name_place_matters():
    found = ids(m.suggest_by_name("CDC of Plainfield"))
    assert "2" not in found[:1]
    assert m.suggest_by_name("CDC of Atlantis") == []


def test_name_misspelling_and_missing_word():
    assert ids(m.suggest_by_name("Fairmount Housing Authority"))[0] == "5"
    assert ids(m.suggest_by_name("Riverbend Bank"))[0] == "10"


def test_absent_names_return_nothing():
    for q in ("Zebra Lantern Bakery", "xx", "", "   ", "The Inc"):
        assert m.suggest_by_name(q) == [], q
    assert m.suggest_by_name(None) == []


def test_get_company():
    c = m.get_company("5")
    assert c == m.Company(id="5", name="Fairmont Housing Authority", city="Fairmont", state="ZZ")
    assert m.get_company("nope") is None and m.get_company(None) is None
    assert m.get_company("11") is None  # no name, never indexed


def test_failed_load_returns_empty_never_raises_and_retries(monkeypatch):
    calls = {"n": 0}

    def boom():
        calls["n"] += 1
        raise RuntimeError("down")

    monkeypatch.setattr(m, "_fetch_rows", boom)
    assert m.suggest_by_name("Fairmont Housing Authority") == []
    assert m.suggest_by_email("a@riverbend.example") == []
    assert m.get_company("5") is None
    assert calls["n"] == 1  # second and third calls waited
    monkeypatch.setattr(m, "_failed_at", time.monotonic() - m.RETRY_AFTER_SECONDS - 1)
    monkeypatch.setattr(m, "_fetch_rows", lambda: list(ROWS))
    assert ids(m.suggest_by_name("Fairmont Housing Authority")) == ["5"]


def test_stale_copy_kept_when_reload_fails(monkeypatch):
    assert m.get_company("5")
    monkeypatch.setattr(m, "_loaded_at", time.monotonic() - m.CACHE_TTL_SECONDS - 1)

    def boom():
        raise RuntimeError("down")

    monkeypatch.setattr(m, "_fetch_rows", boom)
    assert m.get_company("5") is not None


def test_search_is_fast():
    rows = [
        {"id": str(i), "name": f"Org{i % 500} Group {i % 97} Services", "domain": f"d{i}.example", "city": f"Town{i % 300}", "state": "ZZ"}
        for i in range(13005)
    ]
    idx = m._Index(rows)
    start = time.perf_counter()
    for _ in range(10):
        idx.search_name("Org12 Group 5 Servces", 5)
    assert (time.perf_counter() - start) / 10 < 0.2


def test_logs_hold_no_email_domain_or_typed_name(monkeypatch, caplog):
    secret_email = "zed.person@secretco.example"
    secret_name = "Qwerty Secret Holdings"

    class Boom:
        def query(self, *a, **k):
            raise RuntimeError(f"failed for {secret_email} {secret_name}")

    monkeypatch.setattr(m, "_bq_client", lambda: Boom())
    with caplog.at_level(logging.DEBUG):
        m.suggest_by_email(secret_email)
        m.suggest_by_name(secret_name)
        m.staff_facts(secret_email, "5")
        m.reset_cache()
        monkeypatch.setattr(m, "_fetch_rows", lambda: (_ for _ in ()).throw(RuntimeError(secret_email)))
        m.suggest_by_name(secret_name)
    text = caplog.text.lower()
    assert "secretco" not in text and "zed.person" not in text and "qwerty" not in text


class _Rows(list):
    def result(self):
        return self


class FakeClient:
    def __init__(self, contact=True, status="CURRENT"):
        self.contact, self.status, self.seen = contact, status, []

    def query(self, sql, job_config=None):
        params = {p.name: p.value for p in job_config.query_parameters}
        self.seen.append((sql, params))
        if "contacts" in sql:
            return _Rows([{"x": 1}] if self.contact else [])
        return _Rows([{"membership_status": self.status}] if self.status is not None else [])


def test_staff_facts_parameterized_and_lowercase(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(m, "_bq_client", lambda: fake)
    out = m.staff_facts("  Pat@Example.ORG ", "5")
    assert out == {"contact_exists": True, "membership_status": "CURRENT"}
    assert fake.seen[0][1] == {"email": "pat@example.org"}
    assert "pat@example.org" not in fake.seen[0][0].lower()


def test_staff_facts_not_found_and_failure(monkeypatch):
    monkeypatch.setattr(m, "_bq_client", lambda: FakeClient(contact=False, status=None))
    assert m.staff_facts("a@b.example", "5") == {"contact_exists": False, "membership_status": None}
    assert m.staff_facts("a@b.example", None)["membership_status"] is None

    def boom():
        raise RuntimeError("down")

    monkeypatch.setattr(m, "_bq_client", boom)
    assert m.staff_facts("a@b.example", "5") == {"contact_exists": None, "membership_status": None}
