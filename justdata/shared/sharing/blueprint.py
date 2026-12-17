"""Share routes.

Admin only (role checked on the server by admin_required):
    POST /api/share/create   {app, job_id}  -> token, links (made once per admin and report)
    POST /api/share/revoke   {app, job_id}  -> stops every live share of the report
    POST /api/share/event    {token, channel} -> one share_click usage row

Public (exempt from the staff gate in main/app.py, no sign-in):
    GET /s/<token>                         the report, read-only
    GET /s/<token>/report-data             the Sight page's data, from the share's snapshot
    GET /s/<token>/geography-context/<id>  BranchSight's context table, from the snapshot
    GET /s/<token>/preview.png             the social preview image stored with the share
    GET /s/<token>/progress/<id>           a stub stream that answers "done" at once
    GET /s/<token>/report                  the citation link the Sight page builds; redirects

The public routes read Firestore only. They never start, rerun or rebuild a report,
so a visitor cannot cause a BigQuery query or an AI call (usage rows aside).
"""
import logging
import re

from flask import Blueprint, g, jsonify, make_response, redirect, render_template, request, url_for

from justdata.main.auth import admin_required, get_user_type, is_authenticated
from justdata.shared.sharing import preview, service, sources
from justdata.shared.sharing.store import ShareStoreUnavailable, get_share_store

logger = logging.getLogger(__name__)

share_bp = Blueprint("share", __name__)

OG_IMAGE = "img/justdata-logo-black.png"
UNAVAILABLE_TEXT = "This shared report is no longer available."
STORE_DOWN_TEXT = "Shared reports are temporarily unavailable. Please try again in a moment."


@share_bp.app_context_processor
def inject_share():
    """public_share: set only while rendering a public share page (no account UI).
    share_admin: the signed-in user may share (admins only for now)."""
    public = getattr(g, "public_share", None)
    admin = False
    if not public:
        try:
            admin = is_authenticated() and get_user_type() == "admin"
        except Exception:  # noqa: BLE001 - a template must still render
            admin = False
    return {"public_share": public, "share_admin": admin}


@share_bp.app_context_processor
def inject_access_request():
    """access_request_enabled / access_request_path: the public request flow is on.
    Templates link to it only when it is (nav, sign-in dialog, hero, refusal page).
    Lives here because this blueprint's context processors reach every page."""
    try:
        from justdata.main.access_request import config as access_config
        on = access_config.enabled()
        return {"access_request_enabled": on, "access_request_path": access_config.REQUEST_PATH}
    except Exception:  # noqa: BLE001 - a template must still render
        return {"access_request_enabled": False, "access_request_path": ""}


def _json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _share_url(token: str) -> str:
    return url_for("share.public_view", token=token, _external=True)


def _admin_caller():
    from justdata.backend.reports import identify_caller
    return identify_caller()


# ---- admin API -------------------------------------------------------------------

@share_bp.route("/api/share/create", methods=["POST"])
@admin_required
def create_share():
    body = _json_body()
    app, job_id = str(body.get("app") or ""), str(body.get("job_id") or "")
    caller = _admin_caller()
    try:
        rec, reused = service.create_or_reuse(app, job_id, caller.user_id)
    except service.ShareError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except sources.NarrativesPending:
        return jsonify({"success": False, "error": sources.NARRATIVES_PENDING_MESSAGE,
                        "narratives_pending": True}), 409
    except sources.ReportUnavailable:
        return jsonify({"success": False,
                        "error": "This report is not stored, so it cannot be shared. Run it again first."}), 404
    except ShareStoreUnavailable:
        return jsonify({"success": False, "error": STORE_DOWN_TEXT}), 503
    url = _share_url(rec["token"])
    expires = rec.get("expires_at")
    return jsonify({"success": True, "token": rec["token"], "url": url, "reused": reused,
                    "title": rec["title"], "links": service.channel_links(url, rec["token"], service.share_text(rec)),
                    "expires_at": expires.isoformat() if hasattr(expires, "isoformat") else None})


@share_bp.route("/api/share/revoke", methods=["POST"])
@admin_required
def revoke_share():
    body = _json_body()
    app, job_id = str(body.get("app") or ""), str(body.get("job_id") or "")
    if app not in sources.APPS or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", job_id):
        return jsonify({"success": False, "error": "Unknown report."}), 400
    try:
        count = service.revoke(app, job_id, _admin_caller().user_id)
    except ShareStoreUnavailable:
        return jsonify({"success": False, "error": STORE_DOWN_TEXT}), 503
    return jsonify({"success": True, "revoked": count})


@share_bp.route("/api/share/event", methods=["POST"])
@admin_required
def share_event():
    body = _json_body()
    token, channel = str(body.get("token") or ""), str(body.get("channel") or "")
    if channel not in service.CHANNELS or not service.valid_token(token):
        return jsonify({"success": False, "error": "Unknown share."}), 400
    try:
        rec = get_share_store().get(token)
    except ShareStoreUnavailable:
        return jsonify({"success": False, "error": STORE_DOWN_TEXT}), 503
    if not service.is_live(rec):
        return jsonify({"success": False, "error": "Unknown share."}), 404
    service.log_click(rec, channel, _admin_caller())
    return jsonify({"success": True})


# ---- public view -------------------------------------------------------------------

def _no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


def _unavailable(token: str):
    """404 for a token that never existed, 410 for one revoked, expired or purged."""
    status = 404
    if service.valid_token(token):
        try:
            if get_share_store().get(token):
                status = 410
        except ShareStoreUnavailable:
            pass
    g.public_share = {"unavailable": True}
    html = render_template("share_unavailable.html", message=UNAVAILABLE_TEXT)
    return _no_store(make_response(html, status))


def _resolve(token: str):
    try:
        return service.resolve(token)
    except ShareStoreUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - a broken store read shows the plain page
        logger.warning("Share %s could not be read: %s", token[:6], e)
        return None


@share_bp.route("/s/<token>", methods=["GET"])
def public_view(token):
    try:
        found = _resolve(token)
    except ShareStoreUnavailable:
        g.public_share = {"unavailable": True}
        return _no_store(make_response(render_template("share_unavailable.html", message=STORE_DOWN_TEXT), 503))
    if not found:
        return _unavailable(token)
    rec, payload = found
    g.public_share = {
        "token": token, "app": rec["app"], "title": rec["title"],
        # The share's sentence; a share made before it was stored keeps its old description.
        "description": rec.get("share_text") or rec["description"],
        "url": _share_url(token),
    }
    if service.preview_current(rec, payload):
        g.public_share.update(image=url_for("share.public_preview", token=token, _external=True),
                              image_width=preview.W, image_height=preview.H, large_image=True)
    else:
        g.public_share.update(image=url_for("static", filename=OG_IMAGE, _external=True), large_image=False)
    if request.method == "GET":
        service.log_visit(rec, request.args, request.referrer, request.headers.get("User-Agent"))
    if rec["app"] == sources.DATAEXPLORER:
        from justdata.apps.dataexplorer.blueprint import render_report_page
        resp = make_response(render_report_page(token, payload["result"]))
    else:
        resp = make_response(_sight_page(rec["app"], token))
    return _no_store(resp)


def _sight_page(app: str, token: str):
    """The app's own page in public mode: its data comes from /s/<token>/report-data."""
    if app == "lendsight":
        from justdata.apps.lendsight.blueprint import _page
    elif app == "bizsight":
        from justdata.apps.bizsight.blueprint import _page
    else:
        from justdata.apps.branchsight.blueprint import _page
    return _page(job_id=token, public_base=url_for("share.public_view", token=token))


def _sight_snapshot(token: str):
    found = _resolve(token)
    if not found or found[0]["app"] not in sources.SIGHT_APPS:
        return None
    return found[1]


@share_bp.route("/s/<token>/report-data", methods=["GET"])
def public_report_data(token):
    try:
        snap = _sight_snapshot(token)
    except ShareStoreUnavailable:
        return _no_store(make_response(jsonify({"success": False, "error": STORE_DOWN_TEXT}), 503))
    if not snap:
        return _no_store(make_response(jsonify({"success": False, "error": UNAVAILABLE_TEXT}), 404))
    # The copy is a finished report: the page must never wait for, or ask for, narratives.
    body = dict(snap["report"])
    body.update(narratives_pending=False, narratives_orphaned=False)
    return _no_store(make_response(jsonify(body)))


@share_bp.route("/s/<token>/progress/<job_id>", methods=["GET"])
def public_progress(token, job_id):
    """A stub for the Sight page's progress and narrative streams. A shared report is
    already finished, so this answers "done" at once. It reads nothing and never starts,
    restarts or waits for any work (the app's own /progress needs a sign-in)."""
    import json as _json
    if request.args.get("narratives") == "1":
        event = {"narratives": "done"}
    else:
        event = {"percent": 100, "step": "Analysis completed!", "done": True, "error": None}
    resp = make_response(": connected\n\ndata: " + _json.dumps(event) + "\n\n")
    resp.headers["Content-Type"] = "text/event-stream"
    return _no_store(resp)


@share_bp.route("/s/<token>/geography-context/<geoid5>", methods=["GET"])
def public_geography_context(token, geoid5):
    try:
        snap = _sight_snapshot(token)
    except ShareStoreUnavailable:
        snap = None
    ctx = ((snap or {}).get("geography_context") or {}).get(geoid5)
    if not ctx:
        return _no_store(make_response(jsonify({"error": "Not available."}), 404))
    return _no_store(make_response(jsonify(ctx)))


@share_bp.route("/s/<token>/preview.png", methods=["GET"])
def public_preview(token):
    """The preview image drawn when the share was made (never drawn here)."""
    try:
        png = service.preview_png(token)
    except Exception as e:  # noqa: BLE001
        logger.warning("Share preview %s could not be read: %s", token[:6], e)
        png = None
    if not png:
        return _no_store(make_response("Not available.", 404))
    resp = make_response(png)
    resp.headers["Content-Type"] = "image/png"
    resp.headers["Cache-Control"] = "public, max-age=300"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


@share_bp.route("/s/<token>/report", methods=["GET"])
def public_report_redirect(token):
    return redirect(url_for("share.public_view", token=token))
