"""Share links, part 3 (Jay, 2026-12-08): the Area Report preview draws its Table 2 (lending
by loan purpose), and every share carries one short sentence about what is shared, built
from stored metadata, kept on the share record, and used for og/twitter:description, the X
and Bluesky text and a subtitle on the preview image."""
import io
from urllib.parse import parse_qs, unquote, urlparse

from tests.shared.test_share_links import (  # noqa: F401  (env is a fixture)
    _client, _create, _lender_result, _store_de_report, env)
from tests.shared.test_share_preview import _area_result


def _area_lending_result(**md):
    r = _area_result()
    r["metadata"].update({"cbsa_name": "Ocala, FL", "counties": ["12083"], "cbsa_total_counties": 1,
                          "county_names": ["Marion County, Florida"]})
    r["metadata"].update(md)
    r["report_data"] = {"years": [2020, 2021, 2022, 2023, 2024], "loan_purpose_over_time": [
        {"year": y, "Home Purchase": hp, "Refinance": rf, "Home Equity": he}
        for y, hp, rf, he in ((2020, 9120, 11873, 1204), (2021, 10455, 9310, 1388), (2022, 8840, 3021, 1690),
                              (2023, 7311, 1450, 1522), (2024, 7604, 1688, 1471))]}
    return r


# ---- state abbreviations (one helper) ----------------------------------------------------

def test_state_abbreviation_helper():
    from justdata.shared.utils.geo_data import place_with_state_abbr, state_abbr
    assert state_abbr("Mississippi") == "MS" and state_abbr("ms") == "MS"
    assert state_abbr("District of Columbia") == "DC" and state_abbr("Washington, D.C.") == "DC"
    assert state_abbr("Atlantis") == "Atlantis"
    assert place_with_state_abbr("Hinds County, Mississippi") == "Hinds County, MS"
    assert place_with_state_abbr("District of Columbia, District of Columbia") == "District of Columbia, DC"
    assert place_with_state_abbr("Ocala, FL") == "Ocala, FL"
    assert place_with_state_abbr("Philadelphia-Camden-Wilmington, PA-NJ-DE-MD") == \
        "Philadelphia-Camden-Wilmington, PA-NJ-DE-MD"


# ---- the sentence for each report type ---------------------------------------------------

def test_share_text_dataexplorer_area():
    from justdata.shared.sharing.sources import share_text_dataexplorer as text
    r = _area_lending_result()
    assert text(r) == "See mortgage lending activity in Ocala, FL"
    r["metadata"]["filters"] = {"actionTaken": "application"}
    assert text(r) == "See mortgage applications in Ocala, FL"
    # A custom county subset of a metro: the report's geography line
    sub = _area_lending_result(cbsa_name="Philadelphia-Camden-Wilmington, PA-NJ-DE-MD",
                               counties=["42101", "42045", "42091"], cbsa_total_counties=11)
    assert text(sub) == "See mortgage lending activity in Philadelphia-Camden-Wilmington, PA-NJ-DE-MD, 3 of 11 counties"
    # Counties with no metro: their names, states abbreviated
    loose = _area_lending_result(cbsa_name=None, counties=["28049"], county_names=["Hinds County, Mississippi"])
    assert text(loose) == "See mortgage lending activity in Hinds County, MS"
    loose["metadata"].update(counties=["28049", "28089", "28121"],
                             county_names=["Hinds County, Mississippi", "Madison County, Mississippi",
                                           "Rankin County, Mississippi"])
    assert text(loose) == "See mortgage lending activity in Hinds County, MS and 2 other counties"


def test_share_text_dataexplorer_lender():
    from justdata.shared.sharing.sources import share_text_dataexplorer as text
    r = _lender_result()
    assert text(r) == "See how Renasant Bank's mortgage lending compares with its peers"
    r["metadata"]["filters"] = {"actionTaken": "application"}
    assert text(r) == "See how Renasant Bank's mortgage applications compare with its peers"
    r = _lender_result()
    r["metadata"]["lender"]["name"] = "FIRST CITIZENS"
    assert text(r).startswith("See how First Citizens' mortgage")


def test_share_text_sight_apps():
    from justdata.shared.sharing.sources import share_text_sight as text
    md = {"metadata": {"counties": ["Hinds County, Mississippi"], "years": [2023, 2024]}}
    assert text("lendsight", md) == "See mortgage lending in Hinds County, MS"
    assert text("branchsight", md) == "See bank branches and the neighborhoods they serve in Hinds County, MS"
    # BizSight keeps county and state apart
    bs = {"metadata": {"county_name": "Hinds County", "state_name": "Mississippi"}}
    assert text("bizsight", bs) == "See small business lending in Hinds County, MS"
    assert text("bizsight", {"metadata": {"counties": [{"name": "Hinds County, Mississippi"}]}}) == \
        "See small business lending in Hinds County, MS"
    two = {"metadata": {"counties": ["Hinds County, Mississippi", "Rankin County, Mississippi"]}}
    assert text("lendsight", two) == "See mortgage lending in Hinds County, MS and Rankin County, MS"
    dc = {"metadata": {"counties": ["District of Columbia, District of Columbia"]}}
    assert text("lendsight", dc) == "See mortgage lending in District of Columbia, DC"


def test_share_text_is_plain():
    from justdata.shared.sharing.sources import share_text_dataexplorer, share_text_sight
    texts = [share_text_dataexplorer(_lender_result()), share_text_dataexplorer(_area_lending_result()),
             share_text_sight("bizsight", {"metadata": {"counties": ["Hinds County, Mississippi"]}})]
    for t in texts:
        assert "—" not in t and ";" not in t and not t.endswith(".")


# ---- stored on the share, used in tags and share links ------------------------------------

def test_share_text_stored_and_used_for_tags_and_links(env):
    from justdata.shared.sharing.store import get_share_store
    job_id, _ = _store_de_report(_area_lending_result(), report_type="area")
    body = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()
    token, links = body["token"], body["links"]
    blurb = "See mortgage lending activity in Ocala, FL"
    assert get_share_store().get(token)["share_text"] == blurb

    x = parse_qs(urlparse(links["x"]).query)
    assert x["text"] == [blurb]
    bsky = unquote(links["bluesky"].split("text=", 1)[1])
    assert bsky.startswith(blurb + " ") and bsky.split(" ")[-1].startswith("http")
    assert "text=" not in links["linkedin"] and "text=" not in links["facebook"]
    assert "?" in links["copy"] and " " not in links["copy"] and blurb not in unquote(links["copy"])

    head = _client(env["app"]).get(f"/s/{token}").get_data(as_text=True).split("</head>")[0]
    assert f'<meta property="og:description" content="{blurb}">' in head
    assert f'<meta name="twitter:description" content="{blurb}">' in head
    assert '<meta property="og:title" content="Area Report: Ocala, FL">' in head


def test_share_made_before_the_sentence_keeps_its_old_text(env):
    from justdata.shared.sharing import service
    from justdata.shared.sharing.store import get_share_store
    job_id, _ = _store_de_report()
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    get_share_store().update(token, {"share_text": None})
    service.clear_cache()
    head = _client(env["app"]).get(f"/s/{token}").get_data(as_text=True).split("</head>")[0]
    old = "Mortgage lending by Renasant Bank compared with peer lenders, from public HMDA data for 2022 to 2024."
    assert f'<meta property="og:description" content="{old}">' in head
    again = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()
    assert again["reused"] and parse_qs(urlparse(again["links"]["x"]).query)["text"] == ["Lender Report: Renasant Bank"]


# ---- Area Report preview: Table 2 ---------------------------------------------------------

def test_area_preview_uses_table_2():
    from justdata.shared.sharing.preview import first_table
    t = first_table("dataexplorer", _area_lending_result())
    assert t.heading == "Table 2: Originations by loan purpose"
    assert t.columns == ["Loan purpose", "2020", "2021", "2022", "2023", "2024"]
    assert t.rows == [["Home Purchase", "9,120", "10,455", "8,840", "7,311", "7,604"],
                      ["Refinance", "11,873", "9,310", "3,021", "1,450", "1,688"],
                      ["Home Equity", "1,204", "1,388", "1,690", "1,522", "1,471"]]
    assert t.source == "Source: HMDA, 2020 to 2024. Home equity is HMDA loan purposes 2 and 4."


def test_area_table_2_applications_and_one_purpose():
    from justdata.shared.sharing.preview import first_table
    r = _area_lending_result(filters={"actionTaken": "application"})
    assert first_table("dataexplorer", r).heading == "Table 2: Applications by loan purpose"
    r = _area_lending_result(filters={"loanPurpose": ["refinance"]})
    t = first_table("dataexplorer", r)
    assert t.heading == "Table 2: Originations for refinance" and [row[0] for row in t.rows] == ["Refinance"]
    r = _area_lending_result(filters={"loanPurpose": ["home-purchase", "home-equity"], "actionTaken": "application"})
    t = first_table("dataexplorer", r)
    assert t.heading == "Table 2: Applications by loan purpose"
    assert [row[0] for row in t.rows] == ["Home Purchase", "Home Equity"]


def test_area_table_2_missing_falls_back_to_table_1_then_logo(env):
    from justdata.shared.sharing.preview import build_preview, first_table
    r = _area_lending_result()
    r["report_data"] = {}
    assert first_table("dataexplorer", r).heading == "Table 1: Adult population by race and ethnicity"
    r["report_data"] = {"loan_purpose_over_time": [{"year": 2024, "Home Purchase": 0, "Refinance": 0, "Home Equity": 0}]}
    assert first_table("dataexplorer", r).heading == "Table 1: Adult population by race and ethnicity"
    r["historical_census_data"] = {}
    assert first_table("dataexplorer", r) is None and build_preview("dataexplorer", r, "Area Report") is None
    job_id, _ = _store_de_report(r, report_type="area")
    token = _create(_client(env["app"], "admin"), "dataexplorer", job_id).get_json()["token"]
    assert "justdata-logo-black.png" in _client(env["app"]).get(f"/s/{token}").get_data(as_text=True).split("</head>")[0]


# ---- subtitle on the preview image ------------------------------------------------------

def _band_rows(png):
    """How many pixel rows down the left edge are the header band and its cyan rule (6 rows)."""
    from PIL import Image
    img = Image.open(io.BytesIO(png)).convert("RGB")
    rows = 0
    for y in range(0, 300):
        r, g, b = img.getpixel((10, y))
        if not (b > 120 and r < 60):
            break
        rows += 1
    return rows


def test_subtitle_drawn_when_it_fits_and_dropped_when_not():
    from justdata.shared.sharing import preview
    t = preview.first_table("dataexplorer", _area_lending_result())
    plain = preview.render_png("Area Report: Ocala, FL", t)
    with_sub = preview.render_png("Area Report: Ocala, FL", t, "See mortgage lending activity in Ocala, FL")
    too_long = preview.render_png("Area Report: Ocala, FL", t, "See mortgage lending activity in " + "Somewhere, " * 20)
    assert _band_rows(plain) == preview.BAND_H + 7
    assert _band_rows(with_sub) == preview.BAND_SUBTITLE_H + 7 and with_sub != plain
    assert too_long == plain                       # never cut or shrunk: left out
    assert preview.SUBTITLE_PX >= 20


def test_build_preview_passes_the_sentence(env):
    from justdata.shared.sharing import preview
    job_id, _ = _store_de_report(_area_lending_result(), report_type="area")
    seen = {}
    real = preview.render_png

    def spy(title, table, subtitle=None):
        seen.update(title=title, heading=table.heading, subtitle=subtitle)
        return real(title, table, subtitle)

    import unittest.mock as um
    with um.patch.object(preview, "render_png", spy):
        _create(_client(env["app"], "admin"), "dataexplorer", job_id)
    assert seen == {"title": "Area Report: Ocala, FL", "heading": "Table 2: Originations by loan purpose",
                    "subtitle": "See mortgage lending activity in Ocala, FL"}

