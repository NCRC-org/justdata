#!/usr/bin/env python3
"""
BranchSight core analysis logic - FULLY FUNCTIONAL.
Adapted from ncrc-test-apps branchsight.
"""

import os

import pandas as pd
from typing import Dict
from datetime import datetime, timezone
from .config import SOD_YEARS
from .data_utils import find_exact_county_match, execute_branch_query
from .comparison import build_comparison
from justdata.shared.reporting.report_builder import build_report
from justdata.shared.utils.error_ref import GENERIC_ERROR
from justdata.shared.utils.geo_data import place_label
from justdata.shared.analysis.narrative.deferred import attach_deferred, json_inputs, narratives_now_or_later
from justdata.shared.utils.perf import perf_stages, start_perf, timed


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
    from .data_utils import expand_state_to_counties, expand_metro_to_counties

    # Parse years
    if years_str.lower() == "all":
        years = list(SOD_YEARS)
    else:
        years = [int(y.strip()) for y in years_str.split(",") if y.strip().isdigit()]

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
        'branch_report.sql'
    )
    try:
        with open(sql_template_path, 'r') as f:
            return f.read().strip()
    except FileNotFoundError:
        raise Exception(f"SQL template not found at {sql_template_path}")


def rebuild_narratives(inputs: Dict) -> Dict:
    """The narratives of a stored run, written again from the inputs stored
    with its tables (shared/utils/staged_results.py)."""
    from .analysis import BranchSightAnalyzer, build_narratives
    report_data = dict(inputs['report_data'])
    if report_data.get('comparison') and 'comparison_metro' in inputs:
        report_data['comparison'] = {**report_data['comparison'], 'metro': inputs['comparison_metro']}
    return build_narratives(report_data, inputs['counties'], [int(y) for y in inputs['years']],
                            BranchSightAnalyzer())


def _start_comparison(counties, years):
    """Start Section 2's query in a thread: (future, geoid5) or None."""
    if len(counties) != 1:
        return None
    from concurrent.futures import ThreadPoolExecutor
    from .data_utils import area_comparison_sums, geoid5_for_county

    def run():
        geoid5 = geoid5_for_county(counties[0])
        return (geoid5, area_comparison_sums(geoid5, max(int(y) for y in years))) if geoid5 else (geoid5, {})
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(run)
    pool.shutdown(wait=False)
    return future


def _finish_comparison(future, report_data, counties, years):
    """The comparison for report_data['comparison'], or None."""
    if future is None:
        return None
    try:
        geoid5, sums = future.result(timeout=120)
        summary = report_data.get('summary')
        rows = summary.to_dict('records') if hasattr(summary, 'to_dict') else list(summary or [])
        return build_comparison(sums, rows, years, counties[0], geoid5)
    except Exception as e:
        print(f"[WARNING] County comparison left out: {type(e).__name__}: {e}")
        return None


def run_analysis(counties_str: str, years_str: str, run_id: str = None, progress_tracker=None,
                 selection_type: str = 'county', state_code: str = None, metro_code: str = None,
                 defer_narratives: bool = False) -> Dict:
    """
    Run analysis for web interface - FULL IMPLEMENTATION.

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
    perf_ref = start_perf('branchsight')
    try:
        # Initialize progress
        if progress_tracker:
            progress_tracker.update_progress('initializing')

        # Parse parameters with selection context
        counties, years = parse_web_parameters(counties_str, years_str, selection_type, state_code, metro_code)

        if progress_tracker:
            progress_tracker.update_progress('parsing_params')

        if not counties:
            return {'success': False, 'error': 'No counties provided'}

        if not years:
            return {'success': False, 'error': 'No years provided'}

        # Resolve each picked county to its exact county_state once.
        if progress_tracker:
            progress_tracker.update_progress('preparing_data')

        clarified_counties = []
        with timed('bq:county_match'):
            for county in counties:
                matches = find_exact_county_match(county)
                if not matches:
                    return {'success': False, 'error': 'No data found for the specified parameters'}
                clarified_counties.extend(matches)

        sql_template = load_sql_template()

        if progress_tracker:
            progress_tracker.update_progress('querying_data', 30, 'Querying federal records')

        # One job per county covers every year (branchsight.sod for the latest
        # year, sod_legacy before it).
        # Section 2's county comparison (one county only) runs beside the
        # branch query, so it adds no wait (Jay, 2026-12-10). It never stops
        # the report: on failure the section is left out.
        comparison_future = _start_comparison(clarified_counties, years)
        # LMI in dollars and the metro's counties (Jay, 2026-12-10): beside
        # the branch query too; on failure the text is left out.
        from . import lmi as _lmi
        lmi_future = _lmi.start(clarified_counties, years)
        # Share of population by tract type for Table 1 (Jay, 2026-12-14): beside the branch query too.
        from . import population as _population
        population_future = _population.start(clarified_counties)

        all_results = []
        try:
            with timed('bq:branch_report'):
                for idx, county in enumerate(clarified_counties, 1):
                    all_results.extend(execute_branch_query(sql_template, county, years))
                    if progress_tracker:
                        progress_tracker.update_query_progress(idx, len(clarified_counties))
        except Exception as e:
            print(f"Branch query failed for {clarified_counties}: {e}")
            return {'success': False, 'error': GENERIC_ERROR, 'exception': e}

        if not all_results:
            # No branch in any year: the only county BranchSight does not run
            # for (Jay, 2026-12-07).
            from justdata.shared.core.minimum_data import no_branches
            place = place_label(clarified_counties[0]) if len(clarified_counties) == 1 else 'the selected counties'
            return {'success': False, 'error': no_branches(place, min(years), max(years)),
                    'too_little_data': True}

        # Build report
        if progress_tracker:
            progress_tracker.update_progress('processing_data')

        print(f"\nBuilding report with {len(all_results)} records...")
        with timed('build_report'):
            report_data = build_report(all_results, clarified_counties, years)
        with timed('bq:area_comparison'):
            report_data['comparison'] = _finish_comparison(comparison_future, report_data, clarified_counties, years)
        with timed('bq:lmi_definition'):
            report_data[_lmi.KEY] = _lmi.finish(lmi_future, years)
        with timed('bq:population_share'):
            report_data[_population.KEY] = _population.finish(population_future)

        # The workbook is built on download from the stored result.
        if progress_tracker:
            progress_tracker.update_progress('building_report', message='Aggregating results')

        # Narrative (Jay, 2026-12-04): code writes the Key Findings and every
        # section from templates built on the tables above; the model writes
        # the overview only, from a fact list, validated, retried once, then
        # replaced by the template overview. One model call per report, two
        # at most.
        if progress_tracker:
            progress_tracker.update_progress('generating_ai')
        ai_insights = {}
        later = None
        try:
            from .analysis import BranchSightAnalyzer, build_narratives
            analyzer = None
            try:
                analyzer = BranchSightAnalyzer()
            except Exception as init_error:
                # No key, AI switched off or no client: the sections are still
                # written; the overview uses its template.
                print(f"[INFO] Overview uses its template (AI unavailable: {type(init_error).__name__})")
            # defer_narratives: return once the tables are built; the model's
            # narratives are written later (shared/analysis/narrative/deferred.py).
            ai_insights, later = narratives_now_or_later(
                lambda a: build_narratives(report_data, clarified_counties, years, a),
                analyzer, 'narrative:all', defer_narratives,
                inputs=lambda: json_inputs({'report_data': {k: v for k, v in report_data.items() if k != 'raw_data'},
                                            'counties': clarified_counties, 'years': years,
                                            # Section 2's metro, as BizSight's narrative_input carries it.
                                            'comparison_metro': (report_data.get('comparison') or {}).get('metro')}))
        except Exception as e:
            import traceback
            print(f"[ERROR] Narrative failed: {type(e).__name__}")
            traceback.print_exc()
            ai_insights = {'key_findings': None, 'table_narratives': {}}

        if progress_tracker:
            progress_tracker.update_progress('finalizing', 98, 'Aggregating results')
        print("Analysis completed successfully!")

        # The blueprint marks the job complete after the result is stored, so
        # "done" never reaches the page before /report-data can serve it.

        return attach_deferred({
            'success': True,
            'report_data': report_data,
            'ai_insights': ai_insights,
            'metadata': {
                'counties': [place_label(c) for c in clarified_counties],  # display names; queries used the stored keys
                'years': years,
                'total_records': len(all_results),
                'comparison_metro': (report_data.get('comparison') or {}).get('metro'),
                # Stored with the metadata, which the cache keeps for every app.
                _lmi.KEY: report_data.get(_lmi.KEY),
                'generated_at': datetime.now(timezone.utc).isoformat(),
                'perf': perf_stages(),
                'perf_ref': perf_ref,
            },
            'message': f'Analysis completed successfully. Generated reports for {len(clarified_counties)} counties and {len(years)} years.',
            'counties': clarified_counties,
            'years': years,
            'records': len(all_results),
        }, later)

    except Exception as e:
        # The blueprint logs the exception under a reference; users see GENERIC_ERROR.
        return {'success': False, 'error': GENERIC_ERROR, 'exception': e}
