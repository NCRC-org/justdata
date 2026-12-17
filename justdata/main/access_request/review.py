"""Staff review of confirmed access requests: /admin/access-requests.

  GET  /admin/access-requests                    open requests, oldest first (?view=decided for decided ones)
  POST /admin/access-requests/<id>/<action>      JSON only, same origin, admin. action is approve, membership,
                                                 decline, spam or retry

Same protection as /admin/sign-in-refusals (login_required, admin_required). The page keeps working when the
public flow is switched off, so people who already asked still get an answer.

Approving grants access in one step: the decision and the person's access grant (level, end date and the
reason) are written in one transaction (access_grants/store.py). Nothing here sets or reads the HubSpot box that
authorizes a tester. Nothing here sends mail: the reply is text for staff to copy. HubSpot is written only through
hubspot.py, whose default client sends nothing, and never for a renewal.

Logs hold the 8 character reference and an action name, never a name, address or note.
"""
import logging
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date, datetime, timedelta
from typing import Optional

from flask import Blueprint, abort, jsonify, make_response, render_template, request

from justdata.main.access_grants import levels, rules, store as grant_store
from justdata.main.access_request import blueprint as flow, config, hubspot, slack_post, store as store_mod
from justdata.main.access_request.web import (
    SERVER_TROUBLE, bad, call_matching, json_request, open_store, staff_facts)
from justdata.main.account.content import ROLE_TITLES, ap_date
from justdata.main.auth import admin_required, get_current_user, login_required
from justdata.main.support import contact

logger = logging.getLogger(__name__)

review_bp = Blueprint("access_review", __name__)

NOTE_MAX = 500
REPLY_BUSINESS_DAYS = 2
FACTS_BUDGET_SECONDS = 8
MAX_FACT_ROWS = 40
ACTIONS = {"approve": "approved", "membership": "membership", "decline": "declined", "spam": "spam"}
STATUS_LABELS = {"approved": "Approved", "membership": "Sent to membership", "declined": "Declined",
                 "spam": "Marked as spam"}
_facts_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="access-review-facts")


@review_bp.before_request
def _known_environment_only():
    if not config.staff_pages_on():
        abort(404)   # the records of an unnamed environment are nobody's


@review_bp.after_request
def _private(resp):
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    return resp


# ------------------------------------------------------------------ time

def _eastern(dt: datetime) -> date:
    try:
        from zoneinfo import ZoneInfo
        return dt.astimezone(ZoneInfo("America/New_York")).date()
    except Exception:   # noqa: BLE001 - no time zone data: fixed UTC-5
        return (dt - timedelta(hours=5)).date()


def business_days_between(start: Optional[datetime], end: datetime) -> int:
    """Weekdays after the day of `start`, up to and including the day of `end`, in Eastern time. Asked on
    Friday, a request is 0 on Friday and Saturday and Sunday, 1 on Monday and 2 on Tuesday. Federal holidays are
    not counted out."""
    start = store_mod.aware(start)
    if not start:
        return 0
    d0, d1 = _eastern(start), _eastern(end)
    days, d = 0, d0
    while d < d1:
        d += timedelta(days=1)
        if d.weekday() < 5:
            days += 1
    return days


def age_text(days: int) -> str:
    return "Received today" if days == 0 else f"Waiting {days} business day{'s' if days != 1 else ''}"


def _when(dt) -> str:
    dt = store_mod.aware(dt)
    return contact.sent_at(dt) if dt else ""   # Eastern, like "2026-12-17, 9:30 am ET"


# ------------------------------------------------------------------ what the page shows

def _yn(value) -> str:
    return "Unknown" if value is None else ("Yes" if value else "No")


def _facts_for(rows):
    """{id: (facts, domain match)} for the first rows, in parallel, within a time budget. Staff only."""
    out = {}

    def one(item):
        rid, rec = item
        org = rec.get("organization") or {}
        cid = org.get("company_id") or None
        facts = staff_facts(rec.get("email"), cid)
        match = call_matching("email_matches_company", None, rec.get("email"), cid) if cid else None
        return rid, (facts, match)

    futures = [_facts_pool.submit(one, item) for item in rows[:MAX_FACT_ROWS]]
    deadline = datetime.now().timestamp() + FACTS_BUDGET_SECONDS
    for f in futures:
        try:
            rid, value = f.result(timeout=max(0.1, deadline - datetime.now().timestamp()))
            out[rid] = value
        except (FutureTimeout, Exception):   # noqa: BLE001
            continue
    return out


def reply_text(rec: dict) -> str:
    """The short reply staff copy. It carries the exact approved address and the end date."""
    first = (rec.get("name") or "").split(" ")[0].rstrip(",;.") or "there"
    base = config.confirm_base_url() or config.public_base_url()
    until = ap_date((rec.get("grant") or {}).get("ends_at")) or "the date shown in your account"
    if rec.get("kind") == "renewal":
        return (f"Hello {first},\n\n"
                f"Your request to renew access to JustData is approved. Your access now runs until {until}. "
                f"Sign in as usual at {base}.\n\n"
                f"If you have trouble, reply to this email.\n\nNCRC")
    return (f"Hello {first},\n\n"
            f"Your request for access to JustData is approved. Go to {base}, create an account with "
            f"{rec.get('email')} and verify the email address. Use that exact address, because your access is "
            f"tied to it.\n\n"
            f"Your access runs until {until}. To keep it after that, ask NCRC to renew it at "
            f"{base}{config.RENEW_PATH}.\n\n"
            f"If you have trouble, reply to this email.\n\nNCRC")


def hubspot_view(rec: dict, live: bool) -> dict:
    """How the HubSpot state reads on the page: a label, whether Try again shows."""
    hub = rec.get("hubspot") or {}
    state = hub.get("state")
    if rec.get("status") != "approved" or rec.get("kind") == "renewal":
        return {"label": "", "retry": False}
    if state == "written":
        return {"label": "In HubSpot", "retry": False}
    if state == "would_send":
        return {"label": "Approved, not in HubSpot yet. HubSpot writing is not live here; what would be sent is "
                         "recorded.", "retry": live, "dry": True}
    if state == "writing":
        return {"label": "Writing to HubSpot now", "retry": False}
    return {"label": "Approved, not in HubSpot yet", "retry": True}


def _renewal_info(rec: dict) -> dict:
    r = rec.get("renewal") or {}
    if rec.get("kind") != "renewal":
        return {}
    return {"still_there": "Yes" if r.get("still_there") else "No", "now_at": r.get("now_at") or "Not given",
            "used_for": r.get("used_for") or "", "needs_next": r.get("needs_next") or "",
            "reports_run": "Unknown" if r.get("reports_run") is None else str(r.get("reports_run")),
            "renewals": str(r.get("renewals", 0)),
            "ends": ap_date(r.get("ends_at")) or "Unknown", "ended_early": bool(r.get("ended_early")), "level": ROLE_TITLES.get(r.get("level"), "Unknown")}


def _grant_summary(grant) -> dict:
    if not grant:
        return {}
    return {"level": ROLE_TITLES.get(grant.get("level"), grant.get("level") or ""),
            "days": grant.get("days"), "ends": ap_date(grant.get("ends_at")) or ""}


def _view(rid, rec, facts, now, live):
    org = rec.get("organization") or {}
    opt = rec.get("opt_in") or {}
    status = rec.get("status")
    days = business_days_between(rec.get("confirmed_at"), now) if status == "confirmed" else None
    f, match = facts or ({}, None)
    return {
        "id": rid, "ref": store_mod.short_id(rid), "status": status,
        "status_label": STATUS_LABELS.get(status, "Waiting for review"),
        "name": rec.get("name") or "", "email": rec.get("email") or "",
        "personal": bool(rec.get("personal_email")),
        "group": flow.GROUPS.get(rec.get("group"), "") or "Not given",
        "purpose": rec.get("purpose") or "Not given", "job_title": rec.get("job_title") or "Not given",
        "org_name": org.get("name") or "", "org_kind": org.get("kind") or "",
        "org_place": ", ".join(p for p in (org.get("city"), org.get("state")) if p),
        "domain": slack_post.domain_line(rec, match) if facts is not None else "Unknown",
        "membership": (f or {}).get("membership_status") or "Unknown",
        "member_note": slack_post.membership_note((f or {}).get("membership_status")),
        "show_membership": slack_post.normalize_status((f or {}).get("membership_status")) in slack_post.active_statuses()
        or rec.get("group") == "member_staff" or not (f or {}).get("membership_status"),
        "in_hubspot": _yn((f or {}).get("contact_exists")),
        "opt_in": "Yes" if opt.get("value") else "No", "opt_wording": opt.get("wording") or "",
        "opt_at": _when(opt.get("at")),
        "confirmed": _when(rec.get("confirmed_at")),
        "days": days, "age": age_text(days) if days is not None else "",
        "overdue": days is not None and days > REPLY_BUSINESS_DAYS,
        "slack_posted": bool(rec.get("slack_posted_at")), "slack_retries": int(rec.get("slack_retries") or 0),
        "renewal": rec.get("kind") == "renewal", "renewal_info": _renewal_info(rec),
        "suggested_level": ((rec.get("renewal") or {}).get("level") if rec.get("kind") == "renewal"
                            else rules.default_level(rec.get("group"))),
        "grant": _grant_summary(rec.get("grant")),
        "decided": _when(rec.get("decided_at")),
        "decided_by": (rec.get("decided_by") or {}).get("email") or (rec.get("decided_by") or {}).get("uid") or "",
        "decision_note": rec.get("decision_note") or "",
        "hubspot": hubspot_view(rec, live),
        "reply": reply_text(rec) if status == "approved" else "",
    }


# ------------------------------------------------------------------ routes

@review_bp.route("/admin/access-requests", methods=["GET"])
@login_required
@admin_required
def review_page():
    decided_view = request.args.get("view") == "decided"
    store = open_store()
    rows, trouble = [], store is None
    if store is not None:
        try:
            rows = store.list_decided() if decided_view else store.list_confirmed()
        except Exception as e:   # noqa: BLE001
            logger.warning("access review: list failed (%s)", type(e).__name__)
            trouble = True
    now = store_mod.utcnow()
    facts = {} if decided_view else _facts_for(rows)
    live = hubspot.live_ready()
    views = [_view(rid, rec, None if decided_view else facts.get(rid), now, live) for rid, rec in rows]
    for v in views:
        v["facts_known"] = v["id"] in facts
    resp = make_response(render_template(
        "admin_access_requests.html", views=views, decided_view=decided_view, trouble=trouble,
        app_description="Staff review of access requests", reply_days=REPLY_BUSINESS_DAYS,
        note_max=NOTE_MAX, live=live, capped=len(rows) >= store_mod.LIST_CAP,
        levels=levels.options(), lengths=rules.LENGTH_CHOICES, default_days=rules.DEFAULT_DAYS,
        reason_max=rules.REASON_MAX,
        overdue_count=sum(1 for v in views if v["overdue"])))
    return resp


def _clean_note(raw):
    """(note, error). Optional, one clean line, at most 500 characters."""
    if raw in (None, ""):
        return "", None
    if not isinstance(raw, str):
        return "", "The note must be text."
    if len(raw) > NOTE_MAX:
        return "", f"Keep the note to {NOTE_MAX} characters or fewer."
    return contact.clean_line(raw, NOTE_MAX), None


def _staff() -> dict:
    user = get_current_user() or {}
    return {"uid": user.get("uid"), "email": user.get("email")}


def _hubspot_hint(rec: dict) -> Optional[bool]:
    """The nightly copy's answer, used only by the dry-run client (it cannot look in HubSpot)."""
    org = rec.get("organization") or {}
    facts = staff_facts(rec.get("email"), org.get("company_id") or None)
    return facts.get("contact_exists")


def run_hubspot(store, rid: str, rec: dict, claimed_at) -> dict:
    """Write (or, by default, record the would-be write of) one approved request and store the outcome.
    Never raises; a failure is stored as "failed" with the error class only, so Try again shows."""
    ref = store_mod.short_id(rid)
    try:
        result = hubspot.write_request(rec, ref, _hubspot_hint(rec) if not hubspot.live_ready() else None)
    except Exception as e:   # noqa: BLE001
        logger.warning("access review %s: HubSpot step failed (%s)", ref, type(e).__name__)
        result = {"state": "failed", "error": type(e).__name__}
    try:
        store.record_hubspot(rid, claimed_at, result)
    except Exception as e:   # noqa: BLE001
        logger.warning("access review %s: could not record the HubSpot result (%s)", ref, type(e).__name__)
    return result


@review_bp.route("/admin/access-requests/<rid>/<action>", methods=["POST"])
@login_required
@admin_required
def act(rid, action):
    data, err = json_request()
    if err:
        return err
    if action not in ACTIONS and action != "retry":
        return bad("Unknown action.", "", 404)
    if len(rid) != 64 or any(c not in "0123456789abcdef" for c in rid):
        return jsonify({"ok": False, "error": "That request was not found."}), 404
    store = open_store()
    if store is None:
        return bad(SERVER_TROUBLE, "", 503)
    ref = store_mod.short_id(rid)
    live = hubspot.live_ready()

    if action == "retry":
        try:
            rec = store.claim_hubspot(rid, live)
        except Exception as e:   # noqa: BLE001
            logger.warning("access review %s: retry claim failed (%s)", ref, type(e).__name__)
            return bad(SERVER_TROUBLE, "", 503)
        if rec is None:
            return jsonify({"ok": False, "error": "Nothing to retry. It was already written, is being written "
                                                  "or is not approved."}), 409
        result = run_hubspot(store, rid, rec, rec["hubspot"]["claimed_at"])
        logger.info("access review %s: retry -> %s", ref, result.get("state"))
        return jsonify({"ok": True, "hubspot_state": result.get("state"), "hubspot": _hub_message(result)})

    note, problem = _clean_note(data.get("note"))
    if problem:
        return bad(problem, "note")
    status = ACTIONS[action]
    staff, also = _staff(), None
    if status == "approved":
        form, problem = levels.parse_form(data)
        if problem:
            return bad(*problem)
        try:
            also = grant_store.get_store().grant_writer(request_id=rid, now=store_mod.utcnow(), staff=staff, **form)
        except Exception as e:   # noqa: BLE001
            logger.warning("access review %s: grants unavailable (%s)", ref, type(e).__name__)
            return bad(SERVER_TROUBLE, "", 503)
    try:
        outcome, rec = store.decide(rid, status, staff, note, also=also)
    except Exception as e:   # noqa: BLE001
        logger.warning("access review %s: decision failed (%s)", ref, type(e).__name__)
        return bad(SERVER_TROUBLE, "", 503)
    if outcome != "ok":
        return jsonify({"ok": False, "code": "already_decided",
                        "error": "Someone already decided this request, or it no longer exists. Reload the page."}), 409
    logger.info("access review %s: %s", ref, status)
    out = {"ok": True, "status": status, "status_label": STATUS_LABELS[status]}
    if status == "approved":
        out.update(reply=reply_text(rec), grant=_grant_summary(rec.get("grant")))
        if rec.get("kind") != "renewal":
            result = run_hubspot(store, rid, rec, rec["hubspot"]["claimed_at"])
            out.update(hubspot_state=result.get("state"), hubspot=_hub_message(result))
    return jsonify(out)


def _hub_message(result: dict) -> str:
    state = result.get("state")
    if state == "written":
        return "In HubSpot."
    if state == "would_send":
        return "HubSpot writing is not live here, so nothing was sent. What would be sent is recorded."
    return "Not in HubSpot yet. Use Try again on the Decided list."
