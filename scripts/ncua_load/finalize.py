"""Create the final NCUA tables from staging. Run by Jay.

Usage: python -I finalize.py
Steps: refuse if either final table exists; run create_tables.sql (CREATE TABLE, no OR REPLACE);
INSERT ... SELECT from each staging table (query jobs, not streaming); print row counts.
Leaves the staging tables in place.
"""
import shutil
import subprocess
import sys
from pathlib import Path

BQ = shutil.which('bq') or shutil.which('bq.cmd')
PROJECT = 'justdata-ncrc'
DS = 'justdata-ncrc.lenderprofile'
TABLES = ('cu_branches_geo', 'cu_financials')


def bq(*args, check=True):
    r = subprocess.run([BQ, f'--project_id={PROJECT}', *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        print(r.stdout, r.stderr)
        sys.exit(f'bq failed: {" ".join(args[:2])}')
    return r


def query(sql, *extra):
    # bq on Windows is a .cmd wrapper that cuts an argument at the first line break,
    # so send the SQL as one line (no -- comments remain to swallow the rest)
    one_line = ' '.join(sql.split())
    return bq('query', '--use_legacy_sql=false', '--format=pretty', *extra, one_line)


if '--dry-run' in sys.argv:
    sql = (Path(__file__).parent / 'create_tables.sql').read_text(encoding='utf-8')
    sql = '\n'.join(l for l in sql.splitlines() if not l.lstrip().startswith('--')).strip()
    print(query(sql, '--dry_run').stdout or 'dry run OK')
    sys.exit(0)


for t in TABLES:
    if bq('show', f'{PROJECT}:lenderprofile.{t}', check=False).returncode == 0:
        sys.exit(f'{DS}.{t} already exists; stopping without changes.')

sql = (Path(__file__).parent / 'create_tables.sql').read_text(encoding='utf-8')
# bq reads a query that starts with "--" as a flag; drop the comment lines
sql = '\n'.join(l for l in sql.splitlines() if not l.lstrip().startswith('--')).strip()
query(sql)
print('Created', ', '.join(TABLES))

for t in TABLES:
    query(f'INSERT INTO `{DS}.{t}` SELECT * FROM `{DS}.{t}_staging`')
    print('Inserted into', t)

print(query(f"""
SELECT 'cu_branches_geo' t, (SELECT COUNT(*) FROM `{DS}.cu_branches_geo`) final_rows,
       (SELECT COUNT(*) FROM `{DS}.cu_branches_geo_staging`) staging_rows
UNION ALL
SELECT 'cu_financials', (SELECT COUNT(*) FROM `{DS}.cu_financials`),
       (SELECT COUNT(*) FROM `{DS}.cu_financials_staging`)
""").stdout)
