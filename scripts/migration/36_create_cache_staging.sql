-- Staging's own saved reports, usage rows and refused sign-ins (Jay, 2026-12-17).
-- Same tables as cache_testing, empty. Run once, before testing is promoted to staging:
--   bq query --project_id=justdata-ncrc --location=US --use_legacy_sql=false < scripts/migration/36_create_cache_staging.sql
-- Safe to run again: nothing that exists is replaced.

CREATE SCHEMA IF NOT EXISTS `justdata-ncrc.cache_staging`
OPTIONS (location = 'US', description = 'JustData staging site (justdata-test): saved reports, usage rows, refused sign-ins');

CREATE TABLE IF NOT EXISTS `justdata-ncrc.cache_staging.analysis_cache` LIKE `justdata-ncrc.cache_testing.analysis_cache`;
CREATE TABLE IF NOT EXISTS `justdata-ncrc.cache_staging.analysis_results` LIKE `justdata-ncrc.cache_testing.analysis_results`;
CREATE TABLE IF NOT EXISTS `justdata-ncrc.cache_staging.analysis_result_sections` LIKE `justdata-ncrc.cache_testing.analysis_result_sections`;
CREATE TABLE IF NOT EXISTS `justdata-ncrc.cache_staging.usage_log` LIKE `justdata-ncrc.cache_testing.usage_log`;
CREATE TABLE IF NOT EXISTS `justdata-ncrc.cache_staging.signin_refusals` LIKE `justdata-ncrc.cache_testing.signin_refusals`;

-- MergerMeter runs under its own account, which needs this on each site's dataset
-- (cache and cache_testing have it). The other apps have project-wide access.
GRANT `roles/bigquery.dataEditor` ON SCHEMA `justdata-ncrc.cache_staging`
TO "serviceAccount:mergermeter@justdata-ncrc.iam.gserviceaccount.com";
