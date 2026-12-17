"""Validation checks from the brief, run on the final frames.

Usage: python -I validate.py <out_dir>
"""
import json
import sys
from pathlib import Path

import pandas as pd

OUT = Path(sys.argv[1])
b = pd.read_parquet(OUT / 'cu_branches_geo.parquet')
f = pd.read_parquet(OUT / 'cu_financials.parquet')
checks = json.loads((OUT / 'parse_checks.json').read_text())
res = {}

res['fin_dupes_cycle_cu'] = int(f.duplicated(['cycle_date', 'cu_number']).sum())
res['branch_dupes_cycle_cu_site'] = int(b.duplicated(['cycle_date', 'cu_number', 'site_id']).sum())
per = f.groupby('cycle_date').cu_number.nunique()
res['cus_per_cycle'] = {str(k): int(v) for k, v in per.items()}
res['cus_per_year_end_within_4000_6000'] = bool(per[[d for d in per.index if d.month == 12]].between(4000, 6000).all())
navy = f[f.cu_number == 5536].set_index('cycle_date').total_assets
res['navy_federal_assets'] = {str(k): int(v) for k, v in navy.items()}
res['navy_federal_cycles_over_100bn'] = int((navy > 100e9).sum())
res['navy_federal_cycles'] = int(len(navy))
res['fin_null_total_assets'] = int(f.total_assets.isna().sum())

r1 = {}
for cyc, c in checks.items():
    yr, mo = int(cyc[:4]), int(cyc[5:])
    d = pd.Timestamp(year=yr, month=mo, day=1) + pd.offsets.MonthEnd(0)
    nb = int((b.cycle_date == d.date()).sum())
    nf = int((f.cycle_date == d.date()).sum())
    r1[cyc] = {'fin_rows': nf, 'report1_foicu': c['report1']['FOICU.TXT'],
               'branch_rows_loaded': nb, 'report1_branch': c['report1']['BRANCH.TXT'],
               'branch_raw_rows': c['rows_branch']}
res['report1'] = r1

us = b[b.country == 'United States']
res['us_site_rows'] = int(len(us))
res['county_fips_rate_us'] = round(us.county_fips.notna().mean() * 100, 2)
res['county_method_counts'] = {str(k): int(v) for k, v in us.county_fips_method.value_counts(dropna=False).items()}
res['tract_rate_us'] = round(us.geoid11.notna().mean() * 100, 2)
res['tract_rate_us_by_year'] = {int(k): round(v * 100, 2) for k, v in us.groupby('year').geoid11.apply(lambda s: s.notna().mean()).items()}
res['county_rate_us_by_year'] = {int(k): round(v * 100, 2) for k, v in us.groupby('year').county_fips.apply(lambda s: s.notna().mean()).items()}
res['geocode_match_counts'] = {str(k): int(v) for k, v in us.geocode_match.value_counts(dropna=False).items()}
res['overseas_rows_with_county'] = int(b[(b.country != 'United States') & b.county_fips.notna()].shape[0])
res['tract_county_prefix_mismatch'] = int((us.geoid11.notna() & (us.geoid11.str[:5] != us.county_fips)).sum())
res['branch_rows_without_financial_row'] = int(len(b.merge(f[['cycle_date', 'cu_number']], how='left', indicator=True)
                                                  .query('_merge == "left_only"')))
res['main_offices_per_cu_gt1'] = int((b[b.main_office == True].groupby(['cycle_date', 'cu_number']).size() > 1).sum())
res['ct_county_codes_by_year'] = {int(y): sorted(s.dropna().unique().tolist())
                                  for y, s in us[us.state == 'CT'].groupby('year').county_fips}
ct = us[us.state == 'CT']
res['ct_rows'] = int(len(ct))
res['ct_missing_old_county'] = int(ct.ct_county_geoid5.isna().sum())
res['ct_missing_region'] = int(ct.ct_planning_region_geoid5.isna().sum())
res['ct_geo_method_counts'] = {str(k): int(v) for k, v in ct.ct_geo_method.value_counts().items()}
res['non_ct_rows_with_ct_columns'] = int(b[(b.state != 'CT') & (b.ct_county_geoid5.notna() | b.ct_planning_region_geoid5.notna())].shape[0])
res['ct_county_fips_matches_year_rule'] = bool((((ct.year <= 2023) & (ct.county_fips == ct.ct_county_geoid5)) |
                                                ((ct.year >= 2024) & (ct.county_fips == ct.ct_planning_region_geoid5))).all())
res['ct_offices_2025_by_old_county'] = {k: int(v) for k, v in ct[ct.year == 2025].ct_county_geoid5.value_counts().sort_index().items()}
res['ct_offices_2025_by_region'] = {k: int(v) for k, v in ct[ct.year == 2025].ct_planning_region_geoid5.value_counts().sort_index().items()}
res['net_worth_ratio_pct_range'] = [float(f.net_worth_ratio_pct.min()), float(f.net_worth_ratio_pct.median()), float(f.net_worth_ratio_pct.max())]

(OUT / 'validation.json').write_text(json.dumps(res, indent=1, default=str))
print(json.dumps(res, indent=1, default=str))
