#!/usr/bin/env python3
"""
BigQuery-based analysis result caching system with section-based storage.
Stores each section (data tables, AI summaries, etc.) separately for better querying.
All results stored as JSON in BigQuery regardless of size.
"""

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Any, List
from google.cloud import bigquery
from justdata.shared.core.environment import cache_dataset
from justdata.shared.utils.bigquery_client import get_bigquery_client

# Project and dataset
PROJECT_ID = os.getenv('JUSTDATA_PROJECT_ID', 'justdata-ncrc')

# Each site writes to its own dataset, so early access activity never mixes with
# the cache entries or usage rows of justdata.org. Same schema, separate tables.
DATASET_ID = cache_dataset()

# Table names
CACHE_TABLE = f'{PROJECT_ID}.{DATASET_ID}.analysis_cache'
USAGE_TABLE = f'{PROJECT_ID}.{DATASET_ID}.usage_log'
RESULTS_TABLE = f'{PROJECT_ID}.{DATASET_ID}.analysis_results'

# Bump an app's revision when a change alters the figures a stored result
# holds, so results cached under the old calculation are not served again.
# BizSight 2: tract income shares divide by classified loans (2026-10-13).
# LendSight 2: narratives after the #212 fixes and the per-section fallback;
# results stored before may lack Sections 3 and 4 (2026-10-13).
# LendSight 3: results stored between the #215 and #216 deploys lack key
# findings (a 400-token ceiling, raised in #216) (2026-10-13).
# BizSight 3: no data is None (an em dash), never 0.0; missing years are gaps
# (2026-11-17).
# LendSight 4: no data is an em dash, not 0.0% or 0.0pp; missing years are
# gaps (2026-11-17).
# BranchSight 1: first revision; no data is an em dash and a missing year a
# gap, not zero branches, and HHI keeps every requested year (2026-11-17).
# BranchSight 2: bank Net Change matched on RSSD, not the name, plus the
# Acquired column and opened, closed and acquired for the narrative (T4,
# 2026-11-20).
# BranchSight 3: HHI, market share and the top-bank lists aggregate by RSSD,
# not the name; same-named banks show their headquarters (2026-11-24).
# BizSight 4: the state and national "$100K-$250K" amount share is built on
# the BigQuery path the deployed services use (BZ-005, 2026-11-24).
# LendSight 5: lenders keyed by LEI in top lenders, both HHIs and lender
# counts; same-named LEIs show their headquarters (2026-12-01).
# BizSight 5: amounts stored in whole dollars, one formatter for every figure,
# and the LMI card read from Table 2 (T6, BZ-031, 2026-12-01).
# LendSight 6: borrower income population shares use the corrected HUD middle
# band (the file's "Middle Income" includes moderate), and minority-tract
# population shares use FFIEC tract populations from shared.census instead of a
# Census API call that always failed and fell back to tract counts (2026-12-03).
# BizSight 6: adult population sums the right age groups for 2010, 2020 and the
# ACS, and the ACS is the 2020 to 2024 release from shared/utils/acs_vintage.py
# (2026-12-03).
# BizSight 7: lenders keyed by agency code plus respondent ID in top lenders
# and both HHIs, names from each lender's latest roster row, and benchmarks
# always read from the corrected sb_county_summary (2026-12-03).
# BizSight 8: window 2021 to 2025 with every year from config.SB_YEARS (comparison,
# benchmarks, top lenders, HHI, summary totals, % change baseline, prompts), and
# lenders with no roster row kept and named by agency and respondent ID (2026-12-03).
# LendSight 7: de_hmda rebuilt without the duplicated Connecticut rows (PR #329),
# summaries rebuilt from it, and lenders18 types refreshed from hmda.lenders
# (2026-12-03).
# MergerMeter 1: Mortgage Goals ~MINB counts minority borrowers, as the data sheets
# define it, not LMI borrowers in majority-minority tracts (PR #281, 2026-11-28).
# MergerMeter 2: SB goals keep every baseline year and divide by the chosen number of years,
# branch rows are one per CBSA code, and the export names the SOD year (2026-12-04).
# LendSight 8: tract population shares are real population (the 11-digit tract GEOID now
# matches FFIEC tract populations) and a tract without a population figure is left out;
# no fallback to counting tracts; the tract income table uses population too (2026-12-04).
# LendSight 9: full lender names (no cut to first and last word) and the lender
# type labels Bank or Affiliate, Mortgage Company, Credit Union (QA round 2, 2026-12-04).
# BizSight 9: the comparison change column holds percentage points for share rows,
# and the county minority threshold leaves out the FFIEC county summary row
# (tract 999999) (QA round 2, 2026-12-04).
# BizSight 10, LendSight 10, BranchSight 5: section narratives and Key Findings written by
# code from templates, one validated AI overview (2026-12-04). BranchSight 5 also covers
# the QA round 2 display fixes (FFIEC summary row left out of Geography Context).
# MergerMeter 3: the Notes sheet names the peer group the run actually used (QA F6, 2026-12-04).
# BizSight 11, LendSight 11, BranchSight 6: section text written by the model from code-chosen
# facts and checked per section; LendSight tract population shares found again (geoid5) (2026-12-06).
# BizSight 12, BranchSight 7: the overview, overview_source and section_sources are stored with the
# report, so the page and PDF show the overview and the AI captions (2026-12-06).
# BizSight 13, LendSight 12: lender names in proper case, not capitals. All three: no
# connector twice in a row in the narratives (2026-12-06). BizSight 14: "National Bank"
# stays in CRA names and every charter suffix (N.A., N A, CO.NA) is dropped (2026-12-06).
# LendSight 13: comparison sentences (lenders against the market, loans for every 10)
# and the checked "What this means" paragraphs (2026-12-06).
# LendSight 19, MergerMeter 4: two lenders' monthly 2025 incomes made annual; MergerMeter
# borrower income over loans that reported an income above zero (2026-12-07).
# LendSight 20, MergerMeter 5: legacy Connecticut loans on 2010 tracts (2018-2021) placed in
# their planning region (de_hmda and both LendSight summaries rebuilt). BizSight 19: 2025 and
# 2023 lender rosters loaded, so no 2025 lender shows as "Unknown" (2026-12-07).
# LendSight 21, BizSight 20, BranchSight 13: Connecticut old counties and planning regions both
# selectable; old counties placed by tract (HMDA, SOD, census), BizSight old counties on their
# pre-2024 years with a Connecticut note, BranchSight regions get 2017-2023 branches (2026-12-07).
# DataExplorer 1: first revision, for the shared job store (stored reports are reused, and an
# older one reruns when opened, only while this matches). Bump it when a change alters the
# figures a Lender or Area Report holds (2026-12-08).
# DataExplorer 2: the Area Report now applies the loan type filter, loan purpose 5 is left out
# of every count, applications are labeled as applications, and loan purpose views follow the
# purposes chosen (2026-12-08). Stored reports from revision 1 are rebuilt when opened.
# DataExplorer 4: the Excel downloads cover the latest 5 HMDA years (2021 to 2025) while the
# pages keep the latest 3. Stored reports are rebuilt so their downloads get the extra years.
# LendSight 26: new Section 3, the county beside the rest of its metro, its state and the
# nation; top lenders and market concentration become Sections 4 and 5 (2026-12-10).
# BranchSight 17: Section 2, the county beside the rest of its metro, its state and the nation
# (branch total and tract-type shares); Bank Networks and Market Concentration renumbered 3 and 4.
# BizSight 29, LendSight 30, BranchSight 20: low- and moderate-income defined in dollars (the
# FFIEC area figure and cutoffs) in the lead-ins and Methods, with the comparison metro's
# counties listed in Methods (2026-12-10).
# DataExplorer 9, BizSight 30: the census population is all persons of all ages, not adults
# 18 and older (2026-12-11). Race and ethnicity shares are unchanged. The Area Report holds the
# headcount; BizSight keeps the same census figures in its stored metadata.
# BizSight 31, LendSight 31, BranchSight 22, DataExplorer 10: calculation fixes from an audit of
# the code against the published methods (2026-12-11). Minority quartiles and tract population
# shares use every tract of the area; loan cost averages weight by loans that report; housing
# structure, owner burden and multi-county burden rates corrected; HHI 2,500 is moderate; income
# category edges are inclusive; 'all loan purposes' is the exact purchase, refinance and equity set.
# BizSight 32, LendSight 32, BranchSight 23, DataExplorer 11: tracts with no income data are no longer
# counted as low income in population shares; AI narratives say 50% or more for majority-minority
# tracts (and, in LendSight, at or below 80% for LMI); methods and download wording match the web
# methods (2026-12-11).
# BizSight 33, LendSight 33, BranchSight 24, DataExplorer 12: tract income fallback uses only the latest
# year's loan rows; medians for several DataExplorer counties come from the combined distribution; HHI
# band names and loan purpose wording in code-written text (2026-12-12).
# BizSight 34, LendSight 34, BranchSight 25, DataExplorer 13: AI narratives say low, moderate and high
# concentration for HHI; HUD borrower income note; race and ethnicity disclosure and Excel groups;
# DataExplorer medians for several counties from batched, cached Census brackets (2026-12-12).
# BizSight 35, LendSight 35, BranchSight 26, DataExplorer 14: second Codex review fixes. DataExplorer
# borrower income uses loans that reported income above zero; LendSight Excel total change is a percent, the
# 1% display rule uses matched years and missing race data is a dash; BizSight lender rankings obey the
# 30-loan rule and the Raw Data sheet is in dollars; BranchSight bands use the unrounded HHI (2026-12-12).
# BranchSight 28: Section 1, Table 1 gains a Population Share column, the share of the county's
# population in each tract type (2026-12-14).
# BizSight 39: the loan size explanation says smaller loans "may help" and larger loans "may fund" (2026-12-15).
# DataExplorer 23: Lender Report peers are chosen for each year and loan purpose on loan counts
# (not dollars), using the five years 2021 to 2025, so stored reports hold different peers (2026-12-16).
# MergerMeter 6: Connecticut loans and branches placed by census tract in the area chosen, no longer
# widened to every planning region or old county that touches it (2026-12-17).
# MergerMeter 7: Connecticut small business goals use the average of the baseline years that have
# data (2026-12-17).
# DataExplorer 24: a Lender Report for one county of a metro names the county (2026-12-17).
# DataExplorer 25: the Lender Report's neighborhood minority groups are each area's quartiles (the tract's
# FFIEC MSA/MD or state nonmetro area, that year), no longer fixed 20, 50 and 80 percent cutoffs (2026-12-17).
# DataExplorer 26: the Lender Report gives each area's minority share cutoffs under the neighborhood
# demographics table and in a new Excel sheet (2026-12-17).
REPORT_REVISIONS = {'bizsight': 39, 'lendsight': 40, 'branchsight': 28, 'mergermeter': 7,
                    'dataexplorer': 26}
SECTIONS_TABLE = f'{PROJECT_ID}.{DATASET_ID}.analysis_result_sections'

# analysis_results.status. A run whose tables are stored while its narratives
# are still being written is STATUS_TABLES_READY (staged_results.py), or a
# restart status (RESTART_STATUSES) once another instance has taken over its
# narratives. /report-data serves every pending status with
# narratives_pending; none is ever a cache hit. Only STATUS_COMPLETED rows
# have a cache entry.
STATUS_COMPLETED = 'completed'
STATUS_TABLES_READY = 'tables_ready'
STATUS_NARRATIVES_RESTARTED = 'narratives_restarted'
# A run's narratives are restarted at most this many times (Jay, 2026-12-08).
# The count lives in the status value itself, so a claim stays one conditional
# UPDATE on one column and needs no schema change. Restart 1 keeps the value
# used before the count existed ('narratives_restarted'), so rows already in
# flight keep their meaning; restart n >= 2 is 'narratives_restarted_<n>'.
MAX_NARRATIVE_RESTARTS = 3


def restart_status(restarts: int) -> str:
    """The status of a pending run whose narratives were restarted `restarts` times."""
    if restarts <= 0:
        return STATUS_TABLES_READY
    return STATUS_NARRATIVES_RESTARTED if restarts == 1 else f'{STATUS_NARRATIVES_RESTARTED}_{restarts}'


RESTART_STATUSES = tuple(restart_status(n) for n in range(1, MAX_NARRATIVE_RESTARTS + 1))
PENDING_STATUSES = (STATUS_TABLES_READY,) + RESTART_STATUSES


def restart_count(status: Optional[str]) -> Optional[int]:
    """How many restarts a pending status records; None for any other status."""
    return PENDING_STATUSES.index(status) if status in PENDING_STATUSES else None


# Sections a staged run stores for itself, never shown: the inputs its
# narratives are written from (read only to restart them) and the writer's
# heartbeat, a row added every NARRATIVE_HEARTBEAT_SECONDS while it writes
# (by the first writer and by every restarted one).
NARRATIVE_JOB_SECTION = 'narrative_job'
NARRATIVE_HEARTBEAT_SECTION = 'narrative_heartbeat'
NARRATIVE_HEARTBEAT_SECONDS = 60
# A pending run (first writer or a restarted one) with no heartbeat for this
# long lost its writer (the instance went away). The next /report-data request
# restarts its narratives from the stored inputs, up to MAX_NARRATIVE_RESTARTS
# times in all (backend/staged.restart_if_orphaned).
NARRATIVE_ORPHAN_SECONDS = 10 * 60


def sanitize_nan_values(data: Any, precision: int = 4) -> Any:
    """
    Recursively sanitize NaN, Infinity, and other non-JSON-serializable values in data.
    Converts float NaN/Inf to None for proper JSON serialization.
    Also rounds floats to specified precision to avoid BigQuery JSON parsing issues
    with numbers that can't round-trip through string representation.

    Args:
        data: The data to sanitize
        precision: Number of decimal places to round floats to (default: 4)
                   Using 4 instead of 6 to avoid BigQuery PARSE_JSON issues with
                   numbers like 37.181006 that can't round-trip through string representation.
                   None leaves finite floats as they are.
    """
    import math

    if isinstance(data, dict):
        return {k: sanitize_nan_values(v, precision) for k, v in data.items()}
    elif isinstance(data, list):
        return [sanitize_nan_values(item, precision) for item in data]
    elif isinstance(data, float):
        if math.isnan(data) or math.isinf(data):
            return None
        # Round to avoid BigQuery JSON parsing issues with long decimals
        return data if precision is None else round(data, precision)
    elif data is None:
        return None
    else:
        # Check for numpy types if numpy is imported
        try:
            import numpy as np
            if isinstance(data, (np.floating, np.integer)):
                if np.isnan(data) or np.isinf(data):
                    return None
                if isinstance(data, np.floating):
                    return float(data) if precision is None else round(float(data), precision)
                return int(data)
            elif isinstance(data, np.ndarray):
                return sanitize_nan_values(data.tolist(), precision)
        except (ImportError, TypeError):
            pass
        return data


def _normalize_years(value: Any) -> str:
    """Render a years parameter as a stable string.

    The apps disagree on the type: LendSight, BizSight and BranchMapper pass the
    raw comma-separated string from the form, while BranchSight passes the parsed
    list of ints from parse_web_parameters. Calling .strip() on the list raised
    AttributeError inside store_cached_result, whose caller swallows exceptions
    and falls back to in-memory storage, so BranchSight's cache writes failed
    silently from early 2026. A string round-trips unchanged here, so existing
    cache keys for the other apps are unaffected.
    """
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return ','.join(str(year) for year in value)
    return '' if value is None else str(value)


def _normalize_purposes(value) -> str:
    """LendSight loan purposes as a sorted, lower-case, comma-joined string.
    Missing or empty means the analyze route's default, purchase only."""
    if isinstance(value, str):
        value = value.split(',')
    purposes = sorted({str(p).strip().lower() for p in (value or []) if str(p).strip()})
    return ','.join(purposes) or 'purchase'


def normalize_parameters(app_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalize parameters to ensure consistent cache keys.
    Handles different parameter formats across apps.
    """
    normalized = {
        'app': app_name.lower(),
    }
    
    if app_name.lower() == 'branchsight':
        normalized['revision'] = REPORT_REVISIONS['branchsight']
        counties = params.get('counties', '')
        if isinstance(counties, str):
            counties_list = [c.strip().lower() for c in counties.split(';') if c.strip()]
            normalized['counties'] = ';'.join(sorted(counties_list))
        else:
            normalized['counties'] = counties
        
        normalized['years'] = _normalize_years(params.get('years'))
        normalized['selection_type'] = params.get('selection_type', 'county').lower()
        normalized['state_code'] = params.get('state_code', '').strip().upper() if params.get('state_code') else None
        normalized['metro_code'] = params.get('metro_code', '').strip() if params.get('metro_code') else None
    
    elif app_name.lower() == 'bizsight':
        normalized['revision'] = REPORT_REVISIONS['bizsight']
        county_data = params.get('county_data', {})
        if isinstance(county_data, dict):
            geoid5 = str(county_data.get('geoid5') or county_data.get('GEOID5', '')).zfill(5)
            normalized['geoid5'] = geoid5
        else:
            normalized['county_data'] = county_data
        
        start_year = params.get('startYear') or params.get('start_year')
        end_year = params.get('endYear') or params.get('end_year')
        if start_year and end_year:
            years = sorted(list(range(int(start_year), int(end_year) + 1)))
            normalized['years'] = ','.join(map(str, years))
        else:
            normalized['years'] = _normalize_years(params.get('years'))
    
    elif app_name.lower() == 'mergermeter':
        normalized['revision'] = REPORT_REVISIONS['mergermeter']
        normalized['acquirer_lei'] = (params.get('acquirer_lei') or '').strip().upper()
        normalized['acquirer_rssd'] = (params.get('acquirer_rssd') or '').strip()
        normalized['target_lei'] = (params.get('target_lei') or '').strip().upper()
        normalized['target_rssd'] = (params.get('target_rssd') or '').strip()
        
        acquirer_aa = params.get('acquirer_assessment_areas', '[]')
        target_aa = params.get('target_assessment_areas', '[]')
        try:
            if isinstance(acquirer_aa, str):
                acquirer_aa = json.loads(acquirer_aa)
            if isinstance(target_aa, str):
                target_aa = json.loads(target_aa)
            normalized['acquirer_aa'] = json.dumps(sorted(acquirer_aa, key=str), sort_keys=True)
            normalized['target_aa'] = json.dumps(sorted(target_aa, key=str), sort_keys=True)
        except:
            normalized['acquirer_aa'] = str(acquirer_aa)
            normalized['target_aa'] = str(target_aa)
        
        # Every setting that changes the workbook keys the cache. The page
        # sends year ranges as start/end fields (never hmda_years/sb_years),
        # and '' for loan purpose means all purposes, so it must not become
        # '1' (home purchase); before 2026-10-13 runs that differed only in
        # these shared a key.
        for field in ('hmda_start_year', 'hmda_end_year', 'sb_start_year', 'sb_end_year',
                      'baseline_hmda_start_year', 'baseline_hmda_end_year',
                      'baseline_sb_start_year', 'baseline_sb_end_year',
                      'peer_group', 'use_national_data', 'acquirer_sb_id', 'target_sb_id'):
            normalized[field] = str(params.get(field) or '').strip()
        normalized['loan_purpose'] = str(params.get('loan_purpose') or '').strip()
        normalized['action_taken'] = (params.get('action_taken') or '1').strip()
        normalized['occupancy_type'] = (params.get('occupancy_type') or '1').strip()
        normalized['total_units'] = (params.get('total_units') or '1-4').strip()
        normalized['construction_method'] = (params.get('construction_method') or '1').strip()
        normalized['not_reverse'] = (params.get('not_reverse') or '1').strip()
    
    elif app_name.lower() == 'lendsight':
        normalized['revision'] = REPORT_REVISIONS['lendsight']
        counties = params.get('counties', '')
        if isinstance(counties, str):
            counties_list = [c.strip().lower() for c in counties.split(';') if c.strip()]
            normalized['counties'] = ';'.join(sorted(counties_list))
        normalized['years'] = _normalize_years(params.get('years'))
        # The loan purposes change every figure, so they are part of the key
        # (QA LS-001, triage T2). Same default as the analyze route.
        normalized['loan_purpose'] = _normalize_purposes(params.get('loan_purpose'))
    
    elif app_name.lower() == 'branchmapper':
        counties = params.get('counties', '')
        if isinstance(counties, str):
            counties_list = [c.strip().lower() for c in counties.split(';') if c.strip()]
            normalized['counties'] = ';'.join(sorted(counties_list))
        normalized['years'] = _normalize_years(params.get('years'))
    
    return normalized


def generate_cache_key(app_name: str, params: Dict[str, Any]) -> str:
    """Generate a unique cache key from normalized parameters."""
    normalized = normalize_parameters(app_name, params)
    cache_string = json.dumps(normalized, sort_keys=True, default=str)
    cache_key = hashlib.sha256(cache_string.encode('utf-8')).hexdigest()
    return f"{app_name.lower()}_{cache_key}"


def _json_for_bigquery(value: Any) -> str:
    """JSON text that PARSE_JSON accepts.

    json.dumps writes NaN and infinity as bare NaN/Infinity, which BigQuery
    rejects. Every BranchSight write to cache_testing failed that way on its
    raw_data section (2026-10), leaving orphaned sections and no cache entry.
    Non-finite numbers become null here for every section, so one app's
    uncleaned frame cannot break the write; other values are kept as they are.
    """
    return json.dumps(sanitize_nan_values(value, precision=None), default=str, allow_nan=False)


# All of a run's sections in one statement. Each DML statement takes 1 to 2.5 s,
# and one per section made the write 10 to 82 s of every uncached run (spec 05,
# 2026-10-20). BigQuery refuses a request over 10 MB; a run's sections came to
# at most 0.8 MB on cache_testing, so a batch is closed at 4 MB of JSON.
SECTIONS_INSERT = f"""
INSERT INTO `{SECTIONS_TABLE}`
(section_id, job_id, app_name, section_type, section_name, section_category,
 section_data, section_metadata, display_order, created_at, updated_at)
SELECT s.section_id, @job_id, @app_name, s.section_type, s.section_name, s.section_category,
       PARSE_JSON(s.section_data), PARSE_JSON(s.section_metadata), s.display_order,
       CURRENT_TIMESTAMP(), CURRENT_TIMESTAMP()
FROM UNNEST(@sections) AS s
"""
_SECTION_BATCH_CHARS = 4_000_000


def _section_batches(sections: List[Dict[str, Any]]) -> List[List[Any]]:
    """The sections as STRUCT parameters, in order, split by JSON size."""
    batches, batch, size = [], [], 0
    for section in sections:
        data = _json_for_bigquery(section['section_data'])
        meta = _json_for_bigquery(section.get('section_metadata', {}))
        if batch and size + len(data) + len(meta) > _SECTION_BATCH_CHARS:
            batches.append(batch)
            batch, size = [], 0
        batch.append(bigquery.StructQueryParameter(
            None,
            bigquery.ScalarQueryParameter("section_id", "STRING", str(uuid.uuid4())),
            bigquery.ScalarQueryParameter("section_type", "STRING", section['section_type']),
            bigquery.ScalarQueryParameter("section_name", "STRING", section['section_name']),
            bigquery.ScalarQueryParameter("section_category", "STRING", section.get('section_category')),
            bigquery.ScalarQueryParameter("section_data", "STRING", data),
            bigquery.ScalarQueryParameter("section_metadata", "STRING", meta),
            bigquery.ScalarQueryParameter("display_order", "INT64", section.get('display_order', 0)),
        ))
        size += len(data) + len(meta)
    if batch:
        batches.append(batch)
    return batches


def _append_section_sources(sections: List[Dict[str, Any]], ai_insights: Dict[str, Any], order: int) -> None:
    """Store section_sources ({section key: "ai" or "template"}) and
    section_explanations ({section key: the checked "What this means"
    paragraph}) as dict sections, so the page and PDF know which sections the
    model arranged (2026-12-06) and show its paragraphs (2026-12-07: BizSight
    and BranchSight stored a fixed list of keys, so their paragraphs never
    reached a page). Restored as dicts because they have no 'text' key."""
    if not isinstance(ai_insights, dict):
        return
    for name in ('section_sources', 'section_explanations'):
        value = ai_insights.get(name)
        if isinstance(value, dict) and value:
            sections.append({
                'section_name': name,
                'section_type': 'ai_narrative',
                'section_category': 'ai_insights',
                'section_data': dict(value),
                'section_metadata': {},
                'display_order': order,
            })


def extract_sections(app_name: str, result_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Extract sections from result data based on app structure.
    Returns list of section dictionaries ready for BigQuery insertion.
    """
    sections = []
    display_order = 1
    
    if app_name.lower() == 'branchsight':
        # Data tables
        report_data = result_data.get('report_data', {})
        import pandas as pd
        import numpy as np
        for table_name in ['by_county', 'by_bank', 'summary', 'trends']:
            if table_name in report_data:
                df = report_data[table_name]
                if hasattr(df, 'to_dict'):
                    # Replace all NaN types before converting to dict
                    df_cleaned = df.replace({pd.NA: None, pd.NaT: None})
                    df_cleaned = df_cleaned.replace({np.nan: None})
                    # Convert any remaining NaN values to None using where()
                    df_cleaned = df_cleaned.where(pd.notnull(df_cleaned), None)
                    sections.append({
                        'section_name': table_name,
                        'section_type': 'data_table',
                        'section_category': 'tables',
                        'section_data': df_cleaned.to_dict('records'),
                        'section_metadata': {
                            'columns': list(df.columns) if hasattr(df, 'columns') else [],
                            'row_count': len(df) if hasattr(df, '__len__') else 0
                        },
                        'display_order': display_order
                    })
                    display_order += 1
        
        # HHI data
        if 'hhi' in report_data:
            hhi_data = report_data['hhi']
            sections.append({
                'section_name': 'hhi',
                'section_type': 'data_table',
                'section_category': 'metrics',
                'section_data': hhi_data if isinstance(hhi_data, dict) else {'hhi': hhi_data},
                'section_metadata': {'data_type': 'hhi_metric'},
                'display_order': display_order
            })
            display_order += 1

        # HHI by year data
        if 'hhi_by_year' in report_data and report_data['hhi_by_year']:
            sections.append({
                'section_name': 'hhi_by_year',
                'section_type': 'data_table',
                'section_category': 'metrics',
                'section_data': sanitize_nan_values(report_data['hhi_by_year']),
                'section_metadata': {'row_count': len(report_data['hhi_by_year'])},
                'display_order': display_order
            })
            display_order += 1

        # Section 2 county comparison: rows, metro and fixed text (2026-12-10)
        if isinstance(report_data.get('comparison'), dict) and report_data['comparison'].get('rows'):
            sections.append({
                'section_name': 'comparison',
                'section_type': 'data_table',
                'section_category': 'tables',
                'section_data': sanitize_nan_values(report_data['comparison']),
                'section_metadata': {'row_count': len(report_data['comparison']['rows'])},
                'display_order': display_order
            })
            display_order += 1

        # Low- and moderate-income in dollars and the metro's counties
        # (2026-12-10). BranchSight stores only named sections, so without this
        # the texts were computed and then lost when the report was stored.
        if isinstance(report_data.get('lmi_definition'), dict) and report_data['lmi_definition']:
            sections.append({
                'section_name': 'lmi_definition',
                'section_type': 'data_table',
                'section_category': 'tables',
                'section_data': sanitize_nan_values(report_data['lmi_definition']),
                'section_metadata': {},
                'display_order': display_order
            })
            display_order += 1

        # Share of population by tract type, Table 1's added column (2026-12-14).
        if isinstance(report_data.get('population_share'), dict) and report_data['population_share'].get('shares'):
            sections.append({
                'section_name': 'population_share',
                'section_type': 'data_table',
                'section_category': 'tables',
                'section_data': sanitize_nan_values(report_data['population_share']),
                'section_metadata': {},
                'display_order': display_order
            })
            display_order += 1

        # Raw data (optional, can be large)
        if 'raw_data' in report_data:
            df = report_data['raw_data']
            if hasattr(df, 'to_dict'):
                sections.append({
                    'section_name': 'raw_data',
                    'section_type': 'raw_data',
                    'section_category': 'raw',
                    'section_data': df.to_dict('records'),
                    'section_metadata': {
                        'columns': list(df.columns) if hasattr(df, 'columns') else [],
                        'row_count': len(df) if hasattr(df, '__len__') else 0
                    },
                    'display_order': display_order
                })
                display_order += 1
        
        # AI insights
        ai_insights = result_data.get('ai_insights', {})
        for insight_name in ['executive_summary', 'key_findings']:
            if insight_name in ai_insights:
                sections.append({
                    'section_name': insight_name,
                    'section_type': 'ai_summary',
                    'section_category': 'ai_insights',
                    'section_data': {'text': ai_insights[insight_name]},
                    'section_metadata': {
                        'word_count': len(ai_insights[insight_name].split()) if isinstance(ai_insights[insight_name], str) else 0
                    },
                    'display_order': display_order
                })
                display_order += 1
        
        # overview, overview_source: the report overview and whether the model arranged it (2026-12-06);
        # without them the page and PDF had no overview and no AI caption.
        for insight_name in ['trends_analysis', 'bank_strategies', 'community_impact', 'hhi_trends_discussion',
                             'overview', 'overview_source', 'overview_intro', 'overview_woven']:
            if insight_name in ai_insights:
                sections.append({
                    'section_name': insight_name,
                    'section_type': 'ai_narrative',
                    'section_category': 'ai_insights',
                    'section_data': {'text': ai_insights[insight_name]},
                    'section_metadata': {
                        'word_count': len(ai_insights[insight_name].split()) if isinstance(ai_insights[insight_name], str) else 0
                    },
                    'display_order': display_order
                })
                display_order += 1
        
        _append_section_sources(sections, ai_insights, display_order)
        display_order += 1

        # Table introductions and narratives (nested)
        if 'table_introductions' in ai_insights:
            for table_name, intro_text in ai_insights['table_introductions'].items():
                sections.append({
                    'section_name': f'table_introduction_{table_name}',
                    'section_type': 'ai_narrative',
                    'section_category': 'ai_insights',
                    'section_data': {'text': intro_text, 'table': table_name},
                    'section_metadata': {'word_count': len(intro_text.split()) if isinstance(intro_text, str) else 0},
                    'display_order': display_order
                })
                display_order += 1
        
        if 'table_narratives' in ai_insights:
            for table_name, narrative_text in ai_insights['table_narratives'].items():
                sections.append({
                    'section_name': f'table_narrative_{table_name}',
                    'section_type': 'ai_narrative',
                    'section_category': 'ai_insights',
                    'section_data': {'text': narrative_text, 'table': table_name},
                    'section_metadata': {'word_count': len(narrative_text.split()) if isinstance(narrative_text, str) else 0},
                    'display_order': display_order
                })
                display_order += 1
    
    elif app_name.lower() == 'bizsight':
        # Data tables - sanitize NaN values before storing
        # county_summary_counts: the loans and dollars behind the county tables' shares, for the hover (Jay, 2026-12-13).
        for table_name in ['county_summary_table', 'comparison_table', 'top_lenders_table', 'county_summary_counts']:
            if table_name in result_data:
                table_data = result_data[table_name]
                if isinstance(table_data, list):
                    # Sanitize NaN values to prevent JSON serialization errors
                    sanitized_data = sanitize_nan_values(table_data)
                    sections.append({
                        'section_name': table_name,
                        'section_type': 'data_table',
                        'section_category': 'tables',
                        'section_data': sanitized_data,
                        'section_metadata': {
                            'row_count': len(table_data),
                            'columns': list(table_data[0].keys()) if table_data else []
                        },
                        'display_order': display_order
                    })
                    display_order += 1

        # HHI data
        if 'hhi' in result_data and result_data['hhi']:
            sections.append({
                'section_name': 'hhi',
                'section_type': 'data_table',
                'section_category': 'metrics',
                'section_data': sanitize_nan_values(result_data['hhi']),
                'section_metadata': {'data_type': 'hhi_metric'},
                'display_order': display_order
            })
            display_order += 1

        if 'hhi_by_year' in result_data:
            sections.append({
                'section_name': 'hhi_by_year',
                'section_type': 'data_table',
                'section_category': 'metrics',
                'section_data': sanitize_nan_values(result_data['hhi_by_year']),
                'section_metadata': {'row_count': len(result_data['hhi_by_year'])},
                'display_order': display_order
            })
            display_order += 1

        # Geographic data
        if 'tract_data_for_map' in result_data:
            sections.append({
                'section_name': 'tract_data_for_map',
                'section_type': 'data_table',
                'section_category': 'geographic',
                'section_data': sanitize_nan_values(result_data['tract_data_for_map']),
                'section_metadata': {'row_count': len(result_data['tract_data_for_map'])},
                'display_order': display_order
            })
            display_order += 1

        # Summary table (displayed next to the map)
        if 'summary_table' in result_data:
            sections.append({
                'section_name': 'summary_table',
                'section_type': 'data_table',
                'section_category': 'summary',
                'section_data': sanitize_nan_values(result_data['summary_table']),
                'section_metadata': {'data_type': 'summary_statistics'},
                'display_order': display_order
            })
            display_order += 1

        # Metadata
        if 'metadata' in result_data:
            sections.append({
                'section_name': 'metadata',
                'section_type': 'metadata',
                'section_category': 'metadata',
                'section_data': sanitize_nan_values(result_data['metadata']),
                'section_metadata': {},
                'display_order': display_order
            })
            display_order += 1

        # AI insights - include both legacy and new split insight names
        ai_insights = result_data.get('ai_insights', {})
        ai_insight_names = [
            # Legacy names (combined discussions)
            'county_summary_discussion', 'comparison_discussion',
            'top_lenders_discussion', 'hhi_trends_discussion',
            # New split names (separate number and amount discussions)
            'county_summary_number_discussion', 'county_summary_amount_discussion',
            'comparison_number_discussion', 'comparison_amount_discussion',
            'top_lenders_number_discussion', 'top_lenders_amount_discussion',
            # Key findings
            'key_findings',
            # The report overview and whether the model arranged it (2026-12-06)
            'overview', 'overview_source',
            # The overview's fixed intro and its woven findings (2026-12-07)
            'overview_intro', 'overview_woven',
        ]
        for insight_name in ai_insight_names:
            if insight_name in ai_insights and ai_insights[insight_name]:
                sections.append({
                    'section_name': insight_name,
                    'section_type': 'ai_narrative',
                    'section_category': 'ai_insights',
                    'section_data': {'text': ai_insights[insight_name]},
                    'section_metadata': {
                        'word_count': len(ai_insights[insight_name].split()) if isinstance(ai_insights[insight_name], str) else 0
                    },
                    'display_order': display_order
                })
                display_order += 1
        _append_section_sources(sections, ai_insights, display_order)
        display_order += 1
    
    elif app_name.lower() == 'mergermeter':
        # Excel sheets as data tables
        report_data = result_data.get('report_data', {})
        for sheet_name, sheet_data in report_data.items():
            if isinstance(sheet_data, dict) and 'data' in sheet_data:
                sections.append({
                    'section_name': sheet_name,
                    'section_type': 'data_table',
                    'section_category': 'tables',
                    'section_data': sheet_data['data'],
                    'section_metadata': {
                        'headers': sheet_data.get('headers', []),
                        'row_count': len(sheet_data['data'])
                    },
                    'display_order': display_order
                })
                display_order += 1
    
    elif app_name.lower() == 'lendsight':
        # LendSight structure - report_data contains pandas DataFrames
        report_data = result_data.get('report_data', {})
        if isinstance(report_data, dict):
            import pandas as pd

            # Handle hhi separately as a metrics section
            if 'hhi' in report_data and report_data['hhi']:
                hhi_data = report_data['hhi']
                sections.append({
                    'section_name': 'hhi',
                    'section_type': 'data_table',
                    'section_category': 'metrics',
                    'section_data': hhi_data if isinstance(hhi_data, dict) else {'hhi': hhi_data},
                    'section_metadata': {'data_type': 'hhi_metric'},
                    'display_order': display_order
                })
                display_order += 1

            # NOTE: raw_data is NOT stored - it's too large (can be 20k+ records)
            # Excel exports will need to regenerate data from original query
            # or use the stored summary tables instead

            for key, value in report_data.items():
                # Skip items we've already handled or that are stored elsewhere
                # Note: census_data is stored in result_summary
                if key in ['census_data', 'hhi', 'raw_data']:
                    continue
                
                # Convert DataFrame to list of dicts if needed
                if isinstance(value, pd.DataFrame):
                    if not value.empty:
                        import numpy as np
                        # Replace all NaN types before converting to dict
                        # This handles pd.NA, pd.NaT, np.nan, and any other NaN values
                        df_cleaned = value.replace({pd.NA: None, pd.NaT: None})
                        df_cleaned = df_cleaned.replace({np.nan: None})
                        # Convert any remaining NaN values to None using where()
                        df_cleaned = df_cleaned.where(pd.notnull(df_cleaned), None)
                        sections.append({
                            'section_name': key,
                            'section_type': 'data_table',
                            'section_category': 'tables',
                            'section_data': df_cleaned.to_dict('records'),
                            'section_metadata': {
                                'row_count': len(value),
                                'columns': list(value.columns)
                            },
                            'display_order': display_order
                        })
                        display_order += 1
                elif isinstance(value, list):
                    # Already a list
                    sections.append({
                        'section_name': key,
                        'section_type': 'data_table',
                        'section_category': 'tables',
                        'section_data': value,
                        'section_metadata': {'row_count': len(value)},
                        'display_order': display_order
                    })
                    display_order += 1
                elif isinstance(value, dict) and value:
                    # Dict data (like hhi) - but we skip hhi above, so this handles other dicts
                    sections.append({
                        'section_name': key,
                        'section_type': 'data_table',
                        'section_category': 'metrics',
                        'section_data': value,
                        'section_metadata': {},
                        'display_order': display_order
                    })
                    display_order += 1
        
        # AI insights for LendSight
        ai_insights = result_data.get('ai_insights', {})
        if isinstance(ai_insights, dict):
            # Extract all AI insights
            for insight_name, insight_value in ai_insights.items():
                if isinstance(insight_value, str):
                    # Simple text insights
                    sections.append({
                        'section_name': insight_name,
                        'section_type': 'ai_summary' if insight_name in ['executive_summary', 'key_findings'] else 'ai_narrative',
                        'section_category': 'ai_insights',
                        'section_data': {'text': insight_value},
                        'section_metadata': {
                            'word_count': len(insight_value.split()) if isinstance(insight_value, str) else 0
                        },
                        'display_order': display_order
                    })
                    display_order += 1
                elif isinstance(insight_value, dict):
                    # Nested structures like table_introductions, table_narratives
                    if insight_name in ['table_introductions', 'table_narratives']:
                        for table_name, text in insight_value.items():
                            section_type = 'ai_narrative'
                            prefix = 'table_introduction_' if insight_name == 'table_introductions' else 'table_narrative_'
                            sections.append({
                                'section_name': f'{prefix}{table_name}',
                                'section_type': section_type,
                                'section_category': 'ai_insights',
                                'section_data': {'text': text, 'table': table_name},
                                'section_metadata': {
                                    'word_count': len(text.split()) if isinstance(text, str) else 0
                                },
                                'display_order': display_order
                            })
                            display_order += 1
                    else:
                        # Other nested dicts - store as-is
                        sections.append({
                            'section_name': insight_name,
                            'section_type': 'ai_narrative',
                            'section_category': 'ai_insights',
                            'section_data': insight_value,
                            'section_metadata': {},
                            'display_order': display_order
                        })
                        display_order += 1
    
    elif app_name.lower() == 'branchmapper':
        # BranchMapper structure (to be implemented based on actual structure)
        report_data = result_data.get('report_data', {})
        if isinstance(report_data, dict):
            for key, value in report_data.items():
                if isinstance(value, list):
                    sections.append({
                        'section_name': key,
                        'section_type': 'data_table',
                        'section_category': 'tables',
                        'section_data': value,
                        'section_metadata': {'row_count': len(value)},
                        'display_order': display_order
                    })
                    display_order += 1
    
    return sections


def latest_sections(rows: List[Any]) -> List[Any]:
    """Rows with one row per (section_name, section_type): the newest by
    created_at, the later row on a tie. A run stored tables first writes its
    narrative and metadata sections again when the narratives are done
    (staged_results.complete_partial_result); the later row is the one to use.
    Rows with no section (a result with none) are kept. Order is kept."""
    keep: Dict[Any, int] = {}
    for i, row in enumerate(rows):
        name = getattr(row, 'section_name', None)
        if name is None:
            continue
        key = (name, getattr(row, 'section_type', None))
        if key in keep:
            j = keep[key]
            new, old = getattr(row, 'created_at', None), getattr(rows[j], 'created_at', None)
            if old is not None and new is not None and new < old:
                continue
        keep[key] = i
    kept = set(keep.values())
    return [row for i, row in enumerate(rows) if getattr(row, 'section_name', None) is None or i in kept]


def narrative_state(rows: List[Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """{narratives_pending, narratives_orphaned, narrative_restarts} for a
    run's rows (all share the result row's status). Pending while the
    narratives are being written; orphaned when a pending run (its first
    writer or a restarted one) has had no sign of its writer (the row itself,
    or a heartbeat section) for NARRATIVE_ORPHAN_SECONDS. narrative_restarts
    is the restart count the status records (0 when not pending); the claim
    for the next restart must match it exactly."""
    restarts = restart_count(getattr(rows[0], 'status', STATUS_COMPLETED)) if rows else None
    if restarts is None:
        return {'narratives_pending': False, 'narratives_orphaned': False, 'narrative_restarts': 0}
    now = now or datetime.now(timezone.utc)

    def utc(value):
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value if isinstance(value, datetime) else None
    signs = [utc(getattr(rows[0], 'result_created_at', None))] + [
        utc(getattr(r, 'created_at', None)) for r in rows
        if getattr(r, 'section_name', None) == NARRATIVE_HEARTBEAT_SECTION]
    signs = [t for t in signs if t is not None]
    orphaned = bool(signs) and (now - max(signs)).total_seconds() > NARRATIVE_ORPHAN_SECONDS
    return {'narratives_pending': True, 'narratives_orphaned': orphaned, 'narrative_restarts': restarts}


def get_cached_result(app_name: str, params: Dict[str, Any], 
                     user_type: str = 'public') -> Optional[Dict[str, Any]]:
    """
    Check if a cached result exists and retrieve it with all sections.
    Returns None if cache miss, or dict with 'job_id', 'result_data', 'cache_key' if cache hit.
    """
    cache_key = generate_cache_key(app_name, params)
    client = get_bigquery_client(PROJECT_ID, app_name=app_name)

    # Check cache
    cache_query = f"""
    SELECT 
        c.job_id,
        c.cache_key,
        c.access_count,
        r.status
    FROM `{CACHE_TABLE}` c
    INNER JOIN `{RESULTS_TABLE}` r ON c.job_id = r.job_id
    WHERE c.cache_key = @cache_key
        AND (c.expires_at IS NULL OR c.expires_at > CURRENT_TIMESTAMP())
        AND r.status = 'completed'
    LIMIT 1
    """
    
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("cache_key", "STRING", cache_key)
        ]
    )
    
    try:
        query_job = client.query(cache_query, job_config=job_config)
        cache_results = list(query_job.result())
        
        if not cache_results:
            return None
        
        cache_row = cache_results[0]
        job_id = cache_row.job_id
        
        # Get all sections for this job
        sections_query = f"""
        SELECT 
            section_name,
            section_type,
            section_category,
            section_data,
            section_metadata,
            display_order,
            created_at
        FROM `{SECTIONS_TABLE}`
        WHERE job_id = @job_id
            AND section_type NOT IN ('narrative_job', 'narrative_heartbeat')
        ORDER BY display_order ASC
        """
        
        sections_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("job_id", "STRING", job_id)
            ]
        )
        
        sections_job = client.query(sections_query, job_config=sections_config)
        sections_rows = latest_sections(list(sections_job.result()))

        # Validate that we have enough sections for a complete result
        # LendSight should have at least 5 sections (summary, demographic_overview, etc.)
        # If not, the cache entry is incomplete and should be ignored
        # MergerMeter stores no sections: its result is the workbook in GCS,
        # found by job_id (mergermeter_ops.ensure_local_excel). Requiring 2
        # sections meant no MergerMeter entry was ever served.
        min_sections = {'lendsight': 5, 'branchsight': 3, 'bizsight': 3, 'mergermeter': 0}
        min_count = min_sections.get(app_name.lower(), 2)
        if len(sections_rows) < min_count:
            print(f"[WARNING] Cache entry has only {len(sections_rows)} sections, expected at least {min_count}. Ignoring incomplete cache.")
            return None
        
        # Reconstruct result_data from sections
        result_data = {}
        report_data = {}
        ai_insights = {}
        
        for row in sections_rows:
            section_name = row.section_name
            section_type = row.section_type
            section_data = json.loads(row.section_data) if isinstance(row.section_data, str) else row.section_data
            
            if section_type == 'data_table' or section_type == 'raw_data':
                # Store in report_data
                if app_name.lower() == 'mergermeter':
                    # MergerMeter stores sheets with headers
                    metadata = json.loads(row.section_metadata) if isinstance(row.section_metadata, str) else row.section_metadata
                    report_data[section_name] = {
                        'headers': metadata.get('headers', []),
                        'data': section_data
                    }
                else:
                    report_data[section_name] = section_data
            elif section_type in ['ai_summary', 'ai_narrative']:
                # Store in ai_insights
                if 'text' in section_data:
                    # Handle nested table introductions/narratives
                    if section_name.startswith('table_introduction_'):
                        table_name = section_name.replace('table_introduction_', '')
                        if 'table_introductions' not in ai_insights:
                            ai_insights['table_introductions'] = {}
                        ai_insights['table_introductions'][table_name] = section_data['text']
                    elif section_name.startswith('table_narrative_'):
                        table_name = section_name.replace('table_narrative_', '')
                        if 'table_narratives' not in ai_insights:
                            ai_insights['table_narratives'] = {}
                        ai_insights['table_narratives'][table_name] = section_data['text']
                    else:
                        ai_insights[section_name] = section_data['text']
                else:
                    ai_insights[section_name] = section_data
        
        result_data['report_data'] = report_data
        result_data['ai_insights'] = ai_insights
        
        # Update cache access stats
        update_query = f"""
        UPDATE `{CACHE_TABLE}`
        SET 
            last_accessed = CURRENT_TIMESTAMP(),
            access_count = access_count + 1
        WHERE cache_key = @cache_key
        """
        client.query(update_query, job_config=job_config).result()
        
        return {
            'job_id': job_id,
            'cache_key': cache_row.cache_key,
            'result_data': result_data,
            'cached': True,
            'access_count': cache_row.access_count
        }
        
    except Exception as e:
        print(f"Error checking cache: {e}")
        import traceback
        traceback.print_exc()
        return None


def get_analysis_result_by_job_id(job_id: str) -> Optional[Dict[str, Any]]:
    """
    Retrieve analysis result from BigQuery by job_id.
    Returns None if not found, or dict with 'report_data', 'ai_insights', 'metadata' if found.
    This is the primary method for retrieving results - BigQuery-only, no in-memory storage.
    """
    client = get_bigquery_client(PROJECT_ID, app_name='cache')

    # Query BigQuery for this job_id
    query = f"""
    SELECT 
        r.result_summary,
        r.sections_summary,
        r.status,
        r.created_at AS result_created_at,
        s.section_name,
        s.section_type,
        s.section_category,
        s.section_data,
        s.section_metadata,
        s.display_order,
        s.created_at
    FROM `{RESULTS_TABLE}` r
    LEFT JOIN `{SECTIONS_TABLE}` s ON r.job_id = s.job_id
        AND s.section_type != 'narrative_job'
    WHERE r.job_id = @job_id
        AND r.status IN ({', '.join(repr(s) for s in (STATUS_COMPLETED,) + PENDING_STATUSES)})
    ORDER BY s.display_order ASC
    """
    
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("job_id", "STRING", job_id)
        ]
    )
    
    try:
        query_job = client.query(query, job_config=job_config)
        rows = latest_sections(list(query_job.result()))

        if not rows:
            return None
        state = narrative_state(rows)
        
        # Reconstruct result from sections
        report_data = {}
        ai_insights = {}
        metadata = {}
        
        # Get metadata from first row's result_summary
        if rows[0].result_summary:
            summary = json.loads(rows[0].result_summary) if isinstance(rows[0].result_summary, str) else rows[0].result_summary
            census_data_retrieved = summary.get('census_data', None)
            # Only use census_data if it has actual content (not empty dict)
            if census_data_retrieved and (not isinstance(census_data_retrieved, dict) or len(census_data_retrieved) > 0):
                census_data_final = census_data_retrieved
            else:
                census_data_final = None
            
            print(f"[DEBUG] Retrieved census_data: type={type(census_data_final)}, value={census_data_final if not isinstance(census_data_final, dict) or len(census_data_final) <= 3 else f'dict with {len(census_data_final)} keys'}")
            
            # Extract county and year info
            counties_list = summary.get('counties', [])
            years_list = summary.get('years', [])

            # Construct county_name from counties list
            county_name = ''
            if counties_list:
                first_county = counties_list[0]
                if isinstance(first_county, dict):
                    county_name = first_county.get('name', '')
                elif isinstance(first_county, str):
                    county_name = first_county

            # Construct year_range from years list
            year_range = ''
            if years_list:
                sorted_years = sorted(years_list)
                if len(sorted_years) == 1:
                    year_range = str(sorted_years[0])
                else:
                    year_range = f"{sorted_years[0]}-{sorted_years[-1]}"

            metadata = {
                'counties': counties_list,
                'years': years_list,
                'county_name': county_name,
                'year_range': year_range,
                'generated_at': summary.get('created_at', ''),
                'app_name': summary.get('app_name', ''),
                'total_records': summary.get('total_records', 0),
                'loan_purpose': summary.get('loan_purpose', ['purchase']),
                'census_data': census_data_final,
                'perf': summary.get('perf'),
                'perf_ref': summary.get('perf_ref'),
            }
        else:
            # Default metadata if result_summary is missing
            metadata = {
                'counties': [],
                'years': [],
                'county_name': '',
                'year_range': '',
                'generated_at': '',
                'app_name': '',
                'total_records': 0,
                'loan_purpose': ['purchase'],
                'census_data': None
            }
        
        # Reconstruct sections
        print(f"[DEBUG] Reconstructing from {len(rows)} rows...")
        for row in rows:
            if row.section_name:
                print(f"[DEBUG] Processing section: {row.section_name} (type: {row.section_type})")
                section_data = json.loads(row.section_data) if isinstance(row.section_data, str) else row.section_data
                
                if row.section_type in ['data_table', 'raw_data']:
                    # Handle MergerMeter format with headers
                    if isinstance(section_data, dict) and 'headers' in section_data:
                        report_data[row.section_name] = section_data
                    else:
                        report_data[row.section_name] = section_data
                    print(f"[DEBUG] Added to report_data: {row.section_name}")
                elif row.section_type in ['ai_summary', 'ai_narrative']:
                    print(f"[DEBUG] AI section - section_data type: {type(section_data)}, keys: {section_data.keys() if isinstance(section_data, dict) else 'N/A'}")
                    if isinstance(section_data, dict) and 'text' in section_data:
                        # Handle nested table introductions/narratives
                        if row.section_name.startswith('table_introduction_'):
                            table_name = row.section_name.replace('table_introduction_', '')
                            if 'table_introductions' not in ai_insights:
                                ai_insights['table_introductions'] = {}
                            ai_insights['table_introductions'][table_name] = section_data['text']
                            print(f"[DEBUG] Added table_introduction for {table_name}, length: {len(section_data['text']) if section_data['text'] else 0}")
                        elif row.section_name.startswith('table_narrative_'):
                            table_name = row.section_name.replace('table_narrative_', '')
                            if 'table_narratives' not in ai_insights:
                                ai_insights['table_narratives'] = {}
                            ai_insights['table_narratives'][table_name] = section_data['text']
                            print(f"[DEBUG] Added table_narrative for {table_name}, length: {len(section_data['text']) if section_data['text'] else 0}")
                        else:
                            ai_insights[row.section_name] = section_data['text']
                            print(f"[DEBUG] Added AI insight: {row.section_name}, length: {len(section_data['text']) if section_data['text'] else 0}")
                    else:
                        # Store as-is if not in expected format
                        ai_insights[row.section_name] = section_data
                        print(f"[DEBUG] Added AI insight (raw): {row.section_name}, type: {type(section_data)}")
                elif row.section_type == 'metadata':
                    # Merge stored metadata with default metadata
                    if isinstance(section_data, dict):
                        metadata.update(section_data)
                        print(f"[DEBUG] Merged metadata from section: {row.section_name}")
                elif row.section_type in (NARRATIVE_JOB_SECTION, NARRATIVE_HEARTBEAT_SECTION):
                    pass  # a staged run's own bookkeeping (staged_results.py)
                else:
                    print(f"[DEBUG] Unknown section type: {row.section_type}, skipping")

        # Determine app name from metadata
        app_name = metadata.get('app_name', '').lower()

        # For BizSight, flatten the result to match frontend expectations
        # The frontend expects data.summary_table, data.hhi, etc. at the top level
        if app_name == 'bizsight':
            result = {
                'success': True,
                'report_data': report_data.get('report_data', {}),  # Nested report_data if present
                'ai_insights': ai_insights,
                'metadata': metadata,
                # Flatten BizSight-specific fields to top level
                'summary_table': report_data.get('summary_table', {}),
                'tract_data_for_map': report_data.get('tract_data_for_map', []),
                'county_summary_table': report_data.get('county_summary_table', []),
                'county_summary_counts': report_data.get('county_summary_counts', []),
                'comparison_table': report_data.get('comparison_table', []),
                'top_lenders_table': report_data.get('top_lenders_table', []),
                'hhi': report_data.get('hhi', None),
                'hhi_by_year': report_data.get('hhi_by_year', []),
            }
        else:
            result = {
                'report_data': report_data,
                'ai_insights': ai_insights,
                'metadata': metadata
            }

        # Tables first, text after (staged_results.py): whether the narratives
        # are still being written, or their step stopped.
        result.update(state)

        # Debug logging
        print(f"[DEBUG] get_analysis_result_by_job_id returning (app: {app_name}):")
        if app_name == 'bizsight':
            print(f"  - summary_table keys: {list(result.get('summary_table', {}).keys()) if isinstance(result.get('summary_table'), dict) else 'N/A'}")
            print(f"  - county_summary_table length: {len(result.get('county_summary_table', []))}")
            print(f"  - comparison_table length: {len(result.get('comparison_table', []))}")
            print(f"  - top_lenders_table length: {len(result.get('top_lenders_table', []))}")
            print(f"  - hhi: {result.get('hhi')}")
            print(f"  - hhi_by_year length: {len(result.get('hhi_by_year', []))}")
            print(f"  - tract_data_for_map length: {len(result.get('tract_data_for_map', []))}")
        else:
            print(f"  - report_data keys: {list(report_data.keys())}")
        print(f"  - ai_insights keys: {list(ai_insights.keys())}")
        print(f"  - metadata keys: {list(metadata.keys())}")

        return result
        
    except Exception as e:
        print(f"Error retrieving analysis result by job_id from BigQuery: {e}")
        import traceback
        traceback.print_exc()
        return None


def _delete_previous_entry(client, cache_key: str) -> None:
    """Delete the cache entry for cache_key with its result row and sections
    (a force refresh replaces them). Errors are logged and ignored."""
    try:
        old_job_config = bigquery.QueryJobConfig(
            query_parameters=[bigquery.ScalarQueryParameter("cache_key", "STRING", cache_key)])
        old_job_result = list(client.query(
            f"SELECT job_id FROM `{CACHE_TABLE}` WHERE cache_key = @cache_key",
            job_config=old_job_config).result())
        if not old_job_result:
            return
        old_job_id = old_job_result[0].job_id
        print(f"[INFO] Found existing cache entry for cache_key {cache_key[:16]}... with job_id {old_job_id}. Deleting old data.")
        sections_config = bigquery.QueryJobConfig(
            query_parameters=[bigquery.ScalarQueryParameter("old_job_id", "STRING", old_job_id)])
        client.query(f"DELETE FROM `{SECTIONS_TABLE}` WHERE job_id = @old_job_id",
                     job_config=sections_config).result()
        client.query(f"DELETE FROM `{RESULTS_TABLE}` WHERE job_id = @old_job_id",
                     job_config=sections_config).result()
        client.query(f"DELETE FROM `{CACHE_TABLE}` WHERE cache_key = @cache_key",
                     job_config=old_job_config).result()
        print(f"[OK] Deleted old cache entry and associated data for job_id {old_job_id}")
    except Exception as cleanup_error:
        print(f"[WARNING] Error during cache cleanup (non-fatal): {cleanup_error}")


def _result_summary(app_name: str, result_data: Dict[str, Any],
                    metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The analysis_results.result_summary JSON for a run."""
    census_data_value = metadata.get('census_data', None) if metadata else None
    # Only store census_data if it has actual content (not empty dict)
    if census_data_value and (not isinstance(census_data_value, dict) or len(census_data_value) > 0):
        census_data_to_store = census_data_value
    else:
        census_data_to_store = None
    return {
        'counties': metadata.get('counties', []) if metadata else [],
        'years': metadata.get('years', []) if metadata else [],
        'created_at': datetime.now(timezone.utc).isoformat(),
        'app_name': app_name,
        'total_records': metadata.get('total_records', 0) if metadata else 0,
        'loan_purpose': metadata.get('loan_purpose', ['purchase']) if metadata else ['purchase'],
        'census_data': census_data_to_store,
        # Stage timings of the run (spec 04 A5). Apps put them in the result's
        # own metadata; not every app stores that as a section, so keep them here.
        'perf': (result_data.get('metadata') or {}).get('perf'),
        'perf_ref': (result_data.get('metadata') or {}).get('perf_ref'),
    }


def _sections_summary(sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Quick reference of a run's sections (analysis_results.sections_summary)."""
    return [{'section_name': s['section_name'], 'section_type': s['section_type'],
             'section_category': s.get('section_category'), 'display_order': s.get('display_order', 0)}
            for s in sections]


def _insert_sections(client, app_name: str, job_id: str, sections: List[Dict[str, Any]]) -> None:
    print(f"[DEBUG] Storing {len(sections)} sections to BigQuery...")
    for batch in _section_batches(sections):
        try:
            client.query(SECTIONS_INSERT, job_config=bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("job_id", "STRING", job_id),
                bigquery.ScalarQueryParameter("app_name", "STRING", app_name.lower()),
                bigquery.ArrayQueryParameter("sections", "STRUCT", batch),
            ])).result()
            print(f"  [OK] Stored {len(batch)} sections")
        except Exception as section_error:
            print(f"  [ERROR] Failed to store {len(batch)} sections: {section_error}")
            raise


RESULTS_INSERT = f"""
INSERT INTO `{RESULTS_TABLE}`
(job_id, app_name, cache_key, result_summary, sections_summary,
 created_at, created_by_user_type, analysis_duration_seconds,
 bigquery_queries_count, ai_calls_count, status, error_message)
VALUES
(@job_id, @app_name, @cache_key, PARSE_JSON(@result_summary), PARSE_JSON(@sections_summary),
 CURRENT_TIMESTAMP(), @user_type, @duration,
 @bq_queries, @ai_calls, @status, @error)
"""


def _insert_results_row(client, app_name: str, job_id: str, cache_key: str,
                        result_summary: Dict[str, Any], sections: List[Dict[str, Any]],
                        user_type: str, metadata: Optional[Dict[str, Any]], status: str) -> None:
    client.query(RESULTS_INSERT, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("job_id", "STRING", job_id),
        bigquery.ScalarQueryParameter("app_name", "STRING", app_name.lower()),
        bigquery.ScalarQueryParameter("cache_key", "STRING", cache_key),
        bigquery.ScalarQueryParameter("result_summary", "STRING", _json_for_bigquery(result_summary)),
        bigquery.ScalarQueryParameter("sections_summary", "STRING", json.dumps(_sections_summary(sections))),
        bigquery.ScalarQueryParameter("user_type", "STRING", user_type),
        bigquery.ScalarQueryParameter("duration", "FLOAT64", metadata.get('duration_seconds', 0.0) if metadata else 0.0),
        bigquery.ScalarQueryParameter("bq_queries", "INT64", metadata.get('bq_queries_count', 0) if metadata else 0),
        bigquery.ScalarQueryParameter("ai_calls", "INT64", metadata.get('ai_calls_count', 0) if metadata else 0),
        bigquery.ScalarQueryParameter("status", "STRING", status),
        bigquery.ScalarQueryParameter("error", "STRING", None),
    ])).result()


CACHE_INSERT = f"""
INSERT INTO `{CACHE_TABLE}`
(cache_key, app_name, job_id, parameters_hash, parameters_json,
 created_at, created_by_user_type, last_accessed, access_count,
 result_size_bytes, cost_saved_usd, expires_at)
VALUES
(@cache_key, @app_name, @job_id, @params_hash, PARSE_JSON(@params_json),
 CURRENT_TIMESTAMP(), @user_type, CURRENT_TIMESTAMP(), 0,
 @result_size, 0.0, @expires_at)
"""


def _insert_cache_entry(client, app_name: str, params: Dict[str, Any], job_id: str,
                        result_data: Dict[str, Any], user_type: str,
                        expires_in: Optional[timedelta]) -> None:
    """Map cache_key to job_id: from here on the run is served as a cache hit."""
    normalized_params = normalize_parameters(app_name, params)
    params_hash = hashlib.sha256(json.dumps(normalized_params, sort_keys=True).encode()).hexdigest()
    total_size = len(json.dumps(result_data, default=str).encode('utf-8'))
    client.query(CACHE_INSERT, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("cache_key", "STRING", generate_cache_key(app_name, params)),
        bigquery.ScalarQueryParameter("app_name", "STRING", app_name.lower()),
        bigquery.ScalarQueryParameter("job_id", "STRING", job_id),
        bigquery.ScalarQueryParameter("params_hash", "STRING", params_hash),
        bigquery.ScalarQueryParameter("params_json", "STRING", json.dumps(normalized_params)),
        bigquery.ScalarQueryParameter("user_type", "STRING", user_type),
        bigquery.ScalarQueryParameter("result_size", "INT64", total_size),
        # None for results held wholly in BigQuery; an app whose result
        # is a file with its own retention passes that retention, so a
        # hit never outlives the file (get_cached_result skips expired).
        bigquery.ScalarQueryParameter(
            "expires_at", "TIMESTAMP",
            datetime.now(timezone.utc) + expires_in if expires_in else None),
    ])).result()


def store_cached_result(app_name: str, params: Dict[str, Any],
                       job_id: str, result_data: Dict[str, Any],
                       user_type: str = 'public',
                       metadata: Optional[Dict[str, Any]] = None,
                       expires_in: Optional[timedelta] = None) -> None:
    """
    Store analysis result in BigQuery with section-based storage.
    If a cache entry with the same cache_key already exists (e.g., force_refresh),
    the old entry and its associated data are deleted first.
    """
    cache_key = generate_cache_key(app_name, params)
    client = get_bigquery_client(PROJECT_ID, app_name=app_name)

    # Delete any existing cache entry with the same cache_key (for force_refresh scenarios)
    _delete_previous_entry(client, cache_key)

    sections = extract_sections(app_name, result_data)
    result_summary = _result_summary(app_name, result_data, metadata)

    try:
        # IMPORTANT: Insert sections FIRST, before the results row.
        # The results row has status='completed' which makes data visible to the
        # report-data endpoint. If we insert results first, the frontend can query
        # via LEFT JOIN and get partial data before all sections are stored.
        _insert_sections(client, app_name, job_id, sections)

        # Now insert result summary (with status='completed') - all sections exist at this point
        _insert_results_row(client, app_name, job_id, cache_key, result_summary, sections,
                            user_type, metadata, STATUS_COMPLETED)

        # Insert cache entry last (maps cache_key -> job_id for cache lookups)
        _insert_cache_entry(client, app_name, params, job_id, result_data, user_type, expires_in)

        print(f"[OK] Stored cache entry, result summary, and {len(sections)} sections for job_id: {job_id}")

    except Exception as e:
        print(f"[ERROR] Error storing in BigQuery: {e}")
        import traceback
        traceback.print_exc()
        raise


def log_usage(user_type: str, app_name: str, params: Dict[str, Any],
             cache_key: str, cache_hit: bool, job_id: str,
             response_time_ms: int = 0,
             costs: Optional[Dict[str, float]] = None,
             error_message: Optional[str] = None,
             request_id: Optional[str] = None,
             user_id: Optional[str] = None,
             user_email: Optional[str] = None,
             ip_address: Optional[str] = None,
             user_agent: Optional[str] = None,
             credentials_app: Optional[str] = None) -> None:
    """
    Log usage to BigQuery usage_log table.
    
    Args:
        user_type: Type of user (admin, staff, member, etc.)
        app_name: Name of the app (lendsight, bizsight, etc.)
        params: Analysis parameters
        cache_key: Cache key for the request
        cache_hit: Whether the result was served from cache
        job_id: Unique job identifier
        response_time_ms: Response time in milliseconds
        costs: Dict with 'bigquery', 'ai', 'total' costs
        error_message: Error message if request failed
        request_id: Unique request identifier
        user_id: Firebase Auth UID (for analytics tracking)
        user_email: User's email address (for analytics tracking)
        ip_address: Client IP address (for geolocation)
        user_agent: Client user agent string
        credentials_app: Whose BigQuery account writes the row. None (the
            default) uses app_name's own account; '' uses the general account,
            for an app whose account cannot write the cache dataset (DataExplorer).
    """
    if request_id is None:
        request_id = str(uuid.uuid4())

    client = get_bigquery_client(PROJECT_ID, app_name=app_name if credentials_app is None else (credentials_app or None))

    costs = costs or {}
    
    insert_query = f"""
    INSERT INTO `{USAGE_TABLE}`
    (request_id, timestamp, user_type, app_name, parameters_json,
     cache_key, cache_hit, job_id, response_time_ms,
     bigquery_cost_usd, ai_cost_usd, total_cost_usd, error_message,
     user_id, user_email, ip_address, user_agent)
    VALUES
    (@request_id, CURRENT_TIMESTAMP(), @user_type, @app_name, PARSE_JSON(@params_json),
     @cache_key, @cache_hit, @job_id, @response_time,
     @bq_cost, @ai_cost, @total_cost, @error,
     @user_id, @user_email, @ip_address, @user_agent)
    """
    
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("request_id", "STRING", request_id),
            bigquery.ScalarQueryParameter("user_type", "STRING", user_type),
            bigquery.ScalarQueryParameter("app_name", "STRING", app_name.lower()),
            bigquery.ScalarQueryParameter("params_json", "STRING", json.dumps(params)),
            bigquery.ScalarQueryParameter("cache_key", "STRING", cache_key),
            bigquery.ScalarQueryParameter("cache_hit", "BOOL", cache_hit),
            bigquery.ScalarQueryParameter("job_id", "STRING", job_id),
            bigquery.ScalarQueryParameter("response_time", "INT64", response_time_ms),
            bigquery.ScalarQueryParameter("bq_cost", "FLOAT64", costs.get('bigquery', 0.0)),
            bigquery.ScalarQueryParameter("ai_cost", "FLOAT64", costs.get('ai', 0.0)),
            bigquery.ScalarQueryParameter("total_cost", "FLOAT64", costs.get('total', 0.0)),
            bigquery.ScalarQueryParameter("error", "STRING", error_message),
            bigquery.ScalarQueryParameter("user_id", "STRING", user_id),
            bigquery.ScalarQueryParameter("user_email", "STRING", user_email),
            bigquery.ScalarQueryParameter("ip_address", "STRING", ip_address),
            bigquery.ScalarQueryParameter("user_agent", "STRING", user_agent),
        ]
    )
    
    try:
        client.query(insert_query, job_config=job_config).result()
    except Exception as e:
        print(f"Warning: Failed to log usage: {e}")

