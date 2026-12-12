"""
BranchSight Blueprint for main JustData app.
Converts the standalone BranchSight app into a blueprint for the unified platform.
"""

from flask import Blueprint, render_template, request, jsonify, session, Response, make_response, send_file, url_for, redirect
from jinja2 import ChoiceLoader, FileSystemLoader
import os
import re
import tempfile
import time
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
import math

from justdata.shared.utils.report_time import download_stamp
from justdata.shared.utils.mojibake import repair_place_name
from justdata.shared.utils.geo_data import is_dc, place_label
from justdata.shared.utils.report_time import analysis_date, analysis_stamp
from justdata.main.auth import (
    require_access, get_user_permissions, get_user_type, login_required,
    is_privileged_user,
)
from justdata.main.auth.export_gate import export_refusal
from justdata.backend import (
    new_job_id, run_in_background, sse_response, narrative_stream_response, store_report, narratives_pending_refusal,
    restart_if_orphaned,
    identify_caller, lookup_cached_analysis, record_cache_hit, record_completion,
)
from justdata.shared.utils.progress_tracker import get_progress, create_progress_tracker
from justdata.shared.utils.analysis_cache import get_analysis_result_by_job_id

# In-memory fallback for when BigQuery cache storage fails
_result_fallback = {}
from .core import run_analysis, parse_web_parameters
from .config import TEMPLATES_DIR, STATIC_DIR, PROJECT_ID, SOD_YEARS
from .data_utils import get_available_counties, get_available_states, get_available_metro_areas, tract_context
from .version import __version__
from justdata.shared.web.app_page import app_page_context, report_exports
from justdata.shared.utils.error_ref import GENERIC_ERROR, REQUEST_ERROR, user_error

def sanitize_for_json(obj):
    """Recursively replace Infinity and NaN with None in nested dicts/lists.
    Prevents JSON serialization errors from invalid float values."""
    if isinstance(obj, dict):
        return {k: sanitize_for_json(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [sanitize_for_json(item) for item in obj]
    elif isinstance(obj, float) and (math.isinf(obj) or math.isnan(obj)):
        return None
    return obj


# Get shared templates directory
REPO_ROOT = Path(__file__).parent.parent.parent.absolute()
SHARED_TEMPLATES_DIR = REPO_ROOT / 'shared' / 'web' / 'templates'

# Convert TEMPLATES_DIR and STATIC_DIR to Path objects if they're strings
TEMPLATES_DIR_PATH = Path(TEMPLATES_DIR) if isinstance(TEMPLATES_DIR, str) else TEMPLATES_DIR
STATIC_DIR_PATH = Path(STATIC_DIR) if isinstance(STATIC_DIR, str) else STATIC_DIR

# Create blueprint
branchsight_bp = Blueprint(
    'branchsight',
    __name__,
    template_folder=str(TEMPLATES_DIR_PATH),
    static_folder=str(STATIC_DIR_PATH),
    static_url_path='/branchsight/static'
)


@branchsight_bp.record_once
def configure_template_loader(state):
    """Configure Jinja2 to search blueprint templates first, then shared templates.

    IMPORTANT: Blueprint templates must come FIRST in the ChoiceLoader so that
    app-specific templates are found before shared
    templates or other blueprints' templates with the same name.
    """
    app = state.app
    blueprint_loader = FileSystemLoader(str(TEMPLATES_DIR_PATH))
    shared_loader = FileSystemLoader(str(SHARED_TEMPLATES_DIR))
    app.jinja_loader = ChoiceLoader([
        blueprint_loader,  # Blueprint templates first (highest priority)
        shared_loader,     # Shared templates (app_page.html and its partials)
        app.jinja_loader   # Main app loader (fallback)
    ])


def _page(job_id=None, public_base=None):
    """The BranchSight page (spec 04 standard). /report?job_id= renders the same
    page; its script then loads that job's results into the results column."""
    # public_base: the public share view (shared/sharing) renders this page read-only,
    # with its data from /s/<token>; no exports, no staff-only controls.
    user_permissions = get_user_permissions()
    years = list(SOD_YEARS)
    ctx = app_page_context(
        'branchsight',
        form_id='brForm',
        data_vintage=f'FDIC Summary of Deposits {years[0]} to {years[-1]}',
        sources=[
            {'name': 'FDIC Summary of Deposits',
             'vintage': f'{years[0]} to {years[-1]}. Branch offices of FDIC-insured institutions, '
                        'as of June 30 each year'},
            {'name': 'FFIEC census data',
             'vintage': 'tract income level, minority share and population, for the '
                        'Geography Context table (the definitions the branch flags use)'},
        ],
        # No help link before a run; after one, the toolbar links to Methods.
        help_url=None,
        methods_anchor='methodsSection',
        exports=report_exports(user_permissions, public_base),
        # No exclusion_note: BranchSight has no "matched with confidence"
        # exclusion (spec 04 decision 2; outcome recorded in the matrix).
        shows_juxtaposition=True,
    )
    response = make_response(render_template(
        'branchsight_analysis.html',
        **ctx,
        is_staff=is_privileged_user(get_user_type()) and not public_base,
        analysis_years=years,
        app_base_url=public_base or url_for('branchsight.index').rstrip('/'),
        job_id=job_id,
        breadcrumb_items=[{'name': 'BranchSight', 'url': '/branchsight'}],
    ))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    return response


@branchsight_bp.route('/')
@login_required
@require_access('branchsight', 'limited')
def index():
    """Main page with the analysis form."""
    return _page()


@branchsight_bp.route('/progress/<job_id>')
@login_required
@require_access('branchsight', 'limited')
def progress_handler(job_id):
    """Progress tracking endpoint using Server-Sent Events. With
    ?narratives=1, waits for the report's narratives instead."""
    if request.args.get('narratives') == '1':
        return narrative_stream_response(job_id)
    return sse_response(job_id)


@branchsight_bp.route('/analyze', methods=['POST'])
@login_required
@require_access('branchsight', 'limited')
def analyze():
    """Handle analysis request"""
    start_time = time.time()
    request_id = new_job_id()

    try:
        data = request.get_json()
        selection_type = data.get('selection_type', 'county')
        counties_str = data.get('counties', '').strip()
        # The analysis always runs config.SOD_YEARS; years the page sends are
        # ignored, and the cache key uses the resolved years.
        years = ','.join(map(str, SOD_YEARS))
        state_code = data.get('state_code', None)
        metro_code = data.get('metro_code', None)
        job_id = new_job_id()

        # Create progress tracker for this job
        progress_tracker = create_progress_tracker(job_id)

        # Validate inputs based on selection type
        if selection_type == 'county':
            if not state_code:
                return jsonify({'error': 'Please select a state'}), 400
            if not counties_str:
                return jsonify({'error': 'Please select a county'}), 400
            # Check if multiple counties were selected
            counties_list_check = [c.strip() for c in counties_str.split(';') if c.strip()]
            if len(counties_list_check) > 1:
                return jsonify({'error': 'Please select only one county at a time'}), 400
        elif selection_type == 'state' and not state_code:
            return jsonify({'error': 'Please select a state'}), 400
        elif selection_type == 'metro' and not metro_code:
            return jsonify({'error': 'Please select a metro area'}), 400

        # Parse parameters
        try:
            counties_list, years_list = parse_web_parameters(
                counties_str, years, selection_type, state_code, metro_code
            )
        except Exception as e:
            return jsonify({'success': False, 'error': user_error(
                "We couldn't read the selected county.", exc=e, context='branchsight parse_web_parameters')[0]}), 400

        def remember_in_session(active_job_id):
            session['counties'] = ';'.join(counties_list) if counties_list else counties_str
            session['years'] = years
            session['job_id'] = active_job_id
            session['selection_type'] = selection_type

        remember_in_session(job_id)

        cache_params = {
            'counties': counties_list,
            'years': years_list,
            'selection_type': selection_type,
            'state_code': state_code or '',
            'metro_code': metro_code or '',
        }

        caller = identify_caller()
        user_type = caller.user_type

        cached = lookup_cached_analysis(
            'branchsight', cache_params, caller,
            force_refresh_requested=bool(data.get('force_refresh', False)),
        )

        if cached:
            # Reuse the stored result instead of re-running BigQuery and Claude
            remember_in_session(cached.job_id)
            record_cache_hit('branchsight', cache_params, caller, cached,
                             start_time, request_id)
            return jsonify({'success': True, 'job_id': cached.job_id, 'cached': True})

        def run_job():
            try:
                result = run_analysis(';'.join(counties_list), ','.join(map(str, years_list)), job_id, progress_tracker,
                                       selection_type, state_code, metro_code, defer_narratives=True)

                if not result.get('success'):
                    # result['error'] is written by core (safe to show); an
                    # unexpected exception is logged under the same reference.
                    exc = result.get('exception')
                    if result.get('too_little_data'):
                        # Too little data is not an error: no reference id on the message.
                        progress_tracker.complete(success=False, error=result['error'])
                    else:
                        progress_tracker.fail(result.get('error') or GENERIC_ERROR, exc=exc)
                    record_completion('branchsight', cache_params, caller, job_id,
                                      start_time, request_id,
                                      error_message=str(exc) if exc else result.get('error'))
                    return

                # Store in BigQuery (survives across Cloud Run instances), tables
                # first and text after (backend/staged.py).
                def metadata_for(res):
                    return {
                        'counties': [place_label(c) for c in counties_list],  # display names; the cache key keeps the stored ones
                        'years': years_list,
                        'duration_seconds': time.time() - start_time,
                        'total_records': res.get('metadata', {}).get('total_records', 0) if isinstance(res.get('metadata'), dict) else 0,
                        'generated_at': datetime.now(timezone.utc).isoformat()
                    }

                store_report('branchsight', cache_params, job_id, result, user_type=user_type,
                             metadata_for=metadata_for, progress_tracker=progress_tracker,
                             fallback=_result_fallback)

                record_completion('branchsight', cache_params, caller, job_id,
                                  start_time, request_id)

            except Exception as e:
                progress_tracker.fail(GENERIC_ERROR, exc=e)

        run_in_background(run_job, job_id=job_id)

        return jsonify({'success': True, 'job_id': job_id})

    except Exception as e:
        return jsonify({'success': False, 'error': user_error(REQUEST_ERROR, exc=e, context='branchsight /analyze')[0]}), 500


@branchsight_bp.route('/report')
@login_required
@require_access('branchsight', 'limited')
def report():
    """Shareable report URL: the same page, which loads ?job_id= into the results."""
    job_id = request.args.get('job_id')
    if not job_id or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', job_id):
        # A report renders only from the id in its URL, never from the
        # session, which a second account on this browser would inherit
        # (BZ-022). Without one, open the form.
        return redirect(url_for('branchsight.index'))
    return _page(job_id)


@branchsight_bp.route('/report-data')
@login_required
@require_access('branchsight', 'limited')
def report_data():
    """Return the analysis report data for web display"""
    try:
        job_id = request.args.get('job_id')
        if not job_id:
            return jsonify({'error': 'Job ID required'}), 400

        # Try BigQuery cache first (works across Cloud Run instances)
        analysis_result = get_analysis_result_by_job_id(job_id)
        # A run whose narratives lost their writer gets them written again here (up to 3 restarts).
        restart_if_orphaned('branchsight', job_id, analysis_result)

        # Fall back to in-memory if BigQuery doesn't have it
        if not analysis_result and job_id in _result_fallback:
            analysis_result = _result_fallback.get(job_id)
            print(f"[INFO] Using in-memory fallback for job_id={job_id}")

        if not analysis_result:
            # Check if analysis is still running
            progress = get_progress(job_id)
            if not progress.get('done', False):
                response = jsonify({
                    'success': False,
                    'error': 'Analysis still in progress',
                    'progress': progress
                })
                response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
                return response, 202

            return jsonify({'error': 'No analysis data found'}), 404

        # Data from BigQuery is already serialized (no DataFrames)
        # Data from in-memory fallback may have DataFrames
        import numpy as np

        report_data = analysis_result.get('report_data', {})
        serialized_data = {}

        for key, val in report_data.items():
            if key == 'hhi_by_year':
                serialized_data[key] = val if isinstance(val, list) else []
            elif hasattr(val, 'to_dict'):
                df_clean = val.replace({np.nan: None, np.inf: None, -np.inf: None})
                serialized_data[key] = df_clean.to_dict('records')
            else:
                serialized_data[key] = val

        ai_insights = analysis_result.get('ai_insights', {})
        stored_meta = analysis_result.get('metadata') or {}

        # Sanitize all data to prevent Infinity/NaN from reaching JSON serialization
        response_data = sanitize_for_json({
            'success': True,
            'data': serialized_data,
            'metadata': {
                **stored_meta,
                'ai_insights': ai_insights
            },
            # Tables first, text after: the narratives are still being written
            # (staged_results.py).
            'narratives_pending': bool(analysis_result.get('narratives_pending')),
            # Stage timings of the run that produced this result (spec 04 A5)
            'perf': stored_meta.get('perf'),
            'ref': stored_meta.get('perf_ref'),
        })

        response = jsonify(response_data)
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        return response

    except Exception as e:
        return jsonify({'success': False, 'error': user_error(REQUEST_ERROR, exc=e, context='branchsight /report-data')[0]}), 500


@branchsight_bp.route('/download')
@login_required
@require_access('branchsight', 'full')
def download():
    """Download the generated reports in various formats"""
    try:
        format_type = request.args.get('format', 'excel').lower()
        job_id = request.args.get('job_id')

        if not job_id:
            return jsonify({'error': 'No analysis session found. Please run an analysis first.'}), 400

        # The role's export_formats decide, on the server (export_gate). Before
        # this the route checked app access only and served CSV and JSON to any
        # role that could open BranchSight.
        refusal = export_refusal(get_user_permissions(), format_type)
        if refusal:
            return jsonify({'error': refusal}), 403

        analysis_result = get_analysis_result_by_job_id(job_id)
        if not analysis_result and job_id in _result_fallback:
            analysis_result = _result_fallback.get(job_id)
        if not analysis_result:
            return jsonify({'error': 'No analysis data found. The analysis may have expired or failed.'}), 400
        if format_type in ('powerpoint', 'pptx'):
            # Charts and code-written notes from the stored tables only (no AI
            # text), so it does not wait for the narratives (Jay, 2026-12-10).
            from justdata.apps.branchsight.pptx_slides import deck_spec
            from justdata.shared.reporting.pptx import pptx_download
            return pptx_download('branchsight', job_id, analysis_result, deck_spec,
                                 _export_name(analysis_result.get('metadata', {}), 'pptx'))
        waiting = narratives_pending_refusal(analysis_result)
        if waiting:
            return waiting

        report_data = _as_frames(analysis_result.get('report_data', {}))
        metadata = analysis_result.get('metadata', {})

        if not report_data:
            return jsonify({'error': 'No report data available for export.'}), 400

        from justdata.shared.reporting import export_store
        store = export_store.complete(analysis_result)
        if format_type in ('excel', 'xlsx'):
            return download_excel(report_data, metadata, job_id, store)
        elif format_type == 'csv':
            return download_csv(report_data, metadata)
        elif format_type == 'json':
            return download_json(report_data, metadata)
        elif format_type == 'pdf':
            return download_pdf(report_data, metadata, analysis_result, job_id, store)
        elif format_type == 'zip':
            return download_zip(report_data, metadata, analysis_result)
        else:
            return jsonify({'error': f'Invalid format specified: {format_type}. Valid formats are: excel, pdf, powerpoint, csv, json, zip'}), 400

    except Exception as e:
        return jsonify({'success': False, 'error': user_error(
            "We couldn't build this download.", exc=e, context='branchsight /download')[0]}), 500


# Tables the workbook, CSV and PDF read as DataFrames. A result read back from
# the analysis cache holds them as lists of records.
_FRAME_KEYS = ('summary', 'by_bank', 'by_county', 'trends', 'raw_data')


def _as_frames(report_data):
    import pandas as pd
    out = dict(report_data or {})
    for key in _FRAME_KEYS:
        if isinstance(out.get(key), list):
            out[key] = pd.DataFrame(out[key])
    return out


def _export_name(metadata, ext):
    """One file-name pattern for every Sight app and format (Jay, 2026-12-10)."""
    from justdata.shared.reporting.export_names import export_filename
    return export_filename('branchsight', (metadata or {}).get('counties') or [], ext)


from justdata.apps.branchsight.comparison import METHODS as COMPARISON_METHODS, add_comparison_sheet  # noqa: E402
from justdata.apps.branchsight.lmi import methods_rows as lmi_methods_rows  # noqa: E402


def _add_methods_sheet(excel_path, metadata, report_data=None):
    """Add a Methods & Definitions sheet to an existing Excel workbook."""
    from openpyxl import load_workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    from justdata.shared.utils.versions import get_version

    wb = load_workbook(excel_path)
    ws = wb.create_sheet('Methods & Definitions')

    # Build geography string from metadata
    geography = 'Not specified'
    if metadata and 'counties' in metadata:
        counties = metadata['counties']
        if isinstance(counties, list) and counties:
            geography = ', '.join(counties)
        elif counties:
            geography = str(counties)

    # Build year range string
    years_str = 'Not specified'
    if metadata and 'years' in metadata:
        years = metadata['years']
        if isinstance(years, list) and years:
            years_str = f"{min(years)}-{max(years)}"
        elif years:
            years_str = str(years)

    rows = [
        ('Methods & Definitions', ''),
        ('', ''),
        ('Data Source', 'FDIC Summary of Deposits (SOD), from NCRC\'s BigQuery copy (branchsight.sod for the latest year, branchsight.sod_legacy for earlier years)'),
        ('Geography', geography),
        ('Years Analyzed', years_str),
        ('', ''),
        ('Definitions', ''),
        ('', ''),
        ('SOD (Summary of Deposits)', 'Annual survey of branch office deposits for all FDIC-insured institutions, collected as of June 30 each year'),
        ('HHI (Herfindahl-Hirschman Index)', 'Market concentration measure calculated as the sum of the squared deposit market shares, with each share expressed as a percentage (0 to 100). The result runs from 0 to 10,000. HHI < 1,500 = low concentration; 1,500-2,500 = moderate concentration; > 2,500 = high concentration. These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.'),
        ('Deposit Market Share', 'Institution\'s deposits as a percentage of total deposits in the geographic area'),
        ('Branch Count', 'Number of unique branch offices (FDIC branch number, uninumbr, the persistent branch identifier; the RSSD ID identifies the institution) reported in the Summary of Deposits. No service-type filter is applied'),
        ('Net Change', 'Difference in branch count between the first and last year. In the bank table, banks are matched across years on their FDIC RSSD ID, not their name'),
        ('Acquired', 'A bank\'s latest-year branches that another institution held in the first year (same FDIC branch number, UNINUMBR)'),
        ('Transferred Out', 'A bank\'s first-year branches that another institution held in the last year (same UNINUMBR)'),
        ('New to this county', 'A bank with no branches in the first year and none acquired; its count is not shown as a change'),
        ('LMI Census Tract', 'Low-to-Moderate Income census tract as defined by FFIEC: median family income below 80% of the FFIEC area median family income'),
        *lmi_methods_rows(report_data, metadata),
        ('MMCT', 'Majority-Minority Census Tract where 50% or more of the population belongs to a racial or ethnic minority group'),
        *[(f'{t} (Section 2)' if t.startswith('County,') else t, b) for t, b in COMPARISON_METHODS],
        ('', ''),
        ('Disclaimer', 'This report was generated by NCRC\'s JustData BranchSight application using publicly available FDIC Summary of Deposits data. Branch counts and deposit figures are as reported by institutions to the FDIC. This analysis is provided for informational purposes and does not constitute legal or financial advice.'),
        ('', ''),
        ('Generated', analysis_stamp(metadata)),
        ('Platform', f'JustData BranchSight {get_version("branchsight")}'),
    ]

    header_font = Font(bold=True, size=14)
    section_font = Font(bold=True, size=12)
    section_fill = PatternFill(start_color='D3D3D3', end_color='D3D3D3', fill_type='solid')
    wrap_alignment = Alignment(wrap_text=True, vertical='top')

    for row_idx, (label, value) in enumerate(rows, start=1):
        cell_a = ws.cell(row=row_idx, column=1, value=label)
        cell_b = ws.cell(row=row_idx, column=2, value=value)
        cell_b.alignment = wrap_alignment

        # Title row
        if row_idx == 1:
            cell_a.font = header_font
        # Section headers (label present, value empty, not blank spacer)
        elif label and not value:
            cell_a.font = section_font
            cell_a.fill = section_fill

    ws.column_dimensions['A'].width = 35
    ws.column_dimensions['B'].width = 90

    wb.save(excel_path)


def _workbook_bytes(report_data, metadata) -> bytes:
    tmp_fd, tmp_path = tempfile.mkstemp(suffix='.xlsx')
    os.close(tmp_fd)
    try:
        from justdata.shared.reporting.report_builder import save_excel_report
        save_excel_report(report_data, tmp_path, metadata=metadata)
        add_comparison_sheet(tmp_path, report_data)
        _add_methods_sheet(tmp_path, metadata, report_data)
        with open(tmp_path, 'rb') as f:
            return f.read()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def download_excel(report_data, metadata, job_id=None, store=False):
    """Download Excel file: built once per job and report revision, then
    served from the shared export store (export_store.py)."""
    try:
        from justdata.shared.reporting import export_store
        return export_store.send('branchsight', job_id, 'excel', lambda: _workbook_bytes(report_data, metadata),
                                 _export_name(metadata, 'xlsx'),
                                 store=store and bool(job_id))
    except Exception as e:
        return jsonify({'error': user_error("We couldn't build this download.", exc=e, context='branchsight Excel export')[0]}), 500


def download_pdf(report_data, metadata, analysis_result, job_id=None, store=False):
    """Download PDF report, from the shared export store when built before."""
    try:
        from justdata.apps.branchsight.pdf_report import generate_branchsight_pdf
        from justdata.shared.reporting import export_store

        ai_insights = analysis_result.get('ai_insights', {})
        filename = _export_name(metadata, 'pdf')
        return export_store.send('branchsight', job_id, 'pdf',
                                 lambda: generate_branchsight_pdf(report_data, metadata, ai_insights).getvalue(),
                                 filename, store=store and bool(job_id))
    except Exception as e:
        return jsonify({'error': user_error("We couldn't build this download.", exc=e, context='branchsight PDF export')[0]}), 500


def download_csv(report_data, metadata):
    """Download CSV file (summary data only)"""
    try:
        import io
        import csv

        output = io.StringIO()
        writer = csv.writer(output)

        if 'summary' in report_data and not report_data['summary'].empty:
            df = report_data['summary']
            writer.writerow(df.columns.tolist())
            for _, row in df.iterrows():
                writer.writerow(row.tolist())

        output.seek(0)

        # The byte-order mark tells Excel on Windows the file is UTF-8, so accented
        # names (Bayamón, Doña Ana) open correctly instead of garbled.
        return Response(
            '\ufeff' + output.getvalue(),
            mimetype='text/csv; charset=utf-8',
            headers={
                'Content-Disposition': f'attachment; filename=branchsight_summary_{download_stamp()}.csv'
            }
        )
    except Exception as e:
        return jsonify({'error': user_error("We couldn't build this download.", exc=e, context='branchsight CSV export')[0]}), 500


def download_json(report_data, metadata):
    """Download JSON file"""
    try:
        import numpy as np

        serialized_data = {}
        for key, df in report_data.items():
            if hasattr(df, 'to_dict'):
                df_clean = df.replace({np.nan: None})
                serialized_data[key] = df_clean.to_dict('records')
            else:
                serialized_data[key] = df

        export_data = {
            'metadata': metadata,
            'data': serialized_data
        }

        return Response(
            json.dumps(export_data, indent=2),
            mimetype='application/json',
            headers={
                'Content-Disposition': f'attachment; filename=branchsight_data_{download_stamp()}.json'
            }
        )
    except Exception as e:
        return jsonify({'error': user_error("We couldn't build this download.", exc=e, context='branchsight JSON export')[0]}), 500


def download_zip(report_data, metadata, analysis_result=None):
    """Download ZIP file with PDF and Excel"""
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            timestamp = download_stamp()
            from justdata.shared.reporting.export_names import export_filename
            counties = metadata.get('counties') or []

            zip_path = os.path.join(temp_dir, 'branchsight_reports.zip')

            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
                # Generate and add Excel file
                excel_path = os.path.join(temp_dir, 'branchsight_analysis.xlsx')
                from justdata.shared.reporting.report_builder import save_excel_report
                save_excel_report(report_data, excel_path, metadata=metadata)
                add_comparison_sheet(excel_path, report_data)
                _add_methods_sheet(excel_path, metadata, report_data)
                xlsx_filename = export_filename('branchsight', counties, 'xlsx', stamp=timestamp)
                if os.path.exists(excel_path):
                    zipf.write(excel_path, xlsx_filename)

                # Generate and add PDF file
                from justdata.apps.branchsight.pdf_report import generate_branchsight_pdf
                ai_insights = analysis_result.get('ai_insights', {}) if analysis_result else {}
                pdf_buf = generate_branchsight_pdf(report_data, metadata, ai_insights)
                pdf_filename = export_filename('branchsight', counties, 'pdf', stamp=timestamp)
                zipf.writestr(pdf_filename, pdf_buf.getvalue())

            with open(zip_path, 'rb') as f:
                zip_content = f.read()

            zip_filename = export_filename('branchsight', counties, 'zip', stamp=timestamp)
            return Response(
                zip_content,
                mimetype='application/zip',
                headers={
                    'Content-Disposition': f'attachment; filename={zip_filename}'
                }
            )
    except Exception as e:
        return jsonify({'error': user_error("We couldn't build this download.", exc=e, context='branchsight ZIP export')[0]}), 500


@branchsight_bp.route('/counties')
@login_required
@require_access('branchsight', 'limited')
def counties():
    """Return a list of all available counties"""
    try:
        counties_list = get_available_counties()
        print(f"Successfully fetched {len(counties_list)} counties")
        return jsonify(counties_list)
    except Exception as e:
        print(f"Error in counties endpoint: {e}")
        import traceback
        traceback.print_exc()
        from .data_utils import get_fallback_counties
        return jsonify(get_fallback_counties())


@branchsight_bp.route('/states')
@login_required
@require_access('branchsight', 'limited')
def states():
    """Return a list of all available states"""
    try:
        states_list = get_available_states()
        print(f"States endpoint: Returning {len(states_list)} states")
        return jsonify(states_list)
    except Exception as e:
        print(f"Error in states endpoint: {e}")
        import traceback
        traceback.print_exc()
        from .data_utils import get_fallback_states
        return jsonify(get_fallback_states())


@branchsight_bp.route('/metro-areas')
@login_required
@require_access('branchsight', 'limited')
def metro_areas():
    """Return a list of all available metro areas (CBSAs)"""
    try:
        metros_list = get_available_metro_areas()
        print(f"Metro areas endpoint: Returning {len(metros_list)} metro areas")
        return jsonify(metros_list)
    except Exception as e:
        print(f"Error in metro_areas endpoint: {e}")
        import traceback
        traceback.print_exc()
        return jsonify([])


@branchsight_bp.route('/counties-by-state/<state_code>')
@login_required
@require_access('branchsight', 'limited')
def counties_by_state(state_code):
    """Get list of counties for a specific state.

    Handles both FIPS codes (e.g., '11' for DC) and state names.
    """
    try:
        from urllib.parse import unquote
        from justdata.shared.utils.bigquery_client import get_bigquery_client

        state_code = unquote(str(state_code)).strip()
        print(f"[DEBUG] branchsight/counties-by-state called with state_code: '{state_code}'")

        client = get_bigquery_client(PROJECT_ID)

        # Check if state_code is a numeric FIPS code (2 digits) or a state name
        is_numeric_code = state_code.isdigit() and len(state_code) <= 2

        if is_numeric_code:
            # Use geoid5 to match by state FIPS code (first 2 digits of geoid5)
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
            # Use state name to match
            print(f"[DEBUG] Using state name: {state_code}")
            escaped_state_code = state_code.replace("'", "''")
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
        seen_geoids = set()

        for row in results:
            geoid5 = str(row.geoid5).zfill(5) if row.geoid5 else None

            if geoid5 and geoid5 in seen_geoids:
                continue
            if geoid5:
                seen_geoids.add(geoid5)

            state_fips = row.state_fips if hasattr(row, 'state_fips') else (geoid5[:2] if geoid5 and len(geoid5) >= 2 else None)
            county_fips = row.county_fips if hasattr(row, 'county_fips') else (geoid5[2:] if geoid5 and len(geoid5) >= 5 else None)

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
                'state_name': '' if is_dc(row.county_state) else state_name,  # DC is its own state: "District of Columbia" once
                'state_fips': state_fips,
                'county_fips': county_fips
            })

        print(f"[DEBUG] branchsight/counties-by-state: Found {len(counties)} counties for state_code: {state_code}")
        # Connecticut: label old counties and planning regions by type.
        from justdata.shared.utils.ct_geography import relabel_picker_counties
        return jsonify(relabel_picker_counties(counties))
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': user_error(REQUEST_ERROR, exc=e, context='branchsight /counties-by-state')[0]}), 500


@branchsight_bp.route('/geography-context/<geoid5>')
@login_required
@require_access('branchsight', 'limited')
def geography_context(geoid5):
    """Census tract context for the report's Geography Context table, from
    the FFIEC census data the branch flags use."""
    if not re.fullmatch(r'\d{5}', geoid5 or ''):
        return jsonify({'error': 'Invalid county.'}), 400
    try:
        return jsonify(tract_context(geoid5))
    except Exception as e:
        return jsonify({'error': user_error(REQUEST_ERROR, exc=e, context='branchsight /geography-context')[0]}), 502


@branchsight_bp.route('/health')
def health():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'app': 'branchsight',
        'version': __version__
    })
