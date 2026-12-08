"""DataExplorer places Connecticut SOD branches in planning regions by tract.

SOD codes Connecticut branches by old county through 2023 and by region from
2024, so a join of geoid5 to shared.cbsa_to_county would send a pre-2024 branch
to an old county and its outdated metro. These tests check the generated SQL
(no BigQuery needed).
"""
import re
import inspect

from justdata.apps.dataexplorer import ct_branch_geo, data_utils
from justdata.apps.dataexplorer.lender_analysis import core as lender_core
from justdata.apps.dataexplorer.lender_background import records
from justdata.shared.utils import ct_geography


def _when_blocks(sql):
    """{region: set(tracts)} read back from the CASE expression."""
    out = {}
    for tracts, region in re.findall(r"IN \(([^)]*)\) THEN '(\d{5})'", sql):
        out[region] = set(re.findall(r"'(\d{11})'", tracts))
    return out


def test_expression_covers_every_region_tract_once():
    sql = ct_branch_geo.sod_region_geoid5_sql('s')
    blocks = _when_blocks(sql)
    assert set(blocks) == set(ct_geography.CT_PLANNING_REGIONS)
    for region, tracts in blocks.items():
        assert tracts == set(ct_geography.tracts_in(region))
    # a tract appears under one region only
    seen = [t for tracts in blocks.values() for t in tracts]
    assert len(seen) == len(set(seen))


def test_old_county_coded_tract_lands_in_its_region():
    old_tract = next(t for t, (oc, rg) in ct_geography._tracts()[0].items() if t.startswith(oc))
    _, region = ct_geography.tract_geographies(old_tract)
    assert old_tract in _when_blocks(ct_branch_geo.sod_region_geoid5_sql('s'))[region]


def test_non_connecticut_rows_keep_their_geoid5_and_connecticut_gets_null_without_tract():
    sql = ct_branch_geo.sod_region_geoid5_sql('s')
    assert sql.startswith("IF(STARTS_WITH(CAST(s.geoid5 AS STRING), '09'), CASE ")
    assert sql.endswith("ELSE NULL END, CAST(s.geoid5 AS STRING))")


def test_no_alias_form_for_unaliased_tables():
    sql = ct_branch_geo.sod_region_geoid5_sql('')
    assert 'CAST(geoid AS STRING)' in sql and ' .' not in sql and '(.' not in sql


class _FakeClient:
    def __init__(self):
        self.sql = []

    def query(self, sql, job_config=None):
        self.sql.append(sql)

        class _Job:
            def result(self_inner):
                return []
        return _Job()


def test_deposits_by_metro_places_branches_by_tract_for_every_year():
    for year in (2019, 2023, 2024, 2026):
        client = _FakeClient()
        records.deposits_vs_lending(client, '761806', 'LEI', year, min(year, 2025))
        sql = client.sql[0]
        assert 'xw.geoid5 = s.place_geoid5' in sql
        assert 'xw.geoid5 = s.geoid5' not in sql
        assert ct_branch_geo.sod_region_geoid5_sql('s') in sql
        # table choice is unchanged: latest year in sod, earlier years in sod_legacy
        assert (records.SOD_CURRENT if year >= records.SOD_LATEST_YEAR else records.SOD_LEGACY) in sql


def test_connecticut_branch_without_tract_is_in_the_total_but_in_no_market_row():
    client = _FakeClient()
    records.deposits_vs_lending(client, '761806', 'LEI', 2026, 2025)
    sql = client.sql[0]
    assert "NOT (s.place_geoid5 IS NULL AND STARTS_WITH(CAST(s.geoid5 AS STRING), '09'))" in sql
    assert 'SUM(deposits_000s) FROM br)' in sql


def test_branch_metro_geography_uses_tract_and_drops_old_county_rows():
    src = inspect.getsource(lender_core.run_lender_analysis)
    assert "ON {sod_region_geoid5_sql('b')} = CAST(c.geoid5 AS STRING)" in src
    assert "NOT (geoid5 BETWEEN '09001' AND '09015')" in src


def test_target_counties_query_uses_region_expression(monkeypatch):
    captured = {}
    monkeypatch.setattr(data_utils, 'get_bigquery_client', lambda *a, **k: object())

    def fake_execute(client, query):
        captured['q'] = query
        return [{'geoid': '09110'}, {'geoid': None}, {'geoid': '25025'}]
    monkeypatch.setattr(data_utils, 'execute_query', fake_execute)
    out = data_utils.get_lender_target_counties('761806', 2023)
    assert out == ['09110', '25025']  # no-tract Connecticut branch skipped
    assert ct_branch_geo.sod_region_geoid5_sql('') in captured['q']
