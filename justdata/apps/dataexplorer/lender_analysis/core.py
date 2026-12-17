"""Lender analysis orchestrator (run_lender_analysis).

The function uses inline state across many phases (loading data,
running peer queries, building section data, generating Excel exports).
It is preserved as a single function — only the surrounding helpers
have been extracted to filters / formatters / data_check / queries.
"""
from justdata.shared.utils.geo_data import place_label
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import pandas as pd

from justdata.apps.dataexplorer.config import PROJECT_ID
from justdata.shared.core.sod_years import SOD_LATEST_YEAR
from justdata.apps.dataexplorer.ct_branch_geo import sod_region_geoid5_sql
from justdata.apps.dataexplorer.data_utils import get_peer_lenders, validate_years
from justdata.apps.dataexplorer.excel_years import EXCEL_KEY, export_years_for, rows_for_years
from justdata.apps.dataexplorer.lender_analysis import ncua_branches, pushdown
from justdata.apps.dataexplorer.lender_report_builder import build_lender_report
from justdata.apps.lendsight.core import load_sql_template
# The wizard's loan purposes reach the subject-lender queries (QA follow-up F4,
# 2026-12-04: '@loan_purpose' was hard-coded to 'all', so the filter was ignored).
from justdata.apps.dataexplorer.shared.filters import (
    PURPOSE_CODES_BY_NAME, lien_status_clause, loan_purpose_param, purpose_codes_sql, purpose_name_sql, purpose_views)

PURPOSE_BY_CODE = {code: name for name, codes in PURPOSE_CODES_BY_NAME.items() for code in codes}
from justdata.apps.dataexplorer.lender_analysis import peers_by_purpose as pbp
from justdata.apps.dataexplorer.lender_analysis.peers_by_purpose import peer_selection_text  # noqa: F401
from justdata.shared.utils.bigquery_client import (
    escape_sql_string,
    execute_query,
    get_bigquery_client,
)
from justdata.shared.utils.error_ref import user_error
from justdata.shared.utils.progress_tracker import ProgressTracker, store_analysis_result
from justdata.shared.utils.unified_env import get_unified_config

from justdata.apps.dataexplorer.lender_analysis.custom_peers import (
    CustomPeerError,
    apply_custom_peers,
    custom_method_text,
)
from justdata.apps.dataexplorer.lender_analysis.data_check import check_lender_has_data
from justdata.apps.dataexplorer.lender_analysis.peer_list import (
    CHOSEN_BY_RULE,
    CHOSEN_BY_USER,
    build_peer_list,
    lenders_for_names,
)
from justdata.apps.dataexplorer.lender_analysis.filters import (
    FilterValueError,
    apply_filters_to_sql_template,
    loan_purpose_clause,
    parse_lender_wizard_parameters,
)
from justdata.apps.dataexplorer.lender_analysis.formatters import (
    _format_all_metros_for_excel,
    _generate_peer_data_sheet_for_excel,
)

logger = logging.getLogger(__name__)


def _county_names(client, geoids):
    """[{'geoid5', 'name'}] for the selected counties, looked up by code (target_counties
    is de-duplicated with set() elsewhere, so it is not aligned with the codes)."""
    from google.cloud import bigquery as _bq
    codes = [str(g).zfill(5) for g in geoids or []]
    names = {}
    try:
        sql = f"""SELECT CAST(geoid5 AS STRING) AS geoid5, ANY_VALUE(county_state) AS name
                  FROM `{PROJECT_ID}.shared.cbsa_to_county`
                  WHERE CAST(geoid5 AS STRING) IN UNNEST(@codes) GROUP BY 1"""
        job = client.query(sql, job_config=_bq.QueryJobConfig(
            query_parameters=[_bq.ArrayQueryParameter('codes', 'STRING', codes)]))
        names = {str(r['geoid5']).zfill(5): place_label(r['name']) for r in job.result()}
    except Exception as e:
        logger.warning(f"Could not look up county names: {e}")
    return [{'geoid5': g, 'name': names.get(g, g)} for g in codes]


def _query_failure(progress_tracker, what, exc):
    """End a run whose data query failed: a safe message with a reference id for the user,
    the real error and traceback in the server log. A report built without this data
    (no peers, no subject rows) would look complete and be wrong, so the run stops."""
    text, _ref = user_error(
        f"We couldn't retrieve the {what} data from the database. Please try again in a few minutes.",
        exc=exc, context=f"lender report: {what} query")
    if progress_tracker:
        progress_tracker.complete(success=False, error=text)
    return {'success': False, 'error': text}


def _market_key(alias):
    """SQL for a geography market key. Metro counties use their CBSA code.
    Non-metro counties all share CBSA code 99999, so they are keyed by state
    ('99999-55' is non-metro Wisconsin). Without this, >1% of a lender's loans
    in rural Wisconsin pulled every non-metro county in the country into the
    Loan CBSAs and Branch CBSAs geographies."""
    p = f'{alias}.' if alias else ''
    return (f"IF(CAST({p}cbsa_code AS STRING) = '99999', "
            f"CONCAT('99999-', CAST({p}state_code AS STRING)), CAST({p}cbsa_code AS STRING))")


def run_lender_analysis(
    wizard_data: Dict[str, Any],
    job_id: str = None,
    progress_tracker: Optional[ProgressTracker] = None
) -> Dict[str, Any]:
    """
    Run lender analysis for web interface.

    Args:
        wizard_data: Dictionary from wizard with lender, geography, and filters
        job_id: Optional job ID for tracking
        progress_tracker: Optional progress tracker for real-time updates

    Returns:
        Dictionary with success status and results
    """
    try:
        # Initialize progress
        if progress_tracker:
            progress_tracker.update_progress('initializing', 0, 'Initializing lender analysis...')
        
        # Peers chosen by the user are checked again here (the Excel download can run the
        # analysis from the browser's request). No custom peers leaves the request as it was.
        wizard_data = dict(wizard_data or {})
        try:
            custom_peers = apply_custom_peers(wizard_data)
        except CustomPeerError as e:
            if progress_tracker:
                progress_tracker.complete(success=False, error=str(e))
            return {'success': False, 'error': str(e), 'error_type': 'invalid_peers', 'status': e.status}

        # Parse parameters
        try:
            lender_info, geography_scope, comparison_group, years, query_filters, counties = parse_lender_wizard_parameters(wizard_data)
        except FilterValueError as e:
            # A filter value outside the known sets (it would reach SQL text). Rejected
            # before any query is built; the message is written by us and safe to show.
            logger.warning(f"Lender analysis rejected: {e}")
            if progress_tracker:
                progress_tracker.complete(success=False, error=str(e))
            return {'success': False, 'error': str(e), 'error_type': 'invalid_filter', 'status': 400}
        
        if not lender_info.get('lei'):
            return {
                'success': False,
                'error': 'Lender LEI is required'
            }
        
        if progress_tracker:
            progress_tracker.update_progress('preparing_data', 5, f'Preparing analysis for {lender_info.get("name", "lender")}...')
        
        # Validate years
        try:
            validated_years = validate_years(years)
        except ValueError as e:
            return {
                'success': False,
                'error': str(e)
            }

        # The page shows validated_years. The Excel download also covers the latest 5
        # HMDA years (excel_years.py): the subject, peer and all metros queries read
        # those years in the same pass. Peers are chosen on export_years (the same five
        # years), so the page and the download use one peer group. Geography is still
        # chosen on validated_years.
        try:
            export_years = validate_years(export_years_for(validated_years))
        except ValueError:
            export_years = validated_years
        
        if progress_tracker:
            progress_tracker.update_progress('connecting_db', 10, 'Connecting to database...')
        
        # Get configuration
        client = get_bigquery_client(PROJECT_ID, app_name='dataexplorer')
        sql_template_base = load_sql_template()
        
        # Apply query filters to SQL template
        sql_template = apply_filters_to_sql_template(sql_template_base, query_filters)
        
        # Determine geography based on geography_scope
        if progress_tracker:
            progress_tracker.update_progress('determining_geography', 15, f'Determining geography based on {geography_scope}...')
        
        # Get lender identifiers
        subject_lei = lender_info.get('lei')
        subject_rssd = lender_info.get('rssd')
        
        # Fetch additional lender details from lenders18 (type_name, city, state, etc.)
        if subject_lei:
            try:
                from justdata.apps.dataexplorer.data_utils import get_lender_details_by_lei, get_gleif_data_by_lei
                lender_details = get_lender_details_by_lei(subject_lei)
                if lender_details:
                    # Update lender_info with details from lenders18
                    if lender_details.get('type_name'):
                        lender_info['type_name'] = lender_details['type_name']
                        lender_info['type'] = lender_details['type_name']  # Also set as 'type' for compatibility
                    if lender_details.get('name') and not lender_info.get('name'):
                        lender_info['name'] = lender_details['name']
                    if lender_details.get('city') and not lender_info.get('city'):
                        lender_info['city'] = lender_details['city']
                    if lender_details.get('state') and not lender_info.get('state'):
                        lender_info['state'] = lender_details['state']
                    if lender_details.get('rssd') and not lender_info.get('rssd'):
                        lender_info['rssd'] = lender_details['rssd']
                    logger.info(f"Updated lender_info with details: type_name={lender_info.get('type_name')}, city={lender_info.get('city')}, state={lender_info.get('state')}")
                
                # Fetch GLEIF data (addresses and relationships)
                gleif_data = get_gleif_data_by_lei(subject_lei)
                if gleif_data:
                    lender_info['gleif_data'] = gleif_data
                    lender_info['legal_address'] = gleif_data.get('legal_address', {})
                    lender_info['headquarters_address'] = gleif_data.get('headquarters_address', {})
                    lender_info['direct_parent'] = gleif_data.get('direct_parent')
                    lender_info['ultimate_parent'] = gleif_data.get('ultimate_parent')
                    lender_info['direct_children'] = gleif_data.get('direct_children', [])
                    lender_info['ultimate_children'] = gleif_data.get('ultimate_children', [])
                    logger.info(f"Updated lender_info with GLEIF data: legal={lender_info.get('legal_address')}, hq={lender_info.get('headquarters_address')}")
            except Exception as e:
                logger.warning(f"Could not fetch additional lender details: {e}", exc_info=True)
        
        # Determine target counties based on geography_scope
        target_county_geoids = []
        # Describes the branch data behind the 'branch_cbsas' option (shown in the report).
        branch_source_text = None
        # Re-read after the lenders18 lookup: a request without an RSSD gets it from there.
        # A supplied RSSD is never replaced, so bank results do not change.
        subject_rssd = lender_info.get('rssd')
        branch_kind = ncua_branches.lender_kind(lender_info.get('type_name') or lender_info.get('type'))
        
        if geography_scope == 'custom':
            # Use counties provided from wizard (custom selection)
            target_county_geoids = counties if counties else []
            if not target_county_geoids:
                if progress_tracker:
                    progress_tracker.complete(success=False, error='No counties selected for custom geography')
                return {
                    'success': False,
                    'error': 'No counties selected for custom geography. Please select at least one county.'
                }
            logger.info(f"Using {len(target_county_geoids)} custom counties for geography scope")
        
        elif geography_scope == 'all_cbsas':
            # Query all counties where the lender has loans matching the selected filters
            # Note: de_hmda activity_year is INT64, use unquoted integers
            years_str = "', '".join(map(str, validated_years))
            years_int_str = ", ".join(map(str, validated_years))
            
            # Build filter clauses to match the data query
            action_taken = query_filters.get('action_taken', ['1'])
            if len(action_taken) == 1:
                action_taken_clause = f"h.action_taken = '{action_taken[0]}'"
            else:
                action_taken_values = "', '".join(action_taken)
                action_taken_clause = f"h.action_taken IN ('{action_taken_values}')"
            
            occupancy = query_filters.get('occupancy', ['1'])
            if len(occupancy) == 1:
                occupancy_clause = f"h.occupancy_type = '{occupancy[0]}'"
            else:
                occupancy_values = "', '".join(occupancy)
                occupancy_clause = f"h.occupancy_type IN ('{occupancy_values}')"
            
            total_units = query_filters.get('total_units', ['1', '2', '3', '4'])
            if total_units == ['5+']:
                total_units_clause = "(h.total_units IN ('5-24','25-49','50-99','100-149','>149'))"
            elif len(total_units) == 1:
                total_units_clause = f"h.total_units = '{total_units[0]}'"
            else:
                total_units_values = "', '".join(total_units)
                total_units_clause = f"h.total_units IN ('{total_units_values}')"
            
            construction = query_filters.get('construction', ['1'])
            if len(construction) == 1:
                construction_clause = f"h.construction_method = '{construction[0]}'"
            else:
                construction_values = "', '".join(construction)
                construction_clause = f"h.construction_method IN ('{construction_values}')"
            
            loan_type = query_filters.get('loan_type', ['1', '2', '3', '4'])
            if len(loan_type) == 1:
                loan_type_clause = f"h.loan_type = '{loan_type[0]}'"
            else:
                loan_type_values = "', '".join(loan_type)
                loan_type_clause = f"h.loan_type IN ('{loan_type_values}')"
            
            exclude_reverse = query_filters.get('exclude_reverse_mortgages', True)
            if exclude_reverse:
                reverse_clause = "(h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')"
            else:
                reverse_clause = "1=1"
            lien_clause = lien_status_clause(query_filters)
            
            # First, get all counties/planning regions where lender has loans.
            # geoid5 already holds the Connecticut planning region. Rows whose tract
            # cannot be placed in a region keep an old county code (09001 to 09015);
            # they are left out here so they never count toward a county or metro.
            counties_query = f"""
            SELECT DISTINCT h.geoid5 as geoid5
            FROM `{PROJECT_ID}.shared.de_hmda` h
            WHERE h.lei = '{escape_sql_string(subject_lei)}'
              AND h.activity_year IN ({years_int_str})
              AND {action_taken_clause}
              AND {occupancy_clause}
              AND {total_units_clause}
              AND {construction_clause}
              AND {loan_type_clause}
              AND {loan_purpose_clause(query_filters.get('loan_purpose'))}
              AND {reverse_clause}
              AND {lien_clause}
              AND h.geoid5 IS NOT NULL
              AND NOT (h.geoid5 BETWEEN '09001' AND '09015')
            """
            counties_result = execute_query(client, counties_query)
            target_county_geoids = [row['geoid5'] for row in counties_result if row.get('geoid5')]
            
            # Now get county_state for the counties we found (for the data query)
            if target_county_geoids:
                # Batch counties to avoid long IN clauses
                county_states = {}
                batch_size_cbsa = 200
                for i in range(0, len(target_county_geoids), batch_size_cbsa):
                    batch = target_county_geoids[i:i + batch_size_cbsa]
                    counties_str = "', '".join([escape_sql_string(c) for c in batch])
                    cbsa_query = f"""
                    SELECT DISTINCT
                        CAST(c.geoid5 AS STRING) as geoid5,
                        c.county_state
                    FROM `{PROJECT_ID}.shared.cbsa_to_county` c
                    WHERE CAST(c.geoid5 AS STRING) IN ('{counties_str}')
                      AND c.county_state IS NOT NULL
                    """
                    cbsa_result = execute_query(client, cbsa_query)
                    for row in cbsa_result:
                        geoid5 = row.get('geoid5')
                        county_state = row.get('county_state')
                        if geoid5 and county_state:
                            county_states[geoid5] = county_state
                
                # Update target_counties to use county_state where available, fallback to geoid5
                target_counties = [county_states.get(geoid5, geoid5) for geoid5 in target_county_geoids]
            else:
                target_counties = []
            
            logger.info(f"Found {len(target_county_geoids)} counties with loans matching filters for {geography_scope}")
            
        elif geography_scope == 'branch_cbsas' and branch_kind != ncua_branches.KIND_BANK:
            # Credit unions use NCUA offices (latest cycle only). Mortgage companies report
            # no branch offices. Either way a lender with no usable branch data gets a plain reason.
            if branch_kind == ncua_branches.KIND_MORTGAGE:
                cu_geo = {'available': False, 'reason': ncua_branches.REASON_MORTGAGE}
            elif not ncua_branches.rssd_int(subject_rssd):
                cu_geo = {'available': False, 'reason': ncua_branches.REASON_CREDIT_UNION}
            else:
                try:
                    cu_geo = ncua_branches.credit_union_branch_geography(client, subject_rssd)
                except Exception as e:
                    return _query_failure(progress_tracker, 'credit union branch', e)
            if not cu_geo.get('available'):
                if progress_tracker:
                    progress_tracker.complete(success=False, error=cu_geo['reason'])
                return {'success': False, 'error': cu_geo['reason']}
            if not cu_geo['cbsa_codes']:
                if progress_tracker:
                    progress_tracker.complete(success=False, error='No CBSAs found with >1% of lender branches')
                return {
                    'success': False,
                    'error': 'No CBSAs found with >1% of lender branches'
                }
            target_county_geoids = cu_geo['county_geoids']
            branch_source_text = cu_geo['source']
            logger.info(f"Credit union branch geography: {cu_geo['total_offices']} NCUA offices ({cu_geo['cycle_date']}), "
                        f"{len(cu_geo['cbsa_codes'])} CBSAs, {len(target_county_geoids)} counties")

        elif geography_scope == 'branch_cbsas':
            # Query CBSAs where lender has >1% of branches, then get all counties in those CBSAs
            if not subject_rssd:
                if progress_tracker:
                    progress_tracker.complete(success=False, error=ncua_branches.REASON_BANK)
                return {
                    'success': False,
                    'error': ncua_branches.REASON_BANK
                }
            
            # SOD25 branch data is separate from HMDA years - get the most recent year available in SOD25
            # First, find what years are available in SOD25
            available_years_query = f"""
            SELECT DISTINCT CAST(year AS STRING) as year_str
            FROM `{PROJECT_ID}.branchsight.sod`
            ORDER BY CAST(year AS STRING) DESC
            LIMIT 1
            """
            try:
                available_years_result = execute_query(client, available_years_query)
                if available_years_result and available_years_result[0]:
                    branch_year = int(available_years_result[0].get('year_str', SOD_LATEST_YEAR))
                    logger.info(f"Found available branch year in SOD25: {branch_year}")
                else:
                    branch_year = SOD_LATEST_YEAR  # Default if the query fails
                    logger.warning(f"Could not determine available branch year, defaulting to {SOD_LATEST_YEAR}")
            except Exception as e:
                logger.warning(f"Error finding available branch year: {e}, defaulting to {SOD_LATEST_YEAR}")
                branch_year = SOD_LATEST_YEAR
            
            # RSSD in SOD25 is stored as STRING - try both padded and unpadded formats
            rssd_original = str(subject_rssd).strip()
            # Try unpadded (remove leading zeros)
            try:
                rssd_unpadded = str(int(rssd_original))
            except (ValueError, TypeError):
                rssd_unpadded = rssd_original
            
            # Try padded to 10 digits
            rssd_padded = rssd_original.zfill(10) if rssd_original.isdigit() else rssd_original
            
            escaped_rssd_unpadded = escape_sql_string(rssd_unpadded)
            escaped_rssd_padded = escape_sql_string(rssd_padded)
            
            logger.info(f"=== BRANCH CBSAS DEBUG START ===")
            logger.info(f"Subject RSSD: original='{rssd_original}', unpadded='{rssd_unpadded}', padded='{rssd_padded}'")
            logger.info(f"HMDA years: {validated_years}, Branch year (SOD25): {branch_year}")
            logger.info(f"Escaped RSSD values: unpadded='{escaped_rssd_unpadded}', padded='{escaped_rssd_padded}', original='{escape_sql_string(rssd_original)}'")
            
            # Step 1: First check what RSSD formats exist in the table (sample query)
            sample_rssd_query = f"""
            SELECT DISTINCT rssd, COUNT(*) as branch_count
            FROM `{PROJECT_ID}.branchsight.sod`
            WHERE rssd LIKE '%{rssd_unpadded[-6:]}%'  -- Last 6 digits to find similar RSSDs
            GROUP BY rssd
            ORDER BY branch_count DESC
            LIMIT 10
            """
            try:
                sample_result = execute_query(client, sample_rssd_query)
                logger.info(f"Sample RSSD values in SOD25 (last 6 digits match): {sample_result}")
            except Exception as e:
                logger.warning(f"Could not run sample RSSD query: {e}")
            
            # Step 2: Try to find any branches without year filter to debug
            debug_query = f"""
            SELECT COUNT(*) as total_branches, 
                   MIN(CAST(year AS STRING)) as min_year,
                   MAX(CAST(year AS STRING)) as max_year,
                   COUNT(DISTINCT CAST(year AS STRING)) as distinct_years
            FROM `{PROJECT_ID}.branchsight.sod`
            WHERE rssd = '{escaped_rssd_unpadded}' OR rssd = '{escaped_rssd_padded}'
            """
            logger.info(f"Running debug query (unpadded/padded): {debug_query[:200]}...")
            try:
                debug_result = execute_query(client, debug_query)
                if debug_result and debug_result[0]:
                    logger.info(f"Debug query (unpadded/padded) result: {debug_result[0]}")
                    if debug_result[0].get('total_branches', 0) == 0:
                        # Try with just the original RSSD format
                        debug_query2 = f"""
                        SELECT COUNT(*) as total_branches, 
                               MIN(CAST(year AS STRING)) as min_year,
                               MAX(CAST(year AS STRING)) as max_year
                        FROM `{PROJECT_ID}.branchsight.sod`
                        WHERE rssd = '{escape_sql_string(rssd_original)}'
                        """
                        logger.info(f"Running debug query (original format): {debug_query2[:200]}...")
                        debug_result2 = execute_query(client, debug_query2)
                        if debug_result2 and debug_result2[0]:
                            logger.info(f"Debug query (original format) result: {debug_result2[0]}")
            except Exception as e:
                logger.error(f"Error in debug query: {e}", exc_info=True)
            
            # Step 1: Get all branches for the lender to calculate total
            # Use the branch_year from SOD25 (not HMDA years)
            total_branches_query = f"""
            SELECT COUNT(*) as total_branches
            FROM `{PROJECT_ID}.branchsight.sod`
            WHERE (rssd = '{escaped_rssd_unpadded}' OR rssd = '{escaped_rssd_padded}' OR rssd = '{escape_sql_string(rssd_original)}')
              AND CAST(year AS STRING) = '{branch_year}'
            """
            logger.info(f"Running total branches query for branch year {branch_year}: {total_branches_query[:300]}...")
            try:
                total_branches_result = execute_query(client, total_branches_query)
                total_branches = total_branches_result[0].get('total_branches', 0) if total_branches_result else 0
                logger.info(f"Query result: {total_branches_result}")
                logger.info(f"Found {total_branches} total branches for RSSD '{rssd_original}' in branch year {branch_year}")
            except Exception as e:
                logger.error(f"Error executing total branches query: {e}", exc_info=True)
                total_branches = 0
                
            if total_branches == 0:
                # Build detailed error message with debug info
                error_details = []
                error_details.append(f"RSSD tried: '{rssd_original}' (unpadded: '{rssd_unpadded}', padded: '{rssd_padded}')")
                error_details.append(f"Branch year checked (SOD25): {branch_year}")
                error_details.append(f"Note: SOD25 branch data is separate from HMDA years {validated_years}")
                
                # Try to get debug info from the queries we ran
                try:
                    # Check if any branches exist at all (without year filter)
                    any_branches_query = f"""
                    SELECT COUNT(*) as total
                    FROM `{PROJECT_ID}.branchsight.sod`
                    WHERE rssd = '{escaped_rssd_unpadded}' OR rssd = '{escaped_rssd_padded}' OR rssd = '{escape_sql_string(rssd_original)}'
                    """
                    any_result = execute_query(client, any_branches_query)
                    any_count = any_result[0].get('total', 0) if any_result else 0
                    if any_count > 0:
                        # Get available years
                        years_query = f"""
                        SELECT DISTINCT CAST(year AS STRING) as year_str
                        FROM `{PROJECT_ID}.branchsight.sod`
                        WHERE rssd = '{escaped_rssd_unpadded}' OR rssd = '{escaped_rssd_padded}' OR rssd = '{escape_sql_string(rssd_original)}'
                        ORDER BY year_str
                        """
                        years_result = execute_query(client, years_query)
                        available_years = [r.get('year_str') for r in years_result if r.get('year_str')]
                        error_details.append(f"Found {any_count} total branches, but in years: {available_years}")
                    else:
                        error_details.append("No branches found for this RSSD in any year")
                except Exception as e:
                    error_details.append(f"Could not check for branches: {str(e)}")
                
                # The detail goes to the log; the user gets the plain reason.
                debug_msg = "No branch data found for lender. " + " | ".join(error_details)
                error_msg = ncua_branches.REASON_BANK
                
                logger.error(f"=== NO BRANCHES FOUND ===")
                logger.error(f"RSSD tried: original='{rssd_original}', unpadded='{rssd_unpadded}', padded='{rssd_padded}'")
                logger.error(f"Years tried: {validated_years}")
                logger.error(f"Branch year checked: {branch_year}")
                logger.error(f"Error message: {debug_msg}")
                
                if progress_tracker:
                    progress_tracker.complete(success=False, error=error_msg)
                return {
                    'success': False,
                    'error': error_msg
                }
            
            # Step 2: Get branches by CBSA
            branches_by_cbsa_query = f"""
            SELECT 
                {_market_key('c')} as cbsa_code,
                COUNT(*) as branch_count
            FROM `{PROJECT_ID}.branchsight.sod` b
            LEFT JOIN `{PROJECT_ID}.shared.cbsa_to_county` c
                ON {sod_region_geoid5_sql('b')} = CAST(c.geoid5 AS STRING)
            WHERE (b.rssd = '{escaped_rssd_unpadded}' OR b.rssd = '{escaped_rssd_padded}' OR b.rssd = '{escape_sql_string(rssd_original)}')
              AND CAST(b.year AS STRING) = '{branch_year}'
              AND c.cbsa_code IS NOT NULL
            GROUP BY 1
            HAVING (COUNT(*) / {total_branches}) > 0.01
            """
            branches_by_cbsa_result = execute_query(client, branches_by_cbsa_query)
            target_cbsa_codes = [row['cbsa_code'] for row in branches_by_cbsa_result if row.get('cbsa_code')]
            
            if not target_cbsa_codes:
                if progress_tracker:
                    progress_tracker.complete(success=False, error='No CBSAs found with >1% of lender branches')
                return {
                    'success': False,
                    'error': 'No CBSAs found with >1% of lender branches'
                }
            
            # Step 3: Get all counties in those CBSAs
            cbsa_codes_str = "', '".join([escape_sql_string(c) for c in target_cbsa_codes])
            # Connecticut is reported by planning region only: leave out the old county rows.
            counties_in_cbsas_query = f"""
            SELECT DISTINCT
                CAST(geoid5 AS STRING) as geoid5
            FROM `{PROJECT_ID}.shared.cbsa_to_county`
            WHERE {_market_key(None)} IN ('{cbsa_codes_str}')
              AND geoid5 IS NOT NULL
              AND NOT (geoid5 BETWEEN '09001' AND '09015')
            """
            counties_result = execute_query(client, counties_in_cbsas_query)
            target_county_geoids = [row['geoid5'] for row in counties_result if row.get('geoid5')]
            
            logger.info(f"Found {len(target_cbsa_codes)} CBSAs with >1% branches, {len(target_county_geoids)} total counties for {geography_scope}")
            branch_source_text = ncua_branches.bank_source_text(branch_year)
                
        elif geography_scope == 'loan_cbsas':
            # Query counties where the lender has >1% of loans
            years_str = "', '".join(map(str, validated_years))
            years_int_str = ", ".join(map(str, validated_years))
            
            # Build filter clauses from query_filters
            action_taken = query_filters.get('action_taken', ['1'])
            if len(action_taken) == 1:
                action_taken_clause = f"h.action_taken = '{action_taken[0]}'"
            else:
                action_taken_values = "', '".join(action_taken)
                action_taken_clause = f"h.action_taken IN ('{action_taken_values}')"
            
            occupancy = query_filters.get('occupancy', ['1'])
            if len(occupancy) == 1:
                occupancy_clause = f"h.occupancy_type = '{occupancy[0]}'"
            else:
                occupancy_values = "', '".join(occupancy)
                occupancy_clause = f"h.occupancy_type IN ('{occupancy_values}')"
            
            total_units = query_filters.get('total_units', ['1', '2', '3', '4'])
            if total_units == ['5+']:
                total_units_clause = "(h.total_units IN ('5-24','25-49','50-99','100-149','>149'))"
            elif len(total_units) == 1:
                total_units_clause = f"h.total_units = '{total_units[0]}'"
            else:
                total_units_values = "', '".join(total_units)
                total_units_clause = f"h.total_units IN ('{total_units_values}')"
            
            construction = query_filters.get('construction', ['1'])
            if len(construction) == 1:
                construction_clause = f"h.construction_method = '{construction[0]}'"
            else:
                construction_values = "', '".join(construction)
                construction_clause = f"h.construction_method IN ('{construction_values}')"
            
            loan_type = query_filters.get('loan_type', ['1', '2', '3', '4'])
            if len(loan_type) == 1:
                loan_type_clause = f"h.loan_type = '{loan_type[0]}'"
            else:
                loan_type_values = "', '".join(loan_type)
                loan_type_clause = f"h.loan_type IN ('{loan_type_values}')"
            
            exclude_reverse = query_filters.get('exclude_reverse_mortgages', True)
            if exclude_reverse:
                reverse_clause = "(h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')"
            else:
                reverse_clause = "1=1"
            lien_clause = lien_status_clause(query_filters)
            
            # Build loan_purpose filter clause
            loan_purpose = query_filters.get('loan_purpose', ['purchase', 'refinance', 'equity'])
            logger.info(f"[loan_cbsas] Applying loan_purpose filter: {loan_purpose}")
            # Same clause as every other query: the chosen purposes' codes, never code 5
            purpose_sql = loan_purpose_clause(loan_purpose)
            logger.info(f"[loan_cbsas] loan_purpose clause: {purpose_sql}")
            
            # Get lender loans per CBSA (aggregate at CBSA level, not county level)
            # Join to cbsa_to_county to get CBSA for each county, then aggregate by CBSA
            # Note: de_hmda activity_year is INT64, use unquoted integers
            years_str = "', '".join(map(str, validated_years))
            years_int_str = ", ".join(map(str, validated_years))
            lender_loans_query = f"""
            SELECT
                {_market_key('c')} as cbsa_code,
                COUNT(*) as lender_loans
            FROM `{PROJECT_ID}.shared.de_hmda` h
            LEFT JOIN `{PROJECT_ID}.shared.cbsa_to_county` c
                ON h.geoid5 = CAST(c.geoid5 AS STRING)
                AND NOT (c.geoid5 BETWEEN '09001' AND '09015')
            WHERE h.lei = '{escape_sql_string(subject_lei)}'
              AND h.activity_year IN ({years_int_str})
              AND {action_taken_clause}
              AND {occupancy_clause}
              AND {total_units_clause}
              AND {construction_clause}
              AND {loan_type_clause}
              AND {purpose_sql}
              AND {reverse_clause}
              AND {lien_clause}
              AND c.cbsa_code IS NOT NULL
            GROUP BY 1
            """
            lender_loans_result = execute_query(client, lender_loans_query)
            logger.info(f"[loan_cbsas] Found {len(lender_loans_result)} CBSAs with lender loans")
            
            if not lender_loans_result:
                logger.warning(f"[loan_cbsas] No loans found for lender {subject_lei} with filters")
                if progress_tracker:
                    progress_tracker.complete(success=False, error=f'No loans found for this lender with the selected filters. Please try different filters or use the Nationwide option.')
                return {
                    'success': False,
                    'error': 'No loans found for this lender with the selected filters. Please try different filters or use the Nationwide option.'
                }
            
            # Calculate lender's total national loans (sum across all CBSAs)
            lender_loans_by_cbsa = {}
            null_cbsa_count = 0
            lender_total_national_loans = 0

            for row in lender_loans_result:
                cbsa_code = row.get('cbsa_code')
                if not cbsa_code:
                    null_cbsa_count += 1
                    logger.warning(f"[loan_cbsas] Skipping row with NULL cbsa_code: lender_loans={row.get('lender_loans', 0)}")
                    continue
                lender_loans = row.get('lender_loans', 0)
                lender_loans_by_cbsa[cbsa_code] = lender_loans
                lender_total_national_loans += lender_loans

            logger.info(f"[loan_cbsas] Lender total national loans: {lender_total_national_loans:,} across {len(lender_loans_by_cbsa)} CBSAs")

            if lender_total_national_loans == 0:
                logger.warning(f"[loan_cbsas] Lender has 0 total national loans")
                if progress_tracker:
                    progress_tracker.complete(success=False, error=f'No loans found for this lender with the selected filters. Please try different filters or use the Nationwide option.')
                return {
                    'success': False,
                    'error': 'No loans found for this lender with the selected filters. Please try different filters or use the Nationwide option.'
                }

            # Filter CBSAs where lender has >=1% of their national loans
            target_cbsa_codes = []
            for cbsa_code, lender_loans_in_cbsa in lender_loans_by_cbsa.items():
                # Calculate percentage: (lender loans in CBSA / lender total national loans) * 100
                percentage = (lender_loans_in_cbsa / lender_total_national_loans) * 100
                # Use >= 1.0 to include CBSAs at exactly 1%
                if percentage >= 1.0:
                    target_cbsa_codes.append(cbsa_code)
                    logger.info(f"[loan_cbsas] CBSA {cbsa_code}: {lender_loans_in_cbsa}/{lender_total_national_loans:,} = {percentage:.2f}% of lender's national loans - INCLUDED")
                else:
                    logger.debug(f"[loan_cbsas] CBSA {cbsa_code}: {lender_loans_in_cbsa}/{lender_total_national_loans:,} = {percentage:.2f}% of lender's national loans - below 1% threshold")

            logger.info(f"[loan_cbsas] Found {len(target_cbsa_codes)} CBSAs with >=1% of lender's national loans")

            # If no CBSAs found but lender has loans, provide more helpful error with details
            if not target_cbsa_codes and lender_loans_result:
                logger.warning(f"[loan_cbsas] Lender has {lender_total_national_loans:,} total national loans across {len(lender_loans_by_cbsa)} CBSAs, but none meet >=1% threshold")

                # Show top CBSAs by percentage of lender's national loans for debugging
                cbsa_details = []
                for cbsa_code, lender_count in lender_loans_by_cbsa.items():
                    pct = (lender_count / lender_total_national_loans) * 100
                    cbsa_details.append((cbsa_code, lender_count, pct))

                # Sort by percentage descending
                cbsa_details.sort(key=lambda x: x[2], reverse=True)
                top_cbsas = cbsa_details[:10]

                logger.info(f"[loan_cbsas] Top 10 CBSAs by percentage of lender's national loans:")
                for cbsa_code, lender_count, pct in top_cbsas:
                    logger.info(f"[loan_cbsas]   {cbsa_code}: {lender_count} loans = {pct:.4f}% of lender's national loans")

                # Build detailed error message
                if top_cbsas:
                    top_cbsa, top_lender, top_pct = top_cbsas[0]
                    error_msg = f'This lender has loans in {len(lender_loans_by_cbsa)} metros, but none holds 1% or more of its loans. '
                    error_msg += f'Top CBSA ({top_cbsa}) has {top_lender} loans, which is {top_pct:.2f}% of the lender\'s {lender_total_national_loans:,} total national loans. '
                    error_msg += 'Try the Nationwide option instead.'
                else:
                    error_msg = f'This lender has loans in {len(lender_loans_by_cbsa)} metros, but none holds 1% or more of its loans. Try the Nationwide option instead.'

                if progress_tracker:
                    progress_tracker.complete(success=False, error=error_msg)
                return {
                    'success': False,
                    'error': error_msg
                }

            # Get ALL counties within the qualifying CBSAs
            cbsa_codes_str = "', '".join([escape_sql_string(c) for c in target_cbsa_codes])
            counties_in_cbsas_query = f"""
            SELECT DISTINCT CAST(geoid5 AS STRING) as geoid5
            FROM `{PROJECT_ID}.shared.cbsa_to_county`
            WHERE {_market_key(None)} IN ('{cbsa_codes_str}')
              AND geoid5 IS NOT NULL
              AND NOT (geoid5 BETWEEN '09001' AND '09015')
            """
            counties_result = execute_query(client, counties_in_cbsas_query)
            target_county_geoids = [row['geoid5'] for row in counties_result if row.get('geoid5')]

            logger.info(f"Found {len(target_cbsa_codes)} CBSAs with >=1% of lender's loans, {len(target_county_geoids)} total counties for {geography_scope}")
        else:
            if progress_tracker:
                progress_tracker.complete(success=False, error=f'Unknown geography_scope: {geography_scope}')
            return {
                'success': False,
                'error': f'Unknown geography_scope: {geography_scope}'
            }
        
        if not target_county_geoids:
            if progress_tracker:
                progress_tracker.complete(success=False, error=f'No counties found for geography_scope: {geography_scope}')
            return {
                'success': False,
                'error': f'No counties found for the selected geography scope. Please try a different option.'
            }
        
        # Get county_state strings for the WHERE clause
        # Convert geoids to county_state format for the data query
        # If target_counties was already set (e.g., for all_cbsas), use it; otherwise convert geoids
        if 'target_counties' not in locals() or not target_counties:
            # Batch geoids to avoid very long IN clauses
            geoids_escaped = [escape_sql_string(g) for g in target_county_geoids]
            geoid_batch_size = 200  # Process 200 geoids at a time
            all_county_states = []
            
            for i in range(0, len(geoids_escaped), geoid_batch_size):
                batch = geoids_escaped[i:i + geoid_batch_size]
                geoids_batch = "', '".join(batch)
                
                # First try shared.cbsa_to_county
                county_state_query = f"""
                SELECT DISTINCT
                    CAST(geoid5 AS STRING) as geoid5,
                    county_state
                FROM `{PROJECT_ID}.shared.cbsa_to_county`
                WHERE CAST(geoid5 AS STRING) IN ('{geoids_batch}')
                  AND county_state IS NOT NULL
                """
                batch_result = execute_query(client, county_state_query)
                found_geoids = set()
                if batch_result:
                    for row in batch_result:
                        if row.get('county_state'):
                            all_county_states.append(row['county_state'])
                            found_geoids.add(row.get('geoid5'))
                
                # For any GEOIDs not found in cbsa_to_county (e.g., CT planning regions),
                # query HMDA data directly to get county_state
                missing_geoids = [g for g in batch if g not in found_geoids]
                if missing_geoids:
                    missing_batch = "', '".join(missing_geoids)
                    # Query HMDA data to get county_state. geoid5 already holds the
                    # Connecticut planning region.
                    hmda_county_state_query = f"""
                    SELECT DISTINCT
                        h.geoid5 as geoid5,
                        h.county_state
                    FROM `{PROJECT_ID}.shared.de_hmda` h
                    WHERE h.geoid5 IN ('{missing_batch}')
                      AND h.county_state IS NOT NULL
                    LIMIT 1000
                    """
                    hmda_result = execute_query(client, hmda_county_state_query)
                    if hmda_result:
                        for row in hmda_result:
                            if row.get('county_state'):
                                all_county_states.append(row['county_state'])
            
            target_counties = list(set(all_county_states))  # Remove duplicates
            logger.info(f"Converted {len(target_county_geoids)} GEOIDs to {len(target_counties)} county_state values")
            if target_counties:
                logger.info(f"Sample county_state values: {target_counties[:5]}")
            else:
                logger.warning(f"No county_state values found for GEOIDs: {target_county_geoids[:10]}")
        
        if not target_counties:
            if progress_tracker:
                progress_tracker.complete(success=False, error='Could not determine county states for selected geography')
            return {
                'success': False,
                'error': 'Could not determine county states for selected geography'
            }
        
        # For the WHERE clause, we'll use IN with all county_state values
        # But the SQL template uses a single @county, so we need to modify the approach
        # We'll query each county separately and combine results, or modify the query to use IN
        # For now, let's use the first county as a test, but we should enhance this to handle multiple counties
        # Actually, let's build a query that handles multiple counties using IN clause
        
        logger.info(f"Using {len(target_counties)} counties for analysis")
        
        if progress_tracker:
            progress_tracker.update_progress('querying_data', 20, f'Querying {lender_info.get("name", "lender")} HMDA data for {len(target_counties)} counties...')
        
        # Step 1: Find peer lenders based on comparison_group and geography
        peer_min_percent = 0.5
        peer_max_percent = 2.0
        
        if progress_tracker:
            progress_tracker.update_progress('querying_data', 25, 'Finding peer lenders...')
        
        # Query aggregated volumes for all lenders to find peers
        years_str = "', '".join(map(str, validated_years))
        years_int_str = ", ".join(map(str, validated_years))  # Unquoted for INT64 columns (de_hmda)
        # Batch counties into chunks to avoid very long IN clauses
        counties_escaped = [escape_sql_string(c) for c in target_counties]
        # Build filter clauses from query_filters
        action_taken = query_filters.get('action_taken', ['1'])
        if len(action_taken) == 1:
            action_taken_clause = f"h.action_taken = '{action_taken[0]}'"
        else:
            action_taken_values = "', '".join(action_taken)
            action_taken_clause = f"h.action_taken IN ('{action_taken_values}')"
        
        occupancy = query_filters.get('occupancy', ['1'])
        if len(occupancy) == 1:
            occupancy_clause = f"h.occupancy_type = '{occupancy[0]}'"
        else:
            occupancy_values = "', '".join(occupancy)
            occupancy_clause = f"h.occupancy_type IN ('{occupancy_values}')"
        
        total_units = query_filters.get('total_units', ['1', '2', '3', '4'])
        if total_units == ['5+']:
            total_units_clause = "(h.total_units IN ('5-24','25-49','50-99','100-149','>149'))"
        elif len(total_units) == 1:
            total_units_clause = f"h.total_units = '{total_units[0]}'"
        else:
            total_units_values = "', '".join(total_units)
            total_units_clause = f"h.total_units IN ('{total_units_values}')"
        
        construction = query_filters.get('construction', ['1'])
        if len(construction) == 1:
            construction_clause = f"h.construction_method = '{construction[0]}'"
        else:
            construction_values = "', '".join(construction)
            construction_clause = f"h.construction_method IN ('{construction_values}')"
        
        loan_type = query_filters.get('loan_type', ['1', '2', '3', '4'])
        if len(loan_type) == 1:
            loan_type_clause = f"h.loan_type = '{loan_type[0]}'"
        else:
            loan_type_values = "', '".join(loan_type)
            loan_type_clause = f"h.loan_type IN ('{loan_type_values}')"
        
        exclude_reverse = query_filters.get('exclude_reverse_mortgages', True)
        if exclude_reverse:
            reverse_clause = "(h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')"
        else:
            reverse_clause = "1=1"
        lien_clause = lien_status_clause(query_filters)
        
        # Use GEOIDs directly instead of county_state to avoid matching issues
        geoids_escaped_for_query = [escape_sql_string(g) for g in target_county_geoids]
        
        logger.info(f"Querying lender volumes for peer selection: {len(target_county_geoids)} GEOIDs, {len(validated_years)} years")
        logger.info(f"GEOIDs being used: {target_county_geoids[:10]}... (showing first 10)")
        logger.debug(f"Subject lender LEI: {subject_lei}")
        logger.debug(f"Years: {years_str}")
        logger.debug(f"Filter clauses: action_taken={action_taken_clause}, occupancy={occupancy_clause}")
        
        # One query for every county. The county list goes in as an array parameter
        # (it was 14 batches of 200 counties, each rebuilt as an IN list).
        if progress_tracker:
            progress_tracker.update_progress('querying_data', 28, f'Querying lender volumes for {len(geoids_escaped_for_query)} '
                                             f'{"county" if len(geoids_escaped_for_query) == 1 else "counties"}...')

        # Build lender type condition based on comparison_group. The condition applies to
        # the peers only: the subject lender is always kept (matched by LEI parameter) so a
        # group of a different type does not remove it from the query.
        type_condition = ""
        if comparison_group == 'banks':
            type_condition = "(LOWER(l.type_name) LIKE '%bank%' OR LOWER(l.type_name) LIKE '%affiliate%')"
        elif comparison_group == 'credit_unions':
            type_condition = "LOWER(l.type_name) LIKE '%credit union%'"
        elif comparison_group == 'mortgage':
            type_condition = "LOWER(l.type_name) LIKE '%mortgage%'"
        # For 'all' or 'peers', no type filter needed
        lender_type_filter = f"AND (UPPER(h.lei) = UPPER(@subject_lei) OR {type_condition})" if type_condition else ""

        # One query, grouped by purpose: each chosen purpose gets its own volumes.
        purposes = purpose_views(query_filters.get('loan_purpose'))
        volume_query = f"""
        SELECT
            h.lei,
            l.type_name,
            {purpose_name_sql('h')} AS purpose_name,
            h.activity_year AS year,
            SUM(h.loan_amount) as total_volume,
            COUNT(*) as loans
        FROM `{PROJECT_ID}.shared.de_hmda` h
        LEFT JOIN `{PROJECT_ID}.lendsight.lenders18` l
            ON h.lei = l.lei
        WHERE h.geoid5 IN UNNEST(@geoids)
          AND h.activity_year IN UNNEST(@years)
          AND {action_taken_clause}
          AND {occupancy_clause}
          AND {total_units_clause}
          AND {construction_clause}
          AND {loan_type_clause}
          AND {reverse_clause}
          AND {lien_clause}
          AND {purpose_codes_sql('h', purposes)}
          {lender_type_filter}
        GROUP BY 1, 2, 3, 4
        """

        volumes = {p: {} for p in purposes}  # purpose -> lei -> volume, loans, type (all years added up)
        volumes_by_year = {p: {} for p in purposes}  # purpose -> year -> lei -> loans, volume, type
        try:
            volume_rows, _ = pushdown.run_query(
                client, volume_query,
                pushdown.query_params(years=export_years, loan_purpose=loan_purpose_param(purposes), geoids=target_county_geoids,
                                      subject_lei=subject_lei),
                label='peer selection volumes')
            for row in volume_rows:
                lei, purpose = row.get('lei'), row.get('purpose_name')
                if not lei or purpose not in volumes:
                    continue
                v = volumes[purpose].setdefault(lei, {'total_volume': 0, 'loans': 0, 'type_name': row.get('type_name', '')})
                v['total_volume'] += float(row.get('total_volume') or 0)
                v['loans'] += int(row.get('loans') or 0)
                if row.get('year') is not None:
                    vy = volumes_by_year[purpose].setdefault(int(row['year']), {}).setdefault(
                        lei, {'total_volume': 0, 'loans': 0, 'type_name': row.get('type_name', '')})
                    vy['total_volume'] += float(row.get('total_volume') or 0)
                    vy['loans'] += int(row.get('loans') or 0)
            logger.info(f"Volume query: Found {len(volume_rows)} rows")
        except Exception as e:
            return _query_failure(progress_tracker, 'lender volume', e)

        # Totals across the chosen purposes (peer list "loans", type names).
        all_volumes = {}
        for by_lei in volumes.values():
            for lei, v in by_lei.items():
                t = all_volumes.setdefault(lei, {'total_volume': 0, 'loans': 0, 'type_name': v.get('type_name', '')})
                t['total_volume'] += v['total_volume']
                t['loans'] += v['loans']
        logger.info(f"Total lenders found in volume query: {len(all_volumes)}")

        if not all_volumes:
            error_msg = f'No lenders found in selected geography ({len(target_county_geoids)} GEOIDs). This may indicate: 1) No HMDA data for the selected filters, 2) Geography selection issue, or 3) Query error.'
            logger.error(error_msg)
            if progress_tracker:
                progress_tracker.complete(success=False, error=error_msg)
            return {
                'success': False,
                'error': error_msg
            }

        # The subject must have loans in at least one chosen purpose. Match the LEI
        # ignoring case and keep the form the data uses.
        matched_lei = pbp.find_subject_lei(volumes, subject_lei)
        if matched_lei is None or not any(pbp.subject_loans_by_purpose(volumes, matched_lei, purposes).values()):
            error_msg = f'No HMDA data found for {lender_info.get("name", "lender")} (LEI: {subject_lei}) in selected geography ({len(target_counties)} counties). The lender may not have originated loans matching the selected filters in this geography.'
            logger.error(error_msg)
            if progress_tracker:
                progress_tracker.complete(success=False, error=error_msg)
            return {
                'success': False,
                'error': error_msg
            }
        if matched_lei != subject_lei:
            logger.info(f"Found case-insensitive match: using '{matched_lei}' instead of '{subject_lei}'")
            subject_lei = matched_lei
            lender_info['lei'] = subject_lei

        # Peers, chosen separately for each purpose. The 50% to 200% rule applies only to
        # the default peers group; every other group is used as selected for every purpose.
        if custom_peers:
            fixed_method = custom_method_text(len(custom_peers))
        else:
            fixed_method = {'banks': 'All banks', 'credit_unions': 'All credit unions',
                            'mortgage': 'All mortgage companies'}.get(comparison_group, 'All other lenders')
        selection = pbp.select_peers_by_purpose_year(
            volumes_by_year, volumes, subject_lei, purposes, list(export_years), comparison_group, custom_peers,
            peer_min_percent, peer_max_percent, fixed_method)
        peer_selection_strategy = pbp.summary_strategy(selection, purposes)
        per_purpose_peers = comparison_group == 'peers' and not custom_peers
        peer_leis = list(dict.fromkeys(lei for p in purposes for lei in selection[p]['leis']))
        for p in purposes:
            logger.info(f"Peers for {p}: {selection[p]['count']} in all ({selection[p]['strategy']}, {selection[p]['status']}); by year "
                        + ', '.join(f"{y}: {e['count']}" for y, e in sorted(selection[p]['by_year'].items())))
        logger.info(f"Using {len(peer_leis)} distinct peer lenders for comparison")
        
        if progress_tracker:
            progress_tracker.update_progress('querying_data', 40, f'Querying data for subject lender and {len(peer_leis)} peers...')
        
        # The three data queries below wrap the shared LendSight query as a CTE and add
        # the rows up inside BigQuery (see pushdown.py), one query each for all counties,
        # so a few dozen rows come back instead of millions of tract rows. The county
        # and lender lists are array parameters.
        purpose_param = loan_purpose_param(query_filters.get('loan_purpose'))

        # All metros: the subject lender's loans everywhere, by county, year and purpose.
        # The report reads only geoid5, year, loan_purpose and total_originations; the
        # CBSA is looked up from the county in Python.
        if progress_tracker:
            progress_tracker.update_progress('querying_data', 45, 'Querying all metros for subject lender...')

        all_metros_results = []
        try:
            sql = pushdown.all_metros_query(sql_template, query_filters)
            logger.info(f"All metros query: Querying ALL loans for {subject_lei} with filters applied")
            all_metros_results, _ = pushdown.run_query(
                client, sql,
                pushdown.query_params(years=export_years, loan_purpose=purpose_param, subject_lei=subject_lei),
                label='all metros')
            total_loans = sum(int(row.get('total_originations') or 0) for row in all_metros_results)
            logger.info(f"All metros query returned {len(all_metros_results)} aggregated rows, total loans: {total_loans:,}")
        except Exception as e:
            return _query_failure(progress_tracker, 'all metros', e)
        # The Excel download keeps every year; the page reads the page years.
        all_metros_export = all_metros_results
        all_metros_results = rows_for_years(all_metros_export, validated_years)
        
        logger.info(f"Found {len(all_metros_results)} aggregated rows for all metros (subject lender)")
        # The report falls back to the selected geography when national data is missing.
        # Flag it so the page says so instead of labeling the fallback as national.
        national_data_unavailable = not all_metros_results
        if national_data_unavailable:
            logger.error("All metros (national) query returned no rows; report will use the selected geography only")

        # Subject lender in the selected geography, by year, purpose and tract minority
        # band. County is kept as a dimension only where the report reads it: the county
        # view of a single-metro ("custom") report and the top metros fallback.
        if progress_tracker:
            progress_tracker.update_progress('querying_data', 55, f'Querying subject lender data for {len(geoids_escaped_for_query)} counties...')
        subject_results = []
        try:
            by_county = geography_scope == 'custom' or national_data_unavailable
            sql = pushdown.subject_query(sql_template, query_filters, by_county=by_county)
            subject_results, _ = pushdown.run_query(
                client, sql,
                pushdown.query_params(years=export_years, loan_purpose=purpose_param,
                                      geoids=target_county_geoids, subject_lei=subject_lei),
                label='subject lender')
        except Exception as e:
            return _query_failure(progress_tracker, 'subject lender', e)
        subject_export = subject_results
        subject_results = rows_for_years(subject_export, validated_years)
        
        logger.info(f"Found {len(subject_results)} aggregated rows for subject lender")
        
        # Log total loans by year for subject lender
        if subject_results:
            year_totals = {}
            for row in subject_results:
                year = row.get('year')
                loans = int(row.get('total_originations', 0)) if row.get('total_originations') else 0
                if year:
                    year_totals[year] = year_totals.get(year, 0) + loans
            for year, total in sorted(year_totals.items()):
                logger.info(f"Subject lender Year {year}: {total:,} loans (from selected geography)")
        # Note: build_lender_report expects a list and will convert to DataFrame internally

        # Peers: all peer lenders and all counties in one query.
        peer_results = []
        peer_export = []
        if peer_leis:
            logger.info(f"Querying data for {len(peer_leis)} peer lenders")
            if progress_tracker:
                progress_tracker.update_progress('querying_data', 65, f'Querying peer lender data ({len(peer_leis)} peers)...')
            # One query per distinct peer set: a single query when every purpose has the same
            # peers, one per purpose group otherwise (in parallel). Each query reads only its
            # own purposes, so a purpose never sees another purpose's peers.
            groups = pbp.peer_cells(selection, purposes, list(export_years))
            peer_sql = pushdown.peer_query(sql_template, query_filters)

            def run_group(group):
                label = 'peers' if len(groups) == 1 else 'peers ' + '+'.join(group['purposes']) + ' ' + '/'.join(str(y) for y in group['years'])
                rows, _ = pushdown.run_query(
                    client, peer_sql,
                    pushdown.query_params(years=group['years'], loan_purpose=loan_purpose_param(group['purposes']),
                                          geoids=target_county_geoids, leis=group['leis']),
                    label=label)
                # The query reads every purpose and year of the group; keep only the cells
                # these peers were chosen for.
                return [r for r in rows if (PURPOSE_BY_CODE.get(str(r.get('loan_purpose'))), int(r['year'])) in group['cells']]
            try:
                peer_export = pbp.fetch_peer_rows(groups, run_group)
            except Exception as e:
                return _query_failure(progress_tracker, 'peer lender', e)
            peer_results = rows_for_years(peer_export, validated_years)
            logger.info(f"Found {len(peer_results)} aggregated groups for {len(peer_leis)} peer lenders")
            if not peer_results:
                logger.warning("Peer query returned no rows for the selected peers; the report has no peer comparison")
        else:
            logger.warning(f"No peer lenders found for comparison. Analysis will proceed with subject lender data only.")
            if progress_tracker:
                progress_tracker.update_progress('querying_data', 45, 'No peer lenders found - proceeding with subject lender only...')
        
        if progress_tracker:
            progress_tracker.update_progress('building_report', 80, 'Building lender report...')
        
        # Try to get assets from CFPB API if available
        assets = None
        try:
            from justdata.apps.dataexplorer.utils.cfpb_client import CFPBClient
            cfpb_client = CFPBClient()
            if cfpb_client and cfpb_client._is_enabled():
                logger.info(f"CFPB client is enabled, attempting to fetch assets for LEI: {subject_lei}")
                institution = cfpb_client.get_institution_by_lei(subject_lei)
                if not institution:
                    lender_name = lender_info.get('name', '')
                    logger.info(f"No institution found by LEI, trying by name: {lender_name}")
                    institution = cfpb_client.get_institution_by_name(lender_name)
                if institution:
                    logger.info(f"Found institution in CFPB API: {institution.get('name', 'Unknown')}")
                    # Try multiple possible asset field names
                    assets = (institution.get('assets') or 
                             institution.get('total_assets') or
                             institution.get('asset_size') or
                             institution.get('assetSize') or
                             institution.get('totalAssets') or
                             institution.get('asset_size_category'))
                    if assets is not None:
                        try:
                            # If it's a string with numbers, try to extract
                            if isinstance(assets, str):
                                # Remove commas and try to parse
                                assets_clean = assets.replace(',', '').replace('$', '').strip()
                                assets = float(assets_clean) if assets_clean else None
                            else:
                                assets = float(assets) if assets else None
                            logger.info(f"Successfully parsed assets: ${assets:,.0f}" if assets else "Assets is None")
                        except (ValueError, TypeError) as e:
                            logger.warning(f"Could not convert assets to float: {assets}, error: {e}")
                            assets = None
                    else:
                        logger.info("No assets field found in institution data")
                else:
                    logger.info(f"No institution found in CFPB API for LEI: {subject_lei} or name: {lender_info.get('name', '')}")
            else:
                logger.info("CFPB client is not enabled or not available")
        except Exception as e:
            logger.warning(f"Could not get assets from CFPB API: {e}", exc_info=True)
        
        # Update lender_info with assets
        lender_info['assets'] = assets
        
        # Build report
        selected_counties = _county_names(client, target_county_geoids) if geography_scope == 'custom' else None
        # Pass all metros data separately so top metros table shows ALL metros, not just selected geography
        report_data = build_lender_report(
            subject_hmda_data=subject_results,
            peer_hmda_data=peer_results,
            lender_info=lender_info,
            years=validated_years,
            census_data={},
            historical_census_data={},
            hud_data={},
            progress_tracker=progress_tracker,
            action_taken=query_filters.get('action_taken', ['1']),
            all_metros_data=all_metros_results,  # For top metros table - shows all metros, not just selected geography
            geography_scope=geography_scope,  # Pass geography scope to conditionally build Table 3
            selected_counties=selected_counties,
            loan_purposes=query_filters.get('loan_purpose')
        )

        # The Excel download's years: the same tables over the longer run, for the same
        # peers, all for the selected geography (no nationwide rows). A failure here
        # leaves the download on the page years.
        if subject_export:
            try:
                excel = build_lender_report(
                    subject_hmda_data=subject_export, peer_hmda_data=peer_export, lender_info=lender_info,
                    years=export_years, census_data={}, historical_census_data={}, hud_data={},
                    action_taken=query_filters.get('action_taken', ['1']),
                    all_metros_data=None, geography_scope=geography_scope,
                    loan_purposes=query_filters.get('loan_purpose'),
                    window=len(export_years), geography_tables=False)
                report_data[EXCEL_KEY] = {
                    'years': excel.get('years') or export_years,
                    'page_years': report_data.get('years') or validated_years,
                    'loan_purpose_over_time': excel.get('loan_purpose_over_time') or [],
                    'loan_amount_purpose_over_time': excel.get('loan_amount_purpose_over_time') or [],
                    'section1_scope': {'loan_purpose': 'selected', 'loan_amounts': 'selected', 'all_metros': 'selected'},
                    'section2': excel.get('section2') or {},
                }
            except Exception as e:
                logger.warning(f"Excel years tables failed: {e}", exc_info=True)
        
        # Tier 1 lender background: FDIC records, SOD branches, CRA ratings and
        # HMDA loan features. Each source fails on its own and never blocks the report.
        if progress_tracker:
            progress_tracker.update_progress('building_report', 88, 'Collecting lender background from federal records...')
        try:
            from justdata.apps.dataexplorer.lender_background import build_lender_background
            report_data['lender_background'] = build_lender_background(client, lender_info, validated_years)
        except Exception as e:
            logger.warning(f"Lender background unavailable: {e}", exc_info=True)
            report_data['lender_background'] = {'error': 'Lender background could not be retrieved.'}

        # Metro areas (and non-metro counties by state) that make up the analysis
        # geography, so the report can list them. LendingPatterns-style reports
        # always state the geography; the old report only gave a county count.
        markets_analyzed = []
        try:
            from google.cloud import bigquery as _bq
            # total_counties = every county in the metro, so the page can say "4 of 11 counties".
            # Non-metro groups have no fixed total (NULL).
            markets_sql = f"""
                WITH sel AS (
                  SELECT IF(cbsa_code = '99999' OR cbsa_code IS NULL, CONCAT(state, ' non-metro'), cbsa) AS market,
                         IF(cbsa_code = '99999', NULL, cbsa_code) AS metro_code,
                         COUNT(DISTINCT county_state) AS counties
                  FROM `{PROJECT_ID}.shared.cbsa_to_county`
                  WHERE county_state IN UNNEST(@counties)
                    AND NOT (geoid5 BETWEEN '09001' AND '09015')
                  GROUP BY market, metro_code
                ),
                tot AS (
                  SELECT cbsa_code AS metro_code, COUNT(DISTINCT county_state) AS total_counties
                  FROM `{PROJECT_ID}.shared.cbsa_to_county`
                  WHERE cbsa_code IN (SELECT metro_code FROM sel WHERE metro_code IS NOT NULL)
                    AND NOT (geoid5 BETWEEN '09001' AND '09015')
                  GROUP BY cbsa_code
                )
                SELECT sel.market, sel.counties, tot.total_counties
                FROM sel LEFT JOIN tot USING (metro_code)
                ORDER BY sel.market
            """
            job = client.query(markets_sql, job_config=_bq.QueryJobConfig(query_parameters=[
                _bq.ArrayQueryParameter('counties', 'STRING', list(target_counties))]))
            markets_analyzed = [{'name': place_label(r['market']), 'counties': int(r['counties']),
                                 'total_counties': int(r['total_counties']) if r.get('total_counties') is not None else None}
                                for r in job.result()]
        except Exception as e:
            logger.warning(f"Could not list markets analyzed: {e}")

        # Store metadata
        original_filters = wizard_data.get('filters', {})
        
        peer_selection_method_text = pbp.summary_text(selection, purposes)
        
        metadata = {
            'lender': lender_info,
            'years': validated_years,
            # Peers actually compared: none if the peer query came back empty.
            'peer_count': len(peer_leis) if peer_results else 0,
            'report_type': 'lender',
            'peer_selection_method': peer_selection_method_text,
            'peer_selection_strategy': peer_selection_strategy,
            'peers_by_purpose': pbp.public_metadata(selection),
            'peers_chosen_by_user': bool(custom_peers),
            **({'custom_peers': list(custom_peers)} if custom_peers else {}),
            'national_data_unavailable': national_data_unavailable,
            'peer_min_percent': peer_min_percent,
            'peer_max_percent': peer_max_percent,
            'geography': f"{len(target_counties)} counties",  # Don't list all counties
            'markets_analyzed': markets_analyzed,
            # Named only when one county was chosen: the report title and first tile name it.
            **({'selected_counties': selected_counties} if selected_counties and len(selected_counties) == 1 else {}),
            # Format geographic selection method: replace underscores, title case, then fix CBSAs capitalization
            'geographic_selection_method': geography_scope.replace('_', ' ').title().replace('Cbsas', 'CBSAs').replace('Cbsa', 'CBSA'),  # e.g., "All CBSAs", "Branch CBSAs", "Loan CBSAs"
            'geography_scope': geography_scope,
            # Which branch data the 'branch_cbsas' option rests on (bank, credit_union or
            # mortgage) and, when that option was used, the source and date.
            'branch_data_kind': branch_kind,
            'branch_source': branch_source_text,
            'comparison_group': comparison_group,
            'hmda_filters': {
                'action_taken': query_filters.get('action_taken', ['1']),
                'occupancy_type': query_filters.get('occupancy', ['1']),
                'total_units': query_filters.get('total_units', ['1', '2', '3', '4']),
                'construction_method': query_filters.get('construction', ['1']),
                'loan_type': query_filters.get('loan_type', ['1', '2', '3', '4']),
                'reverse_mortgage': 'excluded' if query_filters.get('exclude_reverse_mortgages', True) else 'included',
                'lien_status': query_filters.get('lien_status', 'first')
            }
        }
        
        # Peer data sheet for Excel: each peer group over its own purposes only.
        peer_data_sheet = []
        if per_purpose_peers:
            # Peers differ by year and purpose: one query per distinct peer set and purpose,
            # over the years that set was chosen for.
            sheet_groups = [{'leis': g['leis'], 'purpose': p,
                             'years': sorted(y for (pp, y) in g['cells'] if pp == p)}
                            for g in pbp.peer_cells(selection, purposes, list(export_years))
                            for p in g['purposes']]

            def run_sheet(group):
                rows = _generate_peer_data_sheet_for_excel(
                    subject_lei, group['leis'], group['years'], target_county_geoids,
                    dict(query_filters, loan_purpose=[group['purpose']]), PROJECT_ID, client)
                return [dict(r, **{'Loan Purpose': pbp.PURPOSE_LABELS[group['purpose']]}) for r in rows]
            peer_data_sheet = pbp.fetch_peer_rows(sheet_groups, run_sheet)
        else:
            sheet_groups = pbp.peer_groups(selection)
            for group in sheet_groups:
                rows = _generate_peer_data_sheet_for_excel(
                    subject_lei, group['leis'], export_years, target_county_geoids,
                    dict(query_filters, loan_purpose=group['purposes']), PROJECT_ID, client)
                if len(sheet_groups) > 1:
                    label = ', '.join(pbp.PURPOSE_LABELS[p] for p in group['purposes'])
                    rows = [dict(r, **{'Loan Purpose': label}) for r in rows]
                peer_data_sheet.extend(rows)

        # All metros sheet: the selected geography's counties only.
        selected_geoids = {str(g).zfill(5) for g in target_county_geoids}
        all_metros_selected = [r for r in (all_metros_results or [])
                               if str(r.get('geoid5') or '').zfill(5) in selected_geoids]
        all_metros_list = []
        if all_metros_selected:
            metros_df = pd.DataFrame(all_metros_selected)
            all_metros_list = _format_all_metros_for_excel(metros_df, validated_years, PROJECT_ID, client)

        # Who the peers are, one row per peer; per purpose for the volume rule.
        lenders_names = lenders_for_names()
        if per_purpose_peers:
            peer_list = []
            for p in purposes:
                for y in sorted(selection[p]['by_year']):
                    peer_list.extend(build_peer_list(
                        selection[p]['by_year'][y]['leis'], volumes_by_year[p].get(y, {}), lenders_names,
                        CHOSEN_BY_RULE, purpose=p, year=y))
        else:
            peer_list = build_peer_list(
                peer_leis, all_volumes, lenders_names, CHOSEN_BY_USER if custom_peers else CHOSEN_BY_RULE)

        # Store analysis result with all data for Excel export
        result_dict = {
            'success': True,
            'report_data': report_data,
            'metadata': metadata,
            'all_metros_data': all_metros_list,
            'peer_data': peer_data_sheet,
            # Who the peers are: name, LEI, type, loans, chosen by user or rule, and the purpose (volume rule only).
            'peer_list': peer_list
        }
        
        if job_id:
            store_analysis_result(job_id, result_dict)
        
        if progress_tracker:
            progress_tracker.complete(success=True)
        
        return result_dict
        
    except Exception as e:
        logger.error(f"Error in lender analysis: {e}", exc_info=True)
        if progress_tracker:
            progress_tracker.complete(success=False, error=str(e))
        return {
            'success': False,
            'error': f'An error occurred during analysis: {str(e)}'
        }

