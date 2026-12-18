"""Live check of the Lender Report's peer selection. NOT part of CI.

For each lender, over the counties it lends in and the report's five years, this script checks:

  1. Same counts: every lender's loan count in the peer selection query (peer_volumes.py) equals
     the count the report's own data query (the LendSight template the report adds up) gives
     for that lender, by year and loan purpose. Peers are chosen on the numbers the report shows.
  2. Right peers: the 50% to 200% rule, and the widening to 25% to 400% (the 20 largest, ties by
     LEI) when no lender falls in the band, worked out again here in plain Python, picks exactly
     the peers the report's code picks, for every year and loan purpose.
  3. Same each run: selecting twice, from rows in a different order, gives the same peers.
  4. The report reads the chosen peers: the peer data query, run for each peer set, returns
     exactly those peers' loans, and the subject data query returns the subject's.
  5. Coverage: every lender has loans and peers, and at least one lender uses the widened range.
  6. Time: how long the selection query, the data queries and the Excel peer sheet queries take for each lender size.

Run from the repo root (SELECT queries only; jobs run in hdma1-242116, as the other QA scripts do):
    python scripts/dataexplorer/peer_selection_check.py            # four lenders, small to nationwide
    python scripts/dataexplorer/peer_selection_check.py LEI [LEI ...]
Exit code 0 when every check passes.
"""
import os
import random
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from google.cloud import bigquery  # noqa: E402

from justdata.apps.dataexplorer.config import PROJECT_ID  # noqa: E402
from justdata.apps.dataexplorer.lender_analysis import peer_volumes, pushdown  # noqa: E402
from justdata.apps.dataexplorer.lender_analysis import peers_by_purpose as pbp  # noqa: E402
from justdata.apps.dataexplorer.lender_analysis.formatters import _generate_peer_data_sheet_for_excel  # noqa: E402
from justdata.apps.dataexplorer.shared.filters import loan_purpose_param  # noqa: E402
from justdata.apps.lendsight.core import load_sql_template  # noqa: E402

JOB_PROJECT = 'hdma1-242116'
YEARS = [2021, 2022, 2023, 2024, 2025]
PURPOSES = ['purchase', 'refinance', 'equity']
CODE_TO_PURPOSE = {'1': 'purchase', '31': 'refinance', '32': 'refinance', '2': 'equity', '4': 'equity'}
# The Lender Report's default filters (wizard defaults).
FILTERS = {'action_taken': ['1'], 'occupancy': ['1'], 'total_units': ['1', '2', '3', '4'],
           'construction': ['1'], 'loan_type': ['1', '2', '3', '4'], 'exclude_reverse_mortgages': True,
           'lien_status': 'first', 'loan_purpose': PURPOSES}
DEFAULT_LEIS = {
    '549300TWX5Q3V5VXNF89': 'North Shore Bank of Commerce (small)',
    '254900Q6YS0NMCYAH669': 'Tompkins Community Bank (regional)',
    'N8T7HW55LK5D2ORCKP39': 'First National Bank of Pennsylvania (multi-state)',
    '5493003GQDUH26DNNH17': 'Navy Federal Credit Union (nationwide)',
    '549300FGXN1K3HLB1R50': 'Rocket Mortgage (nationwide; refinance 2021 to 2023 uses the widened range)',
}


def run(client, sql, params):
    t = time.time()
    rows = [dict(r.items()) for r in client.query(sql, job_config=bigquery.QueryJobConfig(
        query_parameters=params, use_query_cache=False)).result()]
    return rows, time.time() - t


def counties_of(client, lei):
    rows, _ = run(client, f"""SELECT DISTINCT geoid5 FROM `{PROJECT_ID}.shared.de_hmda`
        WHERE lei = @lei AND activity_year IN UNNEST(@years) AND geoid5 IS NOT NULL""",
                  [bigquery.ScalarQueryParameter('lei', 'STRING', lei),
                   bigquery.ArrayQueryParameter('years', 'INT64', YEARS)])
    return sorted(r['geoid5'] for r in rows)


def report_counts(client, geoids):
    """{(lei, purpose, year): loans} from the report's own data template, for every lender."""
    inner = pushdown._prepare_template(load_sql_template(), "WHERE h.geoid5 IN UNNEST(@geoids)", FILTERS)
    inner = pushdown.strip_trailing_order_by(inner)
    sql = (f"SELECT lei, year, loan_purpose, SUM(total_originations) AS n FROM (\n{inner}\n) "
           "GROUP BY 1, 2, 3")
    rows, secs = run(client, sql, pushdown.query_params(years=YEARS, loan_purpose=loan_purpose_param(PURPOSES),
                                                         geoids=geoids))
    out = defaultdict(int)
    for r in rows:
        out[(r['lei'], CODE_TO_PURPOSE[str(r['loan_purpose'])], int(r['year']))] += int(r['n'])
    return out, secs


def independent_peers(counts_by_lei, subject):
    """The published rule, written again here: 50% to 200% of the subject's loans; if nobody, 25% to 400%,
    the 20 largest, ties by LEI. counts_by_lei is {lei: loans} for one year and purpose."""
    s = counts_by_lei.get(subject, 0)
    if s <= 0:
        return set()
    others = {lei: n for lei, n in counts_by_lei.items() if lei.upper() != subject.upper()}
    band = {lei for lei, n in others.items() if 0.5 * s <= n <= 2 * s}
    if band:
        return band
    wide = sorted(((lei, n) for lei, n in others.items() if 0.25 * s <= n <= 4 * s), key=lambda t: (-t[1], t[0].upper()))
    return {lei for lei, _ in wide[:20]}


def check(client, lei, label):
    problems = []
    geoids = counties_of(client, lei)
    if not geoids:
        print(f'\n{label} ({lei}): no loans in {YEARS}\n  FAIL')
        return False, 0
    sel_sql = peer_volumes.peer_volume_sql(PROJECT_ID, FILTERS, 'peers', PURPOSES)
    params = pushdown.query_params(years=YEARS, loan_purpose=loan_purpose_param(PURPOSES), geoids=geoids, subject_lei=lei)
    vol_rows, sel_secs = run(client, sel_sql, params)
    volumes, by_year = peer_volumes.fold_volume_rows(vol_rows, PURPOSES)

    # 1. same counts as the report's own query
    report, _ = report_counts(client, geoids)
    sel = defaultdict(int)
    for p in PURPOSES:
        for y, by_lei in by_year[p].items():
            for x, v in by_lei.items():
                sel[(x, p, y)] += v['loans']
    diffs = [(k, sel.get(k, 0), report.get(k, 0)) for k in set(sel) | set(report) if sel.get(k, 0) != report.get(k, 0)]
    if diffs:
        problems.append(f'{len(diffs)} lender-year-purpose counts differ from the report query, e.g. {diffs[:3]}')

    # 2. right peers, and 3. the same peers from rows in another order
    chosen = pbp.select_peers_by_purpose_year(by_year, volumes, lei, PURPOSES, YEARS, 'peers', None, 0.5, 2.0)
    shuffled = vol_rows[:]
    random.Random(7).shuffle(shuffled)
    v2, by_year2 = peer_volumes.fold_volume_rows(shuffled, PURPOSES)
    again = pbp.select_peers_by_purpose_year(by_year2, v2, lei, PURPOSES, YEARS, 'peers', None, 0.5, 2.0)
    cells, widened = 0, 0
    for p in PURPOSES:
        for y in YEARS:
            counts = {x: v['loans'] for x, v in by_year[p].get(y, {}).items()}
            mine = independent_peers(counts, lei)
            theirs = set(chosen[p]['by_year'][y]['leis'])
            if mine != theirs:
                problems.append(f'{p} {y}: code picked {len(theirs)} peers, the rule gives {len(mine)}; '
                                f'only in code {sorted(theirs - mine)[:3]}, only in rule {sorted(mine - theirs)[:3]}')
            if set(again[p]['by_year'][y]['leis']) != theirs:
                problems.append(f'{p} {y}: a second selection from reordered rows picked different peers')
            cells += 1
            widened += chosen[p]['by_year'][y]['strategy'] == 'expanded'

    # 4. the data queries read exactly the chosen peers and the subject
    template = load_sql_template()
    data_secs = 0.0
    for cell in pbp.peer_cells(chosen, PURPOSES, YEARS):
        rows, secs = run(client, pushdown.peer_query(template, FILTERS), pushdown.query_params(
            years=cell['years'], loan_purpose=loan_purpose_param(cell['purposes']), geoids=geoids, leis=cell['leis']))
        data_secs += secs
        got = defaultdict(int)
        for r in rows:
            got[(CODE_TO_PURPOSE[str(r['loan_purpose'])], int(r['year']))] += int(r['total_originations'])
        for (p, y) in cell['cells']:
            want = sum(report.get((x, p, y), 0) for x in cell['leis'])
            if got.get((p, y), 0) != want:
                problems.append(f'peer data {p} {y}: {got.get((p, y), 0)} loans read, the chosen peers have {want}')
    rows, secs = run(client, pushdown.subject_query(template, FILTERS), pushdown.query_params(
        years=YEARS, loan_purpose=loan_purpose_param(PURPOSES), geoids=geoids, subject_lei=lei))
    data_secs += secs
    got = defaultdict(int)
    for r in rows:
        got[(CODE_TO_PURPOSE[str(r['loan_purpose'])], int(r['year']))] += int(r['total_originations'])
    for p in PURPOSES:
        for y in YEARS:
            if got.get((p, y), 0) != report.get((lei, p, y), 0):
                problems.append(f'subject data {p} {y}: {got.get((p, y), 0)} read, {report.get((lei, p, y), 0)} expected')

    if not any(report.get((lei, p, y), 0) for p in PURPOSES for y in YEARS):
        problems.append('the subject has no loans in the report query, so nothing was tested')
    # The Excel peer data sheet's queries, as the report runs them (up to MAX_PEER_QUERIES at once).
    sheet_groups = [{'leis': g['leis'], 'purpose': p, 'years': sorted(y for (pp, y) in g['cells'] if pp == p)}
                    for g in pbp.peer_cells(chosen, PURPOSES, YEARS) for p in g['purposes']]
    t = time.time()
    pbp.fetch_peer_rows(sheet_groups, lambda g: _generate_peer_data_sheet_for_excel(
        lei, g['leis'], g['years'], geoids, dict(FILTERS, loan_purpose=[g['purpose']]), PROJECT_ID, client))
    sheet_secs = time.time() - t
    peers = {x for p in PURPOSES for x in chosen[p]['leis']}
    if not peers:
        problems.append('no peers were chosen in any year or purpose, so nothing was tested')
    print(f'\n{label} ({lei}): {len(geoids)} counties, {len(volumes[PURPOSES[0]]) and len({x for p in PURPOSES for x in volumes[p]})} lenders there')
    print(f'  peers: {len(peers)} distinct across {cells} year-purpose cells; {widened} cells used the widened range')
    print(f'  time: peer selection query {sel_secs:.1f}s; subject and peer data queries {data_secs:.1f}s, one after '
          f'another (cache off); Excel peer sheet {len(sheet_groups)} queries {sheet_secs:.1f}s, up to '
          f'{pbp.MAX_PEER_QUERIES} at once (the report runs these alongside its own queries)')
    print('  ' + ('PASS' if not problems else 'FAIL'))
    for line in problems[:15]:
        print('   ', line)
    return not problems, widened


def main(argv):
    client = bigquery.Client(project=JOB_PROJECT)
    leis = {lei: lei for lei in argv} if argv else DEFAULT_LEIS
    ok, widened_total = True, 0
    for lei, label in leis.items():
        passed, widened = check(client, lei, label)
        ok, widened_total = ok and passed, widened_total + widened
    if not widened_total:
        ok = False
        print('\nFAIL: no lender used the widened 25% to 400% range, so that path was not tested on live data')
    print('\nALL CHECKS PASS' if ok else '\nSOME CHECKS FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
