"""Full-list downloads for the Sight apps tab: every person and every county, with the page's filters.
Kept out of blueprint.py to stay under the file size limit (like pricing_routes.py).
The tables on the page show the top 10; these CSVs have everyone. No cost columns."""
import csv
import io

from flask import Response
from justdata.main.auth import login_required, require_access


def register_monitor_downloads(bp, monitor_filters):
    """Add /monitor-people.csv and /monitor-counties.csv to the analytics blueprint.
    monitor_filters() returns (since, groups, apps, app) from the query string."""

    @bp.route('/monitor-people.csv')
    @login_required
    @require_access('analytics', 'full')
    def monitor_people_csv():
        """Every person with a Sight app report, with the page's filters, as CSV."""
        from .monitor import APP_LABELS, SIGHT_APPS, load_monitor
        since, groups, apps, _ = monitor_filters()
        data = load_monitor(since, groups, apps)
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(['Email', 'Role'] + [f'{APP_LABELS[a]} counties' for a in SIGHT_APPS] + ['Reports', 'Last active'])
        for p in data['people']:
            writer.writerow([p['email'], p['role']] + [p[a] for a in SIGHT_APPS] + [p['n'], p['last_label']])
        return Response(out.getvalue(), mimetype='text/csv',
                        headers={'Content-Disposition': f'attachment; filename=people_{since.isoformat()}.csv'})

    @bp.route('/monitor-counties.csv')
    @login_required
    @require_access('analytics', 'full')
    def monitor_counties_csv():
        """Every county with a Sight app report, with the page's filters, as CSV."""
        from .monitor import APP_LABELS, SIGHT_APPS, load_monitor
        since, groups, apps, _ = monitor_filters()
        data = load_monitor(since, groups, apps)
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(['County', 'FIPS'] + [APP_LABELS[a] for a in SIGHT_APPS] + ['Total', 'People', 'Who'])
        for c in data['counties']:
            writer.writerow([c['label'], c['fips']] + [c[a] for a in SIGHT_APPS] + [c['total'], c['people'], c['who']])
        return Response(out.getvalue(), mimetype='text/csv',
                        headers={'Content-Disposition': f'attachment; filename=counties_{since.isoformat()}.csv'})
