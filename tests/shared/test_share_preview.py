"""Share links, part 2 (Jay's decisions, 2026-12-08): Sight shares last 90 days, the social
preview image is the report's first table (drawn when the share is made, never on a visit),
and deleting an account deletes every share the person made or whose report they owned."""
import io
import re
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from tests.shared.test_share_links import (  # noqa: F401  (env is a fixture)
    OWNER_UID, _client, _create, _lender_result, _lendsight_result, _store_de_report, env)


def _png_size(png):
    from PIL import Image
    return Image.open(io.BytesIO(png)).size


# ---- Sight share lifetime --------------------------------------------------------------

def test_sight_share_expires_after_90_days(env, monkeypatch):
    from justdata.shared.sharing import service
    from justdata.shared.sharing.store import get_share_store, utcnow
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id", lambda j: _lendsight_result())
    token = _create(_client(env["app"], "admin"), "lendsight", "ls-9").get_json()["token"]
    left = get_share_store().get(token)["expires_at"] - utcnow()
    assert timedelta(days=89, hours=23) < left <= timedelta(days=90)
    visitor = _client(env["app"])
    assert visitor.get(f"/s/{token}").status_code == 200
    get_share_store().update(token, {"expires_at": utcnow() - timedelta(seconds=1)})
    service.clear_cache()
    assert visitor.get(f"/s/{token}").status_code == 410
    assert visitor.get(f"/s/{token}/report-data").status_code == 404
    assert visitor.get(f"/s/{token}/preview.png").status_code == 404


# ---- the first table -------------------------------------------------------------------

def _sight_payloads():
    ls = {"success": True, "data": {"demographic_overview": [
        {"Metric": "Total Loans", "Population Share (%)": "", "2023": "1,000", "2024": "1,200", "Change Over Time": "+20.0%"},
        {"Metric": "Black (%)", "Population Share (%)": "30.0%", "2023": "10.0%", "2024": "12.0%",
         "Change Over Time": "+2.0pp"}]},
        "metadata": {"counties": ["Hinds County, Mississippi"], "years": [2023, 2024]}}
    bs = {"success": True, "county_summary_table": [
        {"Variable": "Total Loans", "2023": 500, "2024": 550},
        {"Variable": "Loans to Businesses Under $1M Revenue (% of Total)", "2023": 40.0, "2024": 45.5},
        {"Variable": "Total loan amount", "2023": 9e6, "2024": 1e7}],
        "metadata": {"counties": ["Hinds County, Mississippi"]}}
    br = {"success": True, "data": {"summary": [
        {"Variable": "Total Branches", "2023": 40, "2024": 38, "Net Change": -2},
        {"Variable": "LMI Only Branches", "2023": 10, "2024": 11, "Net Change": 1}]},
        "metadata": {"counties": ["Hinds County, Mississippi"]}}
    return ls, bs, br


def _area_result():
    def period(pop, white, black, year=None):
        p = {"demographics": {"total_population": pop, "white_percentage": white, "black_percentage": black}}
        if year:
            p["year"] = year
        return p
    return {"success": True, "metadata": {"cbsa_name": "Jackson, MS"}, "report_data": {},
            "historical_census_data": {
                "28049": {"time_periods": {"census2020": period(1000, 30, 70), "acs": period(1000, 20, 80, 2023)}},
                "28089": {"time_periods": {"census2020": period(3000, 70, 30), "acs": period(3000, 60, 40, 2023)}}}}


def test_first_table_for_each_report_type():
    from justdata.shared.sharing.preview import first_table
    ls, bs, br = _sight_payloads()

    t = first_table("lendsight", ls)
    assert t.heading == "Table 1: Loans by Race and Ethnicity"
    assert t.columns == ["Race / Ethnicity", "2023", "2024", "Change"]
    assert t.rows[0] == ["Total Loans", "1,000", "1,200", "+20.0%"] and t.total_rows == {0}

    t = first_table("bizsight", bs)
    assert t.heading == "Table 1: County Summary, Number of Loans (2023 to 2024)"
    assert t.rows == [["Total Loans", "500", "550", "+10.0%"],
                      ["Loans to Businesses Under $1M Revenue (% of Total)", "40.0%", "45.5%", "+5.5pp"]]

    t = first_table("branchsight", br)
    assert t.heading == "Table 1: Yearly Branch Summary"
    assert t.rows == [["Total Branches", "40", "38", "-2"], ["LMI Only Branches", "10", "11", "+1"]]

    t = first_table("dataexplorer", _lender_result())
    assert t.heading == "Table 1: Loans by race and ethnicity (All loans)"
    assert t.columns == ["Measure"] + ["Lender", "Peers", "Diff."] * 3
    assert t.group_labels == ["2022", "2023", "2024"] and t.group_size == 3
    assert t.rows[0] == ["Total Loans", "1,410", "52,300", "—", "1,122", "44,870", "—",
                         "1,205", "47,915", "—"] and t.total_rows == {0}
    assert t.rows[2][0] == "Black (%)" and t.rows[2][-3:] == ["32.4", "39.6", "-7.2pp*"]
    assert t.rows[7][0] == "Multi-Racial (%)"


def test_lender_table_follows_purpose_view_and_application_wording():
    from justdata.shared.sharing.preview import first_table
    r = _lender_result()
    r["metadata"]["hmda_filters"] = {"loan_purpose": ["home-purchase"]}
    assert first_table("dataexplorer", r).heading == "Table 1: Loans by race and ethnicity (Home purchase)"
    r["metadata"]["hmda_filters"] = {"loan_purpose": ["purchase", "refinance"]}
    assert first_table("dataexplorer", r).heading == "Table 1: Loans by race and ethnicity (Purchase and refinance)"
    r["metadata"]["hmda_filters"] = {}
    r["metadata"]["filters"] = {"actionTaken": "application"}
    t = first_table("dataexplorer", r)
    assert t.heading == "Table 1: Applications by race and ethnicity (All applications)"
    assert t.rows[0][0] == "Total Applications" and "applications" not in t.rows[2][0]
    untested = _lender_result()
    untested["report_data"]["section2"]["by_purpose"]["all"]["loans_by_race_ethnicity"][3]["2024_Diff_Tested"] = False
    assert first_table("dataexplorer", untested).rows[3][-1] == "+9.0pp†"


def test_lender_table_keeps_latest_years_when_all_do_not_fit():
    from justdata.shared.sharing.preview import first_table, render_png
    png = render_png("Lender Report: Renasant Bank", first_table("dataexplorer", _lender_result()))
    assert _png_size(png) == (1200, 630) and _footer_link_pixels(png) > 50     # earliest year left out


def test_footer_explains_only_the_marks_drawn():
    from justdata.shared.sharing.preview import first_table, mark_legend, render_png
    t = first_table("dataexplorer", _lender_result())
    cols = list(range(1, len(t.columns)))
    assert mark_legend(t, t.rows, cols) == "* Statistically significant gap."
    assert mark_legend(t, t.rows[:1], cols) == ""                     # Total Loans only: no marks
    assert mark_legend(t, t.rows, cols[:1]) == ""                      # Lender column only: no marks
    r = _lender_result()
    r["report_data"]["section2"]["by_purpose"]["all"]["loans_by_race_ethnicity"][3]["2024_Diff_Tested"] = False
    t = first_table("dataexplorer", r)
    assert mark_legend(t, t.rows, cols) == "* Statistically significant gap. † Too few loans to test."
    r["metadata"]["filters"] = {"actionTaken": "application"}
    assert mark_legend(first_table("dataexplorer", r), t.rows, cols).endswith("† Too few applications to test.")
    # A legend too long for the footer line goes on its own line above it (one row fewer).
    with_legend = render_png("Lender Report: Renasant Bank", t)
    t.marks = {}
    without = render_png("Lender Report: Renasant Bank", t)
    assert _png_size(with_legend) == (1200, 630) and with_legend != without


def test_area_population_table_used_when_no_lending_table():
    from justdata.shared.sharing.preview import first_table

    t = first_table("dataexplorer", _area_result())
    assert t.heading == "Table 1: Adult population by race and ethnicity"
    assert t.columns == ["Group", "2020 Census", "2019 to 2023 ACS"]
    assert t.rows == [["Population", "4,000", "4,000"], ["White", "60.0%", "50.0%"], ["Black", "40.0%", "50.0%"]]


def _footer_link_pixels(png):
    """NCRC blue text in the footer's right side, where "See the full report" goes."""
    from PIL import Image
    img = Image.open(io.BytesIO(png)).convert("RGB")
    box = img.crop((900, 630 - 52, 1200 - 40, 630 - 8))
    return sum(1 for p in box.getdata() if p[2] > 120 and p[0] < 60 and p[1] < 120)


def test_png_size_and_tall_table_footer():
    from justdata.shared.sharing.preview import Table, render_png
    short = Table("Table 1", ["Group", "2024"], [["A", "1"], ["B", "2"]], set(), "Source: HMDA.")
    png = render_png("LendSight Report: Hinds County, Mississippi", short)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and _png_size(png) == (1200, 630)
    assert _footer_link_pixels(png) == 0
    tall = Table("Table 1", ["Group", "2024"], [[f"Row {i}", str(i)] for i in range(40)], set(), "Source: HMDA.")
    png = render_png("LendSight Report: Hinds County, Mississippi", tall)
    assert _png_size(png) == (1200, 630) and _footer_link_pixels(png) > 50


def test_text_sizes_never_shrink():
    from justdata.shared.sharing import preview
    assert preview.CELL_PX >= 20 and preview.FOOT_PX >= 18 and preview.TITLE_PX >= 36


# ---- stored with the share, served on a visit ------------------------------------------

def test_preview_stored_with_share_and_never_drawn_on_a_visit(env, monkeypatch):
    from justdata.shared.sharing import preview
    job_id, _ = _store_de_report()
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    monkeypatch.setattr(preview, "render_png", MagicMock(side_effect=AssertionError("drawn on a visit")))
    monkeypatch.setattr(preview, "build_preview", MagicMock(side_effect=AssertionError("drawn on a visit")))
    visitor = _client(env["app"])
    resp = visitor.get(f"/s/{token}/preview.png")
    assert resp.status_code == 200 and resp.headers["Content-Type"] == "image/png"
    assert _png_size(resp.data) == (1200, 630)
    head = visitor.get(f"/s/{token}").get_data(as_text=True).split("</head>")[0]
    assert re.search(r'property="og:image" content="http[^"]*/s/' + re.escape(token) + r'/preview.png"', head)
    assert 'name="twitter:card" content="summary_large_image"' in head
    _client(env["app"], "admin").post("/api/share/revoke", json={"app": "dataexplorer", "job_id": job_id})
    assert visitor.get(f"/s/{token}/preview.png").status_code == 404


def test_preview_failure_falls_back_to_logo(env, monkeypatch, caplog):
    from justdata.shared.sharing import preview
    monkeypatch.setattr(preview, "render_png", MagicMock(side_effect=OSError("no font")))
    job_id, _ = _store_de_report()
    with caplog.at_level("WARNING"):
        resp = _create(_client(env["app"], "admin"), "dataexplorer", job_id)
    assert resp.status_code == 200
    token = resp.get_json()["token"]
    assert "could not be drawn" in caplog.text
    head = _client(env["app"]).get(f"/s/{token}").get_data(as_text=True).split("</head>")[0]
    assert re.search(r'property="og:image" content="http[^"]*/static/img/justdata-logo-black.png"', head)
    assert 'name="twitter:card" content="summary"' in head and "og:image:width" not in head
    assert _client(env["app"]).get(f"/s/{token}/preview.png").status_code == 404


def test_report_without_a_first_table_uses_the_logo(env):
    result = _lender_result()
    result["report_data"]["section2"] = {"years": [], "by_purpose": {}}
    job_id, _ = _store_de_report(result)
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    head = _client(env["app"]).get(f"/s/{token}").get_data(as_text=True).split("</head>")[0]
    assert "justdata-logo-black.png" in head


def test_sight_preview_from_the_snapshot(env, monkeypatch):
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id", lambda j: _lendsight_result())
    token = _create(_client(env["app"], "admin"), "lendsight", "ls-p").get_json()["token"]
    monkeypatch.setattr("justdata.apps.lendsight.blueprint.get_analysis_result_by_job_id",
                        MagicMock(side_effect=AssertionError("BigQuery on a visit")))
    resp = _client(env["app"]).get(f"/s/{token}/preview.png")
    assert resp.status_code == 200 and _png_size(resp.data) == (1200, 630)


# ---- account deletion ------------------------------------------------------------------

class _Ref:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def collection(self, name):
        return _Coll(self.db, f"{self.path}/{name}")

    def delete(self):
        self.db.docs.pop(self.path, None)


class _Coll:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def _rows(self, test=lambda d: True):
        return [SimpleNamespace(reference=_Ref(self.db, p)) for p, d in list(self.db.docs.items())
                if p.rsplit("/", 1)[0] == self.path and test(d)]

    def where(self, field, op, value):
        rows = self._rows(lambda d: d.get(field) == value)
        return SimpleNamespace(stream=lambda: rows)

    def stream(self):
        return self._rows()


class _Db:
    def __init__(self, docs):
        self.docs = docs

    def collection(self, name):
        return _Coll(self, name)


def test_account_deletion_removes_every_share_made_or_owned():
    from justdata.shared.sharing.store import delete_account_shares
    db = _Db({
        "report_shares_production/t1": {"created_by": "gone", "job_key": "lendsight:a"},
        "report_shares_production/t1/snapshot_chunks/00000": {"index": 0},
        "report_shares_production/t1/preview_chunks/00000": {"index": 0},
        "report_shares_testing/t2": {"created_by": "admin-x", "report_owner": "gone"},
        "report_shares_testing/t2/preview_chunks/00000": {"index": 0},
        "report_shares_staging/t3": {"created_by": "gone", "report_owner": "gone"},
        "report_shares_production/keep": {"created_by": "someone-else"},
        "report_shares_production/keep/preview_chunks/00000": {"index": 0},
    })
    counts = delete_account_shares(db, "gone")
    assert counts == {"report_shares_testing": 1, "report_shares_staging": 1,
                      "report_shares_production": 1, "report_shares_dev": 0}
    assert sorted(db.docs) == ["report_shares_production/keep", "report_shares_production/keep/preview_chunks/00000"]


def _deletion_db():
    db = MagicMock()
    db.collection.return_value.document.return_value.get.return_value = SimpleNamespace(exists=False, to_dict=dict)
    db.collection.return_value.where.return_value.stream.return_value = []
    return db


def test_delete_account_runs_share_deletion(monkeypatch):
    from justdata.main.auth.services import account_deletion as ad
    calls = []
    monkeypatch.setattr("justdata.shared.sharing.store.delete_account_shares",
                        lambda db, uid: calls.append(uid) or {"report_shares_production": 2})
    monkeypatch.setattr(ad, "is_admin_account", lambda *a: False)
    auth = SimpleNamespace(get_user=lambda uid: SimpleNamespace(email="p@example.org"), delete_user=lambda uid: None)
    result = ad.delete_account("u9", "self", bigquery_client=object(), db=_deletion_db(), firebase_auth=auth,
                               bigquery_steps=lambda c, u, e=None: [])
    assert calls == ["u9"] and result.counts["report_shares_production"] == 2 and result.account_deleted


def test_delete_account_keeps_sign_in_account_if_share_deletion_fails(monkeypatch):
    from justdata.main.auth.services import account_deletion as ad

    def boom(db, uid):
        raise RuntimeError("firestore down")
    monkeypatch.setattr("justdata.shared.sharing.store.delete_account_shares", boom)
    monkeypatch.setattr(ad, "is_admin_account", lambda *a: False)
    deleted = []
    auth = SimpleNamespace(get_user=lambda uid: SimpleNamespace(email="p@example.org"), delete_user=deleted.append)
    result = ad.delete_account("u9", "self", bigquery_client=object(), db=_deletion_db(), firebase_auth=auth,
                               bigquery_steps=lambda c, u, e=None: [])
    assert result.failed.get("report_shares") == "RuntimeError" and not deleted and not result.account_deleted


def test_dataexplorer_share_records_report_owner_but_page_hides_it(env):
    from justdata.shared.sharing.store import get_share_store
    job_id, _ = _store_de_report()
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    assert get_share_store().get(token)["report_owner"] == OWNER_UID
    assert OWNER_UID not in _client(env["app"]).get(f"/s/{token}").get_data(as_text=True)


def test_numbers_round_like_the_pages():
    """JavaScript toFixed and Math.round send an exact half up, not to the even digit."""
    from justdata.shared.sharing.preview import fmt_int, fmt_pct, signed_int
    assert fmt_pct(41.25) == "41.3%" and fmt_pct(-1.25) == "-1.2%" and fmt_pct(None) == "—"
    assert fmt_int(2.5) == "3" and fmt_int(1234567) == "1,234,567" and signed_int(-2.5) == "-2"


DOUBLED_UNIT = re.compile(r"%.*%|\$.*\$|pp.*pp|%.*pp|pp.*%")


def test_preformatted_values_are_drawn_as_they_are():
    """Values the server already formatted are used as is; only raw numbers are formatted.
    No cell may carry a doubled unit."""
    from justdata.shared.sharing.preview import first_table, fmt_int, fmt_pct, signed_int
    for v in ("10.1%", "$1,200", "+1.0pp", "-2.5pp", "+12.3%", "—"):
        for fmt in (fmt_int, fmt_pct, signed_int):
            assert fmt(v) == v, (fmt.__name__, v)
    assert fmt_pct(10.1) == "10.1%" and fmt_int("1,200") == "1,200"

    ls = {"data": {"demographic_overview": [
        {"Metric": "Total Loans", "2023": "1,000", "2024": "1,200", "Population Share (%)": "",
         "Change Over Time (2023-2024)": "+20.0%"},
        {"Metric": "Black", "2023": "10.1%", "2024": "12.0%", "Population Share (%)": "30.0%",
         "Change Over Time (2023-2024)": "+1.9pp"}]}}
    bs = {"county_summary_table": [
        {"Variable": "Total Loans", "2023": "1,000", "2024": "$1,200"},
        {"Variable": "Loans to LMI Tracts (% of Classified Loans)", "2023": "10.1%", "2024": "+1.0pp"}]}
    br = {"data": {"summary": [
        {"Variable": "Total Branches", "2023": "40", "2024": "38", "Net Change": "+1.0pp"},
        {"Variable": "LMI Only Branches", "2023": "10.1%", "2024": "$1,200", "Net Change": "-2"}]}}
    for app, payload in (("lendsight", ls), ("bizsight", bs), ("branchsight", br)):
        table = first_table(app, payload)
        cells = [c for row in table.rows for c in row[1:]]
        assert cells and not [c for c in cells if DOUBLED_UNIT.search(c)], (app, cells)
    assert first_table("lendsight", ls).rows[1] == ["Black", "10.1%", "12.0%", "+1.9pp"]
