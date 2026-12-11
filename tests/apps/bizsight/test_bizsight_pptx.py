"""BizSight's PowerPoint slides (Jay, 2026-12-10): which slides a stored
result gets, the length limits, place labels, no AI text and the same notes
from the same stored report."""

import io
import zipfile

import pytest

pytest.importorskip("pptx")

from justdata.apps.bizsight.pptx_slides import deck_spec  # noqa: E402

from justdata.shared.reporting.pptx import build_deck  # noqa: E402

YEARS = [2021, 2022, 2023, 2024, 2025]
SENTINEL = "ZZ-AI-SENTINEL-7731"
METRO = {"cbsa_code": "47900", "kind": "metro", "name": "Washington-Arlington-Alexandria, DC-VA-MD-WV",
         "other_counties": 24}


def _row(variable, values):
    return dict({"Variable": variable}, **{str(y): v for y, v in zip(YEARS, values)})


def _cmp(metric, county, metro=None, state=None, national=None):
    r = {"Metric": metric, "% Change Since 2021": 1.0, "County (2025)": county, "National (2025)": national}
    if metro is not None:
        r["Metro (2025)"] = metro
    if state is not None:
        r["State (2025)"] = state
    return r


def result(name="Montgomery County, Maryland", state="Maryland", loans=34187, metro=METRO, dc=False,
           counties=None):
    scale = loans / 34187
    totals = [int(v * scale) for v in (35544, 32015, 32242, 34690, 34187)]
    m = 150514 if metro else None
    s = None if dc else 153111
    lenders = [{"Lender Name": f"Lender {i}", "Num Total": max(1, int(loans * (11 - i) / 70)),
                "Amt Total": 1000000 * (11 - i), "Numsb Under 1M %": 50.0, "Lmi Tract": 20.0}
               for i in range(1, 11)]
    hhi = [{"year": y, "hhi_value": v, "concentration_level": "Low"} for y, v in zip(YEARS, [684, 875, 929, 874, 783])]
    if not dc:
        for h in hhi:
            h.update({"state_hhi_value": 600.0, "state_name": state})
    return {
        "metadata": {
            "counties": counties or [{"name": name, "state_name": state}],
            "county_name": name, "state_name": state, "years": YEARS,
            "generated_at": "2026-12-10T13:56:58+00:00", "comparison_metro": metro,
            "lmi_definition": {"tract": "Tract income levels compare each census tract's median family income "
                                        "with the FFIEC median family income."},
        },
        "county_summary_table": [
            _row("Total Loans", totals),
            _row("Loans Under $100K (% of Total)", [93.2, 96.6, 97.3, 97.1, 97.1]),
            _row("Loans to Businesses Under $1M Revenue (% of Total)", [50.4, 53.7, 56.7, 55.5, 51.5]),
            _row("Loans to LMI Tracts (% of Classified Loans)", [23.8, 24.7, 24.2, 24.0, 23.1]),
            _row("Total loan amount", [1224732000, 766106000, 707523000, 775125000, 804603000]),
            _row("Amount to Businesses Under $1M Revenue (% of Total)", [31.9, 36.5, 37.4, 38.2, 34.6]),
        ],
        "comparison_table": [
            _cmp("Total Loans", totals[-1], m, s, 8567144),
            _cmp("Loans to Businesses Under $1M Revenue (% of Total)", 51.5, 51.9 if metro else None,
                 None if dc else 51.6, 52.4),
            _cmp("Loans to Low Income Tracts (% of Classified Loans)", 4.3, 4.5 if metro else None,
                 None if dc else 3.7, 4.0),
            _cmp("Loans to Moderate Income Tracts (% of Classified Loans)", 18.7, 17.9 if metro else None,
                 None if dc else 17.1, 17.9),
            _cmp("Total loan amount", 804603000, 4066848000 if metro else None, None if dc else 4099714000,
                 271645588000),
        ],
        "top_lenders_table": lenders,
        "hhi_by_year": hhi,
        "summary_table": {"unclassified_loans": 3},
        "ai_insights": {k: SENTINEL for k in ("overview", "county_summary_number_discussion",
                                              "comparison_number_discussion", "top_lenders_number_discussion",
                                              "hhi_trends_discussion", "key_findings")},
    }


def keys(spec):
    return [s.key for s in spec.slides]


def check_limits(spec):
    for s in spec.slides:
        assert len(s.title) <= 36, s.title
        assert len(s.subtitle) <= 65, s.subtitle
        assert len(s.source) <= 75, s.source


ALL = ["loans_by_year", "dollars_by_year", "under_1m", "lmi_tracts", "comparison", "top_lenders", "hhi"]


def test_metro_county_gets_every_slide():
    spec = deck_spec(result())
    assert keys(spec) == ALL and spec.left_out == []
    check_limits(spec)
    assert all(s.subtitle.startswith("Montgomery County, MD |") for s in spec.slides)
    cmp = next(s for s in spec.slides if s.key == "comparison")
    assert [x.name for x in cmp.chart.series] == ["County", "Metro", "Maryland", "National"]
    hhi = next(s for s in spec.slides if s.key == "hhi")
    assert [x.name for x in hhi.chart.series if not x.reference] == ["Montgomery County, MD", "Maryland"]


def test_dc_has_no_state():
    spec = deck_spec(result("Washington, DC", "District of Columbia", dc=True))
    check_limits(spec)
    assert all(s.subtitle.startswith("Washington, DC |") for s in spec.slides)
    assert spec.cover_title == "Small business lending in Washington, DC"
    cmp = next(s for s in spec.slides if s.key == "comparison")
    assert [x.name for x in cmp.chart.series] == ["DC", "Metro", "National"]
    hhi = next(s for s in spec.slides if s.key == "hhi")
    assert [x.name for x in hhi.chart.series if not x.reference] == ["Washington, DC"]


def test_county_with_no_cbsa_has_no_metro():
    spec = deck_spec(result("McDowell County, West Virginia", "West Virginia", loans=5900, metro=None))
    check_limits(spec)
    cmp = next(s for s in spec.slides if s.key == "comparison")
    assert [x.name for x in cmp.chart.series] == ["County", "West Virginia", "National"]
    assert "Metro:" not in " ".join(line for _, lines in cmp.notes for line in lines)


def test_small_county_leaves_slides_out_and_lists_them():
    spec = deck_spec(result("Loving County, Texas", "Texas", loans=20, metro=None))
    check_limits(spec)
    assert keys(spec) == ["loans_by_year", "dollars_by_year"]
    left = dict(spec.left_out)
    for title in ("Loans to businesses under $1M", "Small business loans in LMI tracts",
                  "Small business lending compared", "Top small business lenders", "Market concentration (HHI)"):
        assert "fewer than 30" in left[title]
    pptx = build_deck(spec).getvalue()
    assert b"fewer than 30" in b"".join(zipfile.ZipFile(io.BytesIO(pptx)).read(n)
                                         for n in zipfile.ZipFile(io.BytesIO(pptx)).namelist())


def test_multi_county_report_has_no_comparison():
    counties = [{"name": f"{c} County, Mississippi", "state_name": "Mississippi"} for c in ("Hinds", "Madison",
                                                                                            "Rankin")]
    spec = deck_spec(result("Hinds County, Mississippi", "Mississippi", counties=counties))
    check_limits(spec)
    assert "comparison" not in keys(spec)
    assert all("3 counties in MS" in s.subtitle for s in spec.slides)
    cover = " ".join(line for _, lines in spec.cover_notes for line in lines)
    assert "Hinds County, MS, Madison County, MS and Rankin County, MS" in cover


def test_notes_carry_section_1071_and_the_lmi_definition():
    spec = deck_spec(result())
    tracts = next(s for s in spec.slides if s.key == "lmi_tracts")
    text = " ".join(line for _, lines in tracts.notes for line in lines)
    assert "Section 1071" in text and "Tract income levels compare" in text


def _all_xml(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    return "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith((".xml", ".rels")))


def _notes(data: bytes):
    from pptx import Presentation
    prs = Presentation(io.BytesIO(data))
    return [s.notes_slide.notes_text_frame.text for s in prs.slides]


def test_no_ai_text_and_same_notes_every_build():
    r = result()
    first = build_deck(deck_spec(r)).getvalue()
    second = build_deck(deck_spec(r)).getvalue()
    assert SENTINEL not in _all_xml(first)
    assert _notes(first) == _notes(second)
    assert all(n for n in _notes(first))


def test_read_back_matches_the_spec_and_the_size_rules():
    from tests.shared.pptx_checks import check_deck
    for r in (result(), result("District of Columbia, District of Columbia", state="District of Columbia", dc=True),
              result("Holmes County, Mississippi", state="Mississippi", loans=214, metro=None)):
        check_deck(build_deck(deck_spec(r)), deck_spec(r))


# ---- the route ---------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    from justdata.main.app import create_app
    import justdata.apps.bizsight.blueprint as bp
    stored = dict(result(), narratives_pending=True)
    monkeypatch.setattr(bp, "get_analysis_result_by_job_id", lambda job_id: stored)
    app = create_app()
    app.config["TESTING"] = True
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user_type"] = "staff"
        sess["firebase_user"] = {"uid": "t", "email": "t@example.org", "email_verified": True}
    return c


@pytest.mark.parametrize("fmt", ["powerpoint", "pptx"])
def test_download_powerpoint_without_waiting_for_narratives(client, fmt):
    from justdata.shared.reporting.pptx.theme import PPTX_MIME
    resp = client.get(f"/bizsight/download?format={fmt}&job_id=x")
    assert resp.status_code == 200 and resp.mimetype == PPTX_MIME
    disposition = resp.headers["Content-Disposition"]
    assert "BizSight_Montgomery_County_MD_" in disposition and disposition.endswith(".pptx")


def test_a_role_without_powerpoint_is_refused(client, monkeypatch):
    import justdata.apps.bizsight.blueprint as bp
    from justdata.main.auth import FEATURE_PERMISSIONS
    monkeypatch.setattr(bp, "get_user_permissions", lambda: FEATURE_PERMISSIONS["public_registered"])
    assert client.get("/bizsight/download?format=powerpoint&job_id=x").status_code == 403
    assert client.get("/bizsight/download?format=pptx&job_id=x").status_code == 403
