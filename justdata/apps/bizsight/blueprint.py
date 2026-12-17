"""
BizSight Blueprint for main JustData app.
Converts the standalone BizSight app into a blueprint.
"""

from flask import Blueprint, render_template, request, jsonify, session, Response, send_file, make_response, url_for, redirect
from jinja2 import ChoiceLoader, FileSystemLoader
import io
import os
import re
import time
from pathlib import Path
from datetime import datetime, timezone

from justdata.shared.utils.report_time import download_stamp
from justdata.shared.utils.mojibake import repair_place_name
from justdata.shared.utils.geo_data import place_label
from justdata.main.auth import require_access, get_user_permissions, get_user_type, login_required, is_privileged_user
from justdata.main.auth.export_gate import export_refusal
from justdata.backend import (
    new_job_id, run_in_background, sse_response, narrative_stream_response, store_report, narratives_pending_refusal,
    restart_if_orphaned,
    identify_caller, lookup_cached_analysis, record_cache_hit, record_completion,
)
from justdata.shared.utils.analysis_cache import get_analysis_result_by_job_id
from justdata.shared.utils.bigquery_client import escape_sql_string
from justdata.apps.bizsight.config import BizSightConfig, TEMPLATES_DIR_STR, STATIC_DIR_STR
from justdata.apps.bizsight.core import run_analysis
from justdata.apps.bizsight.data_utils import get_available_counties, get_available_years
from justdata.shared.utils.progress_tracker import create_progress_tracker, get_progress
from justdata.shared.utils.error_ref import GENERIC_ERROR, REQUEST_ERROR, user_error
from justdata.shared.web.app_page import app_page_context, report_exports

# In-memory fallback for when BigQuery cache storage fails
_result_fallback = {}
_FALLBACK_LIMIT = 20

# Get shared templates directory
REPO_ROOT = Path(__file__).parent.parent.parent.absolute()
SHARED_TEMPLATES_DIR = REPO_ROOT / 'shared' / 'web' / 'templates'

# Create blueprint
bizsight_bp = Blueprint(
    'bizsight',
    __name__,
    template_folder=TEMPLATES_DIR_STR,
    static_folder=STATIC_DIR_STR,
    static_url_path='/bizsight/static'
)


@bizsight_bp.record_once
def configure_template_loader(state):
    """Configure Jinja2 to search blueprint templates first.

    IMPORTANT: Blueprint templates must come FIRST in the ChoiceLoader so that
    app-specific templates (like report_template.html) are found before shared
    templates with the same name.

    NOTE: We do NOT add shared_loader here because the main app already includes
    shared templates. Adding it again would cause shared templates to be searched
    BEFORE other blueprint templates, leading to wrong template being rendered
    (e.g., BranchSight's report_template.html instead of BizSight's).
    """
    app = state.app
    blueprint_loader = FileSystemLoader(TEMPLATES_DIR_STR)
    app.jinja_loader = ChoiceLoader([
        blueprint_loader,  # Blueprint templates first (highest priority)
        app.jinja_loader   # Main app loader (already includes shared templates)
    ])


def _page(job_id=None, public_base=None):
    """The BizSight page (spec 04 standard). /report?job_id= renders the same
    page; its script then loads that job's results into the results column."""
    # public_base: the public share view (shared/sharing) renders this page read-only,
    # with its data from /s/<token>; no exports, no staff-only controls.
    user_permissions = get_user_permissions()
    years = list(BizSightConfig.SB_YEARS)
    ctx = app_page_context(
        'bizsight',
        form_id='bsForm',
        data_vintage=f'CRA small business {years[0]} to {years[-1]}',
        sources=[
            {'name': 'CRA small business',
             'vintage': f'{years[0]} to {years[-1]}. FFIEC CRA disclosure data: loans of $1 million or '
                        'less reported by covered banks; state and national comparisons from the same data',
             'url': 'https://www.ffiec.gov/cra/craproducts.htm'},
        ],
        help_url=None,
        methods_anchor='section6',
        exports=report_exports(user_permissions, public_base),
        # No exclusion_note: no "matched with confidence" exclusion in BizSight's
        # code (spec 04 decision 2; outcome recorded in the matrix).
        shows_juxtaposition=True,
    )
    response = make_response(render_template(
        'bizsight_analysis.html',
        **ctx,
        is_staff=is_privileged_user(get_user_type()) and not public_base,
        analysis_years=years,
        app_base_url=public_base or url_for('bizsight.index').rstrip('/'),
        job_id=job_id,
        breadcrumb_items=[{'name': 'BizSight', 'url': '/bizsight'}],
    ))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    return response


@bizsight_bp.route('/')
@login_required
@require_access('bizsight', 'limited')
def index():
    """Main page with the analysis form."""
    return _page()


@bizsight_bp.route('/progress/<job_id>')
@login_required
@require_access('bizsight', 'limited')
def progress_handler(job_id):
    """Progress tracking endpoint using Server-Sent Events. With
    ?narratives=1, waits for the report's narratives instead."""
    if request.args.get('narratives') == '1':
        return narrative_stream_response(job_id)
    return sse_response(job_id)


@bizsight_bp.route('/analyze', methods=['POST'])
@login_required
@require_access('bizsight', 'limited')
def analyze():
    """Handle analysis request with caching."""
    start_time = time.time()
    request_id = new_job_id()
    
    try:
        data = request.get_json()
        
        if not data:
            return jsonify({'success': False, 'error': 'No data received'}), 400
        
        # Get county selection
        county_data = data.get('county_data')
        if not county_data:
            return jsonify({'success': False, 'error': 'Please select a county'}), 400
        
        # BizSight analyzes one county at a time; run_analysis reads one county
        # object, so a list is refused here, before any job starts.
        if isinstance(county_data, (list, tuple)):
            return jsonify({
                'success': False,
                'error': 'BizSight analyzes one county at a time. Please select a single county.'
            }), 400

        # Check user permissions for geographic limits
        user_permissions = get_user_permissions()
        geographic_limit = user_permissions.get('geographic_limit', 'unlimited')
        
        # Enforce geographic limits
        if isinstance(county_data, list):
            if geographic_limit == 'own_county_only' and len(county_data) > 1:
                return jsonify({
                    'success': False,
                    'error': 'Your account type allows analysis of only one county at a time. Please select a single county.'
                }), 403
        
        # Get year range - if not provided, automatically use last 5 years
        start_year = data.get('startYear')
        end_year = data.get('endYear')
        
        if not start_year or not end_year:
            # The analysis window from config (ticket 13229487819), not a
            # BigQuery lookup on every request.
            years = list(BizSightConfig.SB_YEARS)
            start_year, end_year = years[0], years[-1]
            years_str = ','.join(map(str, years))
        else:
            start_year = int(start_year)
            end_year = int(end_year)
            
            # Validate year range
            from justdata.apps.bizsight.data_utils import validate_year_range
            is_valid, error_msg = validate_year_range(start_year, end_year)
            if not is_valid:
                return jsonify({'success': False, 'error': error_msg}), 400
            
            # Build years string
            years = list(range(start_year, end_year + 1))
            years_str = ','.join(map(str, years))
        
        # Connecticut: an old county runs on its pre-planning-region years and
        # a region on its own (ct_geography.sb_years); the data cannot be converted.
        from justdata.shared.utils import ct_geography
        if isinstance(county_data, dict) and ct_geography.geo_type(county_data.get('geoid5')):
            years = ct_geography.sb_years(county_data['geoid5'], years)
            if not years:
                return jsonify({'success': False, 'error': 'No CRA small business data for this Connecticut geography in the selected years.'}), 400
            start_year, end_year = years[0], years[-1]
            years_str = ','.join(map(str, years))

        caller = identify_caller()
        user_type = caller.user_type
        if not caller.user_id and not caller.user_email:
            print("[WARN] BizSight analyze: No user identity captured despite @login_required")

        # Prepare parameters for cache lookup
        cache_params = {
            'county_data': county_data,
            'startYear': start_year,
            'endYear': end_year,
            'years': years_str
        }

        def remember_in_session(active_job_id):
            session['county_data'] = county_data
            session['years'] = years_str
            session['job_id'] = active_job_id

        cached = lookup_cached_analysis(
            'bizsight', cache_params, caller,
            force_refresh_requested=bool(data.get('force_refresh', False)),
        )

        if cached:
            # Reuse the stored result instead of re-running BigQuery and Claude
            remember_in_session(cached.job_id)
            record_cache_hit('bizsight', cache_params, caller, cached,
                             start_time, request_id)
            return jsonify({
                'success': True,
                'job_id': cached.job_id,
                'cached': True
            })

        # Cache miss - run new analysis
        job_id = new_job_id()
        progress_tracker = create_progress_tracker(job_id)
        remember_in_session(job_id)

        def run_job():
            try:
                result = run_analysis(
                    county_data,
                    years_str,
                    job_id,
                    progress_tracker,
                    defer_narratives=True,
                )
                
                if not result.get('success'):
                    error_msg = result.get('error') or GENERIC_ERROR
                    if 'Reference:' in error_msg or result.get('too_little_data'):
                        progress_tracker.complete(success=False, error=error_msg)
                    else:
                        progress_tracker.fail(error_msg)
                    record_completion('bizsight', cache_params, caller, job_id,
                                      start_time, request_id, error_message=error_msg)
                    return
                
                # Tables first, text after (backend/staged.py): the report opens
                # once its tables are stored; the narratives follow.
                def metadata_for(res):
                    meta = res.get('metadata') if isinstance(res.get('metadata'), dict) else {}
                    return {
                        'counties': [county_data] if not isinstance(county_data, list) else county_data,
                        'years': years,
                        'duration_seconds': time.time() - start_time,
                        'total_records': meta.get('total_records', 0),
                        'loan_purpose': meta.get('loan_purpose', ['purchase']),
                        'census_data': meta.get('census_data', None),
                        'generated_at': datetime.now(timezone.utc).isoformat()
                    }

                store_report('bizsight', cache_params, job_id, result, user_type=user_type,
                             metadata_for=metadata_for, progress_tracker=progress_tracker,
                             fallback=_result_fallback, fallback_limit=_FALLBACK_LIMIT)

                record_completion('bizsight', cache_params, caller, job_id,
                                  start_time, request_id)

            except Exception as e:
                error_msg, _ref = user_error(GENERIC_ERROR, exc=e, context=f'bizsight job={job_id}')
                progress_tracker.complete(success=False, error=error_msg)
                record_completion('bizsight', cache_params, caller, job_id,
                                  start_time, request_id, error_message=error_msg)

        run_in_background(run_job, job_id=job_id)

        return jsonify({'success': True, 'job_id': job_id})
        
    except Exception as e:
        # The failure may predate caller/cache_params being set, so fall back.
        record_completion(
            'bizsight',
            cache_params if 'cache_params' in locals() else {},
            caller if 'caller' in locals() else identify_caller(),
            job_id if 'job_id' in locals() else new_job_id(),
            start_time, request_id, error_message=str(e),
        )
        return jsonify({
            'success': False,
            'error': user_error(GENERIC_ERROR, exc=e, context='bizsight /analyze')[0]
        }), 500


@bizsight_bp.route('/data', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def data():
    """Return data for the application (counties, years)."""
    try:
        counties = get_available_counties()
        years = get_available_years()
        
        return jsonify({
            'counties': counties,
            'years': years
        })
    except Exception as e:
        return jsonify({'error': user_error(REQUEST_ERROR, exc=e, context='bizsight')[0]}), 500


@bizsight_bp.route('/api/states', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def get_states():
    """Get list of available states."""
    try:
        from justdata.apps.bizsight.data_utils import get_available_states
        states = get_available_states()
        return jsonify(states)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': user_error(REQUEST_ERROR, exc=e, context='bizsight')[0]}), 500


@bizsight_bp.route('/api/planning-regions', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def get_planning_regions():
    """Get Connecticut planning regions (CRA data uses them from 2024 on)."""
    planning_regions = [
        {'code': '09110', 'name': 'Capitol Planning Region', 'geoid5': '09110'},
        {'code': '09120', 'name': 'Greater Bridgeport Planning Region', 'geoid5': '09120'},
        {'code': '09130', 'name': 'Lower Connecticut River Valley Planning Region', 'geoid5': '09130'},
        {'code': '09140', 'name': 'Naugatuck Valley Planning Region', 'geoid5': '09140'},
        {'code': '09150', 'name': 'Northeastern Connecticut Planning Region', 'geoid5': '09150'},
        {'code': '09160', 'name': 'Northwest Hills Planning Region', 'geoid5': '09160'},
        {'code': '09170', 'name': 'South Central Connecticut Planning Region', 'geoid5': '09170'},
        {'code': '09180', 'name': 'Southeastern Connecticut Planning Region', 'geoid5': '09180'},
        {'code': '09190', 'name': 'Western Connecticut Planning Region', 'geoid5': '09190'},
    ]
    return jsonify(planning_regions)


@bizsight_bp.route('/api/counties-by-state/<state_code>', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def get_counties_by_state(state_code):
    """Get counties for a specific state.

    Uses the shared BigQuery client directly (like LendSight and the working app.py).
    This fixes the issue where counties were returning empty results.
    """
    try:
        from urllib.parse import unquote
        from justdata.shared.utils.bigquery_client import get_bigquery_client

        # URL decode the state code
        state_code = unquote(str(state_code)).strip()
        print(f"[DEBUG] bizsight/api/counties-by-state called with state_code: '{state_code}'")

        # Use justdata-ncrc for shared tables (cbsa_to_county is always in justdata-ncrc)
        client = get_bigquery_client(project_id='justdata-ncrc', app_name='bizsight')

        # Check if state_code is a numeric FIPS code (2 digits) or a state name
        is_numeric_code = state_code.isdigit() and len(state_code) <= 2

        if is_numeric_code:
            # Use geoid5 to match by state FIPS code (first 2 digits of geoid5)
            # GEOID5 format: SSCCC where SS = state FIPS (2 digits), CCC = county FIPS (3 digits)
            state_code_padded = state_code.zfill(2)
            print(f"[DEBUG] Using state FIPS code: {state_code_padded}")
            query = f"""
            SELECT DISTINCT
                county_state,
                geoid5,
                SUBSTR(LPAD(CAST(geoid5 AS STRING), 5, '0'), 1, 2) as state_fips,
                SUBSTR(LPAD(CAST(geoid5 AS STRING), 5, '0'), 3, 3) as county_fips
            FROM `justdata-ncrc.shared.cbsa_to_county`
            WHERE geoid5 IS NOT NULL
                AND SUBSTR(LPAD(CAST(geoid5 AS STRING), 5, '0'), 1, 2) = '{state_code_padded}'
                AND county_state IS NOT NULL
                AND TRIM(county_state) != ''
            ORDER BY county_state
            """
        else:
            # Use state name to match (extract from county_state)
            print(f"[DEBUG] Using state name: {state_code}")
            escaped_state_code = escape_sql_string(state_code)
            query = f"""
            SELECT DISTINCT
                county_state,
                geoid5,
                SUBSTR(LPAD(CAST(geoid5 AS STRING), 5, '0'), 1, 2) as state_fips,
                SUBSTR(LPAD(CAST(geoid5 AS STRING), 5, '0'), 3, 3) as county_fips
            FROM `justdata-ncrc.shared.cbsa_to_county`
            WHERE LOWER(TRIM(ARRAY_REVERSE(SPLIT(county_state, ','))[SAFE_OFFSET(0)])) = LOWER('{escaped_state_code}')
                AND county_state IS NOT NULL
                AND TRIM(county_state) != ''
            ORDER BY county_state
            """

        query_job = client.query(query)
        results = list(query_job.result())

        # Return counties with proper structure
        counties = []
        seen_geoids = set()  # Track unique GEOIDs to avoid duplicates

        for row in results:
            # Ensure geoid5 is properly formatted as 5-digit string
            geoid5 = str(row.geoid5).zfill(5) if row.geoid5 else None

            # Skip if we've already seen this GEOID
            if geoid5 and geoid5 in seen_geoids:
                continue

            if geoid5:
                seen_geoids.add(geoid5)

            # Extract state and county FIPS from GEOID5
            state_fips = row.state_fips if hasattr(row, 'state_fips') else (geoid5[:2] if geoid5 and len(geoid5) >= 2 else None)
            county_fips = row.county_fips if hasattr(row, 'county_fips') else (geoid5[2:] if geoid5 and len(geoid5) >= 5 else None)

            # Parse county_name and state_name from county_state
            county_name = ''
            state_name = ''
            if row.county_state and ',' in row.county_state:
                parts = row.county_state.rsplit(',', 1)
                county_name = parts[0].strip()
                state_name = parts[1].strip() if len(parts) > 1 else ''

            counties.append({
                'geoid5': geoid5,
                'name': row.county_state,
                'county_name': repair_place_name(county_name),  # label only; 'name' stays as stored
                'state_name': state_name,
                'state_fips': state_fips,
                'county_fips': county_fips
            })

        print(f"[DEBUG] bizsight/api/counties-by-state: Found {len(counties)} counties for state_code: {state_code}")
        if counties:
            print(f"[DEBUG] Sample counties: {counties[:3]}")
        else:
            print(f"[WARNING] No counties found for state_code: {state_code}")

        # Connecticut: label old counties and planning regions by type.
        from justdata.shared.utils.ct_geography import relabel_picker_counties
        return jsonify(relabel_picker_counties(counties))
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': user_error(REQUEST_ERROR, exc=e, context='bizsight counties-by-state')[0]}), 500


@bizsight_bp.route('/api/county-boundaries', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def get_county_boundaries():
    """Get county boundaries for mapping."""
    try:
        from justdata.apps.bizsight.utils.tract_boundaries import get_county_boundaries
        geoid5 = request.args.get('geoid5')
        if not geoid5:
            return jsonify({'error': 'geoid5 parameter required'}), 400
        boundaries = get_county_boundaries(geoid5)
        return jsonify(boundaries)
    except Exception as e:
        return jsonify({'error': user_error(REQUEST_ERROR, exc=e, context='bizsight')[0]}), 500


@bizsight_bp.route('/api/state-boundaries', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def get_state_boundaries():
    """Get state boundaries for mapping."""
    try:
        from justdata.apps.bizsight.utils.tract_boundaries import get_state_boundaries
        state_code = request.args.get('state_code')
        if not state_code:
            return jsonify({'error': 'state_code parameter required'}), 400
        boundaries = get_state_boundaries(state_code)
        return jsonify(boundaries)
    except Exception as e:
        return jsonify({'error': user_error(REQUEST_ERROR, exc=e, context='bizsight')[0]}), 500


@bizsight_bp.route('/api/tract-boundaries/<geoid5>', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def get_tract_boundaries_endpoint(geoid5):
    """Get census tract boundaries for a county."""
    try:
        from justdata.apps.bizsight.utils.tract_boundaries import get_tract_boundaries
        boundaries = get_tract_boundaries(geoid5)
        if boundaries is None:
            return jsonify({'success': False, 'error': 'No tract boundaries found', 'geojson': None}), 404
        return jsonify({'success': True, 'geojson': boundaries})
    except Exception as e:
        return jsonify({'success': False, 'error': user_error(REQUEST_ERROR, exc=e, context='bizsight tract boundaries')[0], 'geojson': None}), 500


@bizsight_bp.route('/report', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def report():
    """Shareable report URL: the BizSight page with this job's results."""
    job_id = request.args.get('job_id')
    if not job_id or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', job_id):
        # A report renders only from the id in its URL, never from the
        # session, which a second account on this browser would inherit
        # (BZ-022). Without one, open the form.
        return redirect(url_for('bizsight.index'))
    return _page(job_id=job_id)


@bizsight_bp.route('/report-data', methods=['GET'])
@login_required
@require_access('bizsight', 'limited')
def report_data():
    """Return the analysis report data for web display."""
    try:
        # The job id comes from the URL only, never the session (BZ-022)
        job_id = request.args.get('job_id')

        if not job_id:
            return jsonify({
                'success': False,
                'error': 'No analysis session found. Please run an analysis first.'
            }), 400

        # Retrieve from BigQuery cache, with in-memory fallback
        analysis_result = get_analysis_result_by_job_id(job_id)
        # A run whose narratives lost their writer gets them written again here (up to 3 restarts).
        restart_if_orphaned('bizsight', job_id, analysis_result)
        if not analysis_result and job_id in _result_fallback:
            # Not popped: the page may reload it, and /download reads the
            # same fallback. Its report_data holds the raw DataFrames for
            # the workbook; the page never reads them, so they stay out of
            # the response.
            analysis_result = {k: v for k, v in _result_fallback[job_id].items() if k != 'report_data'}
            print(f"[INFO] Using in-memory fallback for job_id={job_id}")
        if not analysis_result:
            # Check progress to see if analysis is still running
            progress = get_progress(job_id)
            if not progress.get('done', False):
                response = jsonify({
                    'success': False,
                    'error': 'Analysis still in progress',
                    'progress': progress
                })
                response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
                return response, 202  # 202 Accepted - still processing

            response = jsonify({
                'success': False,
                'error': 'No analysis data found. The analysis may have expired or failed.',
                'progress': progress
            })
            response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
            return response, 404

        # BizSight result structure is already flattened by get_analysis_result_by_job_id
        # Extract the relevant data fields
        import pandas as pd
        import numpy as np
        import math

        def clean_for_json(obj):
            """Recursively clean data structure for JSON serialization."""
            # DataFrames first: pd.isna() on a DataFrame raises "truth value
            # is ambiguous", which made /report-data return 500 for results
            # served from the in-memory fallback (a failed cache write).
            if isinstance(obj, pd.DataFrame):
                return clean_for_json(obj.to_dict('records'))
            if isinstance(obj, pd.Series):
                return clean_for_json(obj.tolist())
            if isinstance(obj, np.ndarray):
                return clean_for_json(obj.tolist())
            if isinstance(obj, dict):
                return {k: clean_for_json(v) for k, v in obj.items()}
            elif isinstance(obj, list):
                return [clean_for_json(item) for item in obj]
            elif isinstance(obj, (np.integer, np.int64)):
                return int(obj)
            elif isinstance(obj, (np.floating, np.float64)):
                if math.isnan(obj) or math.isinf(obj):
                    return None
                return float(obj)
            elif isinstance(obj, float):
                if math.isnan(obj) or math.isinf(obj):
                    return None
                return obj
            elif pd.isna(obj):
                return None
            elif hasattr(obj, 'to_dict'):
                # Handle pandas DataFrames
                return obj.replace({np.nan: None}).to_dict('records')
            else:
                return obj

        # Clean all data for JSON serialization
        cleaned_result = clean_for_json(analysis_result)

        # Ensure success flag is present
        cleaned_result['success'] = True
        # Stage timings of the run that produced this result (spec 04 A5)
        stored_meta = cleaned_result.get('metadata') or {}
        cleaned_result['perf'] = stored_meta.get('perf')
        cleaned_result['ref'] = stored_meta.get('perf_ref')

        # Return with cache-control headers to prevent browser caching
        response = jsonify(cleaned_result)
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        return response

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': user_error(REQUEST_ERROR, exc=e, context='bizsight /report-data')[0]
        }), 500


def _export_metadata(result, job_id):
    """Metadata for the Excel and PDF builders, read from the stored result
    only, never the session (empty for a shared report URL, and another
    account's on a shared browser, BZ-022)."""
    stored = result.get('metadata') or {}
    counties = stored.get('counties') or []
    county_data = counties[0] if counties else {}
    return {
        'county_data': county_data,
        'county_name': place_label(stored.get('county_name') or (county_data.get('name') if isinstance(county_data, dict) else None)) or None,
        'state_name': stored.get('state_name', ''),
        'years': stored.get('years') or list(BizSightConfig.SB_YEARS),
        'comparison_metro': stored.get('comparison_metro'),
        'comparison_trend': stored.get('comparison_trend'),
        'lmi_definition': stored.get('lmi_definition'),
        # The analysis time, so the files show when the report ran (not the
        # download time) and a stored file is the same for every download.
        'generated_at': stored.get('generated_at'),
        'job_id': job_id,
    }


@bizsight_bp.route('/download', methods=['GET'])
@login_required
@require_access('bizsight', 'full')
def download():
    """Download analysis results."""
    try:
        # The job id comes from the URL only, never the session (BZ-022)
        job_id = request.args.get('job_id')
        format_type = request.args.get('format', 'excel').lower()  # excel, pdf, powerpoint (pptx), zip

        if not job_id:
            return jsonify({'error': 'No analysis session found. Please run an analysis first.'}), 400
        
        # The role's export_formats decide, on the server (export_gate).
        refusal = export_refusal(get_user_permissions(), format_type)
        if refusal:
            return jsonify({'error': refusal}), 403

        # The stored result is the source of truth: the progress record lives in
        # one instance's memory, so a cached report opened later or served by
        # another instance has none.
        result = get_analysis_result_by_job_id(job_id) or _result_fallback.get(job_id)
        if not result:
            return jsonify({'error': 'No analysis data found. The analysis may have expired or failed.'}), 404
        metadata = _export_metadata(result, job_id)
        county_name = metadata.get('county_name') or 'County'
        timestamp = download_stamp()
        from justdata.shared.reporting.export_names import export_filename

        def name(ext):
            # One file-name pattern for every Sight app and format (Jay, 2026-12-10).
            return export_filename('bizsight', county_name, ext, stamp=timestamp)

        if format_type in ('powerpoint', 'pptx'):
            # Charts and code-written notes from the stored tables only (no AI
            # text), so it does not wait for the narratives (Jay, 2026-12-10).
            from justdata.apps.bizsight.pptx_slides import deck_spec
            from justdata.shared.reporting.pptx import pptx_download
            return pptx_download('bizsight', job_id, {**result, 'metadata': {**(result.get('metadata') or {}), **metadata}}, deck_spec,
                                 name('pptx'))

        waiting = narratives_pending_refusal(result)
        if waiting:
            return waiting

        # PDF and Excel are built once per job and report revision, then served
        # from the shared export store (export_store.py).
        from justdata.shared.reporting import export_store
        store = export_store.complete(result)

        def build_workbook():
            from justdata.apps.bizsight.excel_export import save_bizsight_excel_report
            import tempfile
            tmp_fd, tmp_path = tempfile.mkstemp(suffix='.xlsx')
            os.close(tmp_fd)
            try:
                save_bizsight_excel_report(result, tmp_path, metadata=metadata)
                with open(tmp_path, 'rb') as f:
                    return f.read()
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        def build_pdf():
            from justdata.apps.bizsight.pdf_report import generate_bizsight_pdf
            return generate_bizsight_pdf(result, metadata).getvalue()

        if format_type in ('excel', 'xlsx'):
            # "Download Excel": the workbook alone.
            return export_store.send('bizsight', job_id, 'excel', build_workbook,
                                     name('xlsx'), store=store)
        elif format_type == 'zip':
            import zipfile
            xlsx_bytes = export_store.get_or_build('bizsight', job_id, 'excel', build_workbook, store)
            pdf_bytes = export_store.get_or_build('bizsight', job_id, 'pdf', build_pdf, store)
            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(name('xlsx'), xlsx_bytes)
                zf.writestr(name('pdf'), pdf_bytes)
            zip_buffer.seek(0)
            return send_file(zip_buffer, as_attachment=True,
                             download_name=name('zip'),
                             mimetype='application/zip')
        elif format_type == 'pdf':
            return export_store.send('bizsight', job_id, 'pdf', build_pdf, name('pdf'), store=store)
        else:
            return jsonify({'error': 'Invalid format. Valid formats are: excel, pdf, powerpoint, zip.'}), 400
            
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': user_error(REQUEST_ERROR, exc=e, context='bizsight')[0]}), 500


@bizsight_bp.route('/health')
def health():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'app': 'bizsight',
        'version': BizSightConfig.APP_VERSION
    })

