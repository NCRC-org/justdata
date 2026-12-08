-- Final tables for the NCUA credit union load. NOT RUN until Jay approves.
-- Order: (1) load parquet into the two *_staging tables with bq load jobs,
-- (2) rerun the validation queries against staging, (3) run this file,
-- (4) INSERT ... SELECT from staging, (5) rerun counts on the final tables.
-- Creates new tables only. Fails if a table of the same name exists (no OR REPLACE).

CREATE TABLE `justdata-ncrc.lenderprofile.cu_branches_geo` (
  cu_number                  INT64     NOT NULL OPTIONS(description='NCUA charter number'),
  rssd                       INT64     OPTIONS(description='RSSD from FOICU.txt, same cycle'),
  cycle_date                 DATE      NOT NULL,
  year                       INT64     NOT NULL,
  quarter                    INT64     NOT NULL,
  site_id                    INT64     NOT NULL,
  cu_name                    STRING,
  site_name                  STRING,
  site_type_name             STRING    OPTIONS(description='Corporate Office or Branch Office'),
  main_office                BOOL,
  address_line1              STRING    OPTIONS(description='PhysicalAddressLine1 as NCUA gives it'),
  address_line2              STRING,
  city                       STRING,
  state                      STRING,
  zip5                       STRING,
  zip_raw                    STRING,
  county_name_ncua           STRING    OPTIONS(description='PhysicalAddressCountyName, or PhysicalAddressCountyName2 from 2025'),
  country                    STRING,
  county_fips                STRING    OPTIONS(description='5-digit county in the vintage HMDA and SOD use for the cycle year. Connecticut: old county through 2023, planning region from 2024'),
  county_fips_method         STRING    OPTIONS(description='geocoder | ncua_name | hud_zip_dominant | ct_town | ct_zip | state_single_county'),
  ct_county_geoid5           STRING    OPTIONS(description='Connecticut only: old county (09001-09015), every year'),
  ct_planning_region_geoid5  STRING    OPTIONS(description='Connecticut only: planning region (09110-09190), every year'),
  ct_geo_method              STRING    OPTIONS(description='Connecticut only: method for old county / method for region'),
  geoid11                    STRING    OPTIONS(description='Census tract from the Census Geocoder, vintage per tract_vintage'),
  tract_vintage              STRING    OPTIONS(description='2010 (2018-2021) | 2020 (2022-2023) | 2020_ct_planning_regions (2024 on)'),
  geocode_match              STRING    OPTIONS(description='Exact | Non_Exact | NULL when not geocoded'),
  cbsa_code                  STRING    OPTIONS(description='From shared.cbsa_to_county on county_fips'),
  latitude                   FLOAT64,
  longitude                  FLOAT64,
  street_used_for_geocode    STRING,
  qa_flags                   STRING    OPTIONS(description='Semicolon list of address quality flags'),
  phone_number               STRING,
  atm                        BOOL      OPTIONS(description='From 2022 on; NULL before'),
  drive_thru                 BOOL      OPTIONS(description='From 2022 on; NULL before'),
  loaded_at                  TIMESTAMP NOT NULL,
  source_file                STRING
)
PARTITION BY RANGE_BUCKET(year, GENERATE_ARRAY(2018, 2041, 1))
CLUSTER BY cu_number, county_fips
OPTIONS(description='NCUA credit union offices, year-end 2018-2025 and 2026-06, with county and tract. Loaded 2026-12-08 from NCUA call report zips. See L5 Projects/NCUA credit union data load.');

CREATE TABLE `justdata-ncrc.lenderprofile.cu_financials` (
  cu_number                        INT64     NOT NULL,
  rssd                             INT64,
  cycle_date                       DATE      NOT NULL,
  year                             INT64     NOT NULL,
  quarter                          INT64     NOT NULL,
  cu_name                          STRING,
  cu_type                          STRING    OPTIONS(description='1 FCU, 2 FISCU, 3 NFICU'),
  cu_type_label                    STRING,
  year_opened                      INT64,
  low_income_designation           BOOL      OPTIONS(description='FOICU LIMITED_INC'),
  minority_depository_institution  BOOL      OPTIONS(description='FOICU IsMDI, from 2022 on; NULL before'),
  peer_group                       INT64,
  street                           STRING    OPTIONS(description='FOICU mailing address'),
  city                             STRING,
  state                            STRING,
  zip5                             STRING,
  main_office_county_fips          STRING    OPTIONS(description='FOICU STATE_CODE + COUNTY_CODE'),
  total_assets                     INT64     OPTIONS(description='FS220 ACCT_010, whole dollars'),
  total_loans_leases               INT64     OPTIONS(description='FS220 ACCT_025B'),
  total_shares                     INT64     OPTIONS(description='FS220 ACCT_013'),
  total_shares_deposits            INT64     OPTIONS(description='FS220 ACCT_018'),
  members                          INT64     OPTIONS(description='FS220 ACCT_083'),
  net_worth                        INT64     OPTIONS(description='FS220A ACCT_997'),
  net_worth_ratio_pct              FLOAT64   OPTIONS(description='FS220A ACCT_998 / 100'),
  first_lien_1_4_family            INT64     OPTIONS(description='FS220L ACCT_703A'),
  junior_lien_1_4_family           INT64     OPTIONS(description='FS220L ACCT_386A'),
  other_real_estate                INT64     OPTIONS(description='FS220L ACCT_386B'),
  loans_to_shares_pct              FLOAT64   OPTIONS(description='100 * total_loans_leases / total_shares_deposits'),
  loaded_at                        TIMESTAMP NOT NULL,
  source_file                      STRING
)
PARTITION BY RANGE_BUCKET(year, GENERATE_ARRAY(2018, 2041, 1))
CLUSTER BY cu_number
OPTIONS(description='NCUA credit union call report financials and roster, year-end 2018-2025 and 2026-06. Loaded 2026-12-08. See L5 Projects/NCUA credit union data load.');
