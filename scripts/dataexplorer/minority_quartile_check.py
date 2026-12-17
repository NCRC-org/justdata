"""Live check of the Lender Report's neighborhood minority groups. NOT part of CI.

pushdown.py assigns each loan's tract to a minority quartile of its own area inside BigQuery
(MINORITY_QUARTILE_SQL and the CTEs around it). This script works the same groups out a second
way, in Python, from the raw census rows and the raw tract level loan rows, and compares:

  1. every census row is one per year and tract (the join cannot multiply a loan);
  2. the cutoffs, worked out with numpy for every area and year, give the same group for every
     loan as the SQL does (count per year, loan purpose and group must match exactly);
  3. no loan is lost or added in the lender's counties: the grouped query's total equals the raw
     rows' total there, by year and loan purpose. Raw rows with no county (geoid5) cannot be sent to
     the county-filtered report query, so they are left out of both sides and counted separately.
     Loans in no group are only those the rules leave out.

Run from the repo root (SELECT queries only; jobs run in hdma1-242116, as the other QA scripts do):
    python scripts/dataexplorer/minority_quartile_check.py                 # three default lenders
    python scripts/dataexplorer/minority_quartile_check.py LEI [LEI ...]
Exit code 0 when every check passes.
"""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

import numpy as np  # noqa: E402
from google.cloud import bigquery  # noqa: E402

from justdata.apps.dataexplorer.lender_analysis import pushdown  # noqa: E402
from justdata.apps.dataexplorer.lender_analysis.peer_rows import minority_quartile_for  # noqa: E402
from justdata.apps.lendsight.core import load_sql_template  # noqa: E402

JOB_PROJECT = 'hdma1-242116'
YEARS = [2022, 2023, 2024]
FILTERS = {'action_taken': ['1'], 'occupancy': ['1'], 'total_units': ['1', '2', '3', '4'],
           'construction': ['1'], 'exclude_reverse_mortgages': True}
DEFAULT_LEIS = {
    '549300VJQJVZKJBDWS17': 'Total Mortgage Services (Connecticut and many states)',
    '549300FGXN1K3HLB1R50': 'Rocket Mortgage (nationwide)',
}


def area_key(geoid: str, msamd) -> str:
    msamd = (msamd or '').strip()
    if not msamd:
        return None
    return f'{geoid[:2]}-99999' if msamd == '99999' else msamd


def census_universe(client, years):
    """{(year, geoid): (area, share)} for valid tracts, and {(year, area): cutoffs}, worked out in Python."""
    union = ' UNION ALL '.join(
        f"SELECT CAST(year AS INT64) y, LPAD(CAST(geoid AS STRING), 11, '0') g, msamd, "
        f"minority_population s, total_persons p FROM `{t}`" for t in pushdown.CENSUS_YEAR_TABLES)
    sql = f"SELECT * FROM ({union}) WHERE y IN UNNEST(@years)"
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter('years', 'INT64', years)])
    rows = list(client.query(sql, job_config=cfg).result())
    seen = defaultdict(int)
    for r in rows:
        seen[(r.y, r.g)] += 1
    dupes = {k: n for k, n in seen.items() if n > 1}
    tracts, shares = {}, defaultdict(list)
    for r in rows:
        if r.p is None or r.p <= 0 or r.g.endswith('999999') or r.s is None or not (0 <= r.s <= 100):
            continue
        area = area_key(r.g, r.msamd)
        if area is None:
            continue
        tracts[(r.y, r.g)] = (area, float(r.s))
        shares[(r.y, area)].append(float(r.s))
    cutoffs = {k: {'q25': float(np.percentile(v, 25)), 'q50': float(np.percentile(v, 50)),
                   'q75': float(np.percentile(v, 75))} for k, v in shares.items()}
    return tracts, cutoffs, dupes


def raw_rows(client, lei, years):
    """The shared template's tract level rows for one lender, every county it lends in, unaggregated."""
    inner = pushdown._prepare_template(load_sql_template(), "WHERE h.lei = @subject_lei", FILTERS)
    inner = pushdown.strip_trailing_order_by(inner)
    params = pushdown.query_params(years=years, loan_purpose='all', subject_lei=lei)
    return [dict(r.items()) for r in client.query(inner, job_config=bigquery.QueryJobConfig(
        query_parameters=params)).result()]


def grouped_rows(client, lei, years, geoids):
    sql = pushdown.subject_query(load_sql_template(), FILTERS)
    params = pushdown.query_params(years=years, loan_purpose='all', geoids=geoids, subject_lei=lei)
    return [dict(r.items()) for r in client.query(sql, job_config=bigquery.QueryJobConfig(
        query_parameters=params)).result()]


def check(client, lei, label, tracts, cutoffs):
    raw = raw_rows(client, lei, YEARS)
    geoids = sorted({r['geoid5'] for r in raw if r.get('geoid5')})
    expected = defaultdict(int)
    for r in raw:
        key = (int(r['year']), str(r['loan_purpose']))
        if r.get('geoid5') not in geoids:
            continue
        found = tracts.get((int(r['year']), str(r['tract_code'] or '').zfill(11)))
        group = minority_quartile_for(found[1], cutoffs.get((int(r['year']), found[0]))) if found else None
        expected[key + (group,)] += int(r['total_originations'])
    got, got_totals = defaultdict(int), defaultdict(int)
    for r in grouped_rows(client, lei, YEARS, geoids):
        key = (int(r['year']), str(r['loan_purpose']))
        got[key + (r['minority_quartile'],)] += int(r['total_originations'])
        got_totals[key] += int(r['total_originations'])
    in_counties = defaultdict(int)
    for k, n in expected.items():
        in_counties[k[:2]] += n
    problems = []
    for k in sorted(set(expected) | set(got), key=str):
        if expected.get(k, 0) != got.get(k, 0):
            problems.append(f'group {k}: python {expected.get(k, 0)}, BigQuery {got.get(k, 0)}')
    for k in sorted(set(in_counties) | set(got_totals), key=str):
        if in_counties.get(k, 0) != got_totals.get(k, 0):
            problems.append(f'total {k}: raw rows {in_counties.get(k, 0)}, grouped query {got_totals.get(k, 0)}')
    loans = sum(got_totals.values())
    ungrouped = sum(n for k, n in got.items() if k[2] is None)
    by_group = defaultdict(int)
    for k, n in got.items():
        by_group[k[2]] += n
    print(f'\n{label} ({lei}): {loans:,} loans in {len(geoids)} counties, {len(raw):,} tract rows')
    print('  share by group: ' + ', '.join(f'{g or "none"} {100 * n / loans:.1f}%' for g, n in
                                          sorted(by_group.items(), key=lambda x: str(x[0]))))
    print(f'  loans in no group: {ungrouped:,} ({100 * ungrouped / loans:.2f}%)')
    no_county = sum(int(r['total_originations']) for r in raw if not r.get('geoid5'))
    print(f'  raw loans with no county, outside the comparison: {no_county:,}')
    print('  ' + ('PASS' if not problems else 'FAIL'))
    for p in problems[:20]:
        print('   ', p)
    return not problems


def main(argv):
    client = bigquery.Client(project=JOB_PROJECT)
    tracts, cutoffs, dupes = census_universe(client, YEARS)
    print(f'census: {len(tracts):,} usable tract rows in {len(cutoffs):,} area-years for {YEARS}')
    ok = True
    if dupes:
        ok = False
        print(f'FAIL: {len(dupes)} census year and tract pairs appear more than once, e.g. {list(dupes)[:3]}')
    else:
        print('census rows: one per year and tract (PASS)')
    leis = {lei: lei for lei in argv} if argv else DEFAULT_LEIS
    for lei, label in leis.items():
        ok = check(client, lei, label, tracts, cutoffs) and ok
    print('\nALL CHECKS PASS' if ok else '\nSOME CHECKS FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
