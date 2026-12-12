"""The Pricing tab routes of the analytics app (kept out of blueprint.py to stay under the file size limit)."""

from flask import Response, jsonify, render_template, request
from justdata.main.auth import login_required, require_access


def register_pricing_routes(bp, get_context):
    """Add /pricing and /api/pricing to the analytics blueprint."""

    @bp.route('/pricing')
    @login_required
    @require_access('analytics', 'full')
    def pricing():
        """What JustData costs per report: BigQuery and AI, by app, with reconciliation."""
        from jinja2 import TemplateNotFound
        breadcrumbs = [
            {'name': 'Analytics', 'url': '/analytics'},
            {'name': 'Pricing', 'url': '/analytics/pricing'}
        ]
        try:
            return render_template('analytics/pricing.html', **get_context(breadcrumbs))
        except TemplateNotFound:
            # The page template ships separately; the data is at /analytics/api/pricing.
            return Response('<!DOCTYPE html><title>Pricing</title><p>The Pricing page is not installed yet. '
                            'The data is at <a href="/analytics/api/pricing">/analytics/api/pricing</a>.</p>',
                            mimetype='text/html')


    @bp.route('/api/pricing')
    @login_required
    @require_access('analytics', 'full')
    def api_pricing():
        """
        Cost of each original run (BigQuery and AI) by app, with 30, 60 and 90 day
        totals and averages, per-report detail and a billing reconciliation.

        Query params:
            env: all (default), production or testing
            skip_cache: 1 to bypass the five minute cache
        """
        try:
            from .bq.queries.pricing import clean_env, get_pricing
            env = clean_env(request.args.get('env', 'all'))
            skip_cache = request.args.get('skip_cache', '').strip() in ('1', 'true')
            return jsonify({'success': True, 'data': get_pricing(env=env, skip_cache=skip_cache)})
        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': 'The pricing data could not be loaded.'}), 500
