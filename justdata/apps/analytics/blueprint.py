"""
Flask Blueprint for Analytics application.

Provides admin-only routes for viewing user activity patterns,
research activity maps, and coalition-building opportunities.
"""

from flask import Blueprint, jsonify, request, render_template, Response
from justdata.main.auth import login_required, admin_required, require_access
import io
import os
from datetime import datetime

from .bq import (
    get_user_locations,
    get_research_activity,
    get_lender_interest,
    get_coalition_opportunities,
    get_summary,
    get_user_activity_timeline,
    sync_new_events,
    force_full_sync
)

# Create blueprint
analytics_bp = Blueprint(
    'analytics',
    __name__,
    url_prefix='/analytics',
    template_folder='templates',
    static_folder='static',
    static_url_path='/static'
)

# Mapbox configuration from environment
MAPBOX_ACCESS_TOKEN = os.environ.get('MAPBOX_ACCESS_TOKEN', '')
MAPBOX_STYLE = os.environ.get('MAPBOX_STYLE', 'mapbox://styles/jedlebi/cku2skjsw2o5817r19li2o5y1')

# Base template context
BASE_CONTEXT = {
    'app_name': 'Analytics',
    'app_description': 'Internal staff analytics for JustData usage patterns and coalition opportunities',
    'app_subtitle': 'Staff Analytics Tool'
}


def get_context(breadcrumb_items=None):
    """Get template context with optional breadcrumbs."""
    ctx = BASE_CONTEXT.copy()
    if breadcrumb_items:
        ctx['breadcrumb_items'] = breadcrumb_items
    # Add Mapbox configuration for map pages
    ctx['mapbox_token'] = MAPBOX_ACCESS_TOKEN
    ctx['mapbox_style'] = MAPBOX_STYLE
    return ctx


# ============================================
# Page Routes
# ============================================

def _monitor_filters():
    """since (date), groups, apps from the query string, with the page's defaults."""
    from datetime import date as _date
    from .monitor import DEFAULT_GROUPS, DEFAULT_SINCE, ROLE_GROUPS, SIGHT_APPS
    try:
        since = _date.fromisoformat(request.args.get('since', ''))
    except ValueError:
        since = DEFAULT_SINCE
    groups = [g for g in request.args.getlist('who') if g in ROLE_GROUPS] or list(DEFAULT_GROUPS)
    app = request.args.get('app', '')
    apps = [app] if app in SIGHT_APPS else list(SIGHT_APPS)
    return since, groups, apps, app if app in SIGHT_APPS else ''


@analytics_bp.route('/')
@login_required
@require_access('analytics', 'full')
def dashboard():
    """Tester Monitor (Jay, 2026-12-01): who pulls which county in which Sight
    app, and which reports are stored. Cost is on the Pricing tab only."""
    from .monitor import APP_LABELS, ROLE_GROUPS, load_monitor
    since, groups, apps, app = _monitor_filters()
    error = None
    try:
        data = load_monitor(since, groups, apps)
    except Exception as e:  # BigQuery unavailable: show the page with the error
        print(f"[WARN] Tester Monitor: {e}")
        data, error = None, 'The usage data could not be loaded. Try Refresh in a minute.'
    breadcrumbs = [{'name': 'Analytics', 'url': '/analytics'}]
    return render_template('analytics/monitor.html', data=data, error=error, since=since.isoformat(),
                           groups=groups, app=app, app_labels=APP_LABELS, group_names=list(ROLE_GROUPS),
                           **get_context(breadcrumbs))


@analytics_bp.route('/monitor.csv')
@login_required
@require_access('analytics', 'full')
def monitor_csv():
    """The report feed as CSV, with the page's filters."""
    import csv as _csv
    from .monitor import load_monitor
    since, groups, apps, _ = _monitor_filters()
    data = load_monitor(since, groups, apps)
    out = io.StringIO()
    writer = _csv.writer(out)
    writer.writerow(['Time (ET)', 'Email', 'Role', 'App', 'County', 'Years', 'Result', 'Load time', 'Note'])
    for r in data['feed']:
        writer.writerow([r['when'], r['email'], r['role'], r['app'], r['county'], r['years'],
                         r['result'], r['load'], r['note']])
    return Response(out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=tester_monitor_{since.isoformat()}.csv'})


@analytics_bp.route('/monitor-people.csv')
@login_required
@require_access('analytics', 'full')
def monitor_people_csv():
    """Every person with a Sight app report, with the page's filters, as CSV."""
    import csv as _csv
    from .monitor import SIGHT_APPS, APP_LABELS, load_monitor
    since, groups, apps, _ = _monitor_filters()
    data = load_monitor(since, groups, apps)
    out = io.StringIO()
    writer = _csv.writer(out)
    writer.writerow(['Email', 'Role'] + [f'{APP_LABELS[a]} counties' for a in SIGHT_APPS] + ['Reports', 'Last active'])
    for p in data['people']:
        writer.writerow([p['email'], p['role']] + [p[a] for a in SIGHT_APPS] + [p['n'], p['last_label']])
    return Response(out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=people_{since.isoformat()}.csv'})


@analytics_bp.route('/monitor-counties.csv')
@login_required
@require_access('analytics', 'full')
def monitor_counties_csv():
    """Every county with a Sight app report, with the page's filters, as CSV."""
    import csv as _csv
    from .monitor import SIGHT_APPS, APP_LABELS, load_monitor
    since, groups, apps, _ = _monitor_filters()
    data = load_monitor(since, groups, apps)
    out = io.StringIO()
    writer = _csv.writer(out)
    writer.writerow(['County', 'FIPS'] + [APP_LABELS[a] for a in SIGHT_APPS] + ['Total', 'People', 'Who'])
    for c in data['counties']:
        writer.writerow([c['label'], c['fips']] + [c[a] for a in SIGHT_APPS] + [c['total'], c['people'], c['who']])
    return Response(out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=counties_{since.isoformat()}.csv'})


def _stored_filters():
    """apps, app, q, version, page from the query string for the stored-reports pages."""
    from .monitor import SIGHT_APPS
    from .stored_reports import VERSIONS
    app = request.args.get('app', '')
    app = app if app in SIGHT_APPS else ''
    version = request.args.get('version', 'all')
    return (([app] if app else list(SIGHT_APPS)), app, request.args.get('q', '').strip()[:80],
            version if version in VERSIONS else 'all', max(request.args.get('page', 1, type=int) or 1, 1))


@analytics_bp.route('/stored-reports')
@login_required
@require_access('analytics', 'full')
def stored_reports():
    """Search, filter and page through the report cache (Tester Monitor, option 3 and 4)."""
    from . import stored_reports as sr
    from .bq.client import get_bigquery_client
    from .monitor import APP_LABELS, dataset
    apps, app, q, version, page_no = _stored_filters()
    page, rows, error = None, [], None
    try:
        page = sr.load_page(get_bigquery_client(), f"justdata-ncrc.{dataset()}", apps, q, version, page_no)
        rows = sr.rows_of(page)
    except Exception as e:
        print(f"[WARN] Stored reports: {e}")
        error = 'The stored reports could not be loaded. Try again in a minute.'
    breadcrumbs = [{'name': 'Analytics', 'url': '/analytics'},
                   {'name': 'Stored reports', 'url': '/analytics/stored-reports'}]
    return render_template('analytics/stored_reports.html', page=page, rows=rows, error=error, app=app, q=q,
                           version=version, app_labels=APP_LABELS, csv_max=sr.CSV_MAX, **get_context(breadcrumbs))


@analytics_bp.route('/stored-reports.csv')
@login_required
@require_access('analytics', 'full')
def stored_reports_csv():
    """The filtered stored reports as CSV, up to CSV_MAX rows."""
    import csv as _csv
    from . import stored_reports as sr
    from .bq.client import get_bigquery_client
    from .monitor import dataset
    apps, _, q, version, _ = _stored_filters()
    page = sr.load_page(get_bigquery_client(), f"justdata-ncrc.{dataset()}", apps, q, version, 1, sr.CSV_MAX)
    out = io.StringIO()
    writer = _csv.writer(out)
    writer.writerow(['App', 'County', 'Years', 'Built (ET)', 'First built by', 'Opened', 'Last opened (ET)', 'Version'])
    for r in sr.rows_of(page):
        writer.writerow([r['app'], r['county'], r['years'], r['built'], r['by'], r['opens'], r['last'], r['state']])
    return Response(out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=stored_reports.csv'})


def _de_filters():
    """since, groups, org from the query string for the DataExplorer page."""
    from datetime import date as _date
    from .dataexplorer_usage import DEFAULT_GROUPS, DEFAULT_SINCE
    from .monitor import ROLE_GROUPS
    try:
        since = _date.fromisoformat(request.args.get('since', ''))
    except ValueError:
        since = DEFAULT_SINCE
    groups = [g for g in request.args.getlist('who') if g in ROLE_GROUPS] or list(DEFAULT_GROUPS)
    return since, groups, request.args.get('org', '').strip()[:200]


@analytics_bp.route('/dataexplorer')
@login_required
@require_access('analytics', 'full')
def dataexplorer_usage():
    """Analytics > DataExplorer (Jay, 2026-12-04): who pulls which lender and
    which place, with which filters, and where organizations overlap."""
    from . import dataexplorer_usage as deu
    from .monitor import ROLE_GROUPS
    since, groups, org = _de_filters()
    data, error = None, None
    try:
        data = deu.load(since, groups, org)
    except Exception as e:
        print(f"[WARN] DataExplorer usage: {e}")
        error = 'The DataExplorer usage could not be loaded. Try Refresh in a minute.'
    breadcrumbs = [{'name': 'Analytics', 'url': '/analytics'},
                   {'name': 'DataExplorer', 'url': '/analytics/dataexplorer'}]
    return render_template('analytics/dataexplorer_usage.html', data=data, error=error, since=since.isoformat(),
                           groups=groups, org=org, group_names=list(ROLE_GROUPS), **get_context(breadcrumbs))


@analytics_bp.route('/dataexplorer.csv')
@login_required
@require_access('analytics', 'full')
def dataexplorer_usage_csv():
    """Every DataExplorer report request with the page's filters, as CSV."""
    import csv as _csv
    from . import dataexplorer_usage as deu
    since, groups, org = _de_filters()
    data = deu.load(since, groups, org)
    out = io.StringIO()
    writer = _csv.writer(out)
    writer.writerow(['Time (ET)', 'Email', 'Organization', 'Role', 'Report', 'Lender or place', 'Detail',
                     'Filters', 'Result'])
    for r in data['feed']:
        writer.writerow([r['when'], r['email'], r['org'], r['role'], r['type'], r['subject'], r['sub'],
                         '; '.join(r['tags']), r['result']])
    return Response(out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=dataexplorer_usage_{since.isoformat()}.csv'})


@analytics_bp.route('/legacy')
@login_required
@require_access('analytics', 'full')
def legacy_dashboard():
    """The former analytics dashboard (GA4 and production usage), kept for reference."""
    # Trigger incremental sync on dashboard load (rate-limited to once per hour)
    try:
        sync_result = sync_new_events()
        if sync_result.get('synced_count', 0) > 0:
            print(f"[INFO] Analytics: Synced {sync_result['synced_count']} new events on dashboard load")
    except Exception as e:
        print(f"[WARN] Analytics: Sync check failed: {e}")

    breadcrumbs = [{'name': 'Analytics', 'url': '/analytics'}]
    return render_template('analytics/dashboard.html', **get_context(breadcrumbs))


@analytics_bp.route('/user-map')
@login_required
@require_access('analytics', 'full')
def user_map():
    """User locations map view."""
    breadcrumbs = [
        {'name': 'Analytics', 'url': '/analytics'},
        {'name': 'Report Locations', 'url': '/analytics/user-map'}
    ]
    return render_template('analytics/user_map.html', **get_context(breadcrumbs))


@analytics_bp.route('/research-map')
@login_required
@require_access('analytics', 'full')
def research_map():
    """Research activity map view."""
    breadcrumbs = [
        {'name': 'Analytics', 'url': '/analytics'},
        {'name': 'Research Activity', 'url': '/analytics/research-map'}
    ]
    return render_template('analytics/research_map.html', **get_context(breadcrumbs))


@analytics_bp.route('/lender-map')
@login_required
@require_access('analytics', 'full')
def lender_map():
    """Lender interest map view."""
    breadcrumbs = [
        {'name': 'Analytics', 'url': '/analytics'},
        {'name': 'Lender Interest', 'url': '/analytics/lender-map'}
    ]
    return render_template('analytics/lender_map.html', **get_context(breadcrumbs))


@analytics_bp.route('/coalitions')
@login_required
@require_access('analytics', 'full')
def coalitions():
    """Coalition opportunities table view."""
    breadcrumbs = [
        {'name': 'Analytics', 'url': '/analytics'},
        {'name': 'Coalitions', 'url': '/analytics/coalitions'}
    ]
    return render_template('analytics/coalitions.html', **get_context(breadcrumbs))


@analytics_bp.route('/users')
@login_required
@require_access('analytics', 'full')
def users():
    """Users tab view."""
    breadcrumbs = [
        {'name': 'Analytics', 'url': '/analytics'},
        {'name': 'Users', 'url': '/analytics/users'}
    ]
    return render_template('analytics/users.html', **get_context(breadcrumbs))


@analytics_bp.route('/costs')
@login_required
@require_access('analytics', 'full')
def costs():
    """BigQuery costs monitoring view."""
    breadcrumbs = [
        {'name': 'Analytics', 'url': '/analytics'},
        {'name': 'Costs', 'url': '/analytics/costs'}
    ]
    return render_template('analytics/costs.html', **get_context(breadcrumbs))


# ============================================
# API Routes
# ============================================

@analytics_bp.route('/api/summary')
@login_required
@require_access('analytics', 'full')
def api_summary():
    """Get summary metrics for dashboard."""
    try:
        days = request.args.get('days', 90, type=int)
        data = get_summary(days=days)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/user-locations')
@login_required
@require_access('analytics', 'full')
def api_user_locations():
    """Get user location clusters."""
    try:
        days = request.args.get('days', 90, type=int)
        state = request.args.get('state', None)
        # User type filtering
        user_types = request.args.getlist('user_types')
        exclude_user_types = request.args.getlist('exclude_user_types')
        data = get_user_locations(
            days=days,
            state=state,
            user_types=user_types if user_types else None,
            exclude_user_types=exclude_user_types if exclude_user_types else None
        )
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/research-activity')
@login_required
@require_access('analytics', 'full')
def api_research_activity():
    """Get research activity by county."""
    try:
        days = request.args.get('days', 90, type=int)
        app = request.args.get('app', None)
        state = request.args.get('state', None)
        # User type filtering
        user_types = request.args.getlist('user_types')
        exclude_user_types = request.args.getlist('exclude_user_types')
        data = get_research_activity(
            days=days,
            app=app,
            state=state,
            user_types=user_types if user_types else None,
            exclude_user_types=exclude_user_types if exclude_user_types else None
        )
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/lender-interest')
@login_required
@require_access('analytics', 'full')
def api_lender_interest():
    """Get lender interest data."""
    try:
        days = request.args.get('days', 90, type=int)
        min_users = request.args.get('min_users', 1, type=int)
        # User type filtering
        user_types = request.args.getlist('user_types')
        exclude_user_types = request.args.getlist('exclude_user_types')
        data = get_lender_interest(
            days=days,
            min_users=min_users,
            user_types=user_types if user_types else None,
            exclude_user_types=exclude_user_types if exclude_user_types else None
        )
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/coalition-opportunities')
@login_required
@require_access('analytics', 'full')
def api_coalition_opportunities():
    """Get coalition-building opportunities."""
    try:
        days = request.args.get('days', 90, type=int)
        min_users = request.args.get('min_users', 3, type=int)
        entity_type = request.args.get('entity_type', None)
        state = request.args.get('state', None)
        data = get_coalition_opportunities(
            days=days,
            min_users=min_users,
            entity_type=entity_type,
            state=state
        )
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/entity-users')
@login_required
@require_access('analytics', 'full')
def api_entity_users():
    """Get users researching a specific entity (county or lender)."""
    try:
        from .bq import get_entity_users
        entity_type = request.args.get('entity_type')
        entity_id = request.args.get('entity_id')
        days = request.args.get('days', 90, type=int)

        if not entity_type or not entity_id:
            return jsonify({'success': False, 'error': 'entity_type and entity_id are required'}), 400

        data = get_entity_users(
            entity_type=entity_type,
            entity_id=entity_id,
            days=days
        )
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/timeline')
@login_required
@require_access('analytics', 'full')
def api_timeline():
    """Get activity timeline data."""
    try:
        days = request.args.get('days', 30, type=int)
        data = get_user_activity_timeline(days=days)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/lender-interest/<lender_id>')
@login_required
@require_access('analytics', 'full')
def lender_detail(lender_id):
    """Lender detail page showing reports and researchers for a specific lender."""
    breadcrumbs = [
        {'name': 'Analytics', 'url': '/analytics'},
        {'name': 'Lender Interest', 'url': '/analytics/lender-map'},
        {'name': 'Lender Details', 'url': f'/analytics/lender-interest/{lender_id}'}
    ]
    return render_template('analytics/lender_detail.html', lender_id=lender_id, **get_context(breadcrumbs))


@analytics_bp.route('/api/lender-detail/<lender_id>')
@login_required
@require_access('analytics', 'full')
def api_lender_detail(lender_id):
    """Get detailed data for a specific lender including reports and researchers."""
    try:
        from .bq import get_lender_detail
        days = request.args.get('days', 90, type=int)
        data = get_lender_detail(lender_id=lender_id, days=days)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/users')
@login_required
@require_access('analytics', 'full')
def api_users():
    """Get list of users with activity summary."""
    try:
        from .bq import get_users
        days = request.args.get('days', 90, type=int)
        search = request.args.get('search', None)
        data = get_users(days=days, search=search)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/users/<user_id>/activity')
@login_required
@require_access('analytics', 'full')
def api_user_activity(user_id):
    """Get detailed activity for a specific user."""
    try:
        from .bq import get_user_activity
        days = request.args.get('days', 90, type=int)
        data = get_user_activity(user_id=user_id, days=days)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/user-types')
@login_required
@require_access('analytics', 'full')
def api_user_types():
    """Get list of distinct user types for filtering."""
    try:
        from .bq import get_bigquery_client, EVENTS_TABLE
        from .bq.client import run_query
        client = get_bigquery_client()
        query = f"""
            SELECT DISTINCT user_type
            FROM `{EVENTS_TABLE}`
            WHERE user_type IS NOT NULL
            ORDER BY user_type
        """
        results = run_query(client, query).result()
        user_types = [row.user_type for row in results if row.user_type]
        return jsonify({'success': True, 'data': user_types})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/health')
def health():
    """Health check endpoint."""
    return jsonify({'status': 'healthy', 'app': 'analytics'})


@analytics_bp.route('/api/costs')
@login_required
@require_access('analytics', 'full')
def api_costs():
    """
    Get BigQuery cost summary for the cost monitoring dashboard.

    Query params:
        days: Number of days to look back (default 30)
        env: all (default) or an env label (production, testing, local)

    Returns:
        JSON with cost breakdown by app, daily costs, and totals.
    """
    try:
        from .bq import get_cost_summary
        days = request.args.get('days', 30, type=int)
        skip_cache = request.args.get('refresh', '').strip() == '1'
        env = request.args.get('env', 'all')
        data = get_cost_summary(days=days, skip_cache=skip_cache, env=env)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/ai-costs')
@login_required
@require_access('analytics', 'full')
def api_ai_costs():
    """
    Get AI API cost summary (Claude usage).
    
    Query params:
        days: Number of days to look back (default 30)
    
    Returns:
        JSON with AI cost breakdown by app, model, and totals.
    """
    try:
        from justdata.shared.analysis.ai_provider import get_ai_usage_summary
        days = request.args.get('days', 30, type=int)
        data = get_ai_usage_summary(days=days)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/force-sync', methods=['POST'])
@login_required
@admin_required
def api_force_sync():
    """
    Force a full sync of usage_log data to analytics events table.
    
    Admin only. Use this to populate the analytics maps (Report Locations, 
    Lender Interest) with historical data from usage_log.
    
    POST /analytics/api/force-sync
    
    Returns:
        JSON with synced_count and status
    """
    try:
        result = force_full_sync()
        if 'error' in result:
            return jsonify({'success': False, 'error': result['error']}), 500
        return jsonify({
            'success': True,
            'synced_count': result.get('synced_count', 0),
            'last_sync': result.get('last_sync'),
            'message': f"Synced {result.get('synced_count', 0)} events from usage_log"
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/lookup-county-fips')
@login_required
@require_access('analytics', 'full')
def api_lookup_county_fips():
    """
    Look up county FIPS code from county name and state.
    
    Query params:
        county_name: County name (e.g., "O'Brien County")
        state: State name (e.g., "Iowa")
    
    Returns:
        JSON with county_fips if found.
    """
    try:
        from .bq import get_county_centroids
        
        county_name = request.args.get('county_name', '').strip()
        state = request.args.get('state', '').strip()
        
        if not county_name or not state:
            return jsonify({'success': False, 'error': 'county_name and state required'}), 400
        
        # Get centroids which include name -> FIPS mapping
        centroids = get_county_centroids()
        by_name = centroids.get('by_name', {})
        
        # Try exact match first
        lookup_key = f"{county_name}, {state}".lower()
        if lookup_key in by_name:
            return jsonify({'success': True, 'county_fips': by_name[lookup_key]})
        
        # Try without "County" suffix
        county_name_clean = county_name.replace(' County', '').replace(' county', '')
        lookup_key = f"{county_name_clean}, {state}".lower()
        if lookup_key in by_name:
            return jsonify({'success': True, 'county_fips': by_name[lookup_key]})
        
        # Try partial match
        for key, fips in by_name.items():
            if county_name_clean.lower() in key and state.lower() in key:
                return jsonify({'success': True, 'county_fips': fips})
        
        return jsonify({'success': False, 'error': 'County not found'})
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@analytics_bp.route('/api/export')
@login_required
@require_access('analytics', 'full')
def api_export():
    """
    Export analytics data to Excel with multiple joinable sheets.

    Sheets:
    - Events: All events (fact table) with user_id, county_fips, lender_id
    - Users: User profiles with user_id as key
    - Counties: County summary with county_fips as key
    - Lenders: Lender summary with lender_id as key
    - Coalitions: Coalition opportunities

    All sheets are joinable via common keys for AI/offline analysis.
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter
        from .bq import (
            get_bigquery_client, EVENTS_TABLE, get_users,
            get_coalition_opportunities, get_entity_users
        )
        from .bq.client import run_query

        days = request.args.get('days', 90, type=int)

        # Create workbook
        wb = Workbook()

        # Style definitions
        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1E3D5C", end_color="1E3D5C", fill_type="solid")
        header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        thin_border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin')
        )

        def style_header(ws):
            """Apply header styling to first row."""
            for cell in ws[1]:
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_alignment
                cell.border = thin_border

        def auto_width(ws):
            """Auto-adjust column widths."""
            for column in ws.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if cell.value:
                            max_length = max(max_length, len(str(cell.value)))
                    except:
                        pass
                ws.column_dimensions[column_letter].width = min(max_length + 2, 50)

        # Get BigQuery client
        client = get_bigquery_client()

        # ============================================
        # Sheet 1: Events (Fact Table)
        # ============================================
        ws_events = wb.active
        ws_events.title = "Events"

        # Query all events
        cutoff_clause = f"AND event_timestamp >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY)" if days > 0 else ""
        events_query = f"""
            SELECT
                event_id,
                event_timestamp,
                event_name AS app_name,
                user_id,
                county_fips,
                county_name,
                state,
                lender_id,
                lender_name
            FROM `{EVENTS_TABLE}`
            WHERE 1=1 {cutoff_clause}
            ORDER BY event_timestamp DESC
            LIMIT 10000
        """
        events_results = list(run_query(client, events_query, {'days': int(days)}).result())

        # Write headers
        event_headers = ["event_id", "event_timestamp", "app_name", "user_id",
                        "county_fips", "county_name", "state", "lender_id", "lender_name"]
        ws_events.append(event_headers)
        style_header(ws_events)

        # Write data
        for row in events_results:
            ws_events.append([
                row.event_id,
                row.event_timestamp.isoformat() if row.event_timestamp else None,
                row.app_name,
                row.user_id,
                row.county_fips,
                row.county_name,
                row.state,
                row.lender_id,
                row.lender_name
            ])

        auto_width(ws_events)

        # ============================================
        # Sheet 2: Users (Dimension Table)
        # ============================================
        ws_users = wb.create_sheet("Users")

        # Query unique users with enrichment from Firestore
        users_data = get_users(days=days)

        user_headers = ["user_id", "user_email", "user_type", "organization_name",
                       "total_reports", "counties_researched", "lenders_researched",
                       "first_activity", "last_activity"]
        ws_users.append(user_headers)
        style_header(ws_users)

        for user in users_data:
            ws_users.append([
                user.get('user_id'),
                user.get('user_email'),
                user.get('user_type'),
                user.get('organization_name'),
                user.get('total_reports', 0),
                user.get('counties_researched', 0),
                user.get('lenders_researched', 0),
                user.get('first_activity'),
                user.get('last_activity')
            ])

        auto_width(ws_users)

        # ============================================
        # Sheet 3: Counties (Dimension Table)
        # ============================================
        ws_counties = wb.create_sheet("Counties")

        counties_query = f"""
            SELECT
                county_fips,
                county_name,
                state,
                COUNT(*) as total_reports,
                COUNT(DISTINCT user_id) as unique_users,
                MAX(event_timestamp) as last_activity
            FROM `{EVENTS_TABLE}`
            WHERE county_fips IS NOT NULL {cutoff_clause}
            GROUP BY county_fips, county_name, state
            ORDER BY total_reports DESC
        """
        counties_results = list(run_query(client, counties_query, {'days': int(days)}).result())

        county_headers = ["county_fips", "county_name", "state", "total_reports",
                         "unique_users", "last_activity"]
        ws_counties.append(county_headers)
        style_header(ws_counties)

        for row in counties_results:
            ws_counties.append([
                row.county_fips,
                row.county_name,
                row.state,
                row.total_reports,
                row.unique_users,
                row.last_activity.isoformat() if row.last_activity else None
            ])

        auto_width(ws_counties)

        # ============================================
        # Sheet 4: Lenders (Dimension Table)
        # ============================================
        ws_lenders = wb.create_sheet("Lenders")

        lenders_query = f"""
            SELECT
                lender_id,
                lender_name,
                COUNT(*) as total_reports,
                COUNT(DISTINCT user_id) as unique_users,
                COUNT(DISTINCT state) as states_researching,
                MAX(event_timestamp) as last_activity
            FROM `{EVENTS_TABLE}`
            WHERE lender_id IS NOT NULL {cutoff_clause}
            GROUP BY lender_id, lender_name
            ORDER BY total_reports DESC
        """
        lenders_results = list(run_query(client, lenders_query, {'days': int(days)}).result())

        lender_headers = ["lender_id", "lender_name", "total_reports",
                         "unique_users", "states_researching", "last_activity"]
        ws_lenders.append(lender_headers)
        style_header(ws_lenders)

        for row in lenders_results:
            ws_lenders.append([
                row.lender_id,
                row.lender_name,
                row.total_reports,
                row.unique_users,
                row.states_researching,
                row.last_activity.isoformat() if row.last_activity else None
            ])

        auto_width(ws_lenders)

        # ============================================
        # Sheet 5: Coalitions (Analysis Table)
        # ============================================
        ws_coalitions = wb.create_sheet("Coalitions")

        coalitions_data = get_coalition_opportunities(days=days, min_users=2)

        coalition_headers = ["entity_type", "entity_id", "entity_name", "unique_users",
                            "unique_organizations", "organizations", "researcher_states"]
        ws_coalitions.append(coalition_headers)
        style_header(ws_coalitions)

        for item in coalitions_data:
            orgs = item.get('organizations', [])
            states = item.get('researcher_states', [])
            ws_coalitions.append([
                item.get('entity_type'),
                item.get('entity_id'),
                item.get('entity_name'),
                item.get('unique_users', 0),
                item.get('unique_organizations', 0),
                "; ".join(orgs) if orgs else None,
                "; ".join(states) if states else None
            ])

        auto_width(ws_coalitions)

        # ============================================
        # Sheet 6: Data Dictionary
        # ============================================
        ws_dict = wb.create_sheet("Data Dictionary")

        dict_headers = ["Sheet", "Column", "Description", "Join Key"]
        ws_dict.append(dict_headers)
        style_header(ws_dict)

        dictionary = [
            ("Events", "event_id", "Unique identifier for each report generation event", ""),
            ("Events", "event_timestamp", "When the report was generated (ISO 8601)", ""),
            ("Events", "app_name", "Application used (lendsight_report, bizsight_report, etc.)", ""),
            ("Events", "user_id", "Firebase user ID", "→ Users.user_id"),
            ("Events", "county_fips", "5-digit FIPS code for county researched", "→ Counties.county_fips"),
            ("Events", "county_name", "Name of county researched", ""),
            ("Events", "state", "State abbreviation", ""),
            ("Events", "lender_id", "LEI or unique lender identifier", "→ Lenders.lender_id"),
            ("Events", "lender_name", "Name of lender researched", ""),
            ("Users", "user_id", "Firebase user ID (primary key)", ""),
            ("Users", "user_email", "User email address", ""),
            ("Users", "user_type", "User category (member, registered, institutional, etc.)", ""),
            ("Users", "organization_name", "User's organization", ""),
            ("Users", "total_reports", "Total reports generated by this user", ""),
            ("Users", "counties_researched", "Number of unique counties researched", ""),
            ("Users", "lenders_researched", "Number of unique lenders researched", ""),
            ("Counties", "county_fips", "5-digit FIPS code (primary key)", ""),
            ("Counties", "county_name", "County name", ""),
            ("Counties", "state", "State abbreviation", ""),
            ("Counties", "total_reports", "Total reports for this county", ""),
            ("Counties", "unique_users", "Number of unique users researching this county", ""),
            ("Lenders", "lender_id", "LEI or unique identifier (primary key)", ""),
            ("Lenders", "lender_name", "Lender name", ""),
            ("Lenders", "total_reports", "Total reports for this lender", ""),
            ("Lenders", "unique_users", "Number of unique users researching this lender", ""),
            ("Lenders", "states_researching", "Number of states with researchers interested", ""),
            ("Coalitions", "entity_type", "Type of entity (county or lender)", ""),
            ("Coalitions", "entity_id", "county_fips or lender_id", "→ Counties or Lenders"),
            ("Coalitions", "unique_users", "Users researching this entity (coalition potential)", ""),
            ("Coalitions", "organizations", "Organizations involved (semicolon-separated)", ""),
        ]

        for row in dictionary:
            ws_dict.append(row)

        auto_width(ws_dict)

        # Save to bytes buffer
        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)

        # Generate filename
        date_str = datetime.now().strftime("%Y-%m-%d")
        period_str = f"{days}d" if days > 0 else "all-time"
        filename = f"analytics-export-{period_str}-{date_str}.xlsx"

        return Response(
            buffer.getvalue(),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


from .pricing_routes import register_pricing_routes  # noqa: E402  (the Pricing tab routes live in their own module)
register_pricing_routes(analytics_bp, get_context)
