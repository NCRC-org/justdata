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
    {"id": "12", "name": "JPFolder Mortgage Group", "domain": None, "city": "Hollis", "state": "ZZ"},
    {"id": "13", "name": "PayWell", "domain": None, "city": "Hollis", "state": "ZZ"},
    {"id": "14", "name": "Lakeview Housing Authority", "domain": None, "city": "Lakeview", "state": "ZZ"},
    {"id": "15", "name": "Consumer Fairness Protection Board", "domain": None, "city": "Fairmont", "state": "ZZ"},
    {"id": "16", "name": "Truvale Financial Corporation", "domain": None, "city": "Riverbend", "state": "ZZ"},
    {"id": "17", "name": "Truvall Capital", "domain": None, "city": "Riverbend", "state": "ZZ"},
    {"id": "18", "name": "Haven Builders of Fairmont County", "domain": None, "city": "Fairmont", "state": "ZZ"},
    {"id": "19", "name": "Haven Builders of Lakeview County", "domain": None, "city": "Lakeview", "state": "ZZ"},
    {"id": "20", "name": "National Hollis Alliance Network", "domain": "hollisshared.example", "city": "Hollis", "state": "ZZ"},
    {"id": "21", "name": "Unrelated Roofing Supply", "domain": "hollisshared.example", "city": "Elsewhere", "state": "ZZ"},
    {"id": "22", "name": "Bank of Zorro", "domain": None, "city": "Zorro", "state": "ZZ"},
    {"id": "23", "name": "Zorro Bank", "domain": None, "city": "Elsewhere", "state": "ZZ"},
    {"id": "24", "name": "Nat Hollis Alliance Org", "domain": "nhan.example", "city": "Hollis", "state": "ZZ"},
    {"id": "25", "name": "Nine Harbor Area Network", "domain": "nhan.example", "city": "Hollis", "state": "ZZ"},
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
    def result(self, timeout=None):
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


def test_split_and_joined_words():
    assert ids(m.suggest_by_name("JP Folder Mortgage Group"))[0] == "12"
    assert ids(m.suggest_by_name("Pay Well"))[0] == "13"
    assert ids(m.suggest_by_name("PayWell"))[0] == "13"


def test_city_of_county_of_are_filler():
    assert ids(m.suggest_by_name("Housing Authority of the City of Lakeview"))[0] == "14"
    assert ids(m.suggest_by_name("Lakeview Housing Authority"))[0] == "14"


def test_initials_rank_below_exact_name():
    assert ids(m.suggest_by_name("CFPB")) == ["15"]
    # an exact name comes first, initials after
    rows = ROWS + [{"id": "30", "name": "CFPB", "domain": None, "city": "", "state": ""}]
    idx = m._Index(rows)
    assert [c.id for c in idx.search_name("CFPB", 5)] == ["30", "15"]


def test_exact_word_blocks_look_alikes_and_short_words_not_fuzzy():
    assert ids(m.suggest_by_name("Truvale")) == ["16"]
    assert "17" not in ids(m.suggest_by_name("Truvale Financial"))
    # words of 4 letters or fewer are not fuzzy matched
    assert m.suggest_by_name("Zorx") == []


def test_affiliate_named_for_county_matches_city_word():
    got = ids(m.suggest_by_name("Haven Builders Fairmont"))
    assert got[:1] == ["18"] and "19" not in got


def test_shared_domain_best_fit_first():
    assert ids(m.suggest_by_email("x@hollisshared.example")) == ["20", "21"]
    # initials of the name spell the domain label
    assert ids(m.suggest_by_email("x@nhan.example")) == ["25", "24"]


def test_reserved_alias_returns_only_the_intended_company_or_nothing():
    other = {"id": "41", "name": "Sample Nation Chase Bank", "domain": None, "city": "", "state": ""}
    idx = m._Index(ROWS + [{"id": "40", "name": "Bank of Sample Nation", "domain": None, "city": "", "state": ""}, other])
    assert idx.search_name("BofA", 5) == []
    assert idx.search_name("Chase", 5) == []  # the look-alike must not come back
    assert idx.search_name("Citi", 5) == []
    big = [
        {"id": "50", "name": "JPMorgan Chase & Co.", "domain": None, "city": "", "state": ""},
        {"id": "51", "name": "JPMorgan Chase Bank, N.A.", "domain": None, "city": "", "state": ""},
        {"id": "52", "name": "Bank of America, N.A.", "domain": None, "city": "", "state": ""},
        {"id": "53", "name": "Bank of America Foundation Partners", "domain": None, "city": "", "state": ""},
        {"id": "54", "name": "Citigroup Inc.", "domain": None, "city": "", "state": ""},
    ]
    idx = m._Index(ROWS + [other] + big)
    assert [c.id for c in idx.search_name("chase", 5)] == ["50", "51"]
    assert [c.id for c in idx.search_name("BofA", 5)] == ["52"]
    assert [c.id for c in idx.search_name("Citi", 5)] == ["54"]


def test_shared_hosts_never_match_by_parent_domain():
    rows = [
        {"id": "60", "name": "Sharepoint Tenant Co", "domain": "sharepoint.com", "city": "", "state": ""},
        {"id": "61", "name": "Own Site Org", "domain": "ownsite.sharepoint.com", "city": "", "state": ""},
        {"id": "62", "name": "Google Sites Org", "domain": "sites.google.com", "city": "", "state": ""},
        {"id": "63", "name": "Tenant Org", "domain": "contoso.onmicrosoft.com", "city": "", "state": ""},
    ]
    idx = m._Index(rows)
    assert idx.by_email_domain("other.sharepoint.com", 5) == []
    assert idx.by_email_domain("x.y.sharepoint.com", 5) == []
    assert idx.by_email_domain("sharepoint.com", 5) == []
    assert idx.by_email_domain("sites.google.com", 5) == []
    assert idx.by_email_domain("fabrikam.onmicrosoft.com", 5) == []
    # an organization's own domain still matches, exactly or from a subdomain of it
    assert [c.id for c in idx.by_email_domain("ownsite.sharepoint.com", 5)] == ["61"]
    assert [c.id for c in idx.by_email_domain("mail.ownsite.sharepoint.com", 5)] == ["61"]
    assert [c.id for c in idx.by_email_domain("contoso.onmicrosoft.com", 5)] == ["63"]
    for host in ("sharepoint.com", "onmicrosoft.com", "sites.google.com"):
        assert m.is_public_suffix(host)


def test_query_is_capped_at_twelve_words(monkeypatch):
    idx = m._Index(ROWS)
    seen = []
    orig = m.normalize_name
    monkeypatch.setattr(m, "normalize_name", lambda text: (seen.append(text), orig(text))[1])
    idx.search_name(" ".join(f"w{i}" for i in range(50)), 5)
    assert len(seen[0].split()) == m.MAX_QUERY_WORDS
    seen.clear()
    assert ids(idx.search_name("Fairmont Housing Authority", 5)) == ["5"]


def _invented_companies(n):
    syll = ["ar", "bel", "cor", "den", "el", "fan", "gor", "hal", "ist", "jun", "kel", "lor", "mar", "nor", "ov", "pel", "qui", "ros", "sel", "tan", "ul", "var", "wen", "xan", "yor", "zel"]
    vocab = []
    for a in syll:
        for b in syll:
            for c in ("ton", "ville", "field", "dale"):
                vocab.append(a + b + c)
    rows = []
    for i in range(n):
        w = [vocab[(i * 7 + k * 131) % len(vocab)] for k in range(3)]
        rows.append({"id": str(i), "name": " ".join(w).title() + " Services", "domain": f"d{i}.example", "city": f"Town{i % 300}", "state": "ZZ"})
    return rows, vocab


def test_a_query_is_cut_at_twelve_words(monkeypatch):
    """What bounds the cost of a long query: words past the twelfth are never looked up."""
    rows, vocab = _invented_companies(300)
    idx = m._Index(rows)
    looked_up = []
    real = idx._token_matches
    monkeypatch.setattr(idx, "_token_matches", lambda q: looked_up.append(q) or real(q))
    idx.search_name(" ".join(f"zq{chr(97 + n)}word" for n in range(26)), 5)
    assert looked_up and not any(w.startswith(("zqm", "zqn", "zqz")) for w in looked_up)


def test_worst_200_char_query_is_not_slow_on_13000_companies():
    """Guards against a large slowdown, not a budget: about 25 ms on a desktop and 120 ms on a
    shared CI machine. Best of three in CPU time, so a busy machine does not fail it."""
    rows, vocab = _invented_companies(13000)
    idx = m._Index(rows)
    # Distinct near-miss words (one letter changed) packed to 200 characters: every word
    # takes the fuzzy path. Take the slowest of several such queries.
    worst = 0.0
    for shift in range(0, 60, 7):
        words, k = [], 0
        while len(" ".join(words)) < 190:
            w = vocab[(shift * 53 + k * 211) % len(vocab)]
            words.append(w[:-1] + ("x" if w[-1] != "x" else "z"))
            k += 1
        query = " ".join(words)[:200]
        best = float("inf")
        for _ in range(3):
            start = time.thread_time()
            idx.search_name(query, 5)
            best = min(best, time.thread_time() - start)
        worst = max(worst, best)
    assert worst < 0.5, f"{worst * 1000:.0f} ms"


def test_refresh_serves_stale_copy_to_others_and_never_blocks_them(monkeypatch):
    import threading

    assert m.get_company("5")
    monkeypatch.setattr(m, "_loaded_at", time.monotonic() - m.CACHE_TTL_SECONDS - 1)
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        release.wait(5)
        return list(ROWS)

    monkeypatch.setattr(m, "_fetch_rows", slow)
    t = threading.Thread(target=m.get_company, args=("5",))
    t.start()
    assert started.wait(5)
    t0 = time.perf_counter()
    assert m.get_company("5") is not None  # served from the old copy while the refresh runs
    assert time.perf_counter() - t0 < 0.5
    release.set()
    t.join(5)


@pytest.mark.parametrize("fresh_rows", [[], ROWS[:5]])
def test_empty_or_sharply_smaller_refresh_keeps_old_copy_and_retries(monkeypatch, fresh_rows):
    assert m.get_company("5")
    held = m._index
    monkeypatch.setattr(m, "_loaded_at", time.monotonic() - m.CACHE_TTL_SECONDS - 1)
    monkeypatch.setattr(m, "_fetch_rows", lambda: list(fresh_rows))
    assert m.get_company("25") is not None
    assert m._index is held and m._failed_at  # retry later, not in four hours
    monkeypatch.setattr(m, "_failed_at", time.monotonic() - m.RETRY_AFTER_SECONDS - 1)
    monkeypatch.setattr(m, "_fetch_rows", lambda: list(ROWS))
    assert m.get_company("25") is not None
    assert m._index is not held  # a healthy refresh is accepted


def test_first_load_with_zero_rows_is_not_cached(monkeypatch):
    m.reset_cache()
    monkeypatch.setattr(m, "_fetch_rows", lambda: [])
    assert m.get_company("5") is None
    monkeypatch.setattr(m, "_failed_at", 0.0)
    monkeypatch.setattr(m, "_fetch_rows", lambda: list(ROWS))
    assert m.get_company("5") is not None
