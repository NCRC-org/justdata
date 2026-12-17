"""Live parity check for the Lender Report pushdown. NOT part of CI.

Runs the NEW path (run_lender_analysis, which aggregates in BigQuery) and the OLD
path (batched tract level rows into Python, PeerRowFolder, report build) for the same
lender, geography, peers and years, and compares every value in the built report.

Local setup, as the earlier QA scripts did: BigQuery jobs cannot be created in project
justdata-ncrc from a workstation, so jobs run in hdma1-242116 and every reference to
the de_hmda table (justdata-ncrc.dataexplorer.de_hmda and justdata-ncrc.shared.de_hmda)
is rewritten to `hdma1-242116.justdata.de_hmda`. Other tables (shared.cbsa_to_county,
lendsight.lenders18) are read from justdata-ncrc. SELECT queries only.

Run from the repo root:
    python scripts/dataexplorer/lender_pushdown_parity.py small      # one metro, custom counties
    python scripts/dataexplorer/lender_pushdown_parity.py northshore # Loan CBSAs (metros with >= 1% of loans)
    python scripts/dataexplorer/lender_pushdown_parity.py navy       # nationwide, streamed (see below)
    python scripts/dataexplorer/lender_pushdown_parity.py northshore_purchase   # non-default: home purchase only
    python scripts/dataexplorer/lender_pushdown_parity.py small_applications    # non-default: applications, not originations

The filters, peers and counties used by the old path are read from what the new run
actually used (the parsed query filters, the peer and county parameters of its jobs).
Peer SELECTION is derived a second time by the OLD batched volume code (string built
query, 200 counties per batch, the old 50 to 200 percent rule and its fallbacks) and the
set of peer LEIs is compared.

For the nationwide case the old path would hold about 2 million peer rows, so the old
path folds each batch as it arrives (PeerRowFolder for peers; the same fold for the
subject lender and the all metros rows) and the script compares the folded frames, then
builds the report from each set of frames and compares the reports. For the other cases
the old path hands the raw tract rows to build_lender_report, exactly as it did before.

The Lender Report's lender background and Excel peer sheet are switched off for this
run: neither changed, and both add time unrelated to the rows being compared.
"""
import copy
import json
import math
import os
import re
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

import pandas as pd  # noqa: E402
from google.cloud import bigquery  # noqa: E402

from justdata.apps.dataexplorer import lender_report_builder as lrb  # noqa: E402
from justdata.apps.dataexplorer.lender_analysis import core, pushdown  # noqa: E402
from justdata.apps.dataexplorer.lender_analysis.filters import apply_filters_to_sql_template  # noqa: E402
from justdata.apps.dataexplorer.lender_analysis.peer_rows import PeerRowFolder, minority_quartile_for  # noqa: E402

# The old path's tract rows are grouped by minority quartile the way minority_quartile_check.py does it in
# Python (2026-12-17): each tract against its own area's cutoffs, worked out with numpy. Filled in main().
_QUARTILES = {'tracts': {}, 'cutoffs': {}}


def quartile_of(row):
    """The row's minority quartile: the group the SQL assigned, or for a raw tract row, the Python one."""
    if 'minority_quartile' in row:
        return row['minority_quartile']
    found = _QUARTILES['tracts'].get((int(row['year']), str(row.get('tract_code') or '').zfill(11)))
    return minority_quartile_for(found[1], _QUARTILES['cutoffs'].get((int(row['year']), found[0]))) if found else None
from justdata.apps.lendsight.data_utils import loan_purpose_param  # noqa: E402
import justdata.shared.utils.bigquery_client as bqmod  # noqa: E402

LOCAL_TABLE = 'hdma1-242116.justdata.de_hmda'
YEARS = [2023, 2024, 2025]

CASES = {
    # North Shore Bank of Commerce (Duluth): St. Louis and Carlton counties MN, Douglas County WI.
    'small': {'lender': {'name': 'North Shore Bank of Commerce', 'lei': '549300TWX5Q3V5VXNF89'},
              'geography_scope': 'custom', 'comparison_group': 'peers',
              'lenderAnalysis': {'customCounties': ['27137', '27017', '55031']}},
    # North Shore Bank (WI), metros holding at least 1% of its loans.
    'northshore': {'lender': {'name': 'North Shore Bank', 'lei': '254900PST6LLDPCKSN83'},
                   'geography_scope': 'loan_cbsas', 'comparison_group': 'peers'},
    # Non-default filters, in the report panel's own format (static/js/de_panel_payload.js).
    'northshore_purchase': {'lender': {'name': 'North Shore Bank', 'lei': '254900PST6LLDPCKSN83'},
                            'geography_scope': 'loan_cbsas', 'comparison_group': 'peers',
                            'filters': {'loanPurpose': ['home-purchase']}},
    'small_applications': {'lender': {'name': 'North Shore Bank of Commerce', 'lei': '549300TWX5Q3V5VXNF89'},
                           'geography_scope': 'custom', 'comparison_group': 'peers',
                           'lenderAnalysis': {'customCounties': ['27137', '27017', '55031']},
                           'filters': {'actionTaken': 'application'}},
    # NAVY FCU, nationwide (every county with its loans).
    'navy': {'lender': {'name': 'Navy Federal Credit Union', 'lei': '5493003GQDUH26DNNH17'},
             'geography_scope': 'all_cbsas', 'comparison_group': 'peers'},
}


# ---------------------------------------------------------------- client that logs jobs

class LoggingClient:
    """Runs jobs in hdma1-242116, points de_hmda at the local copy and logs every job."""

    def __init__(self):
        self.inner = bigquery.Client(project='hdma1-242116')
        self.log = []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def query(self, sql, job_config=None, **kw):
        sql = sql.replace('`justdata-ncrc.dataexplorer.de_hmda`', f'`{LOCAL_TABLE}`')
        sql = sql.replace('justdata-ncrc.dataexplorer.de_hmda', LOCAL_TABLE)
        sql = sql.replace('`justdata-ncrc.shared.de_hmda`', f'`{LOCAL_TABLE}`')
        sql = sql.replace('justdata-ncrc.shared.de_hmda', LOCAL_TABLE)
        sql = sql.replace('hdma1-242116.justdata.de_hmda` h', f'{LOCAL_TABLE}` h')
        started = time.time()
        job = self.inner.query(sql, job_config=job_config, **kw)
        entry = {'sql': sql, 'job': job, 'started': started, 'params': {}}
        for p in (getattr(job_config, 'query_parameters', None) or []):
            entry['params'][p.name] = list(p.values) if hasattr(p, 'values') else p.value
        self.log.append(entry)
        return job

    def stats(self, entry):
        job = entry['job']
        try:
            job.result()
        except Exception:
            pass
        return {'bytes_billed': job.total_bytes_billed,
                'seconds': round((job.ended - job.started).total_seconds(), 2) if job.ended and job.started else None}


# ---------------------------------------------------------------- deep compare

class Compare:
    def __init__(self):
        self.values = 0
        self.mismatches = []
        self.max_rel = 0.0

    def run(self, a, b, path='report'):
        if isinstance(a, pd.DataFrame):
            a = a.to_dict('records')
        if isinstance(b, pd.DataFrame):
            b = b.to_dict('records')
        if isinstance(a, dict):
            if not isinstance(b, dict) or set(a) != set(b):
                self._bad(path, f'keys differ: {sorted(set(a) ^ set(b)) if isinstance(b, dict) else type(b)}')
                return
            for k in a:
                self.run(a[k], b[k], f'{path}.{k}')
        elif isinstance(a, (list, tuple)):
            if not isinstance(b, (list, tuple)) or len(a) != len(b):
                self._bad(path, f'length {len(a)} vs {len(b) if hasattr(b, "__len__") else b}')
                return
            for i, (x, y) in enumerate(zip(a, b)):
                self.run(x, y, f'{path}[{i}]')
        else:
            self.values += 1
            na = a is None or (isinstance(a, float) and math.isnan(a))
            nb = b is None or (isinstance(b, float) and math.isnan(b))
            if na or nb:
                if na != nb:
                    self._bad(path, f'{a!r} vs {b!r}')
            elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
                rel = abs(a - b) / max(abs(a), abs(b), 1e-300) if a != b else 0.0
                self.max_rel = max(self.max_rel, rel)
                if rel > 1e-9:
                    self._bad(path, f'{a!r} vs {b!r}')
            elif a != b:
                self._bad(path, f'{a!r} vs {b!r}')

    def _bad(self, path, msg):
        self.mismatches.append(f'{path}: {msg}')

    def summary(self, label):
        print(f'  {label}: compared {self.values:,} values, {len(self.mismatches)} mismatches, '
              f'largest relative difference {self.max_rel:.3e}')
        for m in self.mismatches[:15]:
            print('     MISMATCH', m)


# ---------------------------------------------------------------- old path

def old_inner_sql(sql_template, where_geo_and, years, purpose):
    """The old string-built query: county list and years written into the text."""
    sql = sql_template.replace('WHERE h.county_state = @county', where_geo_and)
    sql = sql.replace('@county', "'all'")
    sql = sql.replace('AND h.activity_year = @year', f"AND h.activity_year IN ({', '.join(map(str, years))})")
    sql = sql.replace('@loan_purpose', f"'{purpose}'")
    return sql


def geo_clause(geoids, extra):
    arr = ', '.join(f"'{g}'" for g in geoids)
    return f"WHERE h.geoid5 IN UNNEST([{arr}])\n AND {extra}"


class Fold:
    """Streaming fold used by the nationwide case: sums and loan weighted averages by key."""

    def __init__(self, with_county=False):
        self.with_county = with_county
        self.g = {}

    def add_rows(self, rows):
        for r in rows:
            r = dict(r.items())
            key = (r.get('geoid5') if self.with_county else None, r.get('year'), r.get('loan_purpose'),
                   quartile_of(r))
            n = int(r.get('total_originations') or 0)
            g = self.g.setdefault(key, {'n': 0, 's': {}, 'w': {}})
            g['n'] += n
            for c, v in r.items():
                if c.startswith('avg_'):
                    g['w'][c] = g['w'].get(c, 0.0) + (float(v) * n if v is not None else 0.0)
                elif c.endswith('_originations') and c != 'total_originations' or c in ('total_loan_amount', 'loans_with_demographic_data'):
                    g['s'][c] = g['s'].get(c, 0) + (v or 0)

    def rows(self):
        out = []
        for (geo, year, purpose, band), g in self.g.items():
            row = {'year': year, 'loan_purpose': purpose, 'minority_quartile': band,
                   'total_originations': g['n'], **g['s']}
            if self.with_county:
                row['geoid5'] = geo
            for c, num in g['w'].items():
                row[c] = num / g['n'] if g['n'] else None
            out.append(row)
        return out


def old_path(case_inputs, client, stream):
    """Returns (subject_rows, peer_rows, all_metros_rows, timings)."""
    years, filters = case_inputs['years'], case_inputs['filters']
    purpose = loan_purpose_param(filters.get('loan_purpose'))
    template = apply_filters_to_sql_template(core.load_sql_template(), filters)
    geoids, leis, lei = case_inputs['geoids'], case_inputs['leis'], case_inputs['lei']
    by_county = case_inputs['by_county']
    times = {'subject_s': 0.0, 'peers_s': 0.0, 'all_metros_s': 0.0, 'bytes': 0, 'rows': {'subject': 0, 'peers': 0, 'all_metros': 0}}

    def run(sql, key):
        t = time.time()
        job = client.query(sql, job_config=bigquery.QueryJobConfig(use_query_cache=False))
        it = job.result()
        return job, it, t

    # subject, 100 counties per batch
    subj_fold = Fold(with_county=by_county)
    subj_raw = []
    for i in range(0, len(geoids), 100):
        batch = geoids[i:i + 100]
        sql = old_inner_sql(template, geo_clause(batch, f"h.lei = '{lei}'"), years, purpose)
        job, it, t = run(sql, 'subject')
        if stream:
            for r in it:
                times['rows']['subject'] += 1
                subj_fold.add_rows([r])
        else:
            rows = [dict(r.items()) for r in it]
            times['rows']['subject'] += len(rows)
            for r in rows:
                r['minority_quartile'] = quartile_of(r)
            subj_raw.extend(rows)
        times['subject_s'] += time.time() - t
        times['bytes'] += job.total_bytes_billed or 0

    # all metros, one query
    sql = old_inner_sql(template, f"WHERE h.lei = '{lei}'", years, purpose)
    job, it, t = run(sql, 'all_metros')
    metros_fold, metros_raw = {}, []
    if stream:
        for r in it:
            times['rows']['all_metros'] += 1
            k = (r.get('geoid5'), r.get('year'), r.get('loan_purpose'))
            metros_fold[k] = metros_fold.get(k, 0) + int(r.get('total_originations') or 0)
    else:
        metros_raw = [dict(r.items()) for r in it]
        times['rows']['all_metros'] = len(metros_raw)
    times['all_metros_s'] += time.time() - t
    times['bytes'] += job.total_bytes_billed or 0

    # peers, 100 counties per batch, folded as they arrive
    peer_folder = PeerRowFolder()
    leis_sql = "', '".join(leis)
    for i in range(0, len(geoids), 100):
        batch = geoids[i:i + 100]
        sql = old_inner_sql(template, geo_clause(batch, f"h.lei IN ('{leis_sql}')"), years, purpose)
        job, it, t = run(sql, 'peers')
        rows = [dict(r.items()) for r in it]
        for r in rows:
            r['minority_quartile'] = quartile_of(r)
        times['rows']['peers'] += len(rows)
        peer_folder.add(rows)
        rows = None
        times['peers_s'] += time.time() - t
        times['bytes'] += job.total_bytes_billed or 0

    if stream:
        subject_rows = subj_fold.rows()
        metros_rows = [{'geoid5': k[0], 'year': k[1], 'loan_purpose': k[2], 'total_originations': v}
                       for k, v in metros_fold.items()]
    else:
        subject_rows, metros_rows = subj_raw, metros_raw
    return subject_rows, peer_folder.rows(), metros_rows, times


def _old_clauses(qf):
    """The filter clauses exactly as the old core.py built them for the volume query."""
    def one_or_in(col, values):
        return f"{col} = '{values[0]}'" if len(values) == 1 else f"{col} IN ('" + "', '".join(values) + "')"
    total_units = qf.get('total_units', ['1', '2', '3', '4'])
    if total_units == ['5+']:
        units = "(h.total_units IS NOT NULL AND h.total_units NOT IN ('1','2','3','4'))"
    else:
        units = one_or_in('h.total_units', total_units)
    reverse = "(h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')" if qf.get('exclude_reverse_mortgages', True) else "1=1"
    return [one_or_in('h.action_taken', qf.get('action_taken', ['1'])),
            one_or_in('h.occupancy_type', qf.get('occupancy', ['1'])), units,
            one_or_in('h.construction_method', qf.get('construction', ['1'])),
            one_or_in('h.loan_type', qf.get('loan_type', ['1', '2', '3', '4'])), reverse]


def old_volume_sql(batch, qf, years, comparison_group):
    """The string-built peer-selection volume query text, written independently of pushdown.py.
    It matches h.geoid5 directly, as core.py does now."""
    type_filter = {'banks': "AND (LOWER(l.type_name) LIKE '%bank%' OR LOWER(l.type_name) LIKE '%affiliate%')",
                   'credit_unions': "AND LOWER(l.type_name) LIKE '%credit union%'",
                   'mortgage': "AND LOWER(l.type_name) LIKE '%mortgage%'"}.get(comparison_group, '')
    arr = ', '.join(f"'{g}'" for g in batch)
    act, occ, units, cons, ltype, rev = _old_clauses(qf)
    return f"""
    SELECT h.lei, SUM(h.loan_amount) as total_volume, l.type_name
    FROM `justdata-ncrc.shared.de_hmda` h
    LEFT JOIN `justdata-ncrc.lendsight.lenders18` l ON h.lei = l.lei
    WHERE h.geoid5 IN UNNEST([{arr}])
      AND h.activity_year IN ({', '.join(map(str, years))})
      AND {act} AND {occ} AND {units} AND {cons} AND {ltype} AND {rev}
      {type_filter}
    GROUP BY h.lei, l.type_name"""


def old_peer_selection(client, inputs, comparison_group='peers'):
    """The old way: 200 counties per batch, volumes summed in Python, then the old peer rule
    (50 to 200 percent of the subject's volume; else 25 to 400 percent, largest 20; else the
    20 largest). Returns (peer LEIs, volumes by LEI, seconds)."""
    geoids, qf, years, lei = inputs['geoids'], inputs['filters'], inputs['years'], inputs['lei']
    volumes = {}
    t = time.time()
    for i in range(0, len(geoids), 200):
        for r in client.query(old_volume_sql(geoids[i:i + 200], qf, years, comparison_group)).result():
            if r['lei']:
                volumes[r['lei']] = volumes.get(r['lei'], 0) + r['total_volume']
    seconds = time.time() - t
    subject = volumes[lei]
    others = {k: v for k, v in volumes.items() if k != lei}
    if comparison_group == 'peers':
        peers = [k for k, v in others.items() if subject * 0.5 <= v <= subject * 2.0]
        if not peers:
            wide = sorted(((k, v) for k, v in others.items() if subject * 0.25 <= v <= subject * 4.0),
                          key=lambda kv: -kv[1])[:20]
            peers = [k for k, _ in wide] or [k for k, _ in sorted(others.items(), key=lambda kv: -kv[1])[:20]]
    else:
        peers = list(others)
    return peers, volumes, seconds


# ---------------------------------------------------------------- main

class Recorder:
    def __init__(self):
        self.updates = []

    def update_progress(self, step, pct, msg, *a, **k):
        self.updates.append((step, pct, msg))

    def complete(self, success=True, error=None):
        self.updates.append(('complete', 100 if success else -1, error or 'done'))


def main(case_name):
    wizard = copy.deepcopy(CASES[case_name])
    wizard['years'] = YEARS
    wizard['filters'] = wizard.get('filters', {})
    client = LoggingClient()
    from minority_quartile_check import census_universe
    _QUARTILES['tracts'], _QUARTILES['cutoffs'], _ = census_universe(bigquery.Client(project='hdma1-242116'), YEARS)

    # Local setup: jobs in hdma1-242116, de_hmda local, background and peer sheet off.
    core.get_bigquery_client = lambda *a, **k: client
    bqmod.get_bigquery_client = lambda *a, **k: client
    import justdata.apps.dataexplorer.lender_background as lb
    lb.build_lender_background = lambda *a, **k: {}
    core._generate_peer_data_sheet_for_excel = lambda *a, **k: []

    captured = {}
    real_parse = core.parse_lender_wizard_parameters

    def capture_parse(data):
        out = real_parse(data)
        captured['query_filters'] = copy.deepcopy(out[4])
        return out
    core.parse_lender_wizard_parameters = capture_parse
    real_build = core.build_lender_report

    def capture(**kw):
        captured['kwargs'] = kw
        out = real_build(**kw)
        captured['report'] = copy.deepcopy(out)
        return out
    core.build_lender_report = capture

    print(f'== {case_name}: {wizard["lender"]["name"]} ({wizard["geography_scope"]}), years {YEARS}')
    progress = Recorder()
    t0 = time.time()
    result = core.run_lender_analysis(wizard, None, progress)
    new_wall = time.time() - t0
    if not result.get('success'):
        print('NEW PATH FAILED:', result.get('error'))
        return 1
    print(f'NEW path run_lender_analysis wall {new_wall:.1f}s (includes geography and peer selection steps)')
    print('  progress steps:', [(p[1], p[2][:60]) for p in progress.updates][:40])

    # Inputs the new path used, read back from its own jobs.
    def find(pred):
        return [e for e in client.log if pred(e['params'], e['sql'])]
    peers_job = find(lambda p, s: 'leis' in p and 'geoids' in p)[0]
    subject_job = find(lambda p, s: 'subject_lei' in p and 'geoids' in p and 'leis' not in p)[0]
    metros_job = find(lambda p, s: 'subject_lei' in p and 'geoids' not in p)[0]
    volume_job = find(lambda p, s: 'geoids' in p and 'subject_lei' not in p and 'leis' not in p and 'lenders18' in s)[0]
    new_stats = {k: client.stats(e) for k, e in
                 [('subject', subject_job), ('peers', peers_job), ('all_metros', metros_job), ('volumes', volume_job)]}
    new_rows = {'subject': captured['kwargs']['subject_hmda_data'], 'peers': captured['kwargs']['peer_hmda_data'],
                'all_metros': captured['kwargs']['all_metros_data']}
    for k in ('subject', 'peers', 'all_metros', 'volumes'):
        n = len(new_rows[k]) if k in new_rows else '-'
        print(f'  NEW {k}: {new_stats[k]["seconds"]}s query time, {(new_stats[k]["bytes_billed"] or 0) / 1e9:.2f} GB billed, rows returned {n}')

    inputs = {
        'years': YEARS, 'filters': captured['query_filters'],   # what the run actually used
        'geoids': subject_job['params']['geoids'], 'leis': peers_job['params']['leis'],
        'lei': subject_job['params']['subject_lei'], 'by_county': wizard['geography_scope'] == 'custom',
        'volume_sql': volume_job['sql'],
    }
    print('  filters used:', json.dumps(inputs['filters'], sort_keys=True))
    print(f'  geography: {len(inputs["geoids"])} counties, {len(inputs["leis"])} peers')

    # Peer selection derived independently by the OLD batched code, compared with what the new run used.
    old_peers, old_vol, vol_s = old_peer_selection(client, inputs, wizard.get('comparison_group', 'peers'))
    new_vol = {}
    for r in client.inner.query(volume_job['sql'], job_config=bigquery.QueryJobConfig(query_parameters=pushdown.query_params(
            years=YEARS, loan_purpose='all', geoids=inputs['geoids']))).result():
        if r['lei']:
            new_vol[r['lei']] = new_vol.get(r['lei'], 0) + r['total_volume']
    vc = Compare()
    vc.run(old_vol, new_vol, 'volumes')
    print(f'  peer selection by the old batched code: {vol_s:.1f}s')
    vc.summary('volumes (LEIs %d old / %d new)' % (len(old_vol), len(new_vol)))
    same_peers = set(old_peers) == set(inputs['leis']) and len(old_peers) == len(inputs['leis'])
    print(f'  PEER LEI SET: old code selected {len(old_peers)}, new run used {len(inputs["leis"])}, '
          f'identical sets: {same_peers}')
    if not same_peers:
        print('     only old:', sorted(set(old_peers) - set(inputs['leis']))[:10],
              'only new:', sorted(set(inputs['leis']) - set(old_peers))[:10])

    # Old path
    stream = case_name == 'navy'
    t0 = time.time()
    subj_old, peers_old, metros_old, times = old_path(inputs, client, stream)
    old_wall = time.time() - t0
    print(f'OLD path (batched rows into Python{", streamed" if stream else ""}): wall {old_wall:.1f}s, '
          f'{times["bytes"] / 1e9:.2f} GB billed (cache off), rows returned {times["rows"]}')
    print(f'  OLD subject {times["subject_s"]:.1f}s, all metros {times["all_metros_s"]:.1f}s, peers {times["peers_s"]:.1f}s')

    # Compare the frames the report reads
    kw = captured['kwargs']
    def keyed(rows, with_county):
        out = {}
        for r in rows:
            k = (r.get('geoid5') if with_county else None, str(r['year']), str(r['loan_purpose']),
                 quartile_of(r))
            if k in out:
                raise SystemExit(f'DUPLICATE KEY in a frame (would have been overwritten): {k}')
            out[k] = r
        return out
    drop = {'year', 'loan_purpose', 'tract_minority_population_percent', 'minority_quartile', 'geoid5'}

    def clean(framed):
        return {str(k): {x: y for x, y in v.items() if x not in drop} for k, v in framed.items()}
    if True:
        c = Compare()
        c.run(clean(keyed(peers_old, False)), clean(keyed(new_rows['peers'], False)), 'peer frame')
        c.summary('peer frame (old PeerRowFolder vs new SQL fold)')
        if stream:
            subj_frame = subj_old
        else:  # fold the raw tract rows the way the SQL does, for a frame-level comparison
            f = Fold(inputs['by_county'])
            f.add_rows(subj_old)
            subj_frame = f.rows()
        c = Compare()
        c.run(clean(keyed(subj_frame, inputs['by_county'])), clean(keyed(new_rows['subject'], inputs['by_county'])), 'subject frame')
        c.summary('subject frame (old rows folded vs new SQL fold)')
        c = Compare()
        def metro_keys(rows):
            out = {}
            for r in rows:
                k = (r['geoid5'], str(r['year']), str(r['loan_purpose']))
                if k in out:
                    raise SystemExit(f'DUPLICATE KEY in all metros rows: {k}')
                out[k] = int(r['total_originations'] or 0)
            return out
        ma, mb = metro_keys(_fold_metros(metros_old)), metro_keys(new_rows['all_metros'])
        c.run(ma, mb, 'all metros')
        c.summary('all metros frame (by county, year, purpose)')

    # Build the report from the old inputs and compare with the new one
    old_kwargs = dict(kw)
    old_kwargs.update(subject_hmda_data=subj_old, peer_hmda_data=peers_old, all_metros_data=metros_old, progress_tracker=None)
    t0 = time.time()
    old_report = real_build(**old_kwargs)
    print(f'  old report build {time.time() - t0:.1f}s')
    c = Compare()
    c.run(old_report, captured['report'], 'report_data')
    c.summary('REPORT DATA (old inputs vs new inputs)')

    # Excel All Metros sheet
    from justdata.apps.dataexplorer.lender_analysis.formatters import _format_all_metros_for_excel
    old_excel = _format_all_metros_for_excel(pd.DataFrame(metros_old), YEARS, core.PROJECT_ID, client)
    c = Compare()
    # Metros with equal loan counts are listed in input row order, which differs between the
    # paths (the new query is ordered by county). Compare by CBSA code.
    def by_cbsa(rows):
        out = {}
        for r in rows:
            if r['CBSA Code'] in out:
                raise SystemExit(f"DUPLICATE CBSA in the Excel sheet: {r['CBSA Code']}")
            out[r['CBSA Code']] = r
        return out
    c.run(by_cbsa(old_excel), by_cbsa(result['all_metros_data']), 'all_metros_excel')
    c.summary('EXCEL all metros sheet')
    return 0


def _fold_metros(rows):
    df = pd.DataFrame(rows)
    return df.groupby(['geoid5', 'year', 'loan_purpose'], dropna=False)['total_originations'].sum().reset_index().to_dict('records')


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in CASES:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
