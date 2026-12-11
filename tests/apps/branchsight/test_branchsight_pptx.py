"""BranchSight PowerPoint slides (Jay, 2026-12-10): which slides a stored
report gets, the length rules, place labels, no AI text and the same notes
from the same report."""

import io
import zipfile

import pytest

pytest.importorskip("pptx")

from justdata.apps.branchsight.pptx_slides import deck_spec  # noqa: E402
from justdata.shared.reporting.pptx import build_deck  # noqa: E402

YEARS = [2022, 2023, 2024, 2025, 2026]
SENTINEL = "ZZ-AI-SENTINEL-7Q"


def _summary(total, lmi, mmct, both):
    rows = []
    for label, vals in (("Total Branches", total), ("LMI Only Branches", lmi), ("MMCT Only Branches", mmct),
                        ("Both LMICT/MMCT Branches", both)):
        row = {"Variable": label, "Net Change": vals[-1] - vals[0]}
        row.update({str(y): v for y, v in zip(YEARS, vals)})
        rows.append(row)
    return rows


def _banks(n):
    names = ["Truist Bank", "Bank of America", "Capital One", "Manufacturers and Traders Trust Company",
             "Atlantic Union Bank", "Wells Fargo Bank", "JPMorgan Chase Bank", "PNC Bank", "Citibank", "EagleBank"]
    return [{"Bank Name": name, "Total Branches": 30 - i * 2, "Net Change": 1 - i, "Acquired": 0,
             "Transferred Out": 0, "Deposits ($ Millions)": f"{(10 - i) * 500:,}"} for i, name in enumerate(names[:n])]


def _comparison(place, dc=False, metro=True):
    areas = {"County": (217, 2.3, 30.0, 27.2), "Metro": (969, 7.1, 26.1, 21.8), "State": (1129, 7.9, 21.2, 18.2),
             "National": (75859, 12.3, 12.9, 11.9)}
    if dc:
        areas.pop("State")
    if not metro:
        areas.pop("Metro")
    labels = ("Total Branches", "Branches in LMI, Majority-White Tracts (% of Branches)",
              "Branches in Majority-Minority, Middle- and Upper-Income Tracts (% of Branches)",
              "Branches in LMI and Majority-Minority Tracts (% of Branches)")
    rows = []
    for i, label in enumerate(labels):
        row = {"Metric": label, "% Change Since 2022": 0.5}
        row.update({f"{a} (2026)": v[i] for a, v in areas.items()})
        rows.append(row)
    m = {"cbsa_code": "47900", "kind": "metro", "name": "Washington-Arlington-Alexandria, DC-VA-MD-WV",
         "other_counties": 24} if metro else None
    return {"rows": rows, "metro": m, "dc": dc, "year": 2026, "baseline_year": 2022, "place": place}


def result(counties, total=(241, 237, 218, 223, 217), banks=10, comparison=True, dc=False, metro=True):
    small = total[-1] < 30
    rd = {
        "summary": _summary(list(total), [4, 4, 4, 5, 5] if not small else [1] * 5,
                            [74, 72, 65, 67, 65] if not small else [2] * 5,
                            [66, 67, 61, 62, 59] if not small else [3] * 5),
        "by_bank": _banks(banks),
        "hhi_by_year": [{"year": y, "hhi_value": v} for y, v in zip(YEARS, [1025.2, 1004.9, 983.7, 938.3, 911.8])],
    }
    if comparison:
        rd["comparison"] = _comparison(counties[0], dc=dc, metro=metro)
    return {"report_data": rd,
            "metadata": {"counties": counties, "years": YEARS, "generated_at": "2026-12-10T14:46:18+00:00"},
            "ai_insights": {"overview": SENTINEL, "table_narratives": {"table1": SENTINEL, "table2": SENTINEL},
                            "hhi_trends_discussion": SENTINEL, "key_findings": SENTINEL}}


def build_pptx(r):
    return build_deck(deck_spec(r))


def keys(spec):
    return [s.key for s in spec.slides]


def check_limits(spec):
    for s in spec.slides:
        assert len(s.title) <= 36, s.title
        assert len(s.subtitle) <= 65, s.subtitle
        assert len(s.source) <= 75, s.source


def test_metro_county_gets_every_slide():
    spec = deck_spec(result(["Montgomery County, Maryland"]))
    assert keys(spec) == ["branches_by_year", "by_tract_type", "comparison", "top_banks", "hhi"]
    assert spec.left_out == []
    check_limits(spec)
    assert all(s.subtitle.startswith("Montgomery County, MD | ") for s in spec.slides)
    cmp = next(s for s in spec.slides if s.key == "comparison")
    assert [x.name for x in cmp.chart.series] == ["County", "Metro", "Maryland", "National"]
    top = next(s for s in spec.slides if s.key == "top_banks")
    assert len(top.chart.categories) == 8
    numbers = dict(top.notes)["The numbers"]
    assert len(numbers) == 10 and numbers[9].startswith("10. EagleBank")


def test_dc_has_no_state_and_reads_washington_dc():
    spec = deck_spec(result(["District of Columbia, District of Columbia"], dc=True))
    check_limits(spec)
    assert all(s.subtitle.startswith("Washington, DC | ") for s in spec.slides)
    cmp = next(s for s in spec.slides if s.key == "comparison")
    assert [x.name for x in cmp.chart.series] == ["DC", "Metro", "National"]
    assert spec.cover_title == "Bank branches in Washington, DC"


def test_county_outside_any_metro_has_no_metro_series():
    spec = deck_spec(result(["Hidalgo County, Texas"], metro=False))
    cmp = next(s for s in spec.slides if s.key == "comparison")
    assert [x.name for x in cmp.chart.series] == ["County", "Texas", "National"]


def test_small_county_leaves_slides_out_and_lists_them():
    spec = deck_spec(result(["McDowell County, West Virginia"], total=(5, 5, 5, 5, 5), banks=2, comparison=False))
    assert keys(spec) == ["branches_by_year"]
    left = dict(spec.left_out)
    assert left.pop("Branches by tract type compared") == "this stored report has no comparison table"
    assert set(left) == {"Branches by tract type", "Banks with the most branches", "Deposit market concentration"}
    assert all("fewer than 30 branches" in why for why in left.values())
    pptx = build_pptx(result(["McDowell County, West Virginia"], total=(5, 5, 5, 5, 5), banks=2,
                             comparison=False)).getvalue()
    from pptx import Presentation
    last = Presentation(io.BytesIO(pptx)).slides[-1]
    assert "Branches by tract type" in last.notes_slide.notes_text_frame.text


def test_multi_county_report_has_no_comparison():
    counties = ["Hinds County, Mississippi", "Madison County, Mississippi", "Rankin County, Mississippi"]
    spec = deck_spec(result(counties))
    assert "comparison" not in keys(spec)
    check_limits(spec)
    assert all(s.subtitle.startswith("3 counties in MS | ") for s in spec.slides)


def _all_xml(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist()
                       if n.endswith(".xml") or n.endswith(".rels"))


def test_no_ai_text_anywhere_in_the_file():
    data = build_pptx(result(["Montgomery County, Maryland"])).getvalue()
    assert SENTINEL not in _all_xml(data)
    # The embedded chart workbooks too.
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.endswith(".xlsx"):
                assert SENTINEL not in _all_xml(z.read(n))


def test_two_builds_give_identical_notes():
    from pptx import Presentation

    def notes(data):
        return [s.notes_slide.notes_text_frame.text for s in Presentation(io.BytesIO(data)).slides]
    r = result(["Montgomery County, Maryland"])
    a, b = notes(build_pptx(r).getvalue()), notes(build_pptx(r).getvalue())
    assert a == b and all(a)


def test_notes_explain_unclassified_tracts_and_no_deposit_comparison():
    spec = deck_spec(result(["Montgomery County, Maryland"]))
    cmp = dict(next(s for s in spec.slides if s.key == "comparison").notes)
    caveats = " ".join(cmp["Caveats"])
    assert "no FFIEC income level" in caveats and "Deposits are not compared" in caveats


def test_read_back_matches_the_spec_and_the_size_rules():
    from tests.shared.pptx_checks import check_deck
    for r in (result(["Montgomery County, Maryland"]),
              result(["District of Columbia, District of Columbia"], dc=True)):
        check_deck(build_pptx(r), deck_spec(r))


# ---- the route ---------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    from justdata.main.app import create_app
    import justdata.apps.branchsight.blueprint as bp
    stored = dict(result(["Montgomery County, Maryland"]), narratives_pending=True)
    monkeypatch.setattr(bp, "get_analysis_result_by_job_id", lambda job_id: stored)
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_type"] = "staff"
        s["firebase_user"] = {"uid": "t", "email": "t@example.org", "email_verified": True}
    return c


@pytest.mark.parametrize("fmt", ["powerpoint", "pptx"])
def test_download_powerpoint_without_waiting_for_narratives(client, fmt):
    from justdata.shared.reporting.pptx.theme import PPTX_MIME
    resp = client.get(f"/branchsight/download?format={fmt}&job_id=x")
    assert resp.status_code == 200 and resp.mimetype == PPTX_MIME
    disposition = resp.headers["Content-Disposition"]
    assert "BranchSight_" in disposition and "Montgomery" in disposition and disposition.endswith(".pptx")


def test_a_role_without_powerpoint_is_refused(client, monkeypatch):
    import justdata.apps.branchsight.blueprint as bp
    from justdata.main.auth import FEATURE_PERMISSIONS
    monkeypatch.setattr(bp, "get_user_permissions", lambda: FEATURE_PERMISSIONS["public_registered"])
    assert client.get("/branchsight/download?format=powerpoint&job_id=x").status_code == 403
    assert client.get("/branchsight/download?format=pptx&job_id=x").status_code == 403
