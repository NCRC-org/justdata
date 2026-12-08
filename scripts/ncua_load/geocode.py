"""Send unique addresses to the Census batch geocoder, one vintage at a time.

Usage: python -I geocode.py <input_csv> <out_dir> <vintage> [<vintage> ...]
  input_csv: addr_id,street,city,state,zip (no header).
Writes out_dir/geo_<vintage>_<n>.csv per chunk; skips chunks already written.
"""
import csv
import io
import sys
import time
from pathlib import Path

import requests

URL = 'https://geocoding.geo.census.gov/geocoder/geographies/addressbatch'
CHUNK = 9000

src, out = Path(sys.argv[1]), Path(sys.argv[2])
vintages = sys.argv[3:]
rows = list(csv.reader(src.open(encoding='utf-8')))
chunks = [rows[i:i + CHUNK] for i in range(0, len(rows), CHUNK)]

for v in vintages:
    for n, ch in enumerate(chunks):
        dest = out / f'geo_{v}_{n}.csv'
        if dest.exists() and dest.stat().st_size > 0:
            continue
        buf = io.StringIO()
        csv.writer(buf).writerows(ch)
        for attempt in range(4):
            try:
                t = time.time()
                r = requests.post(URL, files={'addressFile': ('a.csv', buf.getvalue())},
                                  data={'benchmark': 'Public_AR_Current', 'vintage': v}, timeout=1800)
                r.raise_for_status()
                dest.write_text(r.text, encoding='utf-8')
                print(f'{v} chunk {n}: {len(ch)} sent, {r.text.count(chr(10))} lines back, {time.time()-t:.0f}s', flush=True)
                break
            except Exception as e:
                print(f'{v} chunk {n} attempt {attempt+1} failed: {e}', flush=True)
                time.sleep(30 * (attempt + 1))
        else:
            print(f'{v} chunk {n}: GAVE UP', flush=True)
