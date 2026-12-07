"""
DataExplorer Blueprint for main JustData app.
Converts the standalone DataExplorer app into a blueprint.
"""

from flask import Blueprint, render_template, request, jsonify, send_from_directory, Response
from jinja2 import ChoiceLoader, FileSystemLoader
import os
import json
import logging
import time
from pathlib import Path

from justdata.main.auth import require_access, get_user_permissions, get_user_type, login_required
from justdata.shared.utils.query_context import set_query_context
from justdata.shared.utils.unified_env import ensure_unified_env_loaded, get_unified_config
from .config import TEMPLATES_DIR, STATIC_DIR
from .version import __version__
from .data_utils import validate_years, validate_geoids, lookup_lender
from .cache_utils import clear_cache
from .area_analysis_processor import (
    process_hmda_area_analysis, process_sb_area_analysis, process_branch_area_analysis
)
from .lender_analysis_processor import process_lender_analysis

# Get repo root for shared static files
REPO_ROOT = Path(__file__).parent.parent.parent.absolute()
SHARED_TEMPLATES_DIR = REPO_ROOT / 'shared' / 'web' / 'templates'

# Configure logging
logger = logging.getLogger(__name__)

# Create blueprint
dataexplorer_bp = Blueprint(
    'dataexplorer',
    __name__,
    template_folder=str(TEMPLATES_DIR),
    static_folder=str(STATIC_DIR),
    static_url_path='/static'
)


@dataexplorer_bp.record_once
def configure_template_loader(state):
    """Configure Jinja2 to search blueprint templates first.

    IMPORTANT: Blueprint templates must come FIRST in the ChoiceLoader so that
    app-specific templates are found before shared templates.

    NOTE: We do NOT add shared_loader here because the main app already includes
    shared templates. Adding it again would cause shared templates to be searched
    BEFORE other blueprint templates, leading to wrong template being rendered.
    """
    app = state.app
    blueprint_loader = FileSystemLoader(str(TEMPLATES_DIR))
    app.jinja_loader = ChoiceLoader([
        blueprint_loader,  # Blueprint templates first (highest priority)
        app.jinja_loader   # Main app loader (already includes shared templates)
    ])


def report_panel_context():
    """Context for report_panel.html, the one-page report setup on app_page.html."""
    from justdata.shared.web.app_page import app_page_context
    from justdata.shared.core.hmda_years import default_hmda_years, LATEST_HMDA_YEAR
    years = default_hmda_years()
    ctx = app_page_context(
        'dataexplorer',
        form_id='dePanelForm',
        data_vintage=f'HMDA {years[0]} to {years[-1]}',
        sources=[
            {'name': 'HMDA', 'vintage': f'{years[0]} to {years[-1]} (CFPB)',
             'url': 'https://www.consumerfinance.gov/data-research/hmda/'},
            {'name': 'FDIC', 'vintage': 'Summary of Deposits and BankFind, for the Lender Report background'},
            {'name': 'Census', 'vintage': 'American Community Survey, for the Area Report'},
        ],
        idle_message='Choose a report type and a lender or metro, then run the report. The report opens on its own page.',
    )
    ctx.update(analysis_years=years, latest_hmda_year=LATEST_HMDA_YEAR, version=__version__)
    return ctx


@dataexplorer_bp.route('/')
@login_required
@require_access('dataexplorer', 'full')
def index():
    """Main DataExplorer page: the one-page report setup (report_panel.html)."""
    return render_template('report_panel.html', **report_panel_context())


@dataexplorer_bp.route('/wizard-legacy')
@login_required
@require_access('dataexplorer', 'full')
def wizard_legacy():
    """The former card wizard, kept until its removal is approved."""
    breadcrumb_items = [{'name': 'DataExplorer', 'url': '/dataexplorer'}]
    return render_template('wizard.html', version=__version__, app_name='DataExplorer', breadcrumb_items=breadcrumb_items)


@dataexplorer_bp.route('/dashboard')
@require_access('dataexplorer', 'full')
def dashboard():
    """Dashboard page."""
    breadcrumb_items = [
        {'name': 'DataExplorer', 'url': '/dataexplorer'},
        {'name': 'Dashboard', 'url': '/dataexplorer/dashboard'}
    ]
    return render_template('dashboard.html', version=__version__, app_name='DataExplorer', breadcrumb_items=breadcrumb_items)


@dataexplorer_bp.route('/wizard')
@require_access('dataexplorer', 'full')
def wizard():
    """Wizard page for guided analysis."""
    breadcrumb_items = [{'name': 'DataExplorer', 'url': '/dataexplorer'}]
    return render_template('wizard.html', version=__version__, app_name='DataExplorer', breadcrumb_items=breadcrumb_items)


@dataexplorer_bp.route('/api/lender-markets', methods=['GET'])
@require_access('dataexplorer', 'full')
def api_lender_markets():
    """The lender's metros in the latest HMDA year, ranked by loans (report panel)."""
    from .panel_data import lender_markets
    lei = (request.args.get('lei') or '').strip().upper()
    try:
        return jsonify({'success': True, **lender_markets(lei)})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error getting lender markets for {lei}: {e}", exc_info=True)
        return jsonify({'success': False, 'error': "The lender's metros could not be loaded."}), 500


@dataexplorer_bp.route('/api/lender-markets/<code>/counties', methods=['GET'])
@require_access('dataexplorer', 'full')
def api_lender_market_counties(code):
    """Every county in one metro with the lender's loans in each (report panel)."""
    from .panel_data import lender_market_counties
    lei = (request.args.get('lei') or '').strip().upper()
    try:
        return jsonify({'success': True, **lender_market_counties(lei, code)})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error getting counties for {code}, lender {lei}: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'The counties could not be loaded.'}), 500


@dataexplorer_bp.route('/api/states', methods=['GET'])
@require_access('dataexplorer', 'full')
def api_states():
    """Get list of states."""
    from .data_utils import get_states
    try:
        states = get_states()
        return jsonify({'success': True, 'states': states})
    except Exception as e:
        logger.error(f"Error getting states: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/metros', methods=['GET'])
@require_access('dataexplorer', 'full')
def api_metros():
    """Get list of metro areas."""
    from .data_utils import get_metros
    try:
        metros = get_metros()
        return jsonify({'success': True, 'metros': metros})
    except Exception as e:
        logger.error(f"Error getting metros: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/get-counties', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_get_counties():
    """Get counties for a state or metro."""
    from .data_utils import get_counties_for_state, get_counties_for_metro
    try:
        data = request.get_json()
        selection_type = data.get('type', 'state')

        if selection_type == 'state':
            state_fips = data.get('state_fips')
            counties = get_counties_for_state(state_fips)
        else:
            cbsa_code = data.get('cbsa_code')
            counties = get_counties_for_metro(cbsa_code)

        return jsonify({'success': True, 'counties': counties})
    except Exception as e:
        logger.error(f"Error getting counties: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/metros/<cbsa_code>/counties', methods=['GET'])
@require_access('dataexplorer', 'full')
def api_metros_counties(cbsa_code):
    """Get counties for a specific metro area (CBSA)."""
    from .data_utils import get_counties_for_metro
    try:
        counties = get_counties_for_metro(cbsa_code)
        return jsonify({'success': True, 'counties': counties})
    except Exception as e:
        logger.error(f"Error getting counties for metro {cbsa_code}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/area/hmda/analysis', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_hmda_analysis():
    """Run HMDA area analysis."""
    try:
        data = request.get_json()
        result = process_hmda_area_analysis(data)
        return jsonify(result)
    except Exception as e:
        logger.error(f"Error in HMDA analysis: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/area/sb/analysis', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_sb_analysis():
    """Run Small Business area analysis."""
    try:
        data = request.get_json()
        result = process_sb_area_analysis(data)
        return jsonify(result)
    except Exception as e:
        logger.error(f"Error in SB analysis: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/area/branches/analysis', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_branch_analysis():
    """Run Branch area analysis."""
    try:
        data = request.get_json()
        result = process_branch_area_analysis(data)
        return jsonify(result)
    except Exception as e:
        logger.error(f"Error in Branch analysis: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/lender/analysis', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_lender_analysis():
    """Run lender analysis."""
    try:
        data = request.get_json()
        result = process_lender_analysis(data)
        return jsonify(result)
    except Exception as e:
        logger.error(f"Error in lender analysis: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/lender/lookup', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_lender_lookup():
    """Lookup lender by name or LEI."""
    try:
        data = request.get_json()
        search_term = data.get('search_term', '')
        results = lookup_lender(search_term)
        return jsonify({'success': True, 'results': results})
    except Exception as e:
        logger.error(f"Error in lender lookup: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/lenders', methods=['GET'])
@require_access('dataexplorer', 'full')
def get_all_lenders():
    """Get all lenders from Lenders18 table."""
    try:
        from .data_utils import load_all_lenders18
        lenders = load_all_lenders18()
        logger.info(f"Returning {len(lenders)} lenders")
        return jsonify({
            'success': True,
            'lenders': lenders
        })
    except Exception as e:
        logger.error(f"Error loading lenders: {e}", exc_info=True)
        return jsonify({'error': f'An error occurred loading lenders: {str(e)}'}), 500


@dataexplorer_bp.route('/api/lender/lookup-by-lei', methods=['POST'])
@require_access('dataexplorer', 'full')
def lookup_lender_by_lei():
    """Look up lender RSSD and SB_RESID by LEI."""
    try:
        data = request.get_json()
        lei = data.get('lei', '').strip()

        if not lei:
            return jsonify({'error': 'LEI is required'}), 400

        from .data_utils import get_lender_details_by_lei
        lender_info = get_lender_details_by_lei(lei)

        if lender_info:
            return jsonify({
                'success': True,
                'rssd': lender_info.get('rssd'),
                'sb_resid': lender_info.get('sb_resid'),
                'name': lender_info.get('name'),
                'type': lender_info.get('type')
            })
        else:
            return jsonify({
                'success': True,
                'rssd': None,
                'sb_resid': None,
                'message': 'Lender not found for this LEI'
            })
    except Exception as e:
        logger.error(f"Error looking up lender by LEI: {e}", exc_info=True)
        return jsonify({'error': f'An error occurred: {str(e)}'}), 500


@dataexplorer_bp.route('/api/lender/gleif-data', methods=['POST'])
@require_access('dataexplorer', 'full')
def get_lender_gleif_data():
    """Get GLEIF data (legal/hq addresses, parent/child relationships) by LEI."""
    try:
        data = request.get_json()
        lei = data.get('lei', '').strip()

        if not lei:
            return jsonify({'error': 'LEI is required'}), 400

        from .data_utils import get_gleif_data_by_lei
        gleif_data = get_gleif_data_by_lei(lei)

        if gleif_data:
            return jsonify({
                'success': True,
                'data': gleif_data
            })
        else:
            return jsonify({
                'success': True,
                'data': None,
                'message': 'No GLEIF data found for this LEI'
            })
    except Exception as e:
        logger.error(f"Error fetching GLEIF data: {e}", exc_info=True)
        return jsonify({'error': f'An error occurred: {str(e)}'}), 500


@dataexplorer_bp.route('/api/lender/verify-gleif', methods=['POST'])
@require_access('dataexplorer', 'full')
def verify_lender_gleif():
    """Verify lender with GLEIF API and return enriched data."""
    try:
        data = request.get_json()
        lei = data.get('lei', '').strip()

        if not lei:
            return jsonify({'error': 'LEI is required'}), 400

        from .data_utils import get_gleif_data_by_lei, verify_lender_with_external_sources

        # Get GLEIF data from our table
        gleif_data = get_gleif_data_by_lei(lei)

        # Also try external verification
        name = data.get('name', '')
        city = data.get('city', '')
        state = data.get('state', '')

        verification = None
        if name:
            try:
                verification = verify_lender_with_external_sources(lei, name, city, state)
            except Exception as e:
                logger.warning(f"External verification failed: {e}")

        return jsonify({
            'success': True,
            'gleif_data': gleif_data,
            'verification': verification
        })
    except Exception as e:
        logger.error(f"Error verifying GLEIF: {e}", exc_info=True)
        return jsonify({'error': f'An error occurred: {str(e)}'}), 500


@dataexplorer_bp.route('/api/lender/assets', methods=['POST'])
@require_access('dataexplorer', 'full')
def get_lender_assets():
    """Get lender assets from CFPB HMDA API by LEI."""
    try:
        data = request.get_json()
        lei = data.get('lei', '').strip()

        if not lei:
            return jsonify({'error': 'LEI is required'}), 400

        # Try to get assets from CFPB API
        assets = None
        try:
            from justdata.apps.dataexplorer.utils.cfpb_client import CFPBClient
            cfpb_client = CFPBClient()

            if cfpb_client._is_enabled():
                # Get institution by LEI to get detailed info including assets
                institution = cfpb_client.get_institution_by_lei(lei)

                if institution:
                    # Extract assets from various possible field names
                    assets = (institution.get('assets') or
                             institution.get('total_assets') or
                             institution.get('asset_size') or
                             institution.get('assetSize') or
                             institution.get('totalAssets'))

                    # Ensure assets is a number if it exists
                    # Note: CFPB API returns -1 for non-banks/credit unions
                    if assets is not None:
                        try:
                            if isinstance(assets, str):
                                # Remove commas and dollar signs
                                assets_clean = assets.replace(',', '').replace('$', '').strip()
                                assets = float(assets_clean) if assets_clean else None
                            else:
                                assets = float(assets) if assets else None

                            # If assets is -1, it means not applicable for this institution type
                            if assets == -1:
                                logger.debug(f"Assets is -1 for LEI {lei} (not applicable for institution type)")
                        except (ValueError, TypeError):
                            assets = None
        except Exception as e:
            logger.debug(f"Could not get assets from CFPB API: {e}", exc_info=True)

        return jsonify({
            'success': True,
            'assets': assets
        })

    except Exception as e:
        logger.error(f"Error getting lender assets: {e}", exc_info=True)
        return jsonify({'error': f'An error occurred: {str(e)}'}), 500


@dataexplorer_bp.route('/api/clear-cache', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_clear_cache():
    """Clear analysis cache."""
    try:
        clear_cache()
        return jsonify({'success': True, 'message': 'Cache cleared'})
    except Exception as e:
        logger.error(f"Error clearing cache: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/api/generate-area-report', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_generate_area_report():
    """Generate area analysis report from wizard data."""
    import uuid
    import threading
    from justdata.shared.utils.progress_tracker import create_progress_tracker, store_analysis_result
    from justdata.apps.dataexplorer.core import run_area_analysis

    try:
        data = request.get_json()

        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400

        # Validate required fields
        geography = data.get('geography', {})
        counties = geography.get('counties', [])
        if not counties:
            return jsonify({'success': False, 'error': 'At least one county is required'}), 400

        # Who asked, read now: the worker thread has no request (Analytics > DataExplorer).
        from justdata.backend.reports import identify_caller
        from .usage import log_report
        caller, started_at = identify_caller(), time.time()

        # Create job ID
        job_id = str(uuid.uuid4())
        try:
            progress_tracker = create_progress_tracker(job_id)
            progress_tracker.update_progress('initializing', 0, 'Initializing area analysis...')
        except Exception as e:
            logger.error(f"Error creating progress tracker: {e}", exc_info=True)
            return jsonify({
                'success': False,
                'error': f'Failed to create progress tracker: {str(e)}',
                'error_type': type(e).__name__
            }), 500

        def run_job():
            # Label this run's BigQuery jobs with the app and job id so the run's cost is
            # metered and logged with its usage row (Analytics > DataExplorer).
            set_query_context(app='dataexplorer', job_id=job_id)
            try:
                result = run_area_analysis(
                    wizard_data=data,
                    job_id=job_id,
                    progress_tracker=progress_tracker
                )

                if result.get('success'):
                    store_analysis_result(job_id, result)
                    logger.info(f"Area analysis completed successfully for job {job_id}")
                    log_report('area', data, caller, job_id, started_at)
                else:
                    logger.error(f"Area analysis failed for job {job_id}: {result.get('error')}")
                    log_report('area', data, caller, job_id, started_at, error=str(result.get('error') or 'Failed'))
                    if progress_tracker:
                        progress_tracker.complete(success=False, error=result.get('error', 'Unknown error'))

            except Exception as e:
                logger.error(f"Error in area analysis job {job_id}: {e}", exc_info=True)
                log_report('area', data, caller, job_id, started_at, error=str(e))
                if progress_tracker:
                    progress_tracker.complete(success=False, error=str(e))

        threading.Thread(target=run_job, daemon=True).start()
        return jsonify({'success': True, 'report_id': job_id})

    except Exception as e:
        logger.error(f"Error in generate area report: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e),
            'error_type': type(e).__name__
        }), 500


@dataexplorer_bp.route('/api/generate-lender-report', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_generate_lender_report():
    """Generate lender analysis report from wizard data."""
    import uuid
    import threading
    from justdata.shared.utils.progress_tracker import create_progress_tracker, store_analysis_result
    from justdata.apps.dataexplorer.lender_analysis import run_lender_analysis, check_lender_has_data

    try:
        data = request.get_json()

        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400

        # Validate required fields
        lender = data.get('lender', {})
        if not lender.get('lei'):
            return jsonify({'success': False, 'error': 'Lender LEI is required'}), 400

        # Who asked, read now: the worker thread has no request (Analytics > DataExplorer).
        from justdata.backend.reports import identify_caller
        from .usage import NO_DATA, log_report
        caller, started_at = identify_caller(), time.time()

        # EARLY DATA CHECK: Before starting async job, verify lender has data
        # This provides a better UX than showing progress then an error
        try:
            data_check = check_lender_has_data(data)
            logger.info(f"Lender data check result: {data_check}")

            # If we definitively know there's no data, return early with no_data response
            if data_check.get('has_data') is False and data_check.get('error') is None:
                logger.info(f"No HMDA data found for {data_check.get('lender_name')} - returning no_data response")
                log_report('lender', data, caller, str(uuid.uuid4()), started_at, error=NO_DATA)
                return jsonify({
                    'success': True,
                    'no_data': True,
                    'lender_name': data_check.get('lender_name', 'Unknown'),
                    'county_count': data_check.get('county_count', 0),
                    'year_range': data_check.get('year_range', ''),
                    'message': f"No lending activity found for {data_check.get('lender_name', 'the selected lender')} in the selected geography."
                })
        except Exception as e:
            # If the early check fails, log it but proceed with normal flow
            # The detailed analysis might still work or provide a better error
            logger.warning(f"Early data check failed, proceeding with normal flow: {e}")

        # Create job ID
        job_id = str(uuid.uuid4())
        try:
            progress_tracker = create_progress_tracker(job_id)
            progress_tracker.update_progress('initializing', 0, 'Initializing lender analysis...')
        except Exception as e:
            logger.error(f"Error creating progress tracker: {e}", exc_info=True)
            return jsonify({
                'success': False,
                'error': f'Failed to create progress tracker: {str(e)}',
                'error_type': type(e).__name__
            }), 500

        def run_job():
            # Label this run's BigQuery jobs with the app and job id so the run's cost is
            # metered and logged with its usage row (Analytics > DataExplorer).
            set_query_context(app='dataexplorer', job_id=job_id)
            try:
                result = run_lender_analysis(
                    wizard_data=data,
                    job_id=job_id,
                    progress_tracker=progress_tracker
                )

                if result.get('success'):
                    logger.info(f"Lender analysis completed successfully for job {job_id}")
                    log_report('lender', data, caller, job_id, started_at)
                else:
                    logger.error(f"Lender analysis failed for job {job_id}: {result.get('error')}")
                    log_report('lender', data, caller, job_id, started_at, error=str(result.get('error') or 'Failed'))

            except Exception as e:
                logger.error(f"Error in lender analysis job {job_id}: {e}", exc_info=True)
                log_report('lender', data, caller, job_id, started_at, error=str(e))
                if progress_tracker:
                    progress_tracker.complete(success=False, error=str(e))

        threading.Thread(target=run_job, daemon=True).start()
        return jsonify({'success': True, 'report_id': job_id})

    except Exception as e:
        logger.error(f"Error in generate lender report: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e),
            'error_type': type(e).__name__
        }), 500


@dataexplorer_bp.route('/progress/<job_id>', methods=['GET'])
@login_required
@require_access('dataexplorer', 'full')
def progress_handler(job_id):
    """Progress tracking endpoint using Server-Sent Events."""
    from justdata.shared.utils.progress_tracker import get_progress
    import time
    import sys

    def event_stream():
        last_percent = -1
        last_step = ""
        keepalive_counter = 0
        max_keepalive = 4
        max_iterations = 3600
        iteration_count = 0
        consecutive_errors = 0
        max_consecutive_errors = 10

        try:
            # Send initial progress data
            try:
                initial_progress = get_progress(job_id)
                if not initial_progress:
                    initial_progress = {'percent': 0, 'step': 'Processing...', 'done': False, 'error': None}

                percent = initial_progress.get("percent", 0)
                step = initial_progress.get("step", "Processing...")
                done = initial_progress.get("done", False)
                error = initial_progress.get("error", None)

                try:
                    step_escaped = step.replace('"', '\\"').replace('\n', '\\n').replace('\r', '')
                except:
                    step_escaped = "Processing..."

                initial_message = f"data: {{\"percent\": {percent}, \"step\": \"{step_escaped}\", \"done\": {str(done).lower()}, \"error\": {json.dumps(error) if error else 'null'}}}\n\n"
                yield initial_message
                sys.stdout.flush()

                last_percent = percent
                last_step = step
            except Exception as e:
                logger.error(f"Error sending initial progress: {e}")
                yield f"data: {{\"percent\": 0, \"step\": \"Processing...\", \"done\": false, \"error\": null}}\n\n"
                sys.stdout.flush()

            while iteration_count < max_iterations:
                try:
                    iteration_count += 1

                    try:
                        progress = get_progress(job_id)
                        if not progress:
                            progress = {'percent': max(0, last_percent), 'step': 'Processing...', 'done': False, 'error': None}
                        consecutive_errors = 0
                    except Exception as e:
                        consecutive_errors += 1
                        progress = {'percent': max(0, last_percent), 'step': 'Processing...', 'done': False, 'error': None}
                        if consecutive_errors >= max_consecutive_errors:
                            yield f"data: {{\"percent\": {max(0, last_percent)}, \"step\": \"Connection issue - please refresh\", \"done\": false, \"error\": null}}\n\n"
                            break

                    percent = progress.get("percent", 0)
                    step = progress.get("step", "Processing...")
                    done = progress.get("done", False)
                    error = progress.get("error", None)

                    if percent != last_percent or step != last_step or done:
                        try:
                            step_escaped = step.replace('"', '\\"').replace('\n', '\\n').replace('\r', '')
                        except:
                            step_escaped = "Processing..."

                        message = f"data: {{\"percent\": {percent}, \"step\": \"{step_escaped}\", \"done\": {str(done).lower()}, \"error\": {json.dumps(error) if error else 'null'}}}\n\n"
                        yield message
                        sys.stdout.flush()

                        last_percent = percent
                        last_step = step

                        if done:
                            break
                    else:
                        keepalive_counter += 1
                        if keepalive_counter >= max_keepalive:
                            yield ": keepalive\n\n"
                            sys.stdout.flush()
                            keepalive_counter = 0

                    time.sleep(0.5)

                except GeneratorExit:
                    break
                except Exception as e:
                    logger.error(f"Error in progress stream: {e}")
                    time.sleep(1)

        except GeneratorExit:
            pass

    return Response(
        event_stream(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'
        }
    )


# Area Report: the all-lender Section 3 tables (every lender in the area, for
# the Excel download) can run to megabytes, so report pages and report-data
# responses leave them out; the Excel button fetches them from the route below.
ALL_LENDERS_KEY = 'section3_all_lenders'


def _page_report_data(result):
    report_data = (result or {}).get('report_data', {}) or {}
    if ALL_LENDERS_KEY in report_data:
        report_data = {k: v for k, v in report_data.items() if k != ALL_LENDERS_KEY}
    return report_data


@dataexplorer_bp.route('/api/report/<job_id>/all-lenders', methods=['GET'])
@require_access('dataexplorer', 'full')
def report_all_lenders(job_id):
    """Section 3 tables for every lender in the area, by loan purpose (Excel download)."""
    from justdata.shared.utils.progress_tracker import get_analysis_result
    result = get_analysis_result(job_id)
    if not result:
        return jsonify({'success': False, 'error': 'Report not found. Run it again to download every lender.'}), 404
    tables = ((result.get('report_data') or {}).get(ALL_LENDERS_KEY)) or {}
    return jsonify({'success': True, 'by_purpose': tables})


@dataexplorer_bp.route('/report/<job_id>', methods=['GET'])
@require_access('dataexplorer', 'full')
def show_report(job_id):
    """Display the analysis report (area or lender)."""
    from justdata.shared.utils.progress_tracker import get_analysis_result, get_progress

    try:
        result = get_analysis_result(job_id)

        if not result:
            progress = get_progress(job_id)
            if progress and not progress.get('done', False):
                return render_template('area_report_progress.html',
                                     job_id=job_id,
                                     version=__version__)

            return f"""
            <html><body style="font-family: Arial; padding: 40px; text-align: center;">
                <h2>Report Not Found</h2>
                <p>Report not found. The analysis may still be running or may have expired.</p>
                <p>Job ID: {job_id}</p>
                <a href="/">Return to Home</a>
            </body></html>
            """, 404

        if not result.get('success'):
            return render_template('error_template.html',
                                 error=result.get('error', 'Unknown error'),
                                 job_id=job_id), 500

        metadata = result.get('metadata', {})
        report_data = _page_report_data(result)

        if metadata.get('lender'):
            # Lender Report on the shared JustData framework (lender_report.html).
            from justdata.shared.web.app_page import find_app
            group_label, app_entry = find_app('dataexplorer')
            years = report_data.get('years') or metadata.get('years') or []
            vintage = f"HMDA {min(years)} to {max(years)}" if years else None
            return render_template('lender_report.html',
                                 report_data=report_data,
                                 metadata=metadata,
                                 job_id=job_id,
                                 app=app_entry,
                                 group_label=group_label,
                                 data_vintage=vintage,
                                 help_url=None,
                                 version=__version__,
                                 app_name='DataExplorer')
        elif request.args.get('legacy') != '1':
            # Area Report on the shared JustData framework (area_report.html).
            # ?legacy=1 still serves the former page for comparison until it is retired.
            from justdata.shared.web.app_page import find_app
            group_label, app_entry = find_app('dataexplorer')
            years = (report_data.get('section2') or {}).get('years') or metadata.get('years') or []
            vintage = f"HMDA {min(years)} to {max(years)}" if years else None
            return render_template('area_report.html',
                                 report_data=report_data,
                                 metadata=metadata,
                                 historical_census_data=result.get('historical_census_data', {}),
                                 job_id=job_id,
                                 app=app_entry,
                                 group_label=group_label,
                                 data_vintage=vintage,
                                 help_url=None,
                                 version=__version__,
                                 app_name='DataExplorer')
        else:
            breadcrumb_items = [
                {'name': 'DataExplorer', 'url': '/dataexplorer'},
                {'name': 'Area Analysis', 'url': f'/dataexplorer/report/{job_id}'}
            ]
            historical_census_data = result.get('historical_census_data', {})
            return render_template('area_report_template.html',
                                 report_data=report_data,
                                 metadata=metadata,
                                 census_data=result.get('census_data', {}),
                                 historical_census_data=historical_census_data,
                                 version=__version__,
                                 app_name='DataExplorer',
                                 breadcrumb_items=breadcrumb_items)

    except Exception as e:
        logger.error(f"Error displaying report {job_id}: {e}", exc_info=True)
        return f"""
        <html><body style="font-family: Arial; padding: 40px; text-align: center;">
            <h2>Error</h2>
            <p>An error occurred displaying the report: {str(e)}</p>
            <a href="/">Return to Home</a>
        </body></html>
        """, 500


@dataexplorer_bp.route('/no-data')
@require_access('dataexplorer', 'full')
def show_no_data():
    """Display the no data found info page."""
    lender_name = request.args.get('lender_name', 'the selected lender')
    county_count = request.args.get('county_count', '0')
    year_range = request.args.get('year_range', '')

    breadcrumb_items = [
        {'name': 'DataExplorer', 'url': '/dataexplorer'},
        {'name': 'No Data Found', 'url': '#'}
    ]

    return render_template('no_data_template.html',
                           lender_name=lender_name,
                           county_count=county_count,
                           year_range=year_range,
                           version=__version__,
                           app_name='DataExplorer',
                           breadcrumb_items=breadcrumb_items)


@dataexplorer_bp.route('/api/export-area-report-excel', methods=['POST'])
@require_access('dataexplorer', 'full')
def export_area_report_excel():
    """Export area report to Excel with all data."""
    try:
        data = request.get_json()
        job_id = data.get('job_id')
        geography = data.get('geography', {})
        years = data.get('years', [])
        filters = data.get('filters', {})

        # Try to get cached data first
        from justdata.shared.utils.progress_tracker import get_analysis_result
        cached_result = None
        if job_id:
            cached_result = get_analysis_result(job_id)

        # If we have cached data, use it
        if cached_result and cached_result.get('success'):
            logger.info(f"Using cached data for Excel export (job_id: {job_id})")
            report_data = _page_report_data(cached_result)
            metadata = cached_result.get('metadata', {})
            census_data = cached_result.get('census_data', {})
            historical_census_data = cached_result.get('historical_census_data', {})
        else:
            # Need to regenerate - reconstruct wizard_data from request
            logger.info("No cached data found, running analysis for Excel export")
            from justdata.apps.dataexplorer.core import run_area_analysis

            wizard_data = {
                'geography': geography,
                'years': years,
                'filters': filters
            }

            result = run_area_analysis(wizard_data, job_id=None, progress_tracker=None)

            if not result.get('success'):
                return jsonify({
                    'success': False,
                    'error': result.get('error', 'Failed to generate report data')
                }), 500

            report_data = _page_report_data(result)
            metadata = result.get('metadata', {})
            census_data = result.get('census_data', {})
            historical_census_data = result.get('historical_census_data', {})

        return jsonify({
            'success': True,
            'report_data': report_data,
            'metadata': metadata,
            'census_data': census_data,
            'historical_census_data': historical_census_data
        })

    except Exception as e:
        logger.error(f"Error exporting area report to Excel: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': f'Error generating Excel export: {str(e)}'
        }), 500




@dataexplorer_bp.route('/api/search-lender', methods=['POST'])
@require_access('dataexplorer', 'full')
def search_lender():
    """Search for lenders by name using BigQuery Lenders18 table."""
    try:
        data = request.get_json()
        query = data.get('query', '').strip()
        
        if not query or len(query) < 2:
            return jsonify({'error': 'Search query must be at least 2 characters'}), 400
        
        # Use Lenders18 table directly
        try:
            from justdata.apps.dataexplorer.data_utils import search_lenders18
            results = search_lenders18(query, limit=20)
            logger.info(f"Found {len(results)} lenders from Lenders18 for query: {query}")
        except Exception as bq_error:
            logger.error(f"BigQuery Lenders18 search failed: {bq_error}", exc_info=True)
            results = []
        
        return jsonify({
            'success': True,
            'results': results
        })
        
    except Exception as e:
        logger.error(f"Error searching lenders: {e}", exc_info=True)
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        return jsonify({'error': f'An error occurred searching lenders: {str(e)}'}), 500


@dataexplorer_bp.route('/api/config/data-types', methods=['GET'])
@require_access('dataexplorer', 'full')
def get_data_types():
    """Get available data types and their configurations."""
    from justdata.apps.dataexplorer.config import (
        HMDA_YEARS, SB_YEARS, BRANCH_YEARS
    )
    
    return jsonify({
        'success': True,
        'data': {
            'hmda': {
                'name': 'HMDA Mortgage Lending',
                'years': HMDA_YEARS,
                'description': 'Home Mortgage Disclosure Act mortgage lending data'
            },
            'sb': {
                'name': 'Small Business Lending',
                'years': SB_YEARS,
                'description': 'HMDA Section 1071 small business lending data'
            },
            'branches': {
                'name': 'Bank Branches',
                'years': BRANCH_YEARS,
                'description': 'FDIC Summary of Deposits branch data'
            }
        }
    })



@dataexplorer_bp.route('/api/export-lender-report-excel', methods=['POST'])
@require_access('dataexplorer', 'full')
def export_lender_report_excel():
    """Export lender report to Excel with all data including all metros and peer details."""
    try:
        data = request.get_json()
        job_id = data.get('job_id')
        wizard_data = data.get('wizard_data', {})
        
        # Try to get cached data first
        from justdata.shared.utils.progress_tracker import get_analysis_result
        cached_result = None
        if job_id:
            cached_result = get_analysis_result(job_id)
        
        # If we have cached data, use it
        if cached_result and cached_result.get('success'):
            logger.info(f"Using cached data for Excel export (job_id: {job_id})")
            report_data = _page_report_data(cached_result)
            metadata = cached_result.get('metadata', {})
            all_metros_data = cached_result.get('all_metros_data', [])
            peer_data = cached_result.get('peer_data', [])
        else:
            # Need to regenerate - use wizard_data to run analysis
            logger.info("No cached data found, running analysis for Excel export")
            from justdata.apps.dataexplorer.lender_analysis import run_lender_analysis
            
            # Run analysis to get all data
            result = run_lender_analysis(wizard_data, job_id=None, progress_tracker=None)
            
            if not result.get('success'):
                return jsonify({
                    'success': False,
                    'error': result.get('error', 'Failed to generate report data')
                }), 500
            
            report_data = _page_report_data(result)
            metadata = result.get('metadata', {})
            all_metros_data = result.get('all_metros_data', [])
            peer_data = result.get('peer_data', [])
        
        # If all_metros_data or peer_data is missing, we already have it from the result above
        # No need to query again - the result from run_lender_analysis already includes these
        
        # Format all metros data for Excel (if not already formatted)
        if all_metros_data and len(all_metros_data) > 0:
            # Check if it's already in the right format (list of dicts)
            if isinstance(all_metros_data[0], dict):
                # Already in correct format
                formatted_metros = all_metros_data
            else:
                # Convert DataFrame to list of dicts
                import pandas as pd
                if isinstance(all_metros_data, pd.DataFrame):
                    formatted_metros = all_metros_data.to_dict('records')
                else:
                    formatted_metros = []
        else:
            formatted_metros = []
        
        # NaN is not JSON: rows built with and without the *_Diff_Tested keys come
        # back from pandas with NaN, Flask writes it bare and the browser's
        # JSON.parse fails, so every lender Excel export showed "could not be
        # created" (QA follow-up F2, 2026-12-04: 5 of 5 attempts, 42 to 48 NaN).
        from justdata.shared.utils.json_utils import clean_nan_values
        return jsonify(clean_nan_values({
            'success': True,
            'report_data': report_data,
            'all_metros_data': formatted_metros,
            'peer_data': peer_data if peer_data else [],
            'metadata': metadata
        }))
        
    except Exception as e:
        logger.error(f"Error exporting lender report to Excel: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': f'Error generating Excel export: {str(e)}'
        }), 500


@dataexplorer_bp.route('/api/bigquery/job-history', methods=['GET'])
@require_access('dataexplorer', 'full')
def get_bigquery_job_history():
    """Query BigQuery job history to see recent queries."""
    try:
        from justdata.shared.utils.bigquery_client import get_bigquery_client
        from google.cloud import bigquery
        from datetime import datetime, timedelta
        
        # Get query parameters
        max_results = request.args.get('max_results', 50, type=int)
        hours_back = request.args.get('hours_back', 24, type=int)
        lei_filter = request.args.get('lei', None)  # Optional LEI filter
        
        # Get BigQuery client
        client = get_bigquery_client(app_name='dataexplorer')
        if not client:
            return jsonify({'success': False, 'error': 'BigQuery client not available'}), 500
        
        # Calculate time threshold
        time_threshold = datetime.utcnow() - timedelta(hours=hours_back)
        
        # List jobs
        jobs = []
        job_count = 0
        
        # Query the INFORMATION_SCHEMA for query history
        # This is more reliable than listing jobs
        project_id = os.getenv('JUSTDATA_PROJECT_ID', 'justdata-ncrc')
        
        # Query job history from INFORMATION_SCHEMA
        query = f"""
        SELECT
            job_id,
            creation_time,
            start_time,
            end_time,
            state,
            total_bytes_processed,
            total_slot_ms,
            user_email,
            query,
            statement_type,
            error_result
        FROM `{project_id}`.`region-us`.INFORMATION_SCHEMA.JOBS_BY_PROJECT
        WHERE creation_time >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {hours_back} HOUR)
            AND job_type = 'QUERY'
            AND state = 'DONE'
        ORDER BY creation_time DESC
        LIMIT {max_results}
        """
        
        try:
            query_job = client.query(query)
            results = query_job.result()
            
            for row in results:
                job_data = {
                    'job_id': row.job_id,
                    'creation_time': row.creation_time.isoformat() if row.creation_time else None,
                    'start_time': row.start_time.isoformat() if row.start_time else None,
                    'end_time': row.end_time.isoformat() if row.end_time else None,
                    'state': row.state,
                    'total_bytes_processed': row.total_bytes_processed,
                    'total_slot_ms': row.total_slot_ms,
                    'user_email': row.user_email,
                    'query': row.query,
                    'statement_type': row.statement_type,
                    'error': str(row.error_result) if row.error_result else None
                }
                
                # Filter by LEI if provided
                if lei_filter and lei_filter.upper() in (job_data.get('query', '') or '').upper():
                    jobs.append(job_data)
                    job_count += 1
                elif not lei_filter:
                    jobs.append(job_data)
                    job_count += 1
                
                if job_count >= max_results:
                    break
        except Exception as e:
            logger.error(f"Error querying job history: {e}", exc_info=True)
            # Fallback: try listing jobs directly
            try:
                for job in client.list_jobs(max_results=max_results):
                    if job.created < time_threshold:
                        continue
                    
                    job.reload()  # Get full job details
                    
                    if job.job_type == 'query' and job.state == 'DONE':
                        job_data = {
                            'job_id': job.job_id,
                            'creation_time': job.created.isoformat() if job.created else None,
                            'start_time': job.started.isoformat() if job.started else None,
                            'end_time': job.ended.isoformat() if job.ended else None,
                            'state': job.state,
                            'total_bytes_processed': job.total_bytes_processed,
                            'user_email': job.user_email if hasattr(job, 'user_email') else None,
                            'query': job.query if hasattr(job, 'query') else None,
                            'error': str(job.errors[0]) if job.errors else None
                        }
                        
                        # Filter by LEI if provided
                        if lei_filter and lei_filter.upper() in (job_data.get('query', '') or '').upper():
                            jobs.append(job_data)
                        elif not lei_filter:
                            jobs.append(job_data)
            except Exception as e2:
                logger.error(f"Error in fallback job listing: {e2}", exc_info=True)
                return jsonify({
                    'success': False,
                    'error': f'Error querying job history: {str(e)}. Fallback also failed: {str(e2)}'
                }), 500
        
        return jsonify({
            'success': True,
            'jobs': jobs,
            'count': len(jobs),
            'hours_back': hours_back,
            'lei_filter': lei_filter
        })
        
    except Exception as e:
        logger.error(f"Error getting BigQuery job history: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@dataexplorer_bp.route('/health')
def health():
    """Health check endpoint."""
    return jsonify({
        'status': 'healthy',
        'app': 'dataexplorer',
        'version': __version__
    })
