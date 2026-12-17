"""Parse NCUA call report extracts into branch and financial frames.

Usage: python -I parse.py <extract_root> <out_dir>
  extract_root holds one folder per cycle (YYYY-MM) with the unzipped files.
Writes parquet files and a JSON of checks to out_dir. Reads only; no BigQuery.
"""
import json
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(sys.argv[1])
OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

# output column -> (account code, scale). Table is read from AcctDesc each year.
ACCOUNTS = {
    'total_assets': 'ACCT_010',
    'total_loans_leases': 'ACCT_025B',
    'total_shares': 'ACCT_013',
    'total_shares_deposits': 'ACCT_018',
    'members': 'ACCT_083',
    'net_worth': 'ACCT_997',
    'net_worth_ratio_raw': 'ACCT_998',
    'first_lien_1_4_family': 'ACCT_703A',
    'junior_lien_1_4_family': 'ACCT_386A',
    'other_real_estate': 'ACCT_386B',
}


def find(folder: Path, name: str) -> Path:
    for p in folder.iterdir():
        if p.name.lower() == name.lower():
            return p
    raise FileNotFoundError(f'{name} in {folder}')


def read(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, encoding='latin-1', keep_default_na=False)
    df.columns = [c.strip().upper() for c in df.columns]
    return df


def report1_counts(path: Path) -> dict:
    text = path.read_text(encoding='latin-1')
    text = re.sub(r'Credit Union Branch\s+Information\.txt', 'BRANCH.txt', text)
    out = {}
    for m in re.finditer(r'([A-Za-z0-9 ]+?\.txt)\s+([\d,]+)', text):
        out[m.group(1).strip().upper()] = int(m.group(2).replace(',', ''))
    return out


def to_num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.str.strip().replace('', None), errors='coerce')


checks = {}
branches, fins = [], []
for folder in sorted(p for p in ROOT.iterdir() if p.is_dir()):
    cyc = folder.name
    year, month = int(cyc[:4]), int(cyc[5:7])
    c = {}
    rep = report1_counts(find(folder, 'Report1.txt'))
    c['report1'] = {k: rep.get(k) for k in ('FOICU.TXT', 'FS220.TXT', 'FS220A.TXT', 'FS220L.TXT', 'BRANCH.TXT')}

    # Account definitions for this cycle
    acct = read(find(folder, 'AcctDesc.txt'))
    acct['ACCOUNT'] = acct['ACCOUNT'].str.upper()
    defs = {}
    for col, code in ACCOUNTS.items():
        row = acct[acct['ACCOUNT'] == code]
        defs[col] = {'code': code,
                     'table': row['TABLENAME'].iloc[0] if len(row) else None,
                     'name': row['ACCTNAME'].iloc[0] if len(row) else None}
    c['acct_defs'] = defs

    foicu = read(find(folder, 'FOICU.txt'))
    c['rows_foicu'] = len(foicu)
    fin = foicu[['CU_NUMBER', 'CYCLE_DATE', 'RSSD', 'CU_TYPE', 'CU_NAME', 'CITY', 'STATE',
                 'STATE_CODE', 'COUNTY_CODE', 'ZIP_CODE', 'STREET', 'YEAR_OPENED',
                 'LIMITED_INC', 'PEER_GROUP']].copy()
    fin['IS_MDI'] = foicu['ISMDI'] if 'ISMDI' in foicu else ''
    tables = {}
    for col, d in defs.items():
        t = d['table']
        if t not in tables:
            df = read(find(folder, f'{t}.txt'))
            c[f'rows_{t.lower()}'] = len(df)
            tables[t] = df
        df = tables[t]
        code = d['code']
        if code not in df.columns:
            raise KeyError(f'{cyc}: {code} not in {t}')
        fin = fin.merge(df[['CU_NUMBER', code]].rename(columns={code: col}), on='CU_NUMBER', how='left')
    fin['cycle'] = cyc
    fin['source_file'] = f'call-report-data-{cyc}.zip'
    fins.append(fin)

    br = read(find(folder, 'Credit Union Branch Information.txt'))
    c['rows_branch'] = len(br)
    c['branch_county_col'] = 'PHYSICALADDRESSCOUNTYNAME2' if 'PHYSICALADDRESSCOUNTYNAME2' in br else 'PHYSICALADDRESSCOUNTYNAME'
    br = br.rename(columns={c['branch_county_col']: 'COUNTY_NAME_NCUA'})
    for opt in ('ATM', 'DRIVETHRU'):
        if opt not in br:
            br[opt] = ''
    keep = ['CU_NUMBER', 'CYCLE_DATE', 'SITEID', 'CU_NAME', 'SITENAME', 'SITETYPENAME', 'MAINOFFICE',
            'PHYSICALADDRESSLINE1', 'PHYSICALADDRESSLINE2', 'PHYSICALADDRESSCITY',
            'PHYSICALADDRESSSTATECODE', 'PHYSICALADDRESSPOSTALCODE', 'COUNTY_NAME_NCUA',
            'PHYSICALADDRESSCOUNTRY', 'PHONENUMBER', 'ATM', 'DRIVETHRU']
    br = br[keep].copy()
    br['cycle'] = cyc
    br['source_file'] = f'call-report-data-{cyc}.zip'
    branches.append(br)
    checks[cyc] = c

fin = pd.concat(fins, ignore_index=True)
for col in ACCOUNTS:
    fin[col] = to_num(fin[col])
br = pd.concat(branches, ignore_index=True)
fin.to_parquet(OUT / 'financials_raw.parquet', index=False)
br.to_parquet(OUT / 'branches_raw.parquet', index=False)
(OUT / 'parse_checks.json').write_text(json.dumps(checks, indent=1))
print('financial rows', len(fin), 'branch rows', len(br))
