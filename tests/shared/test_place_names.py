"""County and state pickers (QA round 2, 2026-12-04).

- Puerto Rico municipio names showed Mac Roman mojibake from
  shared.cbsa_to_county ("Bayam—n" for Bayamón).
- The BranchSight state list had a bogus "Moore County metropolitan
  government": one county_state value has a comma in the county name
  ("Lynchburg, Moore County metropolitan government, Tennessee"), and the
  state was read as the text after the first comma, not the last.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from justdata.shared.utils.mojibake import repair_place_name

ROOT = Path(__file__).resolve().parents[2] / "justdata"


@pytest.mark.parametrize("stored, shown", [
    ("Bayam—n Municipio", "Bayamón Municipio"),
    ("MayagŸez Municipio", "Mayagüez Municipio"),
    ("A–asco Municipio", "Añasco Municipio"),
    ("R’o Grande Municipio", "Río Grande Municipio"),
    ("San Germ‡n Municipio", "San Germán Municipio"),
    ("Ca–on City, CO", "Cañon City, CO"),
    ("Doña Ana County", "Doña Ana County"),      # already right: unchanged
    ("Cook County", "Cook County"),
    (None, None),
])
def test_repair_place_name(stored, shown):
    assert repair_place_name(stored) == shown


def test_metros_file_has_no_mojibake():
    data = json.loads((ROOT / "apps/dataexplorer/static/data/metros.json").read_text(encoding="utf-8"))
    names = [m["name"] for m in data["metros"]]
    assert "San Juan-Bayamón-Caguas, PR" in names and "Mayagüez, PR" in names
    assert all(repair_place_name(n) == n for n in names)


@pytest.mark.parametrize("app, url", [
    ("branchsight", "/branchsight/counties-by-state/72"),
    ("lendsight", "/lendsight/counties-by-state/72"),
])
def test_county_picker_labels_are_repaired_and_values_kept(monkeypatch, app, url):
    rows = [SimpleNamespace(county_state="Bayam—n Municipio, Puerto Rico", geoid5="72021",
                            state_fips="72", county_fips="021"),
            SimpleNamespace(county_state="Lynchburg, Moore County metropolitan government, Tennessee",
                            geoid5="47127", state_fips="47", county_fips="127")]

    class Client:
        def query(self, sql, *a, **k):
            return SimpleNamespace(result=lambda: rows)
    import justdata.shared.utils.bigquery_client as bq
    monkeypatch.setattr(bq, "get_bigquery_client", lambda *a, **k: Client())
    from justdata.main.app import create_app
    flask_app = create_app()
    flask_app.config["TESTING"] = True
    c = flask_app.test_client()
    with c.session_transaction() as s:
        s["user_type"] = "staff"
        s["firebase_user"] = {"uid": "t", "email": "t@example.org", "email_verified": True}
    out = c.get(url).get_json()
    assert out[0]["county_name"] == "Bayamón Municipio"
    assert out[0]["name"] == "Bayam—n Municipio, Puerto Rico"   # the value still matches the table
    assert out[1]["county_name"] == "Lynchburg, Moore County metropolitan government"
    assert out[1]["state_name"] == "Tennessee"


def test_state_lists_read_the_state_after_the_last_comma():
    for rel in ("apps/branchsight/data_utils.py", "apps/branchmapper/data_utils.py",
                "apps/branchsight/blueprint.py", "apps/lendsight/blueprint.py", "apps/bizsight/blueprint.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "SPLIT(county_state, ',')[SAFE_OFFSET(1)]" not in src, rel
        assert "ARRAY_REVERSE(SPLIT(county_state, ','))[SAFE_OFFSET(0)]" in src, rel


def test_lendsight_picker_label_uses_the_repaired_name():
    js = (ROOT / "shared/web/static/js/lendsight/ls_page.js").read_text(encoding="utf-8")
    assert "countyLabel: function (c) { return c.county_name ?" in js


# --- 2026-12-09: every garbled name found in shared.cbsa_to_county and de_hmda,
# with the official Census spelling, and the District of Columbia label.
from justdata.shared.utils.geo_data import county_label, place_in_text, place_label, place_with_state_abbr

GARBLED_TO_OFFICIAL = [
    ("A\u2013asco Municipio", "Añasco Municipio"),
    ("A\u2013asco Municipio, Puerto Rico", "Añasco Municipio, Puerto Rico"),
    ("Bayam\u2014n Municipio", "Bayamón Municipio"),
    ("Bayam\u2014n Municipio, Puerto Rico", "Bayamón Municipio, Puerto Rico"),
    ("Can\u2014vanas Municipio", "Canóvanas Municipio"),
    ("Can\u2014vanas Municipio, Puerto Rico", "Canóvanas Municipio, Puerto Rico"),
    ("Cata\u2013o Municipio", "Cataño Municipio"),
    ("Cata\u2013o Municipio, Puerto Rico", "Cataño Municipio, Puerto Rico"),
    ("Ca\u2013on City, CO", "Cañon City, CO"),
    ("Comer\u2019o Municipio", "Comerío Municipio"),
    ("Comer\u2019o Municipio, Puerto Rico", "Comerío Municipio, Puerto Rico"),
    ("Do\u2013a Ana County", "Doña Ana County"),
    ("Do\u2013a Ana County, New Mexico", "Doña Ana County, New Mexico"),
    ("Espa\u2013ola, NM", "Española, NM"),
    ("Gu\u2021nica Municipio", "Guánica Municipio"),
    ("Gu\u2021nica Municipio, Puerto Rico", "Guánica Municipio, Puerto Rico"),
    ("Juana D\u2019az Municipio", "Juana Díaz Municipio"),
    ("Juana D\u2019az Municipio, Puerto Rico", "Juana Díaz Municipio, Puerto Rico"),
    ("Las Mar\u2019as Municipio", "Las Marías Municipio"),
    ("Las Mar\u2019as Municipio, Puerto Rico", "Las Marías Municipio, Puerto Rico"),
    ("Lo\u2019za Municipio", "Loíza Municipio"),
    ("Lo\u2019za Municipio, Puerto Rico", "Loíza Municipio, Puerto Rico"),
    ("Manat\u2019 Municipio", "Manatí Municipio"),
    ("Manat\u2019 Municipio, Puerto Rico", "Manatí Municipio, Puerto Rico"),
    ("Mayag\u0178ez Municipio", "Mayagüez Municipio"),
    ("Mayag\u0178ez Municipio, Puerto Rico", "Mayagüez Municipio, Puerto Rico"),
    ("Mayag\u0178ez, PR", "Mayagüez, PR"),
    ("Pe\u2013uelas Municipio", "Peñuelas Municipio"),
    ("Pe\u2013uelas Municipio, Puerto Rico", "Peñuelas Municipio, Puerto Rico"),
    ("Rinc\u2014n Municipio", "Rincón Municipio"),
    ("Rinc\u2014n Municipio, Puerto Rico", "Rincón Municipio, Puerto Rico"),
    ("R\u2019o Grande Municipio", "Río Grande Municipio"),
    ("R\u2019o Grande Municipio, Puerto Rico", "Río Grande Municipio, Puerto Rico"),
    ("San Germ\u2021n Municipio", "San Germán Municipio"),
    ("San Germ\u2021n Municipio, Puerto Rico", "San Germán Municipio, Puerto Rico"),
    ("San Germ\u2021n, PR", "San Germán, PR"),
    ("San Juan-Bayam\u2014n-Caguas, PR", "San Juan-Bayamón-Caguas, PR"),
    ("San Sebasti\u2021n Municipio", "San Sebastián Municipio"),
    ("San Sebasti\u2021n Municipio, Puerto Rico", "San Sebastián Municipio, Puerto Rico"),
]


@pytest.mark.parametrize("stored, official", GARBLED_TO_OFFICIAL)
def test_every_garbled_name_reads_as_the_official_name(stored, official):
    assert place_label(stored) == official


@pytest.mark.parametrize("stored, shown, in_text", [
    ("District of Columbia, District of Columbia", "Washington, DC", "DC"),
    ("District of Columbia, DC", "Washington, DC", "DC"),
    ("District of Columbia", "Washington, DC", "DC"),
    ("Washington, D.C.", "Washington, DC", "DC"),                 # NCRC style: no periods
    ("Washington, Washington", "Washington, Washington", "Washington, Washington"),
    ("Washington County, Maryland", "Washington County, Maryland", "Washington County, Maryland"),
    ("New York, New York", "New York, New York", "New York, New York"),
    ("Washington-Arlington-Alexandria, DC-VA-MD-WV", "Washington-Arlington-Alexandria, DC-VA-MD-WV",
     "Washington-Arlington-Alexandria, DC-VA-MD-WV"),
    ("Cook County, Illinois", "Cook County, Illinois", "Cook County, Illinois"),
    ("Doña Ana County, New Mexico", "Doña Ana County, New Mexico", "Doña Ana County, New Mexico"),
    (None, "", ""),
])
def test_place_label_and_place_in_text(stored, shown, in_text):
    """Washington, DC in titles and on first mention, DC in later sentences (Jay, 2026-12-09)."""
    assert place_label(stored) == shown
    assert place_in_text(stored) == in_text


def test_county_label_and_share_titles_name_dc_as_washington():
    assert county_label("District of Columbia", "District of Columbia") == "Washington, DC"
    assert county_label("Cook County", "Illinois") == "Cook County, Illinois"
    assert place_with_state_abbr("District of Columbia, District of Columbia") == "Washington, DC"
    assert place_with_state_abbr("Hinds County, Mississippi") == "Hinds County, MS"


def test_lendsight_pdf_census_chart_finds_census_data_by_display_name():
    from justdata.apps.lendsight import pdf_charts
    census = {"District of Columbia, District of Columbia": {"time_periods": {"census2020": {
        "year": "2020 Census", "demographics": {"total_population": 689545, "white_percentage": 38.0,
                                                "black_percentage": 41.0, "hispanic_percentage": 11.0,
                                                "asian_percentage": 5.0}}}}}
    assert pdf_charts.render_census_demographics_chart(census, ["Washington, DC"]) is not None


def test_picker_search_ignores_accents():
    import shutil, subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    js = ROOT / "apps/dataexplorer/static/js/de_picker.js"
    script = ("global.window=global;require(process.argv[1]);const P=global.DEPicker;"
              "const items=[{n:'San Juan-Bayam\\u00f3n-Caguas, PR'},{n:'Do\\u00f1a Ana County, New Mexico'},{n:'Las Cruces, NM'}];"
              "process.stdout.write(JSON.stringify(['bayamon','dona ana','BAYAMÓN'].map(t=>P.rank(t,items,i=>[i.n]).map(i=>i.n))));")
    out = json.loads(subprocess.run([node, "-e", script, str(js)], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    assert out == [["San Juan-Bayamón-Caguas, PR"], ["Doña Ana County, New Mexico"], ["San Juan-Bayamón-Caguas, PR"]]


def test_branchsight_csv_is_marked_utf8():
    import pandas as pd
    from justdata.apps.branchsight.blueprint import download_csv
    from justdata.main.app import create_app
    with create_app().test_request_context():
        resp = download_csv({"summary": pd.DataFrame([{"County": "Bayamón Municipio, Puerto Rico", "Branches": 3}])}, {})
    body = resp.get_data()
    assert body.startswith(b"\xef\xbb\xbf") and "Bayamón".encode("utf-8") in body
    assert "charset=utf-8" in resp.headers["Content-Type"]


def test_bizsight_dc_text_does_not_compare_dc_with_itself():
    """DC is its own state: no "against 19,312 in DC" beside DC's own 19,312."""
    from justdata.apps.bizsight.ai_analysis import build_facts
    result = {'comparison_table': [{'Metric': 'Total Loans', 'County (2025)': '19,312',
                                    'State (2025)': '19,312', 'National (2025)': '8,567,144'}],
              'county_summary_table': [], 'top_lenders_table': [], 'hhi_by_year': []}
    dc = build_facts(result, 'Washington, DC', 'District of Columbia', [2025])
    cook = build_facts(result, 'Cook County, Illinois', 'Illinois', [2025])
    keys = lambda fs: {f.id for f in fs.facts}
    assert not any(k.startswith('compare.state.') for k in keys(dc))
    assert any(k.startswith('compare.state.') for k in keys(cook))
    assert dc.place == 'DC'
