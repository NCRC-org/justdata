# NCUA credit union load

Builds two BigQuery tables from NCUA's public quarterly call report files:

- `justdata-ncrc.lenderprofile.cu_branches_geo`: one row per credit union office per cycle, with address, county, census tract and both Connecticut codes.
- `justdata-ncrc.lenderprofile.cu_financials`: one row per credit union per cycle, with roster fields and call report financials.

First run: 2026-12-08, year-end 2018 to 2025 plus 2026-06. The full record, validation results and decisions are in L5: `Projects/NCUA credit union data load -- branch addresses and call report financials into justdata-ncrc -- task brief 2026-12-08`.

These scripts were run by hand, once. They are not wired into any job and have no tests. Read them before rerunning.

## Steps

All scripts take folders as arguments and are run with `python -I`. Keep downloaded data in a folder separate from the scripts. `<raw>` holds one folder per cycle named `YYYY-MM` with the unzipped NCUA files; `<out>` holds everything the scripts write.

1. **Download.** `https://ncua.gov/files/publications/analysis/call-report-data-{YYYY}-{MM}.zip` (months 03, 06, 09, 12). Unzip each into `<raw>/YYYY-MM/`.
2. **Parse.** `python -I parse.py <raw> <out>`. Reads `FOICU.txt`, the FS220 files, `Credit Union Branch Information.txt`, `AcctDesc.txt` and `Report1.txt`, matching file and header names without regard to case. Each account code's file comes from that cycle's `AcctDesc.txt`. Writes `financials_raw.parquet`, `branches_raw.parquet` and `parse_checks.json` (row counts against `Report1.txt`, account descriptions by cycle).
3. **Lookup files.** `clean.py` and `assemble.py` read five small CSVs from `<out>`. They were pulled with `bq query --format=csv` on the first run and are not produced by a script:
   - `county_centroids.csv`: `state_code, county_fips (5 digits, zero padded), county_name` from `justdata-ncrc.shared.county_centroids`.
   - `hud_zip_county.csv`: `zip_code, county_geoid, res, tot` from the HUD ZIP to county table (`hdma1-242116.hud.zip_to_county`, read only). It codes Guam as 60010; `assemble.py` corrects that to 66010.
   - `cbsa_to_county.csv`: `geoid5, cbsa_code, n` from `justdata-ncrc.shared.cbsa_to_county`.
   - `ct_crosswalk.csv`: `town, old_cty, region, t2020, t2022` from `justdata-ncrc.shared.ct_tract_crosswalk`.
   - `ct_zcta.csv`: `zcta, old_cty, region, tracts` from the same table.
4. **Clean.** `python -I clean.py <out>`. Drops exact duplicate rows, sets aside overseas sites, fixes ZIPs, takes the street from line 2 when line 1 is a building name or PO box, matches NCUA's county name to a FIPS code and the ZIP to a county, and records problems in `qa_flags`. Writes `branches_clean.parquet`, `geocode_input.csv` (unique addresses) and `clean_report.json`.
5. **Geocode.** `python -I geocode.py <out>/geocode_input.csv <out>/geo Current_Current Census2020_Current Census2010_Current`. Census Geocoder batch API, benchmark `Public_AR_Current`, 9,000 addresses per request. About 20 minutes per vintage for 29,000 addresses.
   - Connecticut: the `Current_Current` vintage still returns the old counties. Write the Connecticut rows of `geocode_input.csv` to `<out>/geo_ct/ct_input.csv` (filter with a CSV parser, not `awk`: some addresses contain commas) and run `python -I geocode.py <out>/geo_ct/ct_input.csv <out>/geo_ct ACS2025_Current`. That vintage returns planning regions.
   - Optional retries go in `<out>/geo_retry` and `<out>/geo_retry2` with the same `addr_id`. On the first run, stripping suite numbers and dropping the city added 10 matches out of about 3,200 misses.
6. **Assemble.** `python -I assemble.py <out>`. Picks the tract vintage by cycle year (2010 tracts through 2021, 2020 tracts for 2022 and 2023, 2020 tracts with Connecticut planning regions from 2024), accepts a close geocoder match only when it lands in the input ZIP or an agreeing county, fills the county from NCUA's name and then the ZIP where the geocoder failed, and gives every Connecticut office both `ct_county_geoid5` and `ct_planning_region_geoid5`. Writes `cu_branches_geo.parquet`, `cu_financials.parquet` and `assemble_report.json`.
7. **Validate.** `python -I validate.py <out>`. Writes `validation.json`. Expect: no duplicate credit union per cycle, no duplicate office per cycle, 4,000 to 6,000 credit unions per year-end, no empty total assets, county for more than 99% of US offices, every tract inside its county.
8. **Load.** Load the two parquet files into `_staging` tables with `bq load --source_format=PARQUET` (load jobs, not streaming), rerun the checks in BigQuery, then `python -I finalize.py`, which refuses if a final table exists, runs `create_tables.sql` (no `OR REPLACE`), inserts from staging and prints row counts. Drop the staging tables after checking.

## Known limits

- `clean.py` renumbers addresses on every run, so a rerun geocodes every address again. Key the geocoder results on the address text before making this a yearly job.
- About 10% of US offices get a county but no tract, because the Census Geocoder cannot match the address.
- `finalize.py` only creates the tables. A yearly refresh needs an append or a rebuild-and-swap step that does not exist yet.
- Do not load into `cu_branches` or `cu_call_reports`: `scripts/sync/main.py` overwrites those names.
- On Windows `bq` is a `.cmd` wrapper that cuts a multi-line query argument at the first line break, and a query that starts with `--` is read as a flag. `finalize.py` sends SQL as one line with comments removed.
- After any refresh, raise the report version of each app that reads these tables (`REPORT_REVISIONS` in `justdata/shared/utils/analysis_cache.py`) so stored reports are rebuilt.
