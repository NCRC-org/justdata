"""Clean NCUA branch addresses and derive county FIPS from name and ZIP.

Usage: python -I clean.py <out_dir>
Reads out_dir/branches_raw.parquet, out_dir/county_centroids.csv, out_dir/hud_zip_county.csv.
Writes out_dir/branches_clean.parquet, out_dir/geocode_input.csv, out_dir/clean_report.json.
"""
import json
import re
import sys
import unicodedata
from pathlib import Path

import pandas as pd

OUT = Path(sys.argv[1])
b = pd.read_parquet(OUT / 'branches_raw.parquet')
for c in b.columns:
    b[c] = b[c].astype(str).str.strip()
rep = {'rows_in': len(b)}

# 1. exact duplicate rows
dup = b.duplicated()
rep['exact_duplicates_dropped'] = int(dup.sum())
b = b[~dup].copy()
rep['dup_key_after_drop'] = int(b.duplicated(['cycle', 'CU_NUMBER', 'SITEID']).sum())

b['year'] = b.cycle.str[:4].astype(int)
b['is_us'] = b.PHYSICALADDRESSCOUNTRY.str.upper().isin(['UNITED STATES', 'USA', 'US'])
rep['overseas_site_rows'] = int((~b.is_us).sum())
flags = {i: [] for i in b.index}


def flag(mask, name):
    for i in b.index[mask]:
        flags[i].append(name)
    rep[f'flag_{name}'] = int(mask.sum())


# 2. ZIP
z = b.PHYSICALADDRESSPOSTALCODE
digits = z.str.replace(r'\D', '', regex=True)
b['zip5'] = digits.str[:5].where(digits.str.len() >= 5, '')
flag(b.is_us & (digits.str.len() == 0), 'zip_blank')
flag(b.is_us & ~digits.str.len().isin([0, 5, 9]), 'zip_odd_length')

# 3. City
city_bad = b.PHYSICALADDRESSCITY.str.fullmatch(r'[\d\s-]*')
flag(b.is_us & city_bad, 'city_not_a_name')
b['city_clean'] = b.PHYSICALADDRESSCITY.where(~city_bad, '').str.title()

# 4. Street line
l1, l2 = b.PHYSICALADDRESSLINE1, b.PHYSICALADDRESSLINE2
pobox = re.compile(r'\bP\.?\s?O\.?\s*BOX\b|\bPOB\b|\bPOST OFFICE BOX\b', re.I)
l1_po = l1.str.contains(pobox)
l2_street = l2.str.match(r'^\s*\d+[A-Za-z]?\s+\S') & ~l2.str.contains(pobox)
l1_nonum = ~l1.str.contains(r'\d')
use_l2 = (l1_po | l1_nonum) & l2_street
b['street'] = l1.where(~use_l2, l2)
b['street_source'] = 'line1'
b.loc[use_l2, 'street_source'] = 'line2'
flag(b.is_us & use_l2, 'street_taken_from_line2')
flag(b.is_us & l1_po & ~use_l2, 'po_box_only')
flag(b.is_us & l1_nonum & ~l1_po & ~use_l2, 'street_has_no_number')
b['geocodable'] = b.is_us & ~(l1_po & ~use_l2) & (b.street != '') & ((b.zip5 != '') | (b.city_clean != ''))

# 5. County from NCUA name
def norm(s: str) -> str:
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode().lower()
    s = s.replace('&', ' and ')
    s = re.sub(r'\b(city and borough|census area|planning region|municipality|municipio|county|parish|borough)\b', ' ', s)
    s = re.sub(r'\bsaint\b|\bst\b\.?', 'st', s)
    s = re.sub(r'\bste\b\.?', 'ste', s)
    return re.sub(r'[^a-z]', '', s)


cc = pd.read_csv(OUT / 'county_centroids.csv', dtype=str)
def fix_mojibake(s):
    try:
        return s.encode('latin-1').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s
cc['county_name'] = cc.county_name.map(fix_mojibake)
cc['key'] = cc.county_name.map(norm)
lookup = {(r.state_code, r.key): r.county_fips for r in cc.itertuples()}
# Old Connecticut counties (not in county_centroids, which holds planning regions)
for fips, name in [('09001', 'Fairfield'), ('09003', 'Hartford'), ('09005', 'Litchfield'), ('09007', 'Middlesex'),
                   ('09009', 'New Haven'), ('09011', 'New London'), ('09013', 'Tolland'), ('09015', 'Windham')]:
    lookup[('CT', norm(name))] = fips
# NCUA's Connecticut planning region labels
for label, fips in [('Capitol', '09110'), ('Greater Bridgeport', '09120'), ('Lower CT River Vly', '09130'),
                    ('Naugatuck Vly', '09140'), ('Northeastern CT', '09150'), ('Northeastern Ct', '09150'),
                    ('NW Hills', '09160'), ('South Central CT', '09170'), ('South Central Ct', '09170'),
                    ('Southeastern CT', '09180'), ('Western CT', '09190'), ('Western Ct', '09190')]:
    lookup[('CT', norm(label))] = fips
# Alaska Valdez-Cordova, split in 2019, not in county_centroids
lookup[('AK', norm('Valdez Cordova'))] = '02261'

# Territories missing from county_centroids
for st, name, fips in [('GU', 'Guam', '66010'), ('VI', 'Saint Croix', '78010'), ('VI', 'Saint John', '78020'),
                       ('VI', 'Saint Thomas', '78030')]:
    lookup[(st, norm(name))] = fips
b['county_key'] = b.COUNTY_NAME_NCUA.map(norm)
def by_name(s, k):
    if not k:
        return None
    # Virginia independent cities written without "City" (Salem, Radford) when no county shares the name
    return lookup.get((s, k)) or lookup.get((s, k + 'city'))
b['county_fips_name'] = [by_name(s, k) for s, k in zip(b.PHYSICALADDRESSSTATECODE, b.county_key)]
flag(b.is_us & (b.COUNTY_NAME_NCUA == ''), 'county_name_blank')
unmatched = b.is_us & (b.COUNTY_NAME_NCUA != '') & b.county_fips_name.isna()
flag(unmatched, 'county_name_not_in_state')
_um = (b[unmatched].groupby(['PHYSICALADDRESSSTATECODE', 'COUNTY_NAME_NCUA'])
       .size().sort_values(ascending=False).head(60))
rep['county_names_unmatched'] = {f'{s}|{n}': int(v) for (s, n), v in _um.items()}

# 6. County from ZIP (HUD, largest residential ratio)
hz = pd.read_csv(OUT / 'hud_zip_county.csv', dtype={'zip_code': str, 'county_geoid': str})
hz = hz.sort_values(['zip_code', 'res', 'tot'], ascending=[True, False, False]).drop_duplicates('zip_code')
zip_cty = dict(zip(hz.zip_code, hz.county_geoid))
b['county_fips_zip'] = b.zip5.map(zip_cty)
flag(b.is_us & (b.zip5 != '') & b.county_fips_zip.isna(), 'zip_not_in_hud')

# State check: ZIP's county state vs stated state
st_fips = {r.state_code: r.county_fips[:2] for r in cc.itertuples()}
st_fips.update({'CT': '09', 'GU': '66', 'VI': '78'})
b['state_fips'] = b.PHYSICALADDRESSSTATECODE.map(st_fips)
zip_state_mismatch = b.is_us & b.county_fips_zip.notna() & (b.county_fips_zip.str[:2] != b.state_fips)
flag(zip_state_mismatch, 'zip_state_mismatch')

# Name and ZIP disagree (outside CT, where vintages differ)
disagree = (b.county_fips_name.notna() & b.county_fips_zip.notna() & (b.county_fips_name != b.county_fips_zip)
            & (b.PHYSICALADDRESSSTATECODE != 'CT'))
flag(disagree, 'name_zip_county_disagree')

b['qa_flags'] = pd.Series({i: ';'.join(v) for i, v in flags.items()})

# Unique addresses for the geocoder
g = b[b.geocodable][['street', 'city_clean', 'PHYSICALADDRESSSTATECODE', 'zip5']].drop_duplicates().reset_index(drop=True)
g.insert(0, 'addr_id', g.index + 1)
b = b.merge(g, on=['street', 'city_clean', 'PHYSICALADDRESSSTATECODE', 'zip5'], how='left')
rep['site_rows_geocodable'] = int(b.geocodable.sum())
rep['unique_addresses'] = len(g)

b.to_parquet(OUT / 'branches_clean.parquet', index=False)
g.to_csv(OUT / 'geocode_input.csv', index=False, header=False)
(OUT / 'clean_report.json').write_text(json.dumps(rep, indent=1))
print(json.dumps({k: v for k, v in rep.items() if k != 'county_names_unmatched'}, indent=1))
print('unmatched county names (top):')
for k, v in list(rep['county_names_unmatched'].items())[:60]:
    print(' ', v, k)
