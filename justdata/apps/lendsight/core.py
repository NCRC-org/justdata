#!/usr/bin/env python3
"""
LendSight core analysis logic - Mortgage lending analysis.
Similar structure to BranchSight but for HMDA mortgage data.
"""

import os
import pandas as pd
from typing import Dict
from datetime import datetime, timezone
from justdata.apps.lendsight.data_utils import (
    find_exact_county_match, 
    execute_mortgage_query,
    execute_tiered_queries,
    USE_SUMMARY_TABLES,
    SUMMARY_PROJECT_ID
)
from justdata.apps.lendsight.report_builder import build_mortgage_report
from justdata.apps.lendsight.report_builder.sections.concentration import statewide_market_concentration
from justdata.apps.lendsight.comparison import finish_comparison, start_comparison
from justdata.apps.lendsight import lmi_text
from justdata.apps.lendsight.hud_processor import get_hud_data_for_counties
from justdata.apps.lendsight.version import __version__
from justdata.shared.analysis.narrative.deferred import attach_deferred, json_inputs, narratives_now_or_later
from justdata.shared.utils.perf import perf_stages, start_perf, timed
from justdata.shared.utils.error_ref import GENERIC_ERROR
from justdata.shared.utils.geo_data import is_dc, place_label


# Number of years in LendSight's analysis window.
ANALYSIS_SPAN = 5


def analysis_years() -> list:
    """LendSight's analysis window: the ANALYSIS_SPAN most recent HMDA years."""
    from justdata.shared.core.hmda_years import recent_hmda_years
    return recent_hmda_years(ANALYSIS_SPAN)


def parse_web_parameters(counties_str: str, years_str: str, selection_type: str = 'county', 
                        state_code: str = None, metro_code: str = None) -> tuple:
    """Parse parameters from web interface.
    
    Args:
        counties_str: Semicolon-separated county names (for county selection)
        years_str: Comma-separated years or "all"
        selection_type: 'county', 'state', or 'metro'
        state_code: Two-digit state FIPS code (for state selection)
        metro_code: CBSA code (for metro selection)
    
    Returns:
        Tuple of (counties_list, years_list)
    """
    from justdata.apps.lendsight.data_utils import expand_state_to_counties, expand_metro_to_counties
    
    # Parse years. Empty, "auto" or "all" mean the analysis window: the five
    # most recent verified HMDA years (shared/core/hmda_years.py), so the app
    # moves forward when LATEST_HMDA_YEAR does (ticket 13229533844).
    if not years_str or years_str.strip() == "" or years_str.lower().startswith("auto") \
            or years_str.lower() == "all":
        years = analysis_years()
    else:
        years = [int(y.strip()) for y in years_str.split(",") if y.strip().isdigit()]
        if not years:
            years = analysis_years()
    
    # Parse counties based on selection type
    if selection_type == 'state' and state_code:
        # Expand state to counties
        counties = expand_state_to_counties(state_code)
        if not counties:
            raise ValueError(f"No counties found for state code: {state_code}")
    elif selection_type == 'metro' and metro_code:
        # Expand metro area to counties
        counties = expand_metro_to_counties(metro_code)
        if not counties:
            raise ValueError(f"No counties found for metro code: {metro_code}")
    else:
        # Default: parse counties from string
        counties = [c.strip() for c in counties_str.split(";") if c.strip()]
    
    return counties, years


def load_sql_template() -> str:
    """Load the SQL query template from file."""
    sql_template_path = os.path.join(
        os.path.dirname(__file__), 
        'sql_templates', 
        'mortgage_report.sql'
    )
    try:
        with open(sql_template_path, 'r') as f:
            sql = f.read().strip()
    except FileNotFoundError:
        raise Exception(f"SQL template not found at {sql_template_path}")
    # Two lenders reported 2025 income as monthly income; their incomes and
    # borrower income groups are made annual here (Jay, 2026-12-07).
    from justdata.shared.core.hmda_income_fix import use_corrected_hmda
    return use_corrected_hmda(sql, 'justdata-ncrc.dataexplorer.de_hmda')


def rebuild_narratives(inputs: Dict) -> Dict:
    """The narratives of a stored run, written again from the inputs stored
    with its tables (shared/utils/staged_results.py)."""
    from justdata.apps.lendsight.analysis import LendSightAnalyzer, build_narratives
    return build_narratives(inputs['report_data'], inputs['counties'], [int(y) for y in inputs['years']],
                            LendSightAnalyzer())


def run_analysis(counties_str: str, years_str: str, run_id: str = None, progress_tracker=None, 
                 selection_type: str = 'county', state_code: str = None, metro_code: str = None,
                 loan_purpose: list = None, counties_with_fips: list = None,
                 defer_narratives: bool = False) -> Dict:
    """
    Run mortgage analysis for web interface.
    
    Args:
        counties_str: Semicolon-separated county names (or empty if using state/metro selection)
        years_str: Comma-separated years or "all"
        run_id: Optional run ID for tracking
        progress_tracker: Optional progress tracker for real-time updates
        selection_type: 'county', 'state', or 'metro'
        state_code: Two-digit state FIPS code (for state selection)
        metro_code: CBSA code (for metro selection)
    
    Returns:
        Dictionary with success status and results
    """
    # defer_narratives: return once the tables are built; the model's
    # narratives are written later (shared/analysis/narrative/deferred.py).
    perf_ref = start_perf('lendsight')
    try:
        # Initialize progress
        if progress_tracker:
            progress_tracker.update_progress('initializing', 0, 'Querying federal records')
        
        # Parse parameters with selection context
        counties, years = parse_web_parameters(counties_str, years_str, selection_type, state_code, metro_code)
        
        if progress_tracker:
            progress_tracker.update_progress('preparing_data', 5, 'Querying federal records')
        
        if not counties:
            return {'success': False, 'error': 'No counties provided'}
        
        if not years:
            return {'success': False, 'error': 'No years provided'}
        
        # Clarify county selections
        if progress_tracker:
            progress_tracker.update_progress('preparing_data', 10, 'Querying federal records')
        
        clarified_counties = []
        total_counties = len(counties)
        for idx, county in enumerate(counties, 1):
            try:
                if progress_tracker:
                    progress_tracker.update_progress('preparing_data', 
                        int(10 + (idx / total_counties) * 5),
                        f'Querying federal records ({idx}/{total_counties})')
                
                print(f"Matching county {idx}/{total_counties}: {county}")
                matches = find_exact_county_match(county)
                if not matches:
                    print(f"Warning: No matches found for {county}, using input as-is")
                    clarified_counties.append(county)
                else:
                    clarified_counties.append(matches[0])
                    print(f"Using county: {matches[0]}")
            except Exception as e:
                print(f"Error matching county {county}: {e}, using input as-is")
                clarified_counties.append(county)
        
        # Execute BigQuery queries - choose between tiered (cost-optimized) or raw queries
        if progress_tracker:
            progress_tracker.update_progress('connecting_db', 15, 'Querying federal records')
        
        all_results = []
        
        if USE_SUMMARY_TABLES:
            # =================================================================
            # TIERED QUERIES: Use pre-aggregated summary tables (~99% cost reduction)
            # =================================================================
            print(f"\n[DEBUG] Using TIERED QUERIES (cost-optimized) from {SUMMARY_PROJECT_ID}")
            if progress_tracker:
                progress_tracker.update_progress('querying_data', 20, 'Querying federal records')
            
            total_counties = len(clarified_counties)
            for idx, county in enumerate(clarified_counties, 1):
                try:
                    if progress_tracker:
                        progress_tracker.update_progress('querying_data', 
                            20 + int((idx / total_counties) * 25),
                            f'Querying federal records ({idx}/{total_counties})')
                    
                    print(f"  [TIERED] Querying {county} for years {years}...")
                    with timed('bq:tiered_summary'):
                        tiered_data = execute_tiered_queries(county, years, loan_purpose)
                    
                    # Get both county and tract level data
                    county_data = tiered_data.get('county_data', [])
                    tract_data = tiered_data.get('tract_data', [])
                    
                    # Add county_code column (alias for geoid5) to match report builder expectations
                    for row in county_data:
                        row['county_code'] = row.get('geoid5', '')
                    for row in tract_data:
                        row['county_code'] = row.get('geoid5', '')
                    
                    # Strategy: Use COUNTY data for most sections (has all demographic/income columns)
                    # The county summary has all the columns needed for:
                    # - demographic_overview, income_borrowers, top_lenders, market_concentration
                    # - summary, trends, by_lender, by_county
                    # 
                    # Tract data is needed for: minority_tracts, income_tracts
                    # But tract summary is missing some borrower demographic columns.
                    # 
                    # For now: Use county data primarily for ~99% cost reduction.
                    # Tract-specific sections will be less detailed but still functional.
                    # TODO: Add option to fetch tract data for detailed tract analysis
                    
                    if county_data:
                        all_results.extend(county_data)
                        print(f"    [OK] Found {len(county_data)} county-level records for {county}")
                    elif tract_data:
                        # Fallback to tract data if county data unavailable
                        all_results.extend(tract_data)
                        print(f"    [OK] Found {len(tract_data)} tract-level records for {county} (fallback)")
                    else:
                        print(f"    [WARN] No data found for {county}")
                        
                except Exception as e:
                    print(f"    [ERROR] Error with tiered query for {county}: {e}")
                    import traceback
                    traceback.print_exc()
                    continue
            
            print(f"[DEBUG] Tiered data fetch complete: {len(all_results)} total records", flush=True)
        else:
            # =================================================================
            # RAW QUERIES: Use original mortgage_report.sql (full BigQuery scan)
            # =================================================================
            print("\n[DEBUG] Using RAW QUERIES (full scan) - set USE_SUMMARY_TABLES=true for 99% cost reduction")
            sql_template = load_sql_template()
            
            if progress_tracker:
                progress_tracker.update_progress('querying_data', 20, 'Querying federal records')
            
            total_queries = len(clarified_counties) * len(years)
            query_index = 0
            
            print(f"[DEBUG] Starting data fetch: {total_queries} queries ({len(clarified_counties)} counties × {len(years)} years)")
            
            for county in clarified_counties:
                for year in years:
                    try:
                        print(f"  [DEBUG] Querying {county} for year {year} with loan_purpose={loan_purpose}...")
                        if progress_tracker:
                            progress_tracker.update_progress('querying_data', 
                                20 + int((query_index / total_queries) * 25),
                                f'Querying federal records ({query_index}/{total_queries})')
                        
                        with timed('bq:mortgage_report'):
                            results = execute_mortgage_query(sql_template, county, year, loan_purpose)
                        all_results.extend(results)
                        print(f"    [OK] Found {len(results)} records")
                        
                        query_index += 1
                        if progress_tracker:
                            progress_tracker.update_query_progress(query_index, total_queries)
                            
                    except Exception as e:
                        print(f"    [ERROR] Error querying {county} {year}: {e}")
                        import traceback
                        traceback.print_exc()
                        query_index += 1
                        continue
            
            print(f"[DEBUG] Data fetch complete: {len(all_results)} total records", flush=True)
        
        if not all_results:
            print("[ERROR] No data found for the specified parameters", flush=True)
            return {'success': False, 'error': 'No data found for the specified parameters'}

        # Too few loans in the latest year to compare anything: say so instead
        # of building a report of empty tables (Jay, 2026-12-07).
        from justdata.shared.core.minimum_data import too_few_loans
        last_year = max(int(y) for y in years)
        last_loans = sum(int(r.get('total_originations') or 0) for r in all_results
                         if str(r.get('year')) == str(last_year))
        place = place_label(clarified_counties[0]) if len(clarified_counties) == 1 else 'the selected counties'
        too_few = too_few_loans(place, last_year, last_loans, ('home loan', 'home loans'), 'LendSight report')
        if too_few:
            print(f"[INFO] {too_few}", flush=True)
            return {'success': False, 'error': too_few, 'too_little_data': True}

        # Section 3 comparison (Jay, 2026-12-10): one BigQuery scan, run while
        # the Census and HUD data load. One county only.
        comparison_job = start_comparison(clarified_counties, all_results, last_year, loan_purpose)
        # LMI in dollars (Jay, 2026-12-10): the FFIEC area figure and the metro's
        # counties, one small query beside the comparison.
        lmi_job = lmi_text.start(clarified_counties, all_results, last_year)

        print("[DEBUG] Moving to Census data fetch...", flush=True)
        print(f"[DEBUG] counties_with_fips provided: {counties_with_fips is not None}, length: {len(counties_with_fips) if counties_with_fips else 0}", flush=True)
        print(f"[DEBUG] state_code: {state_code}", flush=True)
        # Fetch Census data FIRST (before building report) so it can be used in AI analysis
        if progress_tracker:
            print("[DEBUG] Updating progress to fetching_data", flush=True)
            progress_tracker.update_progress('querying_data', 45, 'Querying federal records')
        
        census_data = {}
        try:
            print("[DEBUG] Importing census_utils...", flush=True)
            import sys
            sys.stdout.flush()
            from justdata.apps.lendsight.census_utils import get_census_data_for_multiple_counties
            import os
            # Use unified environment system (primary method)
            from justdata.shared.utils.unified_env import ensure_unified_env_loaded, get_unified_config
            
            # Ensure unified environment is loaded (already loaded in app.py, but ensure it's loaded here too)
            ensure_unified_env_loaded(verbose=False)
            config = get_unified_config(load_env=False, verbose=False)
            api_key = config.get('CENSUS_API_KEY')
            print("\n[DEBUG] Fetching Census demographic data for context...", flush=True)
            print("  [DEBUG] Checking for CENSUS_API_KEY in environment...", flush=True)
            print(f"  [DEBUG] CENSUS_API_KEY from os.getenv: {api_key is not None}", flush=True)
            if not api_key:
                print("  [WARNING] CENSUS_API_KEY not set - Census data will not be available", flush=True)
                print("  [INFO] To enable Census data, set CENSUS_API_KEY environment variable in Render dashboard", flush=True)
                print("  [INFO] Get a free API key from: https://api.census.gov/data/key_signup.html", flush=True)
                # Debug: Show all environment variables that contain 'CENSUS'
                env_vars_with_census = [k for k in os.environ.keys() if 'CENSUS' in k.upper()]
                if env_vars_with_census:
                    print(f"  [DEBUG] Found these related env vars: {env_vars_with_census}", flush=True)
                else:
                    print("  [DEBUG] No environment variables found containing 'CENSUS'", flush=True)
            else:
                print(f"  [INFO] CENSUS_API_KEY is set (length: {len(api_key)})", flush=True)
            print(f"[DEBUG] Calling get_census_data_for_multiple_counties with {len(clarified_counties)} counties...", flush=True)
            print("[DEBUG] This may take 30-60 seconds as it makes multiple API calls per county...", flush=True)
            sys.stdout.flush()
            if progress_tracker:
                progress_tracker.update_progress('querying_data', 50, 'Querying federal records')
            
            # Use FIPS codes if provided, otherwise look them up
            if counties_with_fips and len(counties_with_fips) > 0:
                # FIPS codes already provided from frontend
                print(f"  [INFO] Using FIPS codes provided from frontend for {len(counties_with_fips)} counties", flush=True)
                print(f"  [DEBUG] Sample county data: {counties_with_fips[0] if counties_with_fips else 'None'}", flush=True)
                # Extract state_code from first county if not provided
                if not state_code and counties_with_fips:
                    first_county = counties_with_fips[0]
                    if isinstance(first_county, dict):
                        state_code = first_county.get('state_fips') or (first_county.get('geoid5', '')[:2] if first_county.get('geoid5') else None)
                        print(f"  [DEBUG] Extracted state_code from county data: {state_code}", flush=True)
                if not state_code:
                    print("  [ERROR] state_code is required but not provided and cannot be extracted from county data", flush=True)
                    census_data = {}
                else:
                    print(f"  [INFO] Starting Census API calls with state_code={state_code} (this may take 1-2 minutes)...", flush=True)
                import sys
                sys.stdout.flush()
                with timed('census_api'):
                    census_data = get_census_data_for_multiple_counties(counties_with_fips, state_code, api_key, progress_tracker)
                print("  [INFO] Census API calls completed", flush=True)
            else:
                # Fallback: Look up FIPS codes from BigQuery
                print(f"  [INFO] Looking up FIPS codes from BigQuery for {len(clarified_counties)} counties...", flush=True)
                from justdata.shared.utils.bigquery_client import get_bigquery_client
                from justdata.apps.lendsight.config import PROJECT_ID
                counties_with_fips_lookup = []
                client = get_bigquery_client(PROJECT_ID)
                
                for county_name in clarified_counties:
                    try:
                        from justdata.shared.utils.bigquery_client import escape_sql_string
                        escaped_county = escape_sql_string(county_name)
                        query = f"""
                        SELECT DISTINCT county_state, geoid5
                        FROM shared.cbsa_to_county
                        WHERE county_state = '{escaped_county}'
                        LIMIT 1
                        """
                        query_job = client.query(query)
                        results = list(query_job.result())
                        if results and results[0].geoid5:
                            geoid5 = str(results[0].geoid5).zfill(5)
                            counties_with_fips_lookup.append({
                                'name': county_name,
                                'geoid5': geoid5,
                                'state_fips': geoid5[:2],
                                'county_fips': geoid5[2:]
                            })
                        else:
                            print(f"  [WARNING] Could not find geoid5 for {county_name}, skipping Census data...")
                    except Exception as e:
                        print(f"  [WARNING] Error looking up FIPS for {county_name}: {e}")
                
                if counties_with_fips_lookup:
                    # Extract state_code from first county if not provided
                    if not state_code and counties_with_fips_lookup:
                        first_county = counties_with_fips_lookup[0]
                        state_code = first_county.get('state_fips')
                        print(f"  [DEBUG] Extracted state_code from lookup: {state_code}", flush=True)
                    if not state_code:
                        print("  [ERROR] state_code is required but not provided and cannot be extracted", flush=True)
                        census_data = {}
                    else:
                        with timed('census_api'):
                            census_data = get_census_data_for_multiple_counties(counties_with_fips_lookup, state_code, api_key, progress_tracker)
                else:
                    print("  [WARNING] No counties with valid FIPS codes found, skipping Census data...", flush=True)
                    census_data = {}
            print("[DEBUG] get_census_data_for_multiple_counties returned successfully", flush=True)
            if census_data and len(census_data) > 0:
                print(f"  [OK] Retrieved Census data for {len(census_data)} counties")
                print(f"  [DEBUG] Census data keys: {list(census_data.keys())}")
                # Debug: print sample data
                for county, data in list(census_data.items())[:1]:  # Print first county only
                    print(f"  [DEBUG] Sample Census data for {county}:")
                    print(f"    - Data keys: {list(data.keys())}")
                    
                    # Check for new structure (time_periods) or old structure (demographics)
                    if 'time_periods' in data:
                        time_periods = data.get('time_periods', {})
                        print(f"    - Time periods: {list(time_periods.keys())}")
                        for period_key, period_data in time_periods.items():
                            demographics = period_data.get('demographics', {})
                            print(f"      - {period_key}: {period_data.get('year', 'N/A')}")
                            print(f"        Total Population: {demographics.get('total_population', 'N/A')}")
                            print(f"        White: {demographics.get('white_percentage', 0):.1f}%")
                            print(f"        Black: {demographics.get('black_percentage', 0):.1f}%")
                            print(f"        Hispanic: {demographics.get('hispanic_percentage', 0):.1f}%")
                    elif 'demographics' in data:
                        demographics = data.get('demographics', {})
                        print("    - Using legacy demographics format")
                        print(f"    - Demographics keys: {list(demographics.keys()) if demographics else 'None'}")
                        print(f"    - Total Population: {demographics.get('total_population', 'N/A')}")
                        print(f"    - Hispanic: {demographics.get('hispanic_percentage', 0):.1f}%")
                        print(f"    - Black: {demographics.get('black_percentage', 0):.1f}%")
                        print(f"    - White: {demographics.get('white_percentage', 0):.1f}%")
                        print(f"    - Data year: {data.get('data_year', 'N/A')}")
            else:
                print("  [WARNING] No Census data retrieved (returned empty dict or None)")
                print(f"  [DEBUG] Census data type: {type(census_data)}, value: {census_data}")
                print(f"  [DEBUG] API key was provided: {api_key is not None}")
                if api_key:
                    print(f"  [DEBUG] API key length: {len(api_key)}")
                else:
                    print("  [ERROR] CENSUS_API_KEY is missing - Census data cannot be fetched")
                census_data = {}  # Ensure it's an empty dict, not None
        except Exception as census_error:
            print(f"  [WARNING] Error fetching Census data: {census_error}")
            import traceback
            traceback.print_exc()
            census_data = {}
        
        print("[DEBUG] Census data fetch complete, moving to report building...", flush=True)
        # Build report (pass census_data so it can be included in tables)
        if progress_tracker:
            print("[DEBUG] Updating progress to building_report", flush=True)
            progress_tracker.update_progress('building_report', 60, 'Aggregating results')
        
        # Load HUD data for income distribution
        if progress_tracker:
            progress_tracker.update_progress('building_report', 62, 'Aggregating results')

        # Extract unique GEOIDs from either counties_with_fips or BigQuery results
        geoids = []

        # First, try to get GEOIDs from counties_with_fips (frontend-provided FIPS data)
        if counties_with_fips:
            for county_data in counties_with_fips:
                if isinstance(county_data, dict) and county_data.get('geoid5'):
                    geoids.append(str(county_data['geoid5']).zfill(5))
            print(f"[DEBUG] Extracted {len(geoids)} GEOIDs from counties_with_fips: {geoids}")

        # If no GEOIDs from counties_with_fips, fall back to BigQuery results
        if not geoids and all_results:
            county_df = pd.DataFrame(all_results)
            if 'geoid5' in county_df.columns:
                raw_geoids = county_df['geoid5'].unique().tolist()
                # Convert to strings with zero-padding
                geoids = [str(g).zfill(5) for g in raw_geoids if g is not None]
                print(f"[DEBUG] Extracted {len(geoids)} GEOIDs from BigQuery results: {geoids[:5]}...")

        # Remove duplicates
        geoids = list(set(geoids))
        print(f"[DEBUG] Final unique GEOIDs for HUD lookup: {geoids}")

        # Load HUD data for these GEOIDs
        with timed('hud'):
            hud_data = get_hud_data_for_counties(geoids) if geoids else {}
        print(f"[DEBUG] HUD data loaded for {len(hud_data)} counties")
        
        print(f"\n[DEBUG] Building report with {len(all_results)} records...", flush=True)
        if progress_tracker:
            progress_tracker.update_progress('building_report', 65, 'Aggregating results')
        with timed('build_report'):
            report_data = build_mortgage_report(all_results, clarified_counties, years, census_data=census_data, hud_data=hud_data, progress_tracker=progress_tracker)
        print("[DEBUG] Report building complete")
        
        # Add census data to report_data
        report_data['census_data'] = census_data

        # Statewide HHI from the same table, filters and years as the county
        # figure, shown beside it in Section 5 and the exports.
        with timed('bq:state_hhi'):
            # DC is its own state: a statewide comparison would set DC beside itself.
            report_data['market_concentration_state'] = [] if all(is_dc(c) for c in clarified_counties) else \
                statewide_market_concentration(all_results, years, loan_purpose)
        with timed('bq:area_comparison'):
            report_data.update(finish_comparison(comparison_job, report_data.get('raw_data'),
                                                 clarified_counties, years, loan_purpose))
        with timed('bq:lmi_definition'):
            report_data.update(lmi_text.finish(lmi_job, years))

        # Note: Excel report is now generated on-demand when user requests download
        # This improves performance and prevents timeouts during analysis
        
        # Narrative (Jay, 2026-12-04): code writes every section and the Key
        # Findings from templates built on the tables above; the model writes
        # the overview only, from a fact list, and it is validated (retried
        # once, then replaced by the template overview). One model call per
        # report, two at most.
        from justdata.shared.analysis.ai_provider import convert_numpy_types
        hhi_data = report_data.get('hhi', {})
        ai_insights = {}
        ai_insights_enabled = False
        later = None
        if progress_tracker:
            progress_tracker.update_progress('generating_ai', 90, 'Building charts and narrative')
        try:
            from justdata.apps.lendsight.analysis import LendSightAnalyzer, build_narratives
            analyzer = None
            try:
                analyzer = LendSightAnalyzer()
                ai_insights_enabled = True
            except Exception as init_error:
                # No key, AI switched off or no client: every section is
                # still written; the overview uses its template.
                print(f"[INFO] Overview uses its template (AI unavailable: {type(init_error).__name__})")
            ai_insights, later = narratives_now_or_later(
                lambda a: build_narratives(report_data, clarified_counties, years, a),
                analyzer, 'narrative:overview', defer_narratives,
                inputs=lambda: json_inputs({'report_data': {k: v for k, v in report_data.items()
                                                            if k not in ('census_data', 'raw_data')},
                                            'counties': clarified_counties, 'years': years}))
        except Exception as e:
            import traceback
            print(f"[ERROR] Narrative failed: {type(e).__name__}")
            traceback.print_exc()
            ai_insights = {}

        # Finalize - but don't mark as complete yet!
        # The blueprint.py will call progress_tracker.complete() AFTER storing results to BigQuery
        if progress_tracker:
            progress_tracker.update_progress('saving', 95, 'Aggregating results')

        print("Analysis completed successfully!")
        
        # Ensure census_data is properly formatted for JSON serialization
        census_data_serialized = {}
        if census_data and len(census_data) > 0:
            from justdata.shared.analysis.ai_provider import convert_numpy_types
            try:
                print(f"  [DEBUG] Before serialization: {len(census_data)} counties")
                # Debug: print structure before serialization
                for county, data in list(census_data.items())[:1]:
                    print(f"  [DEBUG] Sample Census data BEFORE serialization for {county}:")
                    print(f"    - Top-level keys: {list(data.keys())}")
                    if 'time_periods' in data:
                        print(f"    - Has time_periods: {list(data.get('time_periods', {}).keys())}")
                    if 'demographics' in data:
                        print("    - Has demographics (legacy format)")
                
                census_data_serialized = convert_numpy_types(census_data)
                print(f"  [DEBUG] Census data serialized: {len(census_data_serialized)} counties")
                
                if len(census_data_serialized) > 0:
                    for county, data in list(census_data_serialized.items())[:1]:
                        print(f"  [DEBUG] Sample serialized Census data for {county}:")
                        print(f"    - Top-level keys: {list(data.keys())}")
                        if 'time_periods' in data:
                            time_periods = data.get('time_periods', {})
                            print(f"    - Time periods: {list(time_periods.keys())}")
                            for period_key, period_data in time_periods.items():
                                demo = period_data.get('demographics', {})
                                print(f"      - {period_key}: pop={demo.get('total_population', 'N/A')}")
                        elif 'demographics' in data:
                            demo = data['demographics']
                            print(f"    - Demographics keys: {list(demo.keys())}")
                            print(f"    - Total pop: {demo.get('total_population', 'N/A')}")
                else:
                    print("  [WARNING] Census data became empty after serialization!")
                    print(f"  [DEBUG] Original census_data type: {type(census_data)}")
                    print(f"  [DEBUG] Original census_data keys: {list(census_data.keys()) if census_data else 'None'}")
            except Exception as ser_error:
                print(f"  [ERROR] Error serializing census_data: {ser_error}")
                import traceback
                traceback.print_exc()
                census_data_serialized = {}
        else:
            print(f"  [WARNING] No census_data to serialize (type: {type(census_data)}, len: {len(census_data) if census_data else 0})")
        
        # Debug: Check AI insights before returning
        print(f"\n[DEBUG] Final ai_insights keys: {list(ai_insights.keys())}")
        print(f"[DEBUG] demographic_overview_discussion in ai_insights: {'demographic_overview_discussion' in ai_insights}")
        print(f"[DEBUG] demographic_overview_discussion length: {len(ai_insights.get('demographic_overview_discussion', ''))}")
        print(f"[DEBUG] income_neighborhood_discussion in ai_insights: {'income_neighborhood_discussion' in ai_insights}")
        print(f"[DEBUG] income_neighborhood_discussion length: {len(ai_insights.get('income_neighborhood_discussion', ''))}")
        print(f"[DEBUG] top_lenders_detailed_discussion in ai_insights: {'top_lenders_detailed_discussion' in ai_insights}")
        print(f"[DEBUG] top_lenders_detailed_discussion length: {len(ai_insights.get('top_lenders_detailed_discussion', ''))}")
        
        return attach_deferred({
            'success': True,
            'report_data': report_data,
            'ai_insights': ai_insights,
            'metadata': {
                'counties': [place_label(c) for c in clarified_counties],  # display names; queries used the stored keys
                'years': years,
                'total_records': len(all_results),
                'generated_at': datetime.now(timezone.utc).isoformat(),
                'loan_purpose': loan_purpose if loan_purpose else ['purchase', 'refinance', 'equity'],  # Include loan purpose in metadata
                'census_data': census_data_serialized,  # Include Census data for frontend display (serialized)
                'hhi': convert_numpy_types(hhi_data),  # Include HHI data for frontend display
                'version': __version__,  # Include version number
                'ai_insights_enabled': ai_insights_enabled,  # Flag indicating if AI insights are available
                # Stage timings for this run (spec 04 A5); served by /report-data
                'perf': perf_stages(),
                'perf_ref': perf_ref,
            },
            'message': f'Analysis completed successfully. Generated reports for {len(clarified_counties)} counties and {len(years)} years.',
            'counties': clarified_counties,
            'years': years,
            'records': len(all_results)
        }, later)
        
    except Exception as e:
        # The caller ends the job with a safe message and logs this exception's
        # traceback under the reference id the user sees (progress_tracker.fail).
        return {'success': False, 'error': GENERIC_ERROR, 'exception': e}

