"""
Main Flask application for JustData.
Serves as the central entry point with all sub-apps as blueprints.
"""

from flask import Flask, g, render_template, session, request, jsonify, send_from_directory, redirect
from werkzeug.middleware.proxy_fix import ProxyFix
from justdata.main.auth import (
    get_user_type, set_user_type, get_app_access, get_access_row, get_user_permissions,
    auth_bp, init_firebase, get_current_user, is_authenticated, is_privileged_user,
    login_required, admin_required
)
from justdata.main.auth.access_overlay import is_tester, is_early_access_site, testing_gate_admits
from justdata.main.config import MainConfig
from justdata.shared.web.app_factory import resolve_secret_key
import os
import re


# Paths that don't require privileged access
EXEMPT_PATHS = [
    '/health',
    '/favicon.ico',
    '/robots.txt',  # Crawl rules (main/crawl_rules.py); public on every deploy
    '/sitemap.xml',
    '/static/',
    '/shared/',
    '/api/auth/',  # Auth routes for login/logout
    '/verify-email',  # An unverified password account has no session yet (spec 08)
    '/api/platform-stats',  # Public homepage stats (no auth; avoids 127.0.0.1 vs localhost cookie mismatch)
    '/mergermeter/api/generate',  # API key auth, not Firebase — used by codebot
    '/mergermeter/api/search-banks-ext',  # API key auth — used by codebot for entity resolution
    '/s/',  # Public share links: read-only stored reports (shared/sharing/blueprint.py), no sign-in
    # Support chat (main/support). On only when real Slack credentials are present. The chat routes
    # require a signed-in user of any role themselves; /support/slack/events is
    # authenticated by Slack's request signature, not a session.
    '/support/',
    # Cloud Tasks follow-up for an emailed DataExplorer report: authenticated by a header
    # signed with the site's key, not a session (apps/dataexplorer/report_email.py).
    '/dataexplorer/internal/follow-report',
    # Cloud Scheduler's daily access grants job: authenticated by its own token header, not a session
    # (main/access_grants/blueprint.py).
    '/internal/access-grants/',
]

# App health pages: the uptime monitor reads these without signing in. Matched
# exactly, so nothing beneath or beside them opens. They return only status,
# app name and version.
APP_HEALTH_PATHS = frozenset(
    f'/{name}/health'
    for name in ('lendsight', 'bizsight', 'branchsight', 'dataexplorer', 'mergermeter', 'branchmapper')
)


# Error references are 8 hex characters (shared/utils/error_ref.py); job ids
# can also be passed. Anything else is ignored rather than echoed.


# Role text in the header account menu. Keep in step with typeLabels in
# shared/web/static/js/auth.js (updateAuthUI), which fills the same element.
HEADER_ROLE_LABELS = {
    'admin': 'Administrator',
    'senior_executive': 'Executive',
    'staff': 'Staff',
    'member': 'Member',
    'member_premium': 'Premium Member',
    'non_member_org': 'Institutional',
    'tester': 'Early access user',
    'public_registered': 'Registered',
    'public_anonymous': 'Guest',
}


def create_app():
    """Create and configure the main Flask application."""
    
    # Create app with shared templates folder as base
    # This allows blueprints to extend base_app.html
    app = Flask(
        'justdata',
        template_folder=MainConfig.TEMPLATES_DIR,  # Shared templates folder
        static_folder=MainConfig.STATIC_DIR
    )

    # Cloud Run terminates TLS and forwards plain HTTP with X-Forwarded-Proto.
    # Without this, Flask builds absolute URLs (e.g. the 308 from /analytics
    # to /analytics/) as http://. Trust the scheme from exactly one hop. Only
    # the scheme: x_for stays 0 so request.remote_addr (written to the usage
    # log) is unchanged. Found during the spec 03 gate check.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=1)
    
    # Configuration
    app.secret_key = resolve_secret_key()  # refuses to start without a private key
    app.config['DEBUG'] = MainConfig.DEBUG
    app.config['SESSION_PERMANENT'] = True

    # Session cookie settings for cross-path persistence
    app.config['SESSION_COOKIE_PATH'] = '/'  # Ensure cookie is sent for all paths
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'  # Allow cross-site GET requests
    app.config['SESSION_COOKIE_HTTPONLY'] = True  # Security: prevent JS access
    # Use secure cookies only in production (HTTPS)
    app.config['SESSION_COOKIE_SECURE'] = not MainConfig.DEBUG

    # Session lifetime - 30 days
    from datetime import timedelta
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)

    # Initialize Firebase Authentication
    try:
        init_firebase()
        print("[INFO] Firebase initialized successfully")
    except Exception as e:
        print(f"[WARN] Firebase initialization failed: {e}")

    # Register authentication blueprint
    app.register_blueprint(auth_bp)
    from justdata.main.account import account_bp
    app.register_blueprint(account_bp)
    # Admin share links and the public /s/<token> view (shared/sharing)
    from justdata.shared.sharing.blueprint import share_bp
    app.register_blueprint(share_bp)
    # Support chat with NCRC staff through Slack (main/support)
    from justdata.main.support import contact_bp, support_bp
    from justdata.main.support.contact import contact_enabled
    app.register_blueprint(support_bp)
    # Contact doors that email #justdata-support: the Contact page form and Send feedback.
    # The footer and the sign-in pages show "Contact JustData" instead of the research
    # address while this is on.
    app.register_blueprint(contact_bp)
    app.jinja_env.globals['support_contact_enabled'] = contact_enabled
    # Public access request flow (/request-access). Every route answers only when
    # access_request.config.enabled() (switch on and every needed setting present); the gate below reads the same.
    from justdata.main.access_request.blueprint import access_request_bp
    app.register_blueprint(access_request_bp)
    # Staff review page and its actions (/admin/access-requests); 404s while the flow is off.
    from justdata.main.access_request.review import review_bp
    app.register_blueprint(review_bp)
    # Access grants: the "access ended" page, the daily job and the staff changes on /admin/users.
    from justdata.main.access_grants.admin import grants_admin_bp
    from justdata.main.access_grants.blueprint import grants_bp
    app.register_blueprint(grants_bp)
    app.register_blueprint(grants_admin_bp)
    # Holidays and temporary closures for the chat window's hours notice (main/support/hours.py).
    from justdata.main.support.hours import closures_json
    app.jinja_env.globals['support_closures_json'] = closures_json
    # The early access note and badge (shared/web/static/js/early-access.js) show on the
    # testing deploy only.
    from justdata.main.auth.access_overlay import is_early_access_site
    app.jinja_env.globals['early_access_enabled'] = is_early_access_site
    print("[INFO] Auth blueprint registered at /api/auth")

    # NCRC report links for templates, from the one shared list
    from justdata.shared.ncrc_reports import ncrc_report_url
    app.jinja_env.globals['ncrc_report_url'] = ncrc_report_url
    from justdata.shared.ncrc_reports import latest_publication
    app.jinja_env.globals['latest_ncrc_publication'] = latest_publication
    # NCRC contact details for the footers and the contact page, from one place
    from justdata.shared.contact import NCRC_CONTACT
    app.jinja_env.globals['ncrc_contact'] = NCRC_CONTACT

    # Context processor to make auth info available in all templates
    @app.context_processor
    def inject_auth():
        """Make authentication info available to all templates."""
        from justdata.main.support.config import chat_enabled
        signed_in = is_authenticated()
        return {
            'current_user': get_current_user(),
            'is_authenticated': signed_in,
            'user_type': get_user_type(),
            # Support chat button: feature on and someone signed in
            'support_chat_enabled': chat_enabled() and signed_in,
        }

    # Context processor for the shared shell (nav drawer, footer, version).
    # nav_groups/secondary_pages come from shared/web/registry.py. visible_apps
    # is kept as-is, though no shipped template reads it any more.
    # App-wide, so every blueprint's templates get the shell context --
    # including the ones still using the legacy shared_header.html include
    # directly rather than extending base_app.html (see the step 2 PR/L5 log
    # for why shared_header.html itself was kept rather than deleted).
    @app.context_processor
    def inject_shell():
        """Make the platform-shell nav list and version available to templates."""
        from justdata.main.auth import get_access_row
        from justdata.shared.utils.versions import get_version
        from justdata.shared.web.registry import SECONDARY_PAGES, resolve_registry

        shell_user_type = get_user_type()
        shell_app_order = [
            ('lendsight', 'LendSight', '/lendsight'),
            ('bizsight', 'BizSight', '/bizsight'),
            ('branchsight', 'BranchSight', '/branchsight'),
            ('branchmapper', 'BranchMapper', '/branchmapper'),
            ('mergermeter', 'MergerMeter', '/mergermeter'),
            ('dataexplorer', 'DataExplorer', '/dataexplorer'),
            ('analytics', 'Analytics', '/analytics'),
            ('admin', 'Administration', '/admin/users'),
        ]
        visible_apps = []
        for shell_key, shell_name, shell_url in shell_app_order:
            shell_access = get_app_access(shell_key, shell_user_type)
            if shell_access == 'hidden':
                continue
            visible_apps.append({
                'key': shell_key,
                'name': shell_name,
                'url': shell_url,
                'access': shell_access,
            })

        # Header account state, drawn on the server so a signed-in user never sees
        # "Sign in" while the page scripts load. Same labels as auth.js updateAuthUI().
        shell_header_user = None
        shell_current_user = get_current_user()
        if shell_current_user:
            shell_header_user = {
                'email': shell_current_user.get('email') or '',
                'role_label': HEADER_ROLE_LABELS.get(shell_user_type, shell_user_type or ''),
                'picture': shell_current_user.get('picture') or '',
            }

        return {
            'shell_header_user': shell_header_user,
            'visible_apps': visible_apps,
            'nav_groups': resolve_registry(get_access_row, shell_user_type,
                                           is_staff=is_privileged_user(shell_user_type)),
            'secondary_pages': SECONDARY_PAGES,
            'platform_version': get_version('platform'),
        }

    # Daily analytics aggregation trigger
    @app.before_request
    def check_daily_analytics():
        """
        Check if daily analytics aggregation needs to run.

        The first visitor after midnight ET triggers a background job
        to aggregate yesterday's analytics data. This runs at most
        once per day and doesn't affect the user's request.
        """
        # Uptime checks arrive every few minutes. They are not visitors.
        if request.path == '/health' or request.path in APP_HEALTH_PATHS:
            return
        # Only check on HTML page requests (not API, static files, etc.)
        # Public share links (/s/) never start it: a visitor must not cause a BigQuery job.
        # It writes justdata.org's summary, so no other site runs it, named or not.
        from justdata.shared.core.environment import site_name
        if site_name() != "production":
            return
        if request.endpoint and not request.path.startswith(('/api/', '/static/', '/favicon', '/s/')):
            try:
                from justdata.shared.services.analytics_aggregator import check_and_trigger_aggregation
                check_and_trigger_aggregation()
            except Exception as e:
                # Don't let analytics check failures affect the request
                pass

    # Access restriction for non-privileged users
    @app.before_request
    def check_privileged_access():
        """
        Check if user has privileged access (staff, senior_executive, or admin).
        Non-privileged users see a restricted view with only header, footer, and NCRC logo.
        On the testing deploy, tester roles and the exact public paths also pass.
        """
        # Skip check for exempt paths (static files, health check, auth routes)
        path = request.path
        if path in APP_HEALTH_PATHS:
            return None
        for exempt in EXEMPT_PATHS:
            if path.startswith(exempt):
                return None

        # The request flow's public paths (exact /request-access and /request-access/...), in every
        # environment, only while ACCESS_REQUEST_ENABLED is on. Off, this changes nothing.
        from justdata.main.access_request.config import gate_admits
        if gate_admits(path):
            return None

        # Settle the session first: a grant that has ended signs the person out here, before the role is read.
        get_current_user()

        # Testing deploy only: tester roles, anyone on the exact public paths
        # (/, /about, /contact), and a signed-in public_registered user on
        # /apps. See main/auth/access_overlay.py.
        if testing_gate_admits(path, get_user_type(), signed_in=is_authenticated()):
            return None

        # Access ended during this request (a grant ran out): send a browser to the page that says so.
        if g.get('access_ended'):
            if request.is_json or path.startswith('/api/'):
                return jsonify({'error': 'Your access has ended', 'code': 'access_ended',
                                'redirect': '/access-ended'}), 401
            return redirect('/access-ended')

        # Check if user is privileged
        if not is_privileged_user():
            # For API requests, return 403 JSON response
            if request.is_json or path.startswith('/api/'):
                return jsonify({
                    'error': 'Access restricted',
                    'message': 'This application is currently restricted to authorized staff only.',
                    'user_type': get_user_type()
                }), 403

            # For regular requests, render the restricted access page. Signed-out
            # visitors get 401 so crawlers and monitors see a closed page, not content;
            # signed-in people without access keep 200.
            return render_template(
                'access_restricted.html',
                app_description='JustData - NCRC Data Analysis Platform',
            ), (200 if is_authenticated() else 401)

        return None

    # robots.txt, sitemap.xml and the X-Robots-Tag header
    from justdata.main.crawl_rules import register_crawl_rules
    register_crawl_rules(app)

    # Favicon route
    @app.route('/favicon.ico')
    def favicon():
        """Serve favicon from static folder."""
        return send_from_directory(
            MainConfig.STATIC_DIR,
            'favicon.png',
            mimetype='image/png'
        )

    # Shared JS files route
    @app.route('/shared/<path:filename>')
    def shared_files(filename):
        """Serve shared static files (JS modules, etc.)."""
        from pathlib import Path
        shared_js_dir = Path(MainConfig.STATIC_DIR) / 'js'
        if shared_js_dir.exists() and (shared_js_dir / filename).exists():
            return send_from_directory(str(shared_js_dir), filename)
        return '', 404

    # Main landing page route
    @app.route('/')
    def landing():
        """Public landing page (spec 02): what JustData is, what is in it,
        who it is for and where to go next. Facts come from
        main/landing_content.py; the roster renders from nav_groups.

        hero_cta picks the call to action:
          "apps"    staff, and tester roles on the testing deploy (can open apps);
                    the app cards carry the call to action, the hero has none
          "request" signed in but without app access (public_registered)
          "signin"  signed out
        """
        from justdata.main import landing_content as lc
        from justdata.main.landing_content import DATA_INVENTORY, citation_text, count_words
        from justdata.main.access_request import config as access_config

        # The request address shows only when the request flow is on.
        base_url = access_config.public_base_url()
        request_url = (base_url + access_config.REQUEST_PATH) if access_config.enabled() else ''
        # What people read is this site's own address: staging's form is not the one on justdata.org.
        shown_request_url = (access_config.confirm_base_url() + access_config.REQUEST_PATH) if request_url else ''

        user_type = get_user_type()
        if is_privileged_user(user_type) or is_tester(user_type):
            hero_cta = 'apps'
        elif is_authenticated():
            hero_cta = 'request'
        else:
            hero_cta = 'signin'

        return render_template(
            'home.html',
            app_name='JustData',
            app_description=lc.META_DESCRIPTION,
            page_title=lc.PAGE_TITLE,
            canonical_url=base_url + '/',
            json_ld=lc.json_ld(base_url, request_url),
            site_summary=lc.SITE_SUMMARY,
            tools=lc.public_tools(),
            data_sentence=lc.data_sentence(),
            access_statement=lc.ACCESS_STATEMENT,
            request_url=shown_request_url,
            data_inventory=DATA_INVENTORY,
            citation=citation_text(),
            hero_cta=hero_cta,
            count_words=count_words,
        )

    # App launcher (spec 03): grouped cards from the nav registry.
    @app.route('/apps')
    def apps_index():
        """App launcher. Groups, order and each tool's state come from the nav
        registry (nav_groups, resolved against ACCESS_MATRIX plus the testing
        overlay), so the launcher, drawer and landing roster always agree.

        Staff-only registry groups (Admin tools, tools in consolidation) render
        as compact rows. access_level: "staff" (staff roles), "tester" (tester roles on the
        testing deploy) or "free" (a signed-in public_registered user on the
        testing deploy, who sees every tool locked plus the request panel).
        """
        from justdata.main.auth.services.membership import member_request_status
        from justdata.main.landing_content import count_words
        from justdata.main.launcher_content import ANALYSIS_YEARS, APP_DESCRIPTIONS, HEADER_LINES
        from justdata.shared.web.registry import resolve_registry

        user_type = get_user_type()
        if is_privileged_user(user_type):
            access_level = 'staff'
        elif is_tester(user_type):
            access_level = 'tester'
        else:
            access_level = 'free'

        groups = resolve_registry(get_access_row, user_type, is_staff=(access_level == 'staff'))
        any_locked = any(item['state'] == 'locked' for g in groups for item in g['items'])
        request_status = None
        if any_locked:
            user = get_current_user()
            request_status, _ = member_request_status(user.get('uid') if user else None)

        return render_template(
            'apps.html',
            app_name='Apps',
            app_description='Open a JustData tool, or see what each one does.',
            header_line=HEADER_LINES[access_level],
            app_descriptions=APP_DESCRIPTIONS,
            analysis_years=ANALYSIS_YEARS,
            any_locked=any_locked,
            request_pending=(request_status == 'pending'),
            count_words=count_words,
        )

    # About page route
    @app.route('/about')
    def about():
        """About page."""
        return render_template(
            'about.html',
            app_description=(
                "Learn about JustData, NCRC's comprehensive data analysis platform "
                "providing insights across banking, mortgage, small business, and "
                "member management."
            ),
        )

    # Contact page route
    @app.route('/contact')
    def contact():
        """Contact Us page: NCRC's address, phone and website. No message form;
        feedback goes through Send feedback (main/support/contact.py)."""
        return render_template(
            'contact.html',
            app_description=(
                'Contact JustData and the National Community Reinvestment Coalition '
                'for questions, support, or partnership opportunities.'
            ),
        )

    # Email verified landing page
    @app.route('/email-verified')
    def email_verified():
        """
        Landing page after user clicks email verification link.
        Firebase handles the actual verification - this page just
        prompts the user to refresh their session.
        On the testing site the link lands on the verify page instead, which
        signs the user in once Firebase reports the email verified (spec 08).
        """
        if is_early_access_site():
            return verify_email()
        return render_template(
            'email_verified.html',
            app_description='Email verification confirmation for JustData',
        )

    # Where an unverified password account waits (spec 08; see auth_login)
    @app.route('/verify-email')
    def verify_email():
        return render_template(
            'verify_email.html',
            app_description='Verify your email to sign in to JustData.',
        )

    # Where a refused testing-site sign-in lands (spec 08)
    @app.route('/access-refused')
    def access_refused():
        """?reason=unavailable when HubSpot could not be checked; anything else
        reads as not on the tester list. Says nothing about the account."""
        reason = 'unavailable' if request.args.get('reason') == 'unavailable' else 'not_listed'
        # ?who=staff: the sign-in was an ncrc.org address (spec 08 addendum).
        staff = request.args.get('who') == 'staff'
        return render_template(
            'access_refused.html',
            reason=reason,
            staff=staff,
            app_description='JustData is open to invited early access users.',
        )

    # Register blueprints
    register_blueprints(app)
    
    # Register dashboard routes (after landing route to avoid conflicts)
    from justdata.shared.web.dashboard_routes import register_dashboard_routes
    register_dashboard_routes(app)

    # /dev/app-states (spec 04): registered only when debug is on
    from justdata.shared.web.dev_routes import register_dev_routes
    register_dev_routes(app)
    
    # API endpoint to set user type (for testing/demo)
    @app.route('/api/set-user-type', methods=['POST'])
    @login_required
    @admin_required
    def api_set_user_type():
        """Set user type (admin only - prevents privilege escalation)."""
        data = request.get_json() or {}
        user_type = data.get('user_type', 'public')
        try:
            set_user_type(user_type)
            return jsonify({
                'success': True, 
                'user_type': user_type,
                'permissions': get_user_permissions(user_type)
            })
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
    
    # API endpoint to get access info
    @app.route('/api/access-info')
    def api_access_info():
        """Get access information for current user."""
        user_type = get_user_type()
        apps = ['lendsight', 'branchsight', 'branchmapper', 'bizsight', 
                'mergermeter', 'memberview', 'analytics', 'admin']
        
        access_info = {}
        for app in apps:
            access_level = get_app_access(app, user_type)
            access_info[app] = {
                'access': access_level,
                'visible': access_level != 'hidden',
                'locked': access_level == 'locked'
            }
        
        return jsonify({
            'user_type': user_type,
            'permissions': get_user_permissions(user_type),
            'apps': access_info
        })
    
    # Health check
    @app.route('/health')
    def health():
        """Health check endpoint."""
        from justdata.shared.utils.versions import get_version
        return jsonify({
            'status': 'healthy',
            'app': 'justdata',
            'version': get_version('platform')
        })

    # Platform stats cache
    _stats_cache = {'data': None, 'timestamp': None}

    @app.route('/api/platform-stats')
    def api_platform_stats():
        """Get platform statistics for homepage display.

        Returns:
            - mortgage_records: Total HMDA records available
            - lenders_tracked: Unique lenders (LEIs) in HMDA data
            - reports_generated: Total report events from analytics
            - active_researchers: Unique users from analytics

        Results are cached for 1 hour.
        """
        from datetime import datetime, timedelta
        import time

        # Check cache (1 hour TTL); skip if ?refresh=1
        cache_ttl = 3600  # 1 hour in seconds
        now = time.time()
        skip_cache = request.args.get('refresh', '').strip() == '1'

        if not skip_cache and (_stats_cache['data'] is not None and
            _stats_cache['timestamp'] is not None and
            now - _stats_cache['timestamp'] < cache_ttl):
            return jsonify(_stats_cache['data'])

        include_debug = request.args.get('debug', '').strip() == '1'
        stats = {
            'mortgage_records': 0,
            'lenders_tracked': 0,
            'reports_generated': 0,
            'active_researchers': 0,
            'cached_at': datetime.utcnow().isoformat()
        }
        if include_debug:
            stats['_debug'] = {'client_ok': False, 'hmda_error': None, 'reports_error': None, 'firestore_error': None}

        try:
            from justdata.shared.utils.bigquery_client import get_bigquery_client
            # Use analytics service account for platform stats
            client = get_bigquery_client(project_id='justdata-ncrc', app_name='analytics')
            if include_debug:
                stats['_debug']['client_ok'] = client is not None
            if client:
                # Get mortgage records and lenders count from HMDA (2018+)
                try:
                    query = """
                        SELECT
                            COUNT(*) as total_records,
                            COUNT(DISTINCT lei) as unique_leis
                        FROM `justdata-ncrc.dataexplorer.de_hmda`
                        WHERE activity_year >= 2018
                    """
                    result = client.query(query).result()
                    for row in result:
                        stats['mortgage_records'] = row.total_records or 0
                        stats['lenders_tracked'] = row.unique_leis or 0
                        break
                except Exception as e:
                    print(f"[WARN] Failed to get HMDA stats: {e}")
                    if include_debug:
                        stats['_debug']['hmda_error'] = str(e)

                # Get reports count from analytics
                try:
                    query = """
                        SELECT COUNT(*) as total
                        FROM `justdata-ncrc.firebase_analytics.all_events`
                        WHERE event_name IN (
                            'lendsight_report', 'bizsight_report', 'branchsight_report',
                            'branchmapper_report', 'mergermeter_report',
                            'dataexplorer_area_report', 'dataexplorer_lender_report'
                        )
                    """
                    result = client.query(query).result()
                    for row in result:
                        stats['reports_generated'] = row.total or 0
                        break
                except Exception as e:
                    print(f"[WARN] Failed to get report count: {e}")
                    if include_debug:
                        stats['_debug']['reports_error'] = str(e)

                # Get unique researchers from Firestore (users who have logged in)
                try:
                    from justdata.main.auth import get_firestore_client
                    db = get_firestore_client()
                    if db:
                        users_ref = db.collection('users')
                        users = users_ref.stream()
                        active_count = sum(1 for u in users if u.to_dict().get('loginCount', 0) > 0)
                        stats['active_researchers'] = active_count
                except Exception as e:
                    print(f"[WARN] Failed to get active users from Firestore: {e}")
                    if include_debug:
                        stats['_debug']['firestore_error'] = str(e)

        except Exception as e:
            print(f"[WARN] Failed to connect to BigQuery: {e}")
            if include_debug:
                stats['_debug']['client_ok'] = False
                stats['_debug']['hmda_error'] = stats['_debug'].get('hmda_error') or str(e)

        # Update cache (don't cache debug payload)
        cache_payload = {k: v for k, v in stats.items() if k != '_debug'}
        _stats_cache['data'] = cache_payload
        _stats_cache['timestamp'] = now

        return jsonify(stats)

    # Admin Users Dashboard
    @app.route('/admin/users')
    @login_required
    @admin_required
    def admin_users():
        """Admin user management page - requires admin access."""
        from justdata.main.auth import VALID_USER_TYPES

        user_type = get_user_type()
        # render_template, not a bare Jinja Environment: the bare one had no
        # app globals, so the shell footer's `ncrc_contact` (added in #217)
        # was undefined and the page returned 500 (Jay round 2 #1).
        from justdata.main.auth.services.tester_access import REASON_LABELS
        from justdata.main.access_request.config import staff_pages_on
        from justdata.main.access_grants import levels as grant_levels, rules as grant_rules

        return render_template(
            'admin-users.html',
            user_type=user_type,
            permissions=get_user_permissions(user_type),
            valid_user_types=VALID_USER_TYPES,
            tester_reason_labels=REASON_LABELS,
            current_user=get_current_user(),
            access_review_link=staff_pages_on(),
            grant_levels=grant_levels.options(),
            grant_lengths=grant_rules.LENGTH_CHOICES,
        )

    # Refused testing-site sign-ins (spec 08): UID, time and reason, no email
    @app.route('/admin/sign-in-refusals')
    @login_required
    @admin_required
    def admin_signin_refusals():
        from justdata.main.auth.services.tester_access import (
            REASON_LABELS, REFUSALS_SHOWN, recent_refusals,
        )
        return render_template(
            'admin-refusals.html',
            refusals=recent_refusals(),
            reason_labels=REASON_LABELS,
            limit=REFUSALS_SHOWN,
            app_description='Refused sign-ins on this site',
        )

    # Staff: confirmed access requests not yet posted to Slack (every environment), and, on the testing
    # deploy only, confirmation emails for .example and .test addresses, which are stored, not sent
    @app.route('/admin/access-request-outbox')
    @login_required
    @admin_required
    def admin_access_request_outbox():
        from justdata.main.access_request import config as access_config, store as access_store
        # Unposted confirmed requests show in every environment. The stored emails exist on testing only.
        testing = access_config.is_testing()
        rows, unposted = [], []
        if testing:
            try:
                rows = access_store.get_outbox().recent()
            except Exception as e:
                print(f"[WARN] Access request outbox not read: {type(e).__name__}")
        try:
            unposted = access_store.get_store().unposted()
        except Exception as e:
            print(f"[WARN] Unposted access requests not read: {type(e).__name__}")
        # For checking the network limiter on the deployed site: the address it would count for this viewer,
        # and how many entries the X-Forwarded-For header holds. Admin only; the header itself is not shown.
        from justdata.main.support.contact import client_ip
        forwarded = [p for p in (request.headers.get('X-Forwarded-For') or '').split(',') if p.strip()]
        viewer_ip = client_ip()
        return render_template(
            'request_access_outbox.html',
            viewer_ip=viewer_ip,
            viewer_key=access_config.network_key(viewer_ip),
            forwarded_count=len(forwarded),
            rows=rows,
            testing=testing,
            unposted=unposted,
            limit=access_store.OUTBOX_SHOWN,
            app_description='Access request confirmation emails stored on the testing site',
        )

    return app


def register_blueprints(app: Flask):
    """Register all sub-application blueprints."""
    
    # Import and register blueprints
    # We'll create these in the next steps
    try:
        from justdata.apps.branchsight.blueprint import branchsight_bp
        app.register_blueprint(branchsight_bp, url_prefix='/branchsight')
    except ImportError:
        print("[WARN] BranchSight blueprint not yet created")
    
    try:
        from justdata.apps.bizsight.blueprint import bizsight_bp
        app.register_blueprint(bizsight_bp, url_prefix='/bizsight')
    except ImportError:
        print("[WARN] BizSight blueprint not yet created")
    
    try:
        from justdata.apps.lendsight.blueprint import lendsight_bp
        app.register_blueprint(lendsight_bp, url_prefix='/lendsight')
        print("[INFO] LendSight blueprint registered successfully")
    except Exception as e:
        import traceback
        print(f"[ERROR] Failed to load LendSight blueprint: {e}")
        traceback.print_exc()
    
    try:
        from justdata.apps.mergermeter.blueprint import mergermeter_bp
        app.register_blueprint(mergermeter_bp, url_prefix='/mergermeter')
    except ImportError:
        print("[WARN] MergerMeter blueprint not yet created")
    
    try:
        from justdata.apps.branchmapper.blueprint import branchmapper_bp
        app.register_blueprint(branchmapper_bp, url_prefix='/branchmapper')
    except ImportError:
        print("[WARN] BranchMapper blueprint not yet created")

    try:
        from justdata.apps.dotlender.blueprint import dotlender_bp
        app.register_blueprint(dotlender_bp, url_prefix='/dotlender')
    except ImportError:
        print("[WARN] DotLender blueprint not yet created")

    try:
        from justdata.apps.dataexplorer.blueprint import dataexplorer_bp
        app.register_blueprint(dataexplorer_bp, url_prefix='/dataexplorer')
    except ImportError:
        print("[WARN] DataExplorer blueprint not yet created")
    
    try:
        from justdata.apps.memberview.blueprint import memberview_bp
        app.register_blueprint(memberview_bp, url_prefix='/memberview')
    except ImportError:
        print("[WARN] MemberView blueprint not yet created")
    
    # Apps in development (from User Access Matrix)
    try:
        from justdata.apps.commentmaker.blueprint import commentmaker_bp
        app.register_blueprint(commentmaker_bp, url_prefix='/commentmaker')
    except ImportError:
        print("[WARN] CommentMaker blueprint not yet created (In Development)")
    
    try:
        from justdata.apps.justpolicy.blueprint import justpolicy_bp
        app.register_blueprint(justpolicy_bp, url_prefix='/justpolicy')
    except ImportError:
        print("[WARN] JustPolicy blueprint not yet created (In Development)")
    
    # Administrative tools
    try:
        from justdata.apps.analytics.blueprint import analytics_bp
        app.register_blueprint(analytics_bp, url_prefix='/analytics')
    except ImportError:
        print("[WARN] Analytics blueprint not yet created")

    # ElectWatch - archived 2026-08-31, source code retained under justdata/apps/electwatch/
    # for possible revival; blueprint intentionally not registered.

    # Redlining Dashboard - Staff/Admin fair lending analysis
    try:
        from justdata.apps.redlining.blueprint import redlining_bp
        app.register_blueprint(redlining_bp, url_prefix='/redlining')
        print("[INFO] Redlining blueprint registered at /redlining")
    except ImportError as e:
        print(f"[WARN] Redlining blueprint not yet created: {e}")

