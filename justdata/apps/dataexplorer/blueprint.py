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
from .job_service import current_report_version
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


@dataexplorer_bp.route('/dashboard')
@require_access('dataexplorer', 'full')
def dashboard():
    """Dashboard page."""
    breadcrumb_items = [
        {'name': 'DataExplorer', 'url': '/dataexplorer'},
        {'name': 'Dashboard', 'url': '/dataexplorer/dashboard'}
    ]
    return render_template('dashboard.html', version=__version__, app_name='DataExplorer', breadcrumb_items=breadcrumb_items)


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


@dataexplorer_bp.route('/api/lender-branch-option', methods=['GET'])
@require_access('dataexplorer', 'full')
def api_lender_branch_option():
    """Can the branch geography be used for this lender, and why not if not (report panel)."""
    from .panel_data import lender_branch_option
    lei = (request.args.get('lei') or '').strip().upper()
    try:
        return jsonify({'success': True, **lender_branch_option(lei)})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error checking branch option for {lei}: {e}", exc_info=True)
        return jsonify({'success': False, 'error': "The lender's branch records could not be checked."}), 500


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
        from .lender_search import get_lenders_with_aliases
        lenders = get_lenders_with_aliases()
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


# ---------------------------------------------------------------------------
# Shared job state (job_store.py, job_service.py): any instance can report a
# job's status and serve its report; stored reports belong to their owner.
#
# CPU: Cloud Run gives an instance CPU only while a request is open on it, so a
# job runs only on an instance holding an open progress stream. The stream
# handler is the one place that starts a queued job or restarts a stale one.
# The report POSTs, the status endpoint and the report page never start work.
# ---------------------------------------------------------------------------

STREAM_MAX_SECONDS = 1800     # justdata-testing's request timeout is 1,920 s (deploy-cloudrun.yml)
STORE_DOWN_MESSAGE = "Reports are temporarily unavailable. Please try again in a moment."


class StoreUnavailable(Exception):
    """The shared job store could not be read. Retryable (HTTP 503), never "unknown job"."""


def _service():
    from .job_service import get_job_service
    from .job_store import JobStoreUnavailable
    try:
        return get_job_service()
    except JobStoreUnavailable as e:
        raise StoreUnavailable(str(e)) from e


def _viewer():
    """(uid, is_admin) for this request."""
    from justdata.backend.reports import identify_caller
    from justdata.main.auth import get_user_type
    caller = identify_caller()
    return caller.user_id, get_user_type() == 'admin'


def _read_record(svc, job_id):
    try:
        return svc.store.get(job_id)
    except Exception as e:
        logger.warning("Job store read failed for %s: %s", job_id, e)
        raise StoreUnavailable(str(e)) from e


def _visible_record(job_id):
    """The job's record if this user may see it, else None (unknown and hidden look
    alike). Raises StoreUnavailable if the store cannot be read."""
    svc = _service()
    rec = _read_record(svc, job_id)
    uid, is_admin = _viewer()
    return rec if svc.can_view(rec, uid, is_admin) else None


def _store_down_json():
    return jsonify({'success': False, 'status': 'unavailable', 'done': False, 'retry': True,
                    'error': STORE_DOWN_MESSAGE}), 503


def _runner_for(report_type):
    """runner(request, job_id, tracker) -> result for a report type."""
    if report_type == 'area':
        def run(req, job_id, tracker):
            from justdata.apps.dataexplorer.core import run_area_analysis
            return run_area_analysis(wizard_data=req, job_id=job_id, progress_tracker=tracker)
    else:
        def run(req, job_id, tracker):
            from justdata.apps.dataexplorer.lender_analysis import run_lender_analysis
            result = run_lender_analysis(wizard_data=req, job_id=job_id, progress_tracker=tracker)
            if result.get('success'):
                # The analysis metadata omits the loan purpose; add it so the page and Excel state it.
                from justdata.apps.dataexplorer.lender_analysis.filters import add_loan_purpose_to_metadata
                add_loan_purpose_to_metadata(result, req.get('filters'))
            return result
    return run


def _caller_for_record(rec):
    """Who the run is logged under: whoever started or reopened it (run_by)."""
    from justdata.backend.reports import Caller
    who = rec.get('run_by') or {}
    return Caller(user_type=who.get('type') or rec.get('owner_type') or 'staff',
                  user_id=who.get('uid') or rec.get('owner'),
                  user_email=who.get('email') or rec.get('owner_email'))


def _start_worker(rec):
    """Start the claimed run on a background thread of THIS instance and return the
    thread. Only the progress stream and the email follow-up (report_email.py) call
    this, so the instance holds an open request."""
    import threading
    from .report_email import deliver
    from .usage import NO_DATA, log_report_now
    from .job_store import DONE, NO_DATA as NO_DATA_STATUS
    job_id, report_type = rec['job_id'], rec.get('report_type')
    request_data, token = rec.get('request') or {}, rec['run_token']
    caller, runner, started_at = _caller_for_record(rec), _runner_for(report_type), time.time()

    def finished(outcome, result, internal):
        # Called by the worker just before it records the outcome, so the usage row and
        # the cost are written while this instance still has CPU (never after the stream
        # closes). The exception text goes to this internal row, never to the user.
        if outcome == DONE:
            error = None
        elif outcome == NO_DATA_STATUS:
            error = NO_DATA
        else:
            error = str(internal or 'Failed')
        log_report_now(report_type, request_data, caller, job_id, started_at, error=error)

    def target():
        # Label this run's BigQuery jobs with the app and job id so the run's cost is
        # metered and logged with its usage row (Analytics > DataExplorer).
        set_query_context(app='dataexplorer', job_id=job_id)
        svc = _service()
        svc.run_job(job_id, runner, request_data, token, on_finished=finished)
        deliver(svc, job_id)                   # the "email me" request, if the owner made one

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    return worker


def _claim_and_start(svc, rec):
    """Stream handler only: take a queued or stale job for this instance and start it.
    Returns the record as it stands after the claim."""
    if not svc.needs_claim(rec):
        return rec
    claimed, outcome = svc.claim(rec['job_id'])
    if outcome == 'started' and claimed:
        _start_worker(claimed)
    elif outcome == 'failed':                  # out of attempts: no worker is left to send the email
        from .report_email import deliver
        deliver(svc, rec['job_id'])
    return claimed if claimed is not None else rec


def _submit_report(report_type, data, caller):
    """Record a report request (queued; the progress stream starts it), or return
    the owner's stored one for the same request."""
    from .usage import log_report
    from .job_service import identity
    if not caller.user_id:
        return jsonify({'success': False,
                        'error': "We could not identify your account. Please sign out and sign in again."}), 401
    try:
        svc = _service()
    except StoreUnavailable:
        return jsonify({'success': False, 'error': STORE_DOWN_MESSAGE, 'retry': True}), 503
    try:
        reusable = svc.find_reusable(caller.user_id, report_type, data)
    except Exception as e:
        logger.warning("Job store lookup for reuse failed: %s", e)
        reusable = None
    if reusable:
        logger.info("Reusing stored report %s for the same request", reusable['job_id'])
        log_report(report_type, data, caller, reusable['job_id'], time.time(), cache_hit=True)
        return jsonify({'success': True, 'report_id': reusable['job_id'], 'reused': True})
    rec = svc.new_record(caller.user_id, caller.user_type, report_type, data, owner_email=caller.user_email)
    try:
        svc.store.create(rec)
    except Exception as e:
        logger.error("Could not create job record: %s", e, exc_info=True)
        return jsonify({'success': False, 'error': STORE_DOWN_MESSAGE, 'retry': True}), 503
    return jsonify({'success': True, 'report_id': rec['job_id']})


def _record_no_data_job(report_type, data, caller, job_id):
    """A run that found no data is recorded (status no_data)."""
    from .job_store import NO_DATA as NO_DATA_STATUS
    try:
        svc = _service()
        rec = svc.new_record(caller.user_id, caller.user_type, report_type, data,
                             job_id=job_id, status=NO_DATA_STATUS, owner_email=caller.user_email)
        rec.update({'step': 'No data', 'percent': 100})
        svc.store.create(rec)
    except Exception as e:
        logger.warning("Could not record the no-data run %s: %s", job_id, e)


def _stored_result(job_id):
    """The stored result for a job this user may see, else None. Raises
    StoreUnavailable when the store cannot be read (never mistaken for "not found")."""
    rec = _visible_record(job_id)
    if rec is None:
        return None
    try:
        return _service().load_result(job_id, rec)
    except StoreUnavailable:
        raise
    except Exception as e:
        logger.warning("Could not load stored result %s: %s", job_id, e)
        raise StoreUnavailable(str(e)) from e


@dataexplorer_bp.route('/api/job/<job_id>', methods=['GET'])
@login_required
@require_access('dataexplorer', 'full')
def api_job_status(job_id):
    """JSON status for the page. Read-only: it never starts, restarts or reruns anything
    (an open stream does that), so it is safe to call from any instance."""
    try:
        rec = _visible_record(job_id)
    except StoreUnavailable:
        return _store_down_json()
    return jsonify(_service().view(rec)), (200 if rec else 404)


@dataexplorer_bp.route('/api/job/<job_id>/email', methods=['POST'])
@login_required
@require_access('dataexplorer', 'full')
def api_job_email(job_id):
    """Turn "Email me when it's ready" on or off for the caller's own running report.
    Body: {"on": true|false}. The email goes to the address on the job record."""
    from flask import current_app
    from . import report_email
    from .job_store import ACTIVE
    from justdata.main.support import config as mail_config
    data = request.get_json(silent=True)
    on = data.get('on') if isinstance(data, dict) else None
    if not isinstance(on, bool):
        return jsonify({'success': False, 'error': 'on must be true or false'}), 400
    try:
        svc = _service()
        rec = _visible_record(job_id)
        if rec is None:
            return jsonify({'success': False, 'error': 'This report is no longer available.'}), 404
        if not report_email.can_request(rec, _viewer()[0]):
            return jsonify({'success': False, 'error': 'Email is not available for this report.'}), 403
        rec = report_email.request_email(svc, job_id, on, mail_config.site_url() or request.host_url)
    except StoreUnavailable:
        return _store_down_json()
    except Exception as e:
        logger.warning("Could not save the email request for %s: %s", job_id, e)
        return _store_down_json()
    active = bool(rec) and rec.get('status') in ACTIVE
    if on and active:
        report_email.schedule_follow_up(current_app.secret_key, job_id, request.host_url, svc.now())
    return jsonify({'success': True, 'finished': not active, 'on': bool(rec and rec.get('notify_pending'))})


@dataexplorer_bp.route('/internal/follow-report', methods=['POST'])
def follow_report():
    """Called by the Cloud Tasks follow-up of an emailed report (report_email.py), never by
    a browser. No session: the header is signed with the site's key for one job. 200 ends
    the task; 409 asks to be called again."""
    from flask import current_app
    from . import report_email
    job_id = report_email.verified_job_id(current_app.secret_key, request.headers.get(report_email.TOKEN_HEADER))
    if not job_id:
        return jsonify({'error': 'not allowed'}), 401
    try:
        svc = _service()

        def claim_and_start(rec):
            claimed, outcome = svc.claim(rec['job_id'])
            return _start_worker(claimed) if outcome == 'started' and claimed else None

        finished = report_email.follow_up(svc, job_id, claim_and_start)
    except Exception as e:
        logger.warning("Follow-up for report %s failed: %s", job_id, e)
        finished = False
    return jsonify({'finished': finished}), (200 if finished else 409)


def _progress_page(rec):
    """The progress page, with the email button when this viewer can use it."""
    from .report_email import can_request
    try:
        offer = can_request(rec, _viewer()[0])
    except Exception as e:
        logger.warning("Email button left off the progress page: %s", e)
        offer = False
    return render_template('area_report_progress.html', job_id=rec['job_id'], version=__version__,
                           email_offer={'email': rec.get('owner_email'), 'on': bool(rec.get('notify_pending'))}
                           if offer else None)


@dataexplorer_bp.route('/api/generate-area-report', methods=['POST'])
@require_access('dataexplorer', 'full')
def api_generate_area_report():
    """Generate area analysis report from wizard data."""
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
        caller = identify_caller()
        return _submit_report('area', data, caller)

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
    from justdata.apps.dataexplorer.lender_analysis import check_lender_has_data

    try:
        data = request.get_json()

        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400

        # Validate required fields
        lender = data.get('lender', {})
        if not lender.get('lei'):
            return jsonify({'success': False, 'error': 'Lender LEI is required'}), 400

        # Peers chosen by the user: checked here, never trusted from the browser. The cleaned
        # list stays in the request, so it is part of the stored report's identity.
        from justdata.apps.dataexplorer.lender_analysis.custom_peers import CustomPeerError, apply_custom_peers
        try:
            apply_custom_peers(data)
        except CustomPeerError as e:
            return jsonify({'success': False, 'error': str(e), 'error_type': 'invalid_peers'}), e.status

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
                no_data_id = str(uuid.uuid4())
                _record_no_data_job('lender', data, caller, no_data_id)   # record first: the usage log adds its cost to it
                log_report('lender', data, caller, no_data_id, started_at, error=NO_DATA)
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

        return _submit_report('lender', data, caller)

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
    """Progress stream (Server-Sent Events) for a report, kept open for the life of the run.

    It reads the shared job record, so any instance can serve it. It is also the
    only place a job is started: a queued job, or a running one whose heartbeat has
    gone stale, is claimed here and its worker started on THIS instance, which then
    holds the open request (Cloud Run gives CPU only to an instance with an open
    request). A reload opens a new stream: a live job is just followed.
    An unknown or hidden job ends in one event. A store that cannot be read is a
    503 (retry), never "no longer available".
    """
    from flask import stream_with_context
    uid, is_admin = _viewer()
    try:
        svc = _service()
        _read_record(svc, job_id)
    except StoreUnavailable:
        return _store_down_json()

    def payload(view):
        return {'percent': view.get('percent', 0), 'step': view.get('step'), 'done': bool(view.get('done')),
                'error': view.get('error'), 'status': view.get('status'),
                'report_url': view.get('report_url')}

    def event_stream():
        last, failures = None, 0
        deadline = time.monotonic() + STREAM_MAX_SECONDS   # ends before the request timeout; the page reconnects
        while time.monotonic() < deadline:
            try:
                rec = _read_record(svc, job_id)
                rec = _claim_and_start(svc, rec) if svc.can_view(rec, uid, is_admin) else None
                if rec is not None and not svc.can_view(rec, uid, is_admin):
                    rec = None
                view = svc.view(rec)
                failures = 0
            except GeneratorExit:
                return
            except Exception as e:
                failures += 1
                logger.error("Error in progress stream: %s", e)
                if failures >= 10:
                    return                         # the page reconnects with backoff
                yield ": store unavailable\n\n"
                time.sleep(3)
                continue
            data = payload(view)
            if data != last:
                yield "data: " + json.dumps(data) + "\n\n"
                last = data
            else:
                yield ": keepalive\n\n"
            if view.get('done'):
                return
            time.sleep(3)

    return Response(
        stream_with_context(event_stream()),
        mimetype='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive', 'X-Accel-Buffering': 'no'}
    )


# Area Report: the all-lender Section 3 tables (every lender in the area, for
# the Excel download) can run to megabytes, so report pages and report-data
# responses leave them out; the Excel button fetches them from the route below.
ALL_LENDERS_KEY = 'section3_all_lenders'
# The Excel download's longer run of years (excel_years.py): stored with the result,
# never embedded in the page, read by the Excel buttons.
from .excel_years import EXCEL_KEY, EXCEL_MERGE_KEYS
EXPORT_ONLY_KEYS = (ALL_LENDERS_KEY, EXCEL_KEY)


def _page_report_data(result):
    report_data = (result or {}).get('report_data', {}) or {}
    if any(k in report_data for k in EXPORT_ONLY_KEYS):
        report_data = {k: v for k, v in report_data.items() if k not in EXPORT_ONLY_KEYS}
    return report_data


def _excel_report_data(result):
    """The Lender Report data for the Excel download: the page's data with the Section 1
    year charts and Section 2 tables replaced by their 5-year versions when the report
    has them. page_years says which years the web page shows."""
    report_data = _page_report_data(result)
    excel = ((result or {}).get('report_data') or {}).get(EXCEL_KEY) or {}
    if not excel.get('years'):
        return report_data
    merged = dict(report_data)
    for key in EXCEL_MERGE_KEYS:
        if key in excel:
            merged[key] = excel[key]
    merged['page_years'] = excel.get('page_years') or report_data.get('years') or []
    return merged


@dataexplorer_bp.route('/api/report/<job_id>/all-lenders', methods=['GET'])
@require_access('dataexplorer', 'full')
def report_all_lenders(job_id):
    """Section 3 tables for every lender in the area, by loan purpose (Excel download)."""
    try:
        result = _stored_result(job_id)
    except StoreUnavailable:
        return _store_down_json()
    if not result:
        return jsonify({'success': False, 'error': 'Report not found. Run it again to download every lender.'}), 404
    tables = ((result.get('report_data') or {}).get(ALL_LENDERS_KEY)) or {}
    # The longer run of years for the workbook's year sheets (empty for older reports).
    excel = ((result.get('report_data') or {}).get(EXCEL_KEY)) or {}
    return jsonify({'success': True, 'by_purpose': tables, 'excel_years': excel})


def lender_report_sources(metadata, report_data=None):
    """Header chips for a Lender Report: only the sources this lender's report draws on.
    Every lender: HMDA and GLEIF (legal entity record). Banks add FDIC (BankFind, Call Reports,
    Summary of Deposits) and CRA exams; credit unions add NCUA; mortgage companies add nothing."""
    from justdata.apps.dataexplorer.lender_analysis import ncua_branches
    lender = metadata.get('lender') or {}
    kind = metadata.get('branch_data_kind') or ncua_branches.lender_kind(lender.get('type_name') or lender.get('type'))
    bg_kind = ((report_data or {}).get('lender_background') or {}).get('lender_kind')
    if kind == ncua_branches.KIND_CREDIT_UNION and bg_kind != 'credit_union_no_match':
        return ['HMDA', 'NCUA', 'GLEIF']
    if kind != ncua_branches.KIND_BANK:  # mortgage company, or a credit union with no NCUA match
        return ['HMDA', 'GLEIF']
    return ['HMDA', 'FDIC', 'CRA exams', 'GLEIF']


# The page lists at most this many peers; the Excel Peers sheet lists all of them.
PEER_LIST_PAGE_LIMIT = 500


def peer_list_for_page(result):
    """{'rows': the largest peers, 'total': all peers} for the page's peer list, or None
    (older stored reports have no list)."""
    peers = (result or {}).get('peer_list') or []
    if not peers:
        return None
    by_year = any(p.get('year') for p in peers)
    if by_year:   # peers are chosen for each year; the page shows its own years, the download all of them
        page_years = set((result.get('metadata') or {}).get('years') or [])
        if page_years:
            peers = [p for p in peers if p.get('year') in page_years]
    total = len({str(p.get('lei')).upper() for p in peers}) if by_year else len(peers)
    return {'rows': _fair_share(peers, PEER_LIST_PAGE_LIMIT), 'total': total, 'by_year': by_year}


def _fair_share(peers, limit):
    """At most ``limit`` rows, split evenly across the (purpose, year) groups, largest peers first in each
    (the rows arrive sorted that way within a group). Cutting the whole list at ``limit`` let early years use
    every slot, so a later year or purpose showed no peers although its tables used them (Codex, 2026-12-17)."""
    groups = {}
    for p in peers:
        groups.setdefault((p.get('purpose'), p.get('year')), []).append(p)
    if len(peers) <= limit or not groups:
        return list(peers)
    # Round robin: each group in turn gives its next largest peer, so a group with few peers leaves its
    # unused places to the others and the list fills to the limit.
    out, depth = [], 0
    while len(out) < limit:
        added = False
        for rows in groups.values():
            if depth < len(rows) and len(out) < limit:
                out.append(rows[depth])
                added = True
        if not added:
            break
        depth += 1
    keep = {id(p) for p in out}
    return [p for rows in groups.values() for p in rows if id(p) in keep]


def render_report_page(job_id, result):
    """The finished Lender or Area Report page for a stored result. Also used by the public
    share view (shared/sharing), which passes the share token as job_id so the page never
    names the stored job."""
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
                             peer_list=peer_list_for_page(result),
                             app=app_entry,
                             header_sources=lender_report_sources(metadata, report_data),
                             group_label=group_label,
                             data_vintage=vintage,
                             help_url=None,
                             version=__version__,
                             app_name='DataExplorer')
    else:
        # Area Report on the shared JustData framework (area_report.html).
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


@dataexplorer_bp.route('/report/<job_id>', methods=['GET'])
@require_access('dataexplorer', 'full')
def show_report(job_id):
    """Display the analysis report (area or lender)."""
    from .job_store import ACTIVE, DONE, FAILED, NO_DATA as NO_DATA_STATUS
    from .job_service import identity, no_data_message

    def not_found():
        return f"""
            <html><body style="font-family: Arial; padding: 40px; text-align: center;">
                <h2>Report Not Found</h2>
                <p>This report is no longer available.</p>
                <a href="/">Return to Home</a>
            </body></html>
            """, 404

    def store_down():
        return f"""
            <html><body style="font-family: Arial; padding: 40px; text-align: center;">
                <h2>Reports are temporarily unavailable</h2>
                <p>{STORE_DOWN_MESSAGE}</p>
                <a href="">Try again</a>
            </body></html>
            """, 503

    try:
        svc = _service()
        rec = _visible_record(job_id)
        if rec is None:
            return not_found()

        status = rec.get('status')
        if status in ACTIVE:
            # A stream from this page starts or follows the run (never this request).
            return _progress_page(rec)
        if status == NO_DATA_STATUS:
            return render_template('error_template.html',
                                   error=(rec.get('error') or {}).get('message') or no_data_message(rec.get('report_type')),
                                   job_id=job_id), 200
        if status == FAILED:
            return render_template('error_template.html',
                                   error=(rec.get('error') or {}).get('message') or 'We could not complete this report.',
                                   job_id=job_id), 500
        if status == DONE and not (svc.result_is_unexpired(rec)
                                   and rec.get('report_version', 0) >= current_report_version()):
            # Built on an older report version (or its stored copy expired): queue it to run
            # again on the current version, replacing the stored copy. It runs under the
            # progress page's open stream, logged under whoever opened it.
            from justdata.backend.reports import identify_caller
            svc.begin_rerun(job_id, identity(identify_caller()))
            return _progress_page(rec)

        result = svc.load_result(job_id, rec)
        if not result:
            return not_found()

        if not result.get('success'):
            return render_template('error_template.html',
                                 error=result.get('error', 'Unknown error'),
                                 job_id=job_id), 500

        return render_report_page(job_id, result)

    except StoreUnavailable:
        return store_down()
    except Exception as e:
        from justdata.shared.utils.error_ref import user_error
        text, _ref = user_error("An error occurred displaying the report.", exc=e, context=f"report={job_id}")
        return f"""
        <html><body style="font-family: Arial; padding: 40px; text-align: center;">
            <h2>Error</h2>
            <p>{text}</p>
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
        try:
            cached_result = _stored_result(job_id) if job_id else None
        except StoreUnavailable:
            return _store_down_json()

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
        try:
            cached_result = _stored_result(job_id) if job_id else None
        except StoreUnavailable:
            return _store_down_json()
        
        # If we have cached data, use it
        if cached_result and cached_result.get('success'):
            logger.info(f"Using cached data for Excel export (job_id: {job_id})")
            report_data = _excel_report_data(cached_result)
            metadata = cached_result.get('metadata', {})
            all_metros_data = cached_result.get('all_metros_data', [])
            peer_data = cached_result.get('peer_data', [])
            peer_list = cached_result.get('peer_list', [])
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
            
            report_data = _excel_report_data(result)
            metadata = result.get('metadata', {})
            all_metros_data = result.get('all_metros_data', [])
            peer_data = result.get('peer_data', [])
            peer_list = result.get('peer_list', [])
        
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
            'peer_list': peer_list or [],
            'metadata': metadata
        }))
        
    except Exception as e:
        logger.error(f"Error exporting lender report to Excel: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': f'Error generating Excel export: {str(e)}'
        }), 500


REPORT_GONE_MESSAGE = "This report is no longer stored. Please run it again to download its data."


@dataexplorer_bp.route('/api/export-report-data', methods=['POST'])
@require_access('dataexplorer', 'full')
def export_report_data():
    """Data download for R and Stata (a zip of CSV and Stata files, a dictionary and a README).

    Built only from the stored report, with the Excel years applied as the Excel export does. The analysis is
    never re-run. Only the user who ran the report (or an admin) can download it."""
    body = request.get_json(silent=True) or {}
    report_type, job_id = body.get('report_type'), str(body.get('job_id') or '').strip()
    if report_type not in ('lender', 'area') or not job_id:
        return jsonify({'success': False, 'error': 'Choose a report to download.'}), 400
    try:
        rec = _visible_record(job_id)
        result = _service().load_result(job_id, rec) if rec else None
    except StoreUnavailable:
        return _store_down_json()
    except Exception as e:
        logger.warning("Could not load stored result %s for the data export: %s", job_id, e)
        return _store_down_json()
    if not result or not result.get('success'):
        return jsonify({'success': False, 'error': REPORT_GONE_MESSAGE}), 404
    if rec.get('report_type') and rec.get('report_type') != report_type:
        return jsonify({'success': False, 'error': 'This is not a ' + report_type + ' report.'}), 400
    try:
        from .data_export import build_zip
        payload, filename = build_zip(result, _excel_report_data(result), report_type)
    except Exception as e:
        logger.error("Data export failed for %s: %s", job_id, e, exc_info=True)
        return jsonify({'success': False, 'error': 'The data file could not be created. Please try again.'}), 500
    return Response(payload, mimetype='application/zip',
                    headers={'Content-Disposition': 'attachment; filename="' + filename + '"',
                             'Cache-Control': 'no-store'})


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
