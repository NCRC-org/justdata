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
