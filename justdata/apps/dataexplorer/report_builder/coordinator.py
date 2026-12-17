"""Coordinator that assembles area analysis reports.

The build_area_report orchestrator contains inline shared state (e.g.,
fixed_quartile_shares used across multiple sections) and runs the table
builders from sections/. Section 1 year charts and the Section 2 tables are
built by sections/section2.py, so the same code serves the page's years and the
Excel download's longer run of years (build_area_excel_years, excel_years.py).
"""
import gc
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from justdata.apps.dataexplorer.report_builder.housing_fetch import (
    fetch_acs_housing_data_parallel as fetch_acs_housing_data,
)
from justdata.apps.dataexplorer.report_builder.sections.housing_costs import (
    create_housing_costs_table,
)
from justdata.apps.dataexplorer.report_builder.sections.housing_units import (
    create_housing_units_table,
)
from justdata.apps.dataexplorer.report_builder.sections.lender_borrower_income import (
    create_lender_borrower_income_table,
)
from justdata.apps.dataexplorer.report_builder.sections.lender_neighborhood_demographics import (
    create_lender_neighborhood_demographics_table,
)
from justdata.apps.dataexplorer.report_builder.sections.lender_neighborhood_income import (
    create_lender_neighborhood_income_table,
)
from justdata.apps.dataexplorer.report_builder.sections.lender_race_ethnicity import (
    create_lender_race_ethnicity_table,
    population_race_groups,
    shown_race_groups,
)
from justdata.apps.dataexplorer.report_builder.sections.loan_costs import (
    create_lender_loan_costs_table,
)
from justdata.apps.dataexplorer.report_builder.sections.owner_occupancy import (
    create_owner_occupancy_table,
)
from justdata.apps.dataexplorer.report_builder.sections.section2 import (
    build_section2_tables,
    purpose_over_time,
)
from justdata.apps.dataexplorer.report_builder.income_switch import period_note
from justdata.apps.dataexplorer.report_builder.top_lenders import (
    S3_DEFAULT, S3_MAX, add_rank, names_for_size, size_keys, top_lender_names as top_lender_names_for,
)
from justdata.apps.dataexplorer.excel_years import EXCEL_KEY, page_rows_frame
from justdata.shared.utils.race_disclosure import disclosure as race_disclosure, year_rows as race_year_rows
from justdata.apps.dataexplorer.shared.filters import filter_df_by_loan_purpose, purpose_views

# Import LendSight's proven table building functions
from justdata.apps.lendsight.report_builder import calculate_mortgage_hhi_for_year
from justdata.apps.lendsight.hud_processor import get_hud_data_for_counties

logger = logging.getLogger(__name__)


# Each purpose groups its HMDA codes. (Looping code by code overwrote Refinance
# with cash-out refinance only (32) and Home Equity with code 4 only.)
HHI_PURPOSE_GROUPS = {
    'Home Purchase': ['1'],
    'Refinance': ['31', '32'],
    'Home Equity': ['2', '4'],
}


def hhi_by_year_and_purpose(df: pd.DataFrame, years: List[int]) -> List[Dict[str, Any]]:
    """[{'year', 'Home Purchase', 'Refinance', 'Home Equity'}]: HHI on loan dollar volume."""
    out = []
    for year in sorted(years):
        year_df = df[df['year'] == year]
        row = {'year': year}
        for purpose_name, codes in HHI_PURPOSE_GROUPS.items():
            purpose_df = year_df[year_df['loan_purpose'].astype(str).isin(codes)]
            if purpose_df.empty:
                row[purpose_name] = None
                continue
            res = calculate_mortgage_hhi_for_year(purpose_df, year)
            row[purpose_name] = res['hhi'] if res['hhi'] is not None else None
        out.append(row)
    return out


def build_area_report(hmda_data: List[Dict[str, Any]], geoids: List[str], years: List[int], *args, **kwargs) -> Dict[str, Any]:
    """Build the Area Report (see _build_area_report for the arguments).

    The tract universe for minority quartiles and population shares is the
    selected counties (`geoids`), every census tract in them, loans or not.
    """
    from justdata.apps.lendsight.report_builder.sections.tract_universe import (
        reset_tract_scope, set_tract_scope)
    token = set_tract_scope(geoids, app_name='dataexplorer', expand_cbsa=False)
    try:
        return _build_area_report(hmda_data, geoids, years, *args, **kwargs)
    finally:
        reset_tract_scope(token)


def _build_area_report(
    hmda_data: List[Dict[str, Any]],  # Changed: Now expects list of dicts, just like LendSight
    geoids: List[str],
    years: List[int],
    census_data: Dict = None,
    historical_census_data: Dict = None,
    progress_tracker=None,
    action_taken: List[str] = None,  # Track whether this is originations or applications
    loan_purposes: List[str] = None,  # Chosen purposes ('purchase', 'refinance', 'equity'); None means all three
    export_years: List[int] = None,  # Years for the Excel download (the page years and earlier ones); rows must hold them
    housing_prefetch=None  # housing_overlap.HousingPrefetch started before the loan queries
) -> Dict[str, Any]:
    """
    Build area analysis report data structure.
    
    Uses the same structure as LendSight's build_mortgage_report:
    - Takes raw_data (list of dicts from BigQuery) as input
    - Converts to DataFrame internally
    - Uses exact same column names and structure as LendSight
    
    Note: Column names use "_originations" suffix for compatibility with LendSight functions,
    but when action_taken includes applications (not just '1'), these columns actually
    represent applications, not just originations. The data is correct regardless of the label.
    
    Report Structure:
    - Section 1: Population Demographics (shared utility)
    - Section 2 (most recent 5 years): 
      - Table 1: Loans by Race and Ethnicity
      - Table 2: Loans by Borrower Income
      - Table 3: Loans by Neighborhood Income
      - Table 4: Loans by Neighborhood Demographics
    - Section 3 (top lenders - show top 10, expandable):
      - Table 1: Loans by Race and Ethnicity
      - Table 2: Loans by Borrower Income
      - Table 3: Loans by Neighborhood Income
      - Table 4: Loans by Neighborhood Demographics
    - Section 4:
      - Table 1: HHI Market Concentration
    
    Args:
        hmda_data: List of dictionaries from BigQuery results (same as LendSight raw_data)
        geoids: List of county GEOIDs
        years: List of years
        census_data: Optional census demographics data
        historical_census_data: Optional historical census data for chart
        progress_tracker: Optional progress tracker
        action_taken: Optional list of action_taken codes to track data type
        loan_purposes: Optional chosen loan purposes; limits the purpose views that are built
        export_years: Optional longer run of years for the Excel download. hmda_data then
            holds these years; the page is built from `years` only and the extra
            years go to report_data['excel_years'] (excel_years.py).
        
    Returns:
        Dictionary with report data organized by sections
    """
    if not hmda_data:
        raise ValueError("No data provided for report building")
    
    # Initialize report_data dictionary
    report_data = {}
    
    # Track whether this is applications or originations for metadata
    is_applications = action_taken and set(action_taken) != {'1'}
    report_data['data_type'] = 'applications' if is_applications else 'originations'
    
    # Convert to DataFrame - exactly like LendSight does
    df_all = pd.DataFrame(hmda_data)

    # Clean and prepare data - use LendSight's cleaning function (row by row)
    from justdata.apps.lendsight.report_builder import clean_mortgage_data
    df_all = clean_mortgage_data(df_all)

    # Borrower income shares count only loans that reported income above zero (as LendSight
    # since 2026-12-07). Rows without the reported-income columns keep total loans as the base.
    from justdata.apps.dataexplorer.report_builder.income_switch import use_reported_income
    if 'total_originations' in df_all.columns and 'year' in df_all.columns:
        df_all, _ = use_reported_income(df_all)

    # Split geoid5 into state_fips and county_fips for tract population data functions
    # geoid5 is a 5-digit code: first 2 digits = state FIPS, last 3 digits = county FIPS
    if 'geoid5' in df_all.columns and ('state_fips' not in df_all.columns or 'county_fips' not in df_all.columns):
        df_all['state_fips'] = df_all['geoid5'].astype(str).str[:2].astype(int)
        df_all['county_fips'] = df_all['geoid5'].astype(str).str[2:].astype(int)
        logger.info(f"[DEBUG] Split geoid5 into state_fips and county_fips")

    # The rows may hold more years than the page shows (the Excel download's extra
    # years, excel_years.py). Everything on the page is built from the page years only.
    df = page_rows_frame(df_all, years)

    # One name and one type per LEI, so renamed lenders keep every year and a
    # lender's type no longer depends on row order (lender_identity.py).
    from justdata.apps.dataexplorer.report_builder.lender_identity import canonicalize_lenders
    df = canonicalize_lenders(df)
    if not export_years:
        del df_all

    # Memory optimization: Delete original data after DataFrame creation
    del hmda_data
    import gc
    gc.collect()
    
    # Ensure required columns exist (same as LendSight)
    required_columns = ['lei', 'year', 'county_code', 'county_state', 'total_originations', 'lmict_originations', 'mmct_originations']
    missing_columns = [col for col in required_columns if col not in df.columns]
    if missing_columns:
        logger.warning(f"Missing required columns: {missing_columns}")
        # Don't raise error, just log warning - some columns might be optional
    
    logger.info(f"[DEBUG] DataFrame created. Shape: {df.shape}, Columns: {list(df.columns)}")
    if not df.empty:
        logger.info(f"[DEBUG] DataFrame sample: {df.head(1).to_dict('records')}")
        logger.info(f"[DEBUG] Years in DataFrame: {sorted(df['year'].unique()) if 'year' in df.columns else 'NO YEAR COLUMN'}")
        
        # Check for required race/ethnicity columns (same names as LendSight)
        race_columns = ['hispanic_originations', 'black_originations', 'white_originations', 
                       'asian_originations', 'native_american_originations', 'hopi_originations',
                       'multi_racial_originations']
        missing_race_cols = [col for col in race_columns if col not in df.columns]
        if missing_race_cols:
            logger.warning(f"[DEBUG] Missing race/ethnicity columns: {missing_race_cols}")
        else:
            logger.info(f"[DEBUG] All race/ethnicity columns present")
        
        # Check for lender column (same name as LendSight)
        lender_cols = [col for col in df.columns if 'lender' in col.lower() or 'respondent' in col.lower() or 'name' in col.lower()]
        logger.info(f"[DEBUG] Potential lender columns: {lender_cols}")
        if 'lender_name' not in df.columns:
            logger.warning(f"[DEBUG] 'lender_name' column NOT found. Available columns with 'name': {[col for col in df.columns if 'name' in col.lower()]}")
        
        # Check for required income columns
        income_cols = ['lmib_originations', 'low_income_borrower_originations', 'moderate_income_borrower_originations',
                      'middle_income_borrower_originations', 'upper_income_borrower_originations']
        missing_income_cols = [col for col in income_cols if col not in df.columns]
        if missing_income_cols:
            logger.warning(f"[DEBUG] Missing income columns: {missing_income_cols}")
        
        # Check for tract columns
        tract_cols = [col for col in df.columns if 'tract' in col.lower() or 'lmict' in col.lower() or 'mmct' in col.lower()]
        logger.info(f"[DEBUG] Tract-related columns: {tract_cols}")
    else:
        logger.warning(f"[DEBUG] DataFrame is EMPTY!")
    
    # Section 1: Population Demographics
    # This will be handled by the shared population demographics utility
    report_data['population_demographics'] = {
        'census_data': census_data,
        'historical_census_data': historical_census_data,
        'geoids': geoids
    }
    
    # Section 1: Tables 2 and 3 - loans and loan dollars by loan purpose over time
    report_data['loan_purpose_over_time'] = purpose_over_time(df, years, 'total_originations')
    report_data['loan_amount_purpose_over_time'] = purpose_over_time(df, years, 'total_loan_amount')
    
    # Section 1: Tables 4-6 - Housing Data
    if progress_tracker:
        progress_tracker.update_progress('building_report', 65, 'Fetching housing data...')
    
    try:
        logger.info(f"[DEBUG] Starting housing data fetch for {len(geoids)} geoids: {geoids[:3]}...")
        if housing_prefetch is not None and housing_prefetch.matches(geoids):
            # Started before the loan queries; an empty result (failed fetch) leaves the
            # housing tables at their blank values, as a Census table that does not answer.
            housing_data = housing_prefetch.result()
        else:
            housing_data = fetch_acs_housing_data(geoids)
        logger.info(f"[DEBUG] Fetched housing data for {len(housing_data)} counties")
        logger.info(f"[DEBUG] Housing data keys: {list(housing_data.keys())}")
        if housing_data:
            sample_geoid = list(housing_data.keys())[0]
            sample_data = housing_data[sample_geoid]
            logger.info(f"[DEBUG] Sample housing data for {sample_geoid}: time_periods keys = {list(sample_data.get('time_periods', {}).keys())}")
            for period_key, period_data in sample_data.get('time_periods', {}).items():
                logger.info(f"[DEBUG]   {period_key}: has {len(period_data)} fields")
        else:
            logger.warning(f"[DEBUG] No housing data returned from fetch_acs_housing_data!")
        
        # Table 4: Housing Costs
        logger.info(f"[DEBUG] Creating housing costs table with {len(housing_data)} counties...")
        report_data['housing_costs'] = create_housing_costs_table(housing_data, geoids)
        logger.info(f"[DEBUG] Housing costs table: {len(report_data['housing_costs'])} periods")
        if report_data['housing_costs']:
            logger.info(f"[DEBUG] Housing costs sample: {report_data['housing_costs'][0]}")
        
        # Table 5: Owner Occupancy
        logger.info(f"[DEBUG] Creating owner occupancy table...")
        report_data['owner_occupancy'] = create_owner_occupancy_table(
            housing_data, geoids, historical_census_data
        )
        logger.info(f"[DEBUG] Owner occupancy table: {len(report_data['owner_occupancy'])} periods")
        
        # Table 6: Housing Units
        logger.info(f"[DEBUG] Creating housing units table...")
        report_data['housing_units'] = create_housing_units_table(housing_data, geoids)
        logger.info(f"[DEBUG] Housing units table: {len(report_data['housing_units'])} periods")
        
        logger.info(f"Built housing tables: costs={len(report_data['housing_costs'])}, "
                   f"occupancy={len(report_data['owner_occupancy'])}, "
                   f"units={len(report_data['housing_units'])}")
    except Exception as e:
        logger.error(f"Error fetching/building housing tables: {e}")
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        report_data['housing_costs'] = []
        report_data['owner_occupancy'] = []
        report_data['housing_units'] = []
    
    if progress_tracker:
        progress_tracker.update_progress('building_report', 70, 'Building Section 2 tables...')
    
    # Get HUD data for benchmark figures (check cache first)
    from justdata.apps.dataexplorer.cache_utils import load_hud_data, save_hud_data

    logger.info(f"[HUD Debug] Loading HUD data for geoids: {geoids}")
    hud_data = load_hud_data(geoids)

    # Helper to check if HUD data is valid (has non-zero total_persons)
    def is_valid_hud_data(data):
        if not data:
            return False
        total_persons = sum(d.get('total_persons', 0) for d in data.values())
        return total_persons > 0

    if hud_data is None or not is_valid_hud_data(hud_data):
        # Cache miss or invalid cached data - fetch from HUD processor
        cache_status = "cache miss" if hud_data is None else "invalid cache (all zeros)"
        try:
            # get_hud_data_for_counties expects a list of GEOID5 strings
            logger.info(f"[HUD Debug] {cache_status}, fetching from HUD processor")
            hud_data = get_hud_data_for_counties(geoids)
            if hud_data:
                logger.info(f"[HUD Debug] HUD data loaded for {len(hud_data)} counties")
                # Log sample data for first county
                if hud_data:
                    sample_geoid = list(hud_data.keys())[0]
                    sample_data = hud_data[sample_geoid]
                    logger.info(f"[HUD Debug] Sample HUD data for {sample_geoid}: low_mod_pct={sample_data.get('low_mod_income_pct', 'N/A')}, total_persons={sample_data.get('total_persons', 'N/A')}")

                # Calculate total persons to verify data is valid
                total_persons_check = sum(d.get('total_persons', 0) for d in hud_data.values())
                logger.info(f"[HUD Debug] Total persons across all counties: {total_persons_check:,}")

                # Only cache if data is valid
                if total_persons_check > 0:
                    save_hud_data(geoids, hud_data)
                    logger.info("[HUD Debug] Cached valid HUD data")
                else:
                    logger.warning("[HUD Debug] HUD data has zero total_persons - NOT caching (HUD file may be missing)")
        except Exception as e:
            logger.error(f"[HUD Debug] Error fetching HUD data: {e}", exc_info=True)
            hud_data = {}
    else:
        total_persons_cached = sum(d.get('total_persons', 0) for d in hud_data.values())
        logger.info(f"[HUD Debug] Loaded HUD data from cache for {len(hud_data)} counties (total_persons: {total_persons_cached:,})")
    
    # Section 2: Most recent 5 years - aggregate tables
    # Get most recent 5 years (already filtered in years list)
    recent_years = sorted(years)[-5:] if len(years) > 5 else years
    
    # Debug: Check DataFrame structure
    logger.info(f"[DEBUG] Building Section 2 tables")
    logger.info(f"[DEBUG] DataFrame shape: {df.shape}")
    logger.info(f"[DEBUG] DataFrame columns: {list(df.columns)}")
    logger.info(f"[DEBUG] Recent years: {recent_years}")
    recent_years_df = df[df['year'].isin(recent_years)]
    logger.info(f"[DEBUG] Recent years DataFrame shape: {recent_years_df.shape}")
    
    # Calculate quartile_shares once using full dataset (all loans) for Table 4
    # This ensures Population Share doesn't change when switching loan purpose tabs
    from justdata.apps.lendsight.report_builder import (
        calculate_minority_quartiles, 
        classify_tract_minority_quartile,
        get_tract_population_data_for_counties,
        minority_population_shares,
        tract_income_population_shares
    )
    
    fixed_quartile_shares = {}
    fixed_tract_income_shares = {}  # For Table 3
    area_quartiles = None  # also used by Section 3 so both sections use the same tract bands
    tract_pop_data = None
    if not recent_years_df.empty and 'tract_minority_population_percent' in recent_years_df.columns:
        # Every populated tract of the selected counties, from the FFIEC tract file
        tract_pop_data = get_tract_population_data_for_counties(recent_years_df, app_name='dataexplorer')

        # Quartile cutoffs: percentiles of the minority share across ALL tracts of the
        # selected area, loans or not (the tracts in the loan rows only if the lookup failed)
        quartiles = calculate_minority_quartiles(recent_years_df, tract_pop_data)
        area_quartiles = quartiles

        # Population shares: the share of the area's people in each quartile, over every
        # populated tract keyed on the full 11-digit tract GEOID. A tract without a
        # population figure is not counted; there is no fallback to counting tracts (Jay, 2026-12-04).
        fixed_quartile_shares = minority_population_shares(recent_years_df, tract_pop_data, quartiles)

        logger.info(f"[DEBUG] Calculated fixed quartile shares from full dataset: {fixed_quartile_shares}")
    
    # Tract income shares once, from the full dataset (all loans), for Table 3, so the
    # column doesn't change between loan purpose tabs. Population share by tract
    # income band; tracts without a population figure are left out (Jay, 2026-12-04).
    if not recent_years_df.empty and 'tract_to_msa_income_percentage' in recent_years_df.columns:
        if tract_pop_data is None:
            tract_pop_data = get_tract_population_data_for_counties(recent_years_df, app_name='dataexplorer')
        fixed_tract_income_shares = tract_income_population_shares(recent_years_df, tract_pop_data)
        logger.info(f"[DEBUG] Population shares by tract income band: {fixed_tract_income_shares}")

    # Generate tables for each chosen loan purpose: purchase, refinance, equity. There is no combined view.
    # Only the views the page will show (see purpose_views), so page, Excel and stored report agree
    loan_purposes = purpose_views(loan_purposes)
    section2_tables = build_section2_tables(
        recent_years_df, recent_years, loan_purposes, census_data=census_data,
        historical_census_data=historical_census_data, hud_data=hud_data,
        fixed_tract_income_shares=fixed_tract_income_shares, fixed_quartile_shares=fixed_quartile_shares)

    report_data['section2'] = {
        'years': recent_years,
        'by_purpose': section2_tables
    }
    
    if progress_tracker:
        progress_tracker.update_progress('building_report', 80, 'Building Section 3 (top lenders)...')
    
    # Section 3: Top lenders (top 10, expandable) - by loan purpose
    # Structure: Rows = Lenders, Columns = Metrics
    # Same 4 tables as Section 2, but transposed:
    # - Table 1: Loans by Race and Ethnicity (lenders as rows, race/ethnicity % as columns)
    # - Table 2: Loans by Borrower Income (lenders as rows, Low/Mod/Middle/Upper % as columns)
    # - Table 3: Loans by Neighborhood Income (lenders as rows, Low/Mod/Middle/Upper tract % as columns)
    # - Table 4: Loans by Neighborhood Demographics (lenders as rows, Low/Mod/Middle/High minority % as columns)
    
    # Generate tables for each loan purpose (top lenders may differ per purpose)
    logger.info(f"[DEBUG] Building Section 3 tables")
    latest_year = max(years)
    latest_year_df = df[df['year'] == latest_year].copy()
    
    all_lenders_tables = {}  # every lender, for the Excel download only
    # Check if lender_name column exists
    lender_col = None
    if 'lender_name' in latest_year_df.columns:
        lender_col = 'lender_name'
    else:
        for col in ['lender', 'name', 'respondent_name', 'respondent_name_clean']:
            if col in latest_year_df.columns:
                lender_col = col
                break
    
    if not lender_col:
        logger.error(f"[DEBUG] No lender column found. Cannot build Section 3 tables.")
        section3_tables = {}
        for purpose in loan_purposes:
            section3_tables[purpose] = {
                'top_lender_names': [],
                'loans_by_race_ethnicity': pd.DataFrame(),
                'loans_by_borrower_income': pd.DataFrame(),
                'loans_by_neighborhood_income': pd.DataFrame(),
                'loans_by_neighborhood_demographics': pd.DataFrame()
            }
    else:
        section3_tables = {}
        # The race columns Section 3 shows are the same for every loan purpose: a group is a column when it is at
        # least 1% of the area's population (Jay, 2026-12-13). With no census figures, the loans decide: a group
        # that is at least 1% of the area's loans in any purpose view.
        stable_race_groups = population_race_groups(historical_census_data if historical_census_data else census_data)
        if stable_race_groups is None:
            stable_race_groups = set()
            for _p in loan_purposes:
                stable_race_groups |= shown_race_groups(filter_df_by_loan_purpose(df, _p))

        for purpose in loan_purposes:
            logger.info(f"[DEBUG] Building Section 3 tables for loan purpose: {purpose}")
            
            # Filter latest year data by loan purpose to get top lenders for this purpose
            purpose_latest_df = filter_df_by_loan_purpose(latest_year_df, purpose)
            
            if purpose_latest_df.empty or purpose_latest_df[lender_col].notna().sum() == 0:
                logger.warning(f"[DEBUG] No lender data for loan purpose: {purpose}")
                section3_tables[purpose] = {
                    'top_lender_names': [],
                    'loans_by_race_ethnicity': pd.DataFrame(),
                    'loans_by_borrower_income': pd.DataFrame(),
                    'loans_by_neighborhood_income': pd.DataFrame(),
                    'loans_by_neighborhood_demographics': pd.DataFrame(),
                    'loans_by_loan_costs': {}
                }
                continue
            
            # Get top 10 lenders for this loan purpose
            purpose_latest_df_clean = purpose_latest_df[purpose_latest_df[lender_col].notna()].copy()
            # The web page's Show menu reads up to S3_MAX ranked lenders; the default view is the top 10.
            ranked_names = top_lender_names_for(purpose_latest_df_clean, lender_col, n=S3_MAX)
            lender_total = int(purpose_latest_df_clean[lender_col].nunique())
            top_lender_names = ranked_names[:S3_DEFAULT]
            race_by_size, income_by_size, costs_totals = {}, {}, {}
            logger.info(f"[DEBUG] Top {len(top_lender_names)} lenders for {purpose}: {top_lender_names[:3]}...")
            
            # Filter full DataFrame (all years) for these top lenders and this loan purpose
            purpose_df = filter_df_by_loan_purpose(df, purpose)
            if lender_col == 'lender_name':
                top_lenders_df = purpose_df[purpose_df['lender_name'].isin(top_lender_names)] if top_lender_names else pd.DataFrame()
            else:
                top_lenders_df = purpose_df[purpose_df[lender_col].isin(top_lender_names)] if top_lender_names else pd.DataFrame()
                if not top_lenders_df.empty and lender_col != 'lender_name':
                    top_lenders_df = top_lenders_df.rename(columns={lender_col: 'lender_name'})
            
            # Create lender-focused tables
            race_note_top = race_disclosure([], "these lenders' loans", 'in this table')
            income_note_top = ''
            if top_lenders_df.empty:
                loans_by_race_ethnicity_lenders = pd.DataFrame()
                loans_by_borrower_income_lenders = pd.DataFrame()
                loans_by_neighborhood_income_lenders = pd.DataFrame()
                loans_by_neighborhood_demographics_lenders = pd.DataFrame()
                loans_by_loan_costs_lenders = {}
            else:
                # Use historical_census_data if available, otherwise fall back to census_data
                census_data_for_lenders = historical_census_data if historical_census_data else census_data
                loans_by_race_ethnicity_lenders = create_lender_race_ethnicity_table(
                    top_lenders_df, years, census_data=census_data_for_lenders, groups=stable_race_groups
                )
                race_note_top = race_disclosure(race_year_rows(top_lenders_df, years),
                                                "these lenders' loans", 'in this table')
                loans_by_borrower_income_lenders = create_lender_borrower_income_table(
                    top_lenders_df, years, hud_data=hud_data
                )
                income_note_top = period_note(top_lenders_df)
                loans_by_neighborhood_income_lenders = create_lender_neighborhood_income_table(
                    top_lenders_df, years, hud_data=hud_data, census_data=census_data_for_lenders
                )
                loans_by_neighborhood_demographics_lenders = create_lender_neighborhood_demographics_table(
                    top_lenders_df, years, census_data=census_data_for_lenders, quartiles=area_quartiles
                )

                # Widen the four tables to the ranked list for the Show menu. Each lender's row is the
                # same as before; the race columns stay the ones the top 10 picked (1% rule).
                ranked_df = purpose_df[purpose_df[lender_col].isin(ranked_names)]
                if lender_col != 'lender_name':
                    ranked_df = ranked_df.rename(columns={lender_col: 'lender_name'})
                if len(ranked_names) > len(top_lender_names):
                    def _wide(top_table, wide_table):
                        if top_table.empty or wide_table.empty:
                            return top_table
                        return wide_table[[c for c in top_table.columns if c in wide_table.columns]]
                    loans_by_race_ethnicity_lenders = _wide(loans_by_race_ethnicity_lenders, create_lender_race_ethnicity_table(
                        ranked_df, years, census_data=census_data_for_lenders, all_groups=True))
                    loans_by_borrower_income_lenders = _wide(loans_by_borrower_income_lenders, create_lender_borrower_income_table(
                        ranked_df, years, hud_data=hud_data))
                    loans_by_neighborhood_income_lenders = _wide(loans_by_neighborhood_income_lenders, create_lender_neighborhood_income_table(
                        ranked_df, years, hud_data=hud_data, census_data=census_data_for_lenders))
                    loans_by_neighborhood_demographics_lenders = _wide(loans_by_neighborhood_demographics_lenders, create_lender_neighborhood_demographics_table(
                        ranked_df, years, census_data=census_data_for_lenders, quartiles=area_quartiles))
                # The notes about loans left out depend on which lenders are in view, so each menu size has its own.
                for key in size_keys(len(ranked_names)):
                    sub = ranked_df[ranked_df['lender_name'].isin(names_for_size(ranked_names, key))]
                    race_by_size[key] = race_disclosure(race_year_rows(sub, years), "these lenders' loans", 'in this table')
                    income_by_size[key] = period_note(sub)
                loans_by_race_ethnicity_lenders = add_rank(loans_by_race_ethnicity_lenders, ranked_names)
                loans_by_borrower_income_lenders = add_rank(loans_by_borrower_income_lenders, ranked_names)
                loans_by_neighborhood_income_lenders = add_rank(loans_by_neighborhood_income_lenders, ranked_names)
                loans_by_neighborhood_demographics_lenders = add_rank(loans_by_neighborhood_demographics_lenders, ranked_names)
                
                # Table 5: Loan Costs by lender type (new)
                # Get top 10 lenders WITHIN each lender type for this loan purpose
                loans_by_loan_costs_lenders = {}
                if 'lender_type' in purpose_df.columns:
                    # Normalize lender_type values to match expected categories
                    # Map values like "Bank or Affiliate" -> "Bank", "Mortgage Company" -> "Mortgage Company", etc.
                    from justdata.apps.lendsight.report_builder import map_lender_type
                    purpose_df_normalized = purpose_df.copy()
                    purpose_df_normalized['lender_type_normalized'] = purpose_df_normalized['lender_type'].apply(
                        lambda x: map_lender_type(x) if pd.notna(x) else ''
                    )
                    
                    # Map normalized values to display names
                    def normalize_to_display(normalized_type):
                        if normalized_type == 'Bank':
                            return 'Bank'
                        elif normalized_type == 'Mortgage':
                            return 'Mortgage Company'
                        elif normalized_type == 'Credit Union':
                            return 'Credit Union'
                        else:
                            return normalized_type
                    
                    purpose_df_normalized['lender_type_display'] = purpose_df_normalized['lender_type_normalized'].apply(normalize_to_display)
                    
                    # First, create "All Lenders" table with top 10 overall
                    purpose_latest_df = purpose_df_normalized[purpose_df_normalized['year'] == latest_year].copy()
                    if not purpose_latest_df.empty:
                        top_all_lender_names = top_lender_names_for(purpose_latest_df, n=S3_MAX)
                        costs_totals['All'] = int(purpose_latest_df['lender_name'].nunique())
                        top_all_df = purpose_df_normalized[purpose_df_normalized['lender_name'].isin(top_all_lender_names)].copy()
                        # Drop normalized columns before passing to create_lender_loan_costs_table
                        top_all_df_clean = top_all_df.drop(columns=['lender_type_normalized', 'lender_type_display'], errors='ignore')
                        loans_by_loan_costs_lenders['All'] = add_rank(create_lender_loan_costs_table(
                            top_all_df_clean, latest_year, lender_type=None
                        ), top_all_lender_names)
                    else:
                        loans_by_loan_costs_lenders['All'] = pd.DataFrame()
                    
                    # Then, get top 10 within each lender type
                    for lender_type_display in ['Bank', 'Mortgage Company', 'Credit Union']:
                        # Filter to this lender type for this loan purpose using normalized display name
                        type_df = purpose_df_normalized[purpose_df_normalized['lender_type_display'] == lender_type_display].copy()
                        
                        if not type_df.empty:
                            # Get top 10 lenders within this type for this loan purpose
                            type_latest_df = type_df[type_df['year'] == latest_year].copy()
                            if not type_latest_df.empty:
                                top_type_lender_names = top_lender_names_for(type_latest_df, n=S3_MAX)
                                costs_totals[lender_type_display] = int(type_latest_df['lender_name'].nunique())
                                
                                # Filter to top 10 lenders within this type
                                top_type_df = type_df[type_df['lender_name'].isin(top_type_lender_names)].copy()
                                # Drop normalized columns before passing to create_lender_loan_costs_table
                                top_type_df_clean = top_type_df.drop(columns=['lender_type_normalized', 'lender_type_display'], errors='ignore')
                                
                                # Create table with top 10 lenders within this type
                                loans_by_loan_costs_lenders[lender_type_display] = add_rank(create_lender_loan_costs_table(
                                    top_type_df_clean, latest_year, lender_type=None  # Already filtered by type
                                ), top_type_lender_names)
                            else:
                                loans_by_loan_costs_lenders[lender_type_display] = pd.DataFrame()
                        else:
                            loans_by_loan_costs_lenders[lender_type_display] = pd.DataFrame()
                else:
                    # If lender_type not available, get top 10 overall
                    if not purpose_df.empty:
                        purpose_latest_df = purpose_df[purpose_df['year'] == latest_year].copy()
                        if not purpose_latest_df.empty:
                            cost_names = top_lender_names_for(purpose_latest_df, n=S3_MAX)
                            costs_totals['All'] = int(purpose_latest_df['lender_name'].nunique())
                            top_lenders_df = purpose_df[purpose_df['lender_name'].isin(cost_names)].copy()
                            loans_by_loan_costs_lenders['All'] = add_rank(create_lender_loan_costs_table(
                                top_lenders_df, latest_year
                            ), cost_names)
                        else:
                            loans_by_loan_costs_lenders['All'] = pd.DataFrame()
                    else:
                        loans_by_loan_costs_lenders['All'] = pd.DataFrame()
            
            # Every lender in the area for this loan purpose, for the Excel download
            # (Jay, 2026-12-03). Stored with the result and served by
            # /api/report/<id>/all-lenders; the report page does not embed it.
            census_for_all = historical_census_data if historical_census_data else census_data
            try:
                all_lenders_tables[purpose] = {
                    # Every race group, however small, for the Excel download.
                    'loans_by_race_ethnicity': create_lender_race_ethnicity_table(purpose_df, years, census_data=census_for_all,
                                                                                  all_groups=True),
                    'race_disclosure': race_disclosure(race_year_rows(purpose_df, years), 'loans', 'in this table'),
                    'loans_by_borrower_income': create_lender_borrower_income_table(purpose_df, years, hud_data=hud_data),
                    'income_exclusion_note': period_note(purpose_df),
                    'loans_by_neighborhood_income': create_lender_neighborhood_income_table(
                        purpose_df, years, hud_data=hud_data, census_data=census_for_all),
                    'loans_by_neighborhood_demographics': create_lender_neighborhood_demographics_table(
                        purpose_df, years, census_data=census_for_all, quartiles=area_quartiles),
                    'loans_by_loan_costs': create_lender_loan_costs_table(purpose_df, latest_year),
                }
            except Exception as e:  # the download falls back to the top 10
                logger.warning(f"All-lender tables failed for {purpose}: {e}")

            section3_tables[purpose] = {
                'top_lender_names': top_lender_names,
                'race_disclosure': race_note_top,
                'loans_by_race_ethnicity': loans_by_race_ethnicity_lenders,
                'loans_by_borrower_income': loans_by_borrower_income_lenders,
                'income_exclusion_note': income_note_top,
                'loans_by_neighborhood_income': loans_by_neighborhood_income_lenders,
                'loans_by_neighborhood_demographics': loans_by_neighborhood_demographics_lenders,
 'loans_by_loan_costs': loans_by_loan_costs_lenders,
                # The Show menu: how many lenders the area has, how many rows are carried (capped), and the notes for each size.
                'lender_total': lender_total,
                'lender_cap': S3_MAX,
                'costs_lender_total': costs_totals,
                'race_disclosure_by_size': race_by_size,
                'income_exclusion_note_by_size': income_by_size,
            }
    
    report_data['section3'] = {
        'years': years,
        'by_purpose': section3_tables
    }
    # Not embedded in the report page (it can run to megabytes); the blueprint strips
    # it before rendering and serves it from /api/report/<id>/all-lenders.
    report_data['section3_all_lenders'] = all_lenders_tables
    
    # Section 4: HHI Market Concentration by Loan Purpose
    # Calculate HHI separately for each loan purpose
    if progress_tracker:
        progress_tracker.update_progress('building_report', 90, 'Building Section 4 (HHI)...')
    
    hhi_by_year_purpose = hhi_by_year_and_purpose(df, years)
    
    report_data['section4'] = {
        'hhi_by_year_purpose': hhi_by_year_purpose
    }
    
    logger.info(f"[DEBUG] Created section4 with {len(hhi_by_year_purpose)} years of HHI data")
    logger.info(f"[DEBUG] Section4 keys: {list(report_data['section4'].keys())}")
    logger.info(f"[DEBUG] Sample HHI data: {hhi_by_year_purpose[0] if hhi_by_year_purpose else 'None'}")

    if export_years:
        # The Excel download's years: the same tables over the longer run, with the
        # page's population shares, HUD figures and minority quartile cutoffs.
        try:
            report_data[EXCEL_KEY] = build_area_excel_years(
                df_all, years, export_years, loan_purposes, recent_years_df, census_data=census_data,
                historical_census_data=historical_census_data, hud_data=hud_data,
                fixed_tract_income_shares=fixed_tract_income_shares, fixed_quartile_shares=fixed_quartile_shares)
            # The page shows every year the download holds, not only the last three (Jay, 2026-12-13): Section 2's
            # tables take the longer run. Population shares, tract bands and cost exemptions are the page's own.
            _long = (report_data.get(EXCEL_KEY) or {}).get('section2') or {}
            if _long.get('by_purpose') and _long.get('years'):
                report_data['section2'] = dict(report_data['section2'], years=_long['years'], by_purpose=_long['by_purpose'])
        except Exception as e:  # the download falls back to the page years
            logger.warning(f"Excel years tables failed: {e}", exc_info=True)

    return report_data


def build_area_excel_years(df_all: pd.DataFrame, page_years: List[int], export_years: List[int],
                           loan_purposes: List[str], page_recent_df: pd.DataFrame, census_data=None,
                           historical_census_data=None, hud_data=None, fixed_tract_income_shares=None,
                           fixed_quartile_shares=None) -> Dict[str, Any]:
    """Section 1 year charts, Section 2 tables and Section 4 HHI for every export year.

    Population shares, HUD figures and the minority quartile cutoffs are the page's,
    so the workbook's 2023 to 2025 columns match the page and only years are added.
    """
    export_years = sorted(int(y) for y in export_years)
    export_df = page_rows_frame(df_all, export_years)
    quartiles = {}
    if 'tract_minority_population_percent' in page_recent_df.columns:
        from justdata.apps.lendsight.report_builder import (
            calculate_minority_quartiles, get_tract_population_data_for_counties)
        for purpose in loan_purposes:
            purpose_df = filter_df_by_loan_purpose(page_recent_df, purpose)
            if not purpose_df.empty:
                quartiles[purpose] = calculate_minority_quartiles(
                    purpose_df, get_tract_population_data_for_counties(purpose_df, app_name='dataexplorer'))
    section2 = build_section2_tables(
        export_df, export_years, loan_purposes, census_data=census_data,
        historical_census_data=historical_census_data, hud_data=hud_data,
        fixed_tract_income_shares=fixed_tract_income_shares, fixed_quartile_shares=fixed_quartile_shares,
        quartiles_by_purpose=quartiles,
        cost_exempt_years=sorted(int(y) for y in page_years))
    return {
        'years': export_years,
        'page_years': sorted(int(y) for y in page_years),
        'loan_purpose_over_time': purpose_over_time(export_df, export_years, 'total_originations'),
        'loan_amount_purpose_over_time': purpose_over_time(export_df, export_years, 'total_loan_amount'),
        'section2': {'years': export_years, 'by_purpose': section2},
        'section4': {'hhi_by_year_purpose': hhi_by_year_and_purpose(export_df, export_years)},
    }


