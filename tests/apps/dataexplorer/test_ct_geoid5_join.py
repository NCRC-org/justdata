"""Lender Report queries must use h.geoid5 and never match tracts on six digits.

The last six digits of a tract match tracts in every state, so a Connecticut loan
joined that way was copied into other states and the lender's volume was inflated.
de_hmda.geoid5 already holds the Connecticut planning region. Rows that cannot be
placed keep an old county code (09001 to 09015); they must not reach a metro.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DE = ROOT / "justdata/apps/dataexplorer"
FILES = [DE / "lender_analysis/core.py", DE / "lender_analysis/peer_volumes.py", DE / "sql_templates/peer_data.sql",
         DE / "lender_analysis/pushdown.py", ROOT / "scripts/dataexplorer/lender_pushdown_parity.py"]
OLD_RANGE = "BETWEEN '09001' AND '09015'"


def _text(path):
    return path.read_text(encoding="utf-8")


def _sql_block(source, name):
    """The triple-quoted SQL assigned to `name = f\"\"\"...\"\"\"`."""
    m = re.search(rf'{name}\s*=\s*f?"""(.*?)"""', source, re.S)
    assert m, f"{name} not found"
    return m.group(1)


def test_no_six_digit_tract_join_anywhere():
    for path in FILES:
        text = _text(path)
        assert ", 6, 6)" not in text, f"six digit tract match in {path.name}"
        assert "ct_tract" not in text, f"tract to shared.census join in {path.name}"
        assert "shared.census`" not in text, f"shared.census join in {path.name}"


def test_the_minority_quartile_join_uses_the_whole_tract_code_and_the_year():
    """The one census join (pushdown.py, 2026-12-17) matches the full 11 digit tract GEOID for the loan's own
    year, against one census row per year and tract, so a Connecticut loan can never be copied elsewhere."""
    from justdata.apps.dataexplorer.lender_analysis import pushdown
    from justdata.apps.lendsight.core import load_sql_template
    sql = pushdown.peer_query(load_sql_template(), {'action_taken': ['1']})
    assert "a.geoid = LPAD(CAST(tract_rows.tract_code AS STRING), 11, '0')" in sql
    assert "a.y = CAST(tract_rows.year AS INT64)" in sql and "GROUP BY y, geoid" in sql
    assert sql.count("JOIN") == 2 and sql.count("LEFT JOIN") == 2


def test_each_lender_query_reads_geoid5():
    core = _text(DE / "lender_analysis/core.py")
    volumes = _text(DE / "lender_analysis/peer_volumes.py")   # the peer volume query moved here, 2026-12-17
    for name in ("counties_query", "lender_loans_query", "hmda_county_state_query", "volume_query"):
        sql = _sql_block(volumes if name == "volume_query" else core, name)
        assert "h.geoid5" in sql, name
        assert "county_code" not in sql, f"{name} derives the region from county_code"
        assert "census_tract" not in sql, f"{name} reads the tract"


def test_peer_data_template_reads_geoid5():
    sql = _text(DE / "sql_templates/peer_data.sql")
    assert "h.geoid5 = CAST(c.geoid5 AS STRING)" in sql
    assert "county_code" not in sql and "census_tract" not in sql


def test_metro_table_joins_exclude_old_connecticut_counties():
    core = _text(DE / "lender_analysis/core.py")
    # Join of loans to the metro table.
    sql = _sql_block(core, "lender_loans_query")
    assert f"AND NOT (c.geoid5 {OLD_RANGE})" in sql
    # Peer data join.
    assert f"AND NOT (c.geoid5 {OLD_RANGE})" in _text(DE / "sql_templates/peer_data.sql")
    # Both lists of counties in the qualifying metros.
    pattern = re.compile(r"counties_in_cbsas_query = f\"\"\"(.*?)\"\"\"", re.S)
    blocks = pattern.findall(core)
    assert len(blocks) == 2
    for sql in blocks:
        assert f"NOT (geoid5 {OLD_RANGE})" in sql
    # The markets analyzed query counts counties per metro, with and without the selection.
    markets = _sql_block(core, "markets_sql")
    assert markets.count(f"NOT (geoid5 {OLD_RANGE})") == 2


def test_counties_query_leaves_out_unplaced_old_county_rows():
    sql = _sql_block(_text(DE / "lender_analysis/core.py"), "counties_query")
    assert f"NOT (h.geoid5 {OLD_RANGE})" in sql
