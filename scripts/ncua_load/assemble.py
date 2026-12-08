"""Join geocoder results to cleaned branches, assign county and tract by cycle, build final frames.

Usage: python -I assemble.py <out_dir>
Reads branches_clean.parquet, financials_raw.parquet, geo/geo_<vintage>_<n>.csv, cbsa_to_county.csv.
Writes cu_branches_geo.parquet, cu_financials.parquet, assemble_report.json.

Tract and county vintage follow SOD and HMDA:
  cycle year <= 2021: 2010 tracts (Census2010_Current)
  2022 to 2023: 2020 tracts, Connecticut old counties (Census2020_Current)
  2024 on: 2020 tracts, Connecticut planning regions (Current_Current)
"""
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

OUT = Path(sys.argv[1])
LOADED_AT = datetime.now(timezone.utc).replace(microsecond=0)
rep = {}


def vintage_for(year: int) -> str:
    if year <= 2021:
        return 'Census2010_Current'
    if year <= 2023:
        return 'Census2020_Current'
    return 'Current_Current'


def load_geo(v: str) -> pd.DataFrame:
    recs = []
    paths = [p for d in ('geo', 'geo_retry', 'geo_retry2') for p in sorted((OUT / d).glob(f'geo_{v}_*.csv'))]
    for p in paths:
        for row in csv.reader(p.open(encoding='utf-8')):
            if not row or not row[0].isdigit():
                continue
            row += [''] * (12 - len(row))
            recs.append(row[:12])
    g = pd.DataFrame(recs, columns=['addr_id', 'input', 'match', 'match_type', 'matched_address', 'lonlat',
                                    'tiger_id', 'side', 'st', 'cty', 'tract', 'block'])
    g['addr_id'] = g.addr_id.astype(int)
    # A retry with the unit stripped replaces the first attempt only when it matched
    g = g.sort_values('match', key=lambda s: s.ne('Match'), kind='stable').drop_duplicates('addr_id')
    ok = g.match == 'Match'
    g['county_geo'] = (g.st + g.cty).where(ok & (g.st != ''))
    g['geoid11'] = (g.st + g.cty + g.tract).where(ok & (g.tract != ''))
    g['matched_zip'] = g.matched_address.str.extract(r'(\d{5})\s*$')[0]
    ll = g.lonlat.str.split(',', expand=True)
    g['lon'] = pd.to_numeric(ll[0], errors='coerce') if 0 in ll else None
    g['lat'] = pd.to_numeric(ll[1], errors='coerce') if 1 in ll else None
    rep[f'geocoder_{v}'] = {'returned': len(g), 'match': int(ok.sum()),
                            'exact': int((g.match_type == 'Exact').sum()),
                            'non_exact': int((g.match_type == 'Non_Exact').sum()),
                            'tie': int((g.match == 'Tie').sum()), 'no_match': int((g.match == 'No_Match').sum())}
    return g[['addr_id', 'match', 'match_type', 'county_geo', 'geoid11', 'matched_zip', 'lat', 'lon']]


b = pd.read_parquet(OUT / 'branches_clean.parquet')
geo = {v: load_geo(v) for v in ('Census2010_Current', 'Census2020_Current', 'Current_Current')}
# The Current_Current vintage still returns the old Connecticut counties. ACS2025_Current returns
# the planning regions, so Connecticut addresses for 2024 on take their result from it.
ct_paths = sorted((OUT / 'geo_ct').glob('geo_ACS2025_Current_*.csv'))
if ct_paths:
    recs = []
    for p in ct_paths:
        for row in csv.reader(p.open(encoding='utf-8')):
            if row and row[0].isdigit():
                recs.append((row + [''] * 12)[:12])
    ct = pd.DataFrame(recs, columns=['addr_id', 'input', 'match', 'match_type', 'matched_address', 'lonlat',
                                     'tiger_id', 'side', 'st', 'cty', 'tract', 'block'])
    ct['addr_id'] = ct.addr_id.astype(int)
    ok = ct.match == 'Match'
    ct['county_geo'] = (ct.st + ct.cty).where(ok & (ct.st != ''))
    ct['geoid11'] = (ct.st + ct.cty + ct.tract).where(ok & (ct.tract != ''))
    ct['matched_zip'] = ct.matched_address.str.extract(r'(\d{5})\s*$')[0]
    ll = ct.lonlat.str.split(',', expand=True)
    ct['lon'] = pd.to_numeric(ll[0], errors='coerce')
    ct['lat'] = pd.to_numeric(ll[1], errors='coerce')
    ct = ct[['addr_id', 'match', 'match_type', 'county_geo', 'geoid11', 'matched_zip', 'lat', 'lon']]
    cur_g = geo['Current_Current']
    geo['Current_Current'] = pd.concat([cur_g[~cur_g.addr_id.isin(ct.addr_id)], ct], ignore_index=True)
    rep['ct_acs2025_geocoded'] = {'sent': len(ct), 'match': int(ok.sum())}
b['vintage'] = b.year.map(vintage_for)

parts = []
for v, g in geo.items():
    part = b[b.vintage == v].merge(g, on='addr_id', how='left')
    parts.append(part)
b = pd.concat(parts, ignore_index=True)
# Point location from the current vintage (same address point across vintages)
cur = geo['Current_Current'][['addr_id', 'lat', 'lon']].rename(columns={'lat': 'lat_cur', 'lon': 'lon_cur'})
b = b.merge(cur, on='addr_id', how='left')

# Guam is 66010; the HUD table codes Guam ZIPs as 60010
b['county_fips_zip'] = b.county_fips_zip.replace({'60010': '66010'})

is_ct = b.PHYSICALADDRESSSTATECODE == 'CT'
old_ct = b.county_fips_name.str.match(r'^090(0|1)\d$', na=False)
region_ct = b.county_fips_name.str.match(r'^091\d0$', na=False)
# Name-derived county only counts where its Connecticut vintage fits the cycle
name_ok = b.county_fips_name.notna() & ~(is_ct & (((b.year >= 2024) & old_ct) | ((b.year <= 2023) & region_ct)))
# HUD ZIP table uses old Connecticut counties
zip_ok = b.county_fips_zip.notna() & ~(is_ct & (b.year >= 2024))
b['county_name_v'] = b.county_fips_name.where(name_ok)
b['county_zip_v'] = b.county_fips_zip.where(zip_ok)

# Accept a geocode when it is Exact, or when a Non_Exact match lands in the input ZIP
# or in the county given by NCUA's name or by the ZIP. Reject any geocode in another state.
matched = b.match == 'Match'
same_state = b.county_geo.str[:2] == b.state_fips
agrees = (b.matched_zip == b.zip5) | (b.county_geo == b.county_name_v) | (b.county_geo == b.county_zip_v)
accept = matched & same_state & ((b.match_type == 'Exact') | agrees)
# Pentagon offices: NCUA says DC, the building is in Arlington, VA
pentagon = b.zip5.isin(['20301', '20310', '20330', '20350']) & (b.county_geo == '51013')
accept = accept | (matched & pentagon)
b['geo_accept'] = accept
rep['geocode_rejected_other_state'] = int((matched & ~same_state & ~pentagon).sum())
rep['geocode_rejected_non_exact_disagree'] = int((matched & same_state & (b.match_type != 'Exact') & ~agrees & ~pentagon).sum())

b['county_fips'] = b.county_geo.where(accept)
b['county_fips_method'] = pd.Series('geocoder', index=b.index).where(accept)
fill = b.county_fips.isna() & b.is_us & b.county_name_v.notna()
b.loc[fill, 'county_fips'] = b.county_name_v
b.loc[fill, 'county_fips_method'] = 'ncua_name'
fill = b.county_fips.isna() & b.is_us & b.county_zip_v.notna()
b.loc[fill, 'county_fips'] = b.county_zip_v
b.loc[fill, 'county_fips_method'] = 'hud_zip_dominant'
# Guam is one county
fill = b.county_fips.isna() & (b.PHYSICALADDRESSSTATECODE == 'GU')
b.loc[fill, 'county_fips'] = '66010'
b.loc[fill, 'county_fips_method'] = 'state_single_county'
# ZIP written in the city field
hz = pd.read_csv(OUT / 'hud_zip_county.csv', dtype={'zip_code': str, 'county_geoid': str})
hz = hz.sort_values(['zip_code', 'res'], ascending=[True, False]).drop_duplicates('zip_code')
zip_cty = dict(zip(hz.zip_code, hz.county_geoid))
city_zip = b.PHYSICALADDRESSCITY.str.fullmatch(r'\d{5}')
fill = b.county_fips.isna() & b.is_us & city_zip & (b.zip5 == '')
b.loc[fill, 'county_fips'] = b.loc[fill, 'PHYSICALADDRESSCITY'].map(zip_cty)
b.loc[fill & b.county_fips.notna(), 'county_fips_method'] = 'hud_zip_dominant'
b['geoid11'] = b.geoid11.where(accept)
b['geocode_match'] = b.match_type.where(accept)
b['latitude'] = b.lat_cur.where(accept)
b['longitude'] = b.lon_cur.where(accept)

# Disagreements worth a look: accepted geocode vs NCUA name, same vintage
dis = accept & b.county_name_v.notna() & (b.county_geo != b.county_name_v)
b.loc[dis, 'qa_flags'] = (b.loc[dis, 'qa_flags'] + ';geocode_county_differs_from_ncua_name').str.strip(';')
rep['geocode_county_differs_from_ncua_name'] = int(dis.sum())

# Connecticut: every office carries both the old county and the planning region, every year.
# Tracts and towns nest in exactly one of each (L5, 2026-12-07 Connecticut session record).
# Address level: old county from the Census2020 geocode, region from the ACS2025 geocode.
def ct_codes(g, pattern):
    ok = (g.match == 'Match') & g.county_geo.str.match(pattern, na=False)
    return dict(zip(g.addr_id[ok], g.county_geo[ok]))


ct_old = ct_codes(geo['Census2020_Current'], r'^090[01]\d$')
ct_reg = ct_codes(geo['Current_Current'], r'^091\d0$')  # Connecticut ids were replaced by ACS2025 results
is_ct = b.PHYSICALADDRESSSTATECODE == 'CT'
b['ct_county_geoid5'] = b.addr_id.map(ct_old).where(is_ct)
b['ct_planning_region_geoid5'] = b.addr_id.map(ct_reg).where(is_ct)
b['ct_old_method'] = pd.Series('geocoder', index=b.index).where(b.ct_county_geoid5.notna())
b['ct_reg_method'] = pd.Series('geocoder', index=b.index).where(b.ct_planning_region_geoid5.notna())
# NCUA's own county name, when it names that kind of geography
for col, meth, pat in (('ct_county_geoid5', 'ct_old_method', r'^090[01]\d$'),
                       ('ct_planning_region_geoid5', 'ct_reg_method', r'^091\d0$')):
    fill = is_ct & b[col].isna() & b.county_fips_name.str.match(pat, na=False)
    b.loc[fill, col] = b.county_fips_name
    b.loc[fill, meth] = 'ncua_name'
# Town: the state's town crosswalk (169 towns, each in one old county and one region),
# then, for village names that are not towns, the code most geocoded offices with that name carry
xw = pd.read_csv(OUT / 'ct_crosswalk.csv', dtype=str).drop_duplicates('town')
town_old, town_reg = dict(zip(xw.town, xw.old_cty)), dict(zip(xw.town, xw.region))
b['_town'] = b.PHYSICALADDRESSCITY.str.upper().str.replace(r'[^A-Z ]', '', regex=True).str.strip()
for col, meth, tmap in (('ct_county_geoid5', 'ct_old_method', town_old),
                        ('ct_planning_region_geoid5', 'ct_reg_method', town_reg)):
    fill = is_ct & b[col].isna()
    b.loc[fill, col] = b.loc[fill, '_town'].map(tmap)
    b.loc[fill & b[col].notna(), meth] = 'ct_town'
for col, meth in (('ct_county_geoid5', 'ct_old_method'), ('ct_planning_region_geoid5', 'ct_reg_method')):
    src = b[is_ct & (b[meth] == 'geocoder')].drop_duplicates('addr_id')
    town = src.groupby('_town')[col].agg(lambda s: s.value_counts().index[0])
    fill = is_ct & b[col].isna()
    b.loc[fill, col] = b.loc[fill, '_town'].map(town)
    b.loc[fill & b[col].notna(), meth] = 'ct_place_name'
# ZIP: ZIP code areas from the crosswalk, where the ZIP sits in one old county and one region
zc = pd.read_csv(OUT / 'ct_zcta.csv', dtype=str)
zc_one = zc.groupby('zcta').filter(lambda d: d.old_cty.nunique() == 1 and d.region.nunique() == 1).drop_duplicates('zcta')
for col, meth, src in (('ct_county_geoid5', 'ct_old_method', 'old_cty'), ('ct_planning_region_geoid5', 'ct_reg_method', 'region')):
    fill = is_ct & b[col].isna()
    b.loc[fill, col] = b.loc[fill, 'zip5'].map(dict(zip(zc_one.zcta, zc_one[src])))
    b.loc[fill & b[col].notna(), meth] = 'ct_zip'
_xw_all = pd.read_csv(OUT / 'ct_crosswalk.csv', dtype=str)
pairs = set(zip(_xw_all.old_cty, _xw_all.region))  # the 19 (old county, region) pairs that occur
both = is_ct & b.ct_county_geoid5.notna() & b.ct_planning_region_geoid5.notna()
bad_pair = both & ~pd.Series([(o, r) in pairs for o, r in zip(b.ct_county_geoid5, b.ct_planning_region_geoid5)], index=b.index)
rep['ct_rows_with_pair_not_in_crosswalk'] = int(bad_pair.sum())
b.loc[bad_pair, 'qa_flags'] = (b.loc[bad_pair, 'qa_flags'] + ';ct_county_region_pair_not_in_crosswalk').str.strip(';')
# county_fips for Connecticut follows the cycle year: old county through 2023, region from 2024
ct_pick = pd.Series(None, index=b.index, dtype=object)
ct_meth = pd.Series(None, index=b.index, dtype=object)
early, late = is_ct & (b.year <= 2023), is_ct & (b.year >= 2024)
ct_pick[early], ct_meth[early] = b.ct_county_geoid5[early], b.ct_old_method[early]
ct_pick[late], ct_meth[late] = b.ct_planning_region_geoid5[late], b.ct_reg_method[late]
replace = is_ct & ct_pick.notna()
rep['ct_county_fips_changed_by_two_column_rule'] = int((replace & (b.county_fips != ct_pick)).sum())
b.loc[replace, 'county_fips'] = ct_pick[replace]
b.loc[replace, 'county_fips_method'] = ct_meth[replace].replace({'geocoder': 'geocoder', 'ct_town': 'ct_town'})
b['ct_geo_method'] = (b.ct_old_method.fillna('none') + '/' + b.ct_reg_method.fillna('none')).where(is_ct)
rep['ct_rows'] = int(is_ct.sum())
rep['ct_rows_missing_old_county'] = int((is_ct & b.ct_county_geoid5.isna()).sum())
rep['ct_rows_missing_region'] = int((is_ct & b.ct_planning_region_geoid5.isna()).sum())
rep['ct_geo_method_counts'] = {str(k): int(v) for k, v in b.ct_geo_method.value_counts().items()}

cb = pd.read_csv(OUT / 'cbsa_to_county.csv', dtype=str)
cbsa = dict(zip(cb.geoid5, cb.cbsa_code))
b['cbsa_code'] = b.county_fips.map(cbsa)
rep['county_fips_without_cbsa_row'] = sorted(b.loc[b.county_fips.notna() & b.cbsa_code.isna(), 'county_fips'].unique().tolist())


def yesno(s):
    return s.str.strip().str.lower().map({'yes': True, 'no': False, '1': True, '0': False, 'true': True, 'false': False})


def to_int(s):
    return pd.to_numeric(s.astype(str).str.strip().replace('', None), errors='coerce').astype('Int64')


cyc = pd.to_datetime(b.CYCLE_DATE.str.split(' ').str[0], format='%m/%d/%Y')
fin_raw = pd.read_parquet(OUT / 'financials_raw.parquet')
rssd = dict(zip(zip(fin_raw.cycle, fin_raw.CU_NUMBER.str.strip()), fin_raw.RSSD.str.strip()))
out_b = pd.DataFrame({
    'cu_number': to_int(b.CU_NUMBER),
    'rssd': to_int(pd.Series([rssd.get((c, u)) for c, u in zip(b.cycle, b.CU_NUMBER)], index=b.index)),
    'cycle_date': cyc.dt.date,
    'year': cyc.dt.year.astype('Int64'),
    'quarter': cyc.dt.quarter.astype('Int64'),
    'site_id': to_int(b.SITEID),
    'cu_name': b.CU_NAME,
    'site_name': b.SITENAME.replace('', None),
    'site_type_name': b.SITETYPENAME,
    'main_office': yesno(b.MAINOFFICE),
    'address_line1': b.PHYSICALADDRESSLINE1.replace('', None),
    'address_line2': b.PHYSICALADDRESSLINE2.replace('', None),
    'city': b.PHYSICALADDRESSCITY.replace('', None),
    'state': b.PHYSICALADDRESSSTATECODE.replace('', None),
    'zip5': b.zip5.replace('', None),
    'zip_raw': b.PHYSICALADDRESSPOSTALCODE.replace('', None),
    'county_name_ncua': b.COUNTY_NAME_NCUA.replace('', None),
    'country': b.PHYSICALADDRESSCOUNTRY.replace('', None),
    'county_fips': b.county_fips,
    'county_fips_method': b.county_fips_method,
    'ct_county_geoid5': b.ct_county_geoid5,
    'ct_planning_region_geoid5': b.ct_planning_region_geoid5,
    'ct_geo_method': b.ct_geo_method,
    'geoid11': b.geoid11,
    'tract_vintage': b.vintage.map({'Census2010_Current': '2010', 'Census2020_Current': '2020',
                                    'Current_Current': '2020_ct_planning_regions'}).where(b.geoid11.notna()),
    'geocode_match': b.geocode_match,
    'cbsa_code': b.cbsa_code,
    'latitude': b.latitude,
    'longitude': b.longitude,
    'street_used_for_geocode': b.street.where(b.geocodable),
    'qa_flags': b.qa_flags.replace('', None),
    'phone_number': b.PHONENUMBER.replace('', None),
    'atm': yesno(b.ATM),
    'drive_thru': yesno(b.DRIVETHRU),
    'loaded_at': LOADED_AT,
    'source_file': b.source_file,
})
out_b = out_b.sort_values(['year', 'quarter', 'cu_number', 'site_id']).reset_index(drop=True)

f = fin_raw
fcyc = pd.to_datetime(f.CYCLE_DATE.str.split(' ').str[0], format='%m/%d/%Y')
cu_type_label = {'1': 'Federal credit union (federally insured)', '2': 'State credit union, federally insured',
                 '3': 'State credit union, not federally insured'}
mdi = f.IS_MDI.str.strip().str.lower().map({'1': True, '0': False, 'true': True, 'false': False})
yo = to_int(f.YEAR_OPENED)
out_f = pd.DataFrame({
    'cu_number': to_int(f.CU_NUMBER),
    'rssd': to_int(f.RSSD.str.strip().replace('0', '')),
    'cycle_date': fcyc.dt.date,
    'year': fcyc.dt.year.astype('Int64'),
    'quarter': fcyc.dt.quarter.astype('Int64'),
    'cu_name': f.CU_NAME.str.strip(),
    'cu_type': f.CU_TYPE.str.strip(),
    'cu_type_label': f.CU_TYPE.str.strip().map(cu_type_label),
    'year_opened': yo.where(yo > 0),
    'low_income_designation': f.LIMITED_INC.str.strip().map({'1': True, '0': False}),
    'minority_depository_institution': mdi,
    'peer_group': to_int(f.PEER_GROUP),
    'street': f.STREET.str.strip().replace('', None),
    'city': f.CITY.str.strip().replace('', None),
    'state': f.STATE.str.strip().replace('', None),
    'zip5': f.ZIP_CODE.str.replace(r'\D', '', regex=True).str[:5].replace('', None),
    'main_office_county_fips': (f.STATE_CODE.str.strip().str.zfill(2) + f.COUNTY_CODE.str.strip().str.zfill(3))
                               .where((f.STATE_CODE.str.strip() != '') & (f.COUNTY_CODE.str.strip() != '')),
    'total_assets': f.total_assets.round().astype('Int64'),
    'total_loans_leases': f.total_loans_leases.round().astype('Int64'),
    'total_shares': f.total_shares.round().astype('Int64'),
    'total_shares_deposits': f.total_shares_deposits.round().astype('Int64'),
    'members': f.members.round().astype('Int64'),
    'net_worth': f.net_worth.round().astype('Int64'),
    'net_worth_ratio_pct': (f.net_worth_ratio_raw / 100).round(4),
    'first_lien_1_4_family': f.first_lien_1_4_family.round().astype('Int64'),
    'junior_lien_1_4_family': f.junior_lien_1_4_family.round().astype('Int64'),
    'other_real_estate': f.other_real_estate.round().astype('Int64'),
    'loans_to_shares_pct': (100 * f.total_loans_leases / f.total_shares_deposits.where(f.total_shares_deposits > 0)).round(2),
    'loaded_at': LOADED_AT,
    'source_file': f.source_file,
})
out_f = out_f.sort_values(['year', 'quarter', 'cu_number']).reset_index(drop=True)

out_b.to_parquet(OUT / 'cu_branches_geo.parquet', index=False)
out_f.to_parquet(OUT / 'cu_financials.parquet', index=False)
(OUT / 'assemble_report.json').write_text(json.dumps(rep, indent=1, default=str))
print(json.dumps(rep, indent=1, default=str))
