#!/usr/bin/env python3
"""Live parity check: DataExplorer Area Report, old per-county-per-year loop vs the single query.

NOT a CI test (no test_ prefix; needs BigQuery credentials). Run by hand:

    python tests/apps/dataexplorer/area_single_query_parity_standalone.py --dry-run-only
    python tests/apps/dataexplorer/area_single_query_parity_standalone.py --cases casper,philly

LOCAL RUN NOTES
- BigQuery jobs cannot be created in project justdata-ncrc from a workstation, so jobs run in
  project hdma1-242116. Every SQL string is rewritten on the way out:
      `justdata-ncrc.dataexplorer.de_hmda`  ->  `hdma1-242116.justdata.de_hmda`
      FROM shared.cbsa_to_county (unqualified) -> `justdata-ncrc.shared.cbsa_to_county`
  Other justdata-ncrc tables (shared.census, shared.cbsa_to_county) are read cross-project.
- Query cache is switched off so timings and bytes billed are real. Every statement is dry-run
  first; the run stops if the running total would pass --budget-gb (default 300).
- The Census API housing lookup is memoised so the old and new builds read identical housing data.

What is compared, per case:
  1. OLD rows (per county, per year, through execute_mortgage_query_with_filters, as core.py did it)
     against NEW rows (execute_area_mortgage_query), as multisets (exact), plus row-order equality.
  2. build_area_report() on each row set, flattened to path -> value and compared value by value.
"""
import argparse
import collections
import math
import pickle
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import numpy as np
import pandas as pd
from google.cloud import bigquery

LOCAL_PROJECT = "hdma1-242116"
DE_HMDA_PROD = "`justdata-ncrc.dataexplorer.de_hmda`"
DE_HMDA_LOCAL = "`hdma1-242116.justdata.de_hmda`"

CASES = {
    # key: (label, geoids or cbsa, years)
    "casper": ("Casper, WY (Natrona County)", ["56025"], [2023, 2024, 2025]),
    "philly": ("Philadelphia metro, 4 counties", ["42017", "42045", "42091", "42101"], [2023, 2024, 2025]),
    "atlanta": ("Atlanta-Sandy Springs-Roswell, GA, all counties", "12060", [2025]),
    "chicago": ("Chicago-Naperville-Elgin, IL-IN, all counties", "16980", [2025]),
}


class Proxy:
    """BigQuery client in the local project: rewrites SQL, dry-runs first, tracks billing."""

    def __init__(self, budget_gb):
        self.client = bigquery.Client(project=LOCAL_PROJECT)
        self.budget = budget_gb * 1e9
        self.estimated = 0
        self.jobs = []
        self.phase_jobs = []
        self._justdata_instrumented = True

    def __getattr__(self, name):
        return getattr(self.client, name)

    def _rewrite(self, sql):
        sql = sql.replace(DE_HMDA_PROD, DE_HMDA_LOCAL)
        sql = re.sub(r"(?<![`.\w])shared\.cbsa_to_county", "`justdata-ncrc.shared.cbsa_to_county`", sql)
        return sql

    def query(self, sql, job_config=None, *a, **k):
        sql = self._rewrite(sql)
        cfg = job_config or bigquery.QueryJobConfig()
        cfg.use_query_cache = False
        dry = bigquery.QueryJobConfig(dry_run=True, use_query_cache=False,
                                      query_parameters=getattr(cfg, "query_parameters", None) or [])
        est = self.client.query(sql, job_config=dry).total_bytes_processed
        if self.estimated + est > self.budget:
            raise RuntimeError(f"Budget stop: {self.estimated/1e9:.1f} GB used, next query {est/1e9:.1f} GB")
        self.estimated += est
        job = self.client.query(sql, job_config=cfg)
        self.jobs.append((job, est))
        self.phase_jobs.append((job, est))
        return job

    def phase_start(self):
        self.phase_jobs = []

    def phase_stats(self):
        billed = sum((j.total_bytes_billed or 0) for j, _ in self.phase_jobs)
        est = sum(e for _, e in self.phase_jobs)
        return {"jobs": len(self.phase_jobs), "bytes_billed": billed, "bytes_estimated": est}


def install(proxy):
    import justdata.shared.utils.bigquery_client as bq
    import justdata.apps.dataexplorer.data_utils as de_du
    import justdata.apps.lendsight.data_utils as ls_du
    getter = lambda *a, **k: proxy
    bq.get_bigquery_client = getter
    de_du.get_bigquery_client = getter
    ls_du.get_bigquery_client = getter


def estimate_only(proxy, sql_template, county_names, years, loan_purpose):
    from justdata.apps.dataexplorer.data_utils import build_area_mortgage_query, resolve_county_states
    states = resolve_county_states(county_names)
    sql, params = build_area_mortgage_query(sql_template, states, years, loan_purpose, ['1'], ['1'],
                                            ['1', '2', '3', '4'], ['1'], True)
    dry = bigquery.QueryJobConfig(dry_run=True, use_query_cache=False, query_parameters=params)
    return proxy.client.query(proxy._rewrite(sql), job_config=dry).total_bytes_processed


def geoids_for(proxy, spec):
    if isinstance(spec, list):
        return spec
    sql = ("SELECT DISTINCT LPAD(CAST(geoid5 AS STRING),5,'0') g FROM `justdata-ncrc.shared.cbsa_to_county` "
           "WHERE CAST(cbsa_code AS STRING)=@c ORDER BY g")
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("c", "STRING", spec)])
    return [r.g for r in proxy.client.query(sql, job_config=cfg).result()]


def row_key(r):
    out = []
    for k in sorted(r):
        v = r[k]
        if isinstance(v, float):
            v = "nan" if math.isnan(v) else repr(v)
        out.append((k, v if not hasattr(v, "__float__") or isinstance(v, (int, str, bool)) else repr(v)))
    return tuple(out)


def compare_rows(old, new):
    co, cn = collections.Counter(map(row_key, old)), collections.Counter(map(row_key, new))
    only_old, only_new = co - cn, cn - co
    mism = sum(only_old.values()) + sum(only_new.values())
    # numeric-tolerance view: how many of the mismatching rows would match at 1e-9 relative
    def loose(k):
        return tuple((c, (round(float(v), 6) if isinstance(v, str) and re.fullmatch(r"-?\d+\.\d+(e-?\d+)?", v) else v)) for c, v in k)
    lo, ln = collections.Counter(map(loose, only_old.elements())), collections.Counter(map(loose, only_new.elements()))
    loose_mism = sum((lo - ln).values()) + sum((ln - lo).values())
    same_order = [row_key(r) for r in old] == [row_key(r) for r in new]
    return {"old_rows": len(old), "new_rows": len(new), "multiset_mismatches": mism,
            "mismatches_after_6dp_rounding": loose_mism, "same_row_order": same_order}


def flatten(obj, path=""):
    if isinstance(obj, pd.DataFrame):
        obj = obj.to_dict("records")
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from flatten(v, f"{path}/{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from flatten(v, f"{path}[{i}]")
    elif isinstance(obj, np.ndarray):
        yield from flatten(obj.tolist(), path)
    else:
        yield path, obj


def compare_reports(a, b):
    fa, fb = dict(flatten(a)), dict(flatten(b))
    keys = set(fa) | set(fb)
    mism, samples = 0, []
    for k in keys:
        if k not in fa or k not in fb:
            mism += 1
            samples.append((k, fa.get(k, "<missing>"), fb.get(k, "<missing>")))
            continue
        x, y = fa[k], fb[k]
        try:
            same = x == y or (pd.isna(x) and pd.isna(y))
        except (TypeError, ValueError):
            same = repr(x) == repr(y)
        if not same:
            mism += 1
            if len(samples) < 8:
                samples.append((k, x, y))
    return {"values_compared": len(keys), "mismatches": mism, "samples": samples}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="casper,philly,atlanta")
    ap.add_argument("--budget-gb", type=float, default=300)
    ap.add_argument("--dry-run-only", action="store_true")
    ap.add_argument("--years", help="override years, e.g. 2024,2025")
    args = ap.parse_args()

    proxy = Proxy(args.budget_gb)
    install(proxy)

    from justdata.apps.lendsight.core import load_sql_template
    from justdata.apps.dataexplorer.data_utils import (
        get_county_names_from_geoids, execute_mortgage_query_with_filters, execute_area_mortgage_query)
    from justdata.apps.dataexplorer.report_builder import coordinator
    from justdata.apps.dataexplorer.report_builder import build_area_report

    memo = {}
    real_housing = coordinator.fetch_acs_housing_data
    coordinator.fetch_acs_housing_data = lambda g, *a, **k: memo.setdefault(tuple(g), real_housing(g, *a, **k))

    template = load_sql_template()
    loan_purpose = ["purchase", "refinance", "equity"]
    filt = dict(action_taken=["1"], occupancy=["1"], total_units=["1", "2", "3", "4"], construction=["1"],
                exclude_reverse_mortgages=True)

    for key in args.cases.split(","):
        label, spec, years = CASES[key]
        if args.years:
            years = [int(y) for y in args.years.split(",")]
        geoids = geoids_for(proxy, spec)
        names = get_county_names_from_geoids(geoids)
        print(f"\n=== {label}: {len(names)} counties x {len(years)} years ===", flush=True)
        if args.dry_run_only:
            new_est = estimate_only(proxy, template, names, years, loan_purpose)
            print(f"  NEW single query dry run: {new_est/1e9:.2f} GB", flush=True)
            continue

        # OLD: exactly the loop core.py used to run
        proxy.phase_start()
        t0 = time.time()
        old = []
        for name in names:
            for year in years:
                old.extend(execute_mortgage_query_with_filters(template, name, year, loan_purpose, **filt))
        old_t, old_s = time.time() - t0, proxy.phase_stats()

        # NEW
        proxy.phase_start()
        t0 = time.time()
        new = execute_area_mortgage_query(template, names, years, loan_purpose, **filt)
        new_t, new_s = time.time() - t0, proxy.phase_stats()
        print(f"  OLD: {old_t:.1f}s, {old_s['jobs']} jobs, billed {old_s['bytes_billed']/1e9:.2f} GB, {len(old):,} rows")
        print(f"  NEW: {new_t:.1f}s, {new_s['jobs']} jobs, billed {new_s['bytes_billed']/1e9:.2f} GB, {len(new):,} rows")

        rows = compare_rows(old, new)
        print(f"  ROWS: {rows}")

        t0 = time.time()
        rep_old = build_area_report(hmda_data=[dict(r) for r in old], geoids=geoids, years=years,
                                    census_data={}, historical_census_data={}, action_taken=["1"])
        rep_new = build_area_report(hmda_data=[dict(r) for r in new], geoids=geoids, years=years,
                                    census_data={}, historical_census_data={}, action_taken=["1"])
        rc = compare_reports(rep_old, rep_new)
        print(f"  REPORT ({time.time()-t0:.0f}s to build both): values compared {rc['values_compared']:,}, "
              f"mismatches {rc['mismatches']}")
        for s in rc["samples"]:
            print("    ", s)

        pk = len(pickle.dumps(new))
        df = pd.DataFrame(new)
        print(f"  MEMORY: {len(new):,} rows x {len(df.columns)} cols; pickle {pk/1e6:.1f} MB; "
              f"DataFrame deep {df.memory_usage(deep=True).sum()/1e6:.1f} MB")
        del old, new, df, rep_old, rep_new

    print(f"\nTotal estimated scan: {proxy.estimated/1e9:.1f} GB")


if __name__ == "__main__":
    main()
