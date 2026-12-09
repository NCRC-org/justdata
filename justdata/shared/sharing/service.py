"""Share links: create, reuse, revoke, resolve, URLs and usage events.

Rules
- Only admins create or revoke (the routes check the role on the server).
- One live share per admin and report: asking again returns the same token.
- A share lives as long as the stored report (expires_at copied from it), unless revoked.
- The public view reads stored copies only (sources.py). Unknown, revoked, expired or
  purged reports all show the same "no longer available" page.
- Usage events go to this deploy's usage_log through analysis_cache.log_usage with
  app_name 'share', so they never count as report runs in Analytics. A visit row has no
  user id, email, IP address or browser string; the referrer is kept as a host name only.
"""
import logging
import re
import secrets
import threading
import time
from collections import OrderedDict, deque
from typing import Dict, Optional, Tuple
from urllib.parse import quote, urlencode, urlparse

from justdata.shared.sharing import preview, sources
from justdata.shared.sharing.store import (
    PREVIEW, aware, chunk_bytes, get_share_store, join_chunks, pack, unpack, utcnow)

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{22,64}$")
TOKEN_BYTES = 24                     # token_urlsafe(24) is 32 characters
CHANNELS = ("copy", "linkedin", "bluesky", "facebook", "x")
CAMPAIGN = "justdata_share"
USAGE_APP = "share"
CACHE_SECONDS = 60                   # a revoke reaches other instances within this time
CACHE_SIZE = 16
VISIT_LOGS_PER_MINUTE = 120          # per instance; more visits than this are not logged
PREVIEW_AGENTS = ("facebookexternalhit", "linkedinbot", "twitterbot", "bluesky", "cardyb",
                  "slackbot", "discordbot", "whatsapp", "bot", "crawler", "spider", "preview")


class ShareError(Exception):
    """A request the service refuses, with a message safe to show."""


def job_key(app: str, job_id: str) -> str:
    return f"{app}:{job_id}"


def valid_token(token: Optional[str]) -> bool:
    return bool(token) and bool(TOKEN_RE.match(token))


def is_live(rec: Optional[Dict], now=None) -> bool:
    if not rec or rec.get("revoked"):
        return False
    expires = aware(rec.get("expires_at"))
    return expires is None or expires > (now or utcnow())


# ---- create, reuse, revoke ----------------------------------------------------

def create_or_reuse(app: str, job_id: str, admin_uid: str) -> Tuple[Dict, bool]:
    """(record, reused). Raises ShareError or sources.ReportUnavailable."""
    if app not in sources.APPS:
        raise ShareError("This report type cannot be shared.")
    if not job_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", job_id):
        raise ShareError("Unknown report.")
    if not admin_uid:
        raise ShareError("We could not identify your account.")
    store = get_share_store()
    now = utcnow()
    for rec in store.find(job_key(app, job_id)):
        if rec.get("created_by") == admin_uid and is_live(rec, now):
            return rec, True
    info = sources.prepare(app, job_id)
    expires = aware(info.get("expires_at"))
    if expires is not None and expires <= now:
        raise sources.ReportUnavailable("expired")
    token = secrets.token_urlsafe(TOKEN_BYTES)
    record = {
        "token": token, "app": app, "job_id": job_id, "job_key": job_key(app, job_id),
        "report_kind": info.get("report_kind"), "title": info["title"],
        "description": info["description"],
        # One short sentence (stored metadata only) for og/twitter:description, the X and
        # Bluesky text and the preview's subtitle; kept so it never changes.
        "share_text": info.get("share_text") or "", "created_by": admin_uid, "created_at": now,
        "expires_at": expires, "revoked": False, "revoked_at": None, "revoked_by": None,
        "report_owner": info.get("report_owner"), "snapshot": None, "preview": None,
        # DataExplorer: the stored result the preview was drawn from (see preview_current).
        "result_sha256": info.get("result_sha256"),
    }
    if info.get("snapshot") is not None:
        chunks, meta = pack(info["snapshot"])
        store.put_snapshot(token, chunks, expires)          # the copy first, then the record
        record["snapshot"] = meta
    record["preview"] = _store_preview(store, token, app, info, expires)
    store.create(record)
    return record, False


def _store_preview(store, token, app, info, expires) -> Optional[Dict]:
    """Draw and keep the social preview image. A failure is logged and the share uses the
    logo; it never fails the share."""
    png = preview.build_preview(app, info.get("payload") or {}, info["title"], info.get("share_text"))
    if not png:
        return None
    try:
        chunks, meta = chunk_bytes(png)
        store.put_chunks(token, PREVIEW, chunks, expires)
        return meta
    except Exception as e:  # noqa: BLE001
        logger.warning("Share preview for %s not stored: %s; using the logo", app, e)
        return None


def preview_current(rec: Dict, payload: Dict) -> bool:
    """The share has a preview image and it was drawn from the report now served. A
    DataExplorer report rebuilt under the same job id (a REPORT_REVISIONS bump reruns it
    when its owner opens it) has a new stored result; its old image would show the old
    figures, so the share falls back to the logo rather than mix the two."""
    if not rec.get("preview"):
        return False
    if rec.get("app") == sources.DATAEXPLORER and rec.get("result_sha256"):
        return payload.get("result_sha256") == rec["result_sha256"]
    return True


def preview_png(token: str) -> Optional[bytes]:
    """The stored preview image of a live share whose report still exists, else None."""
    found = resolve(token)
    if not found or not preview_current(*found):
        return None
    rec = found[0]
    with _cache_lock:
        hit = _png_cache.get(token)
    if hit and hit[0] == rec["preview"].get("sha256"):
        return hit[1]
    chunks = get_share_store().get_chunks(token, PREVIEW)
    if not chunks:
        return None
    png = join_chunks(chunks, rec["preview"])
    with _cache_lock:
        _png_cache[token] = (rec["preview"].get("sha256"), png)
        while len(_png_cache) > CACHE_SIZE:
            _png_cache.popitem(last=False)
    return png


def revoke(app: str, job_id: str, admin_uid: str) -> int:
    """Stop every live share of this report (any admin's). Returns how many."""
    store = get_share_store()
    count = 0
    for rec in store.find(job_key(app, job_id)):
        if rec.get("revoked"):
            continue
        store.update(rec["token"], {"revoked": True, "revoked_at": utcnow(), "revoked_by": admin_uid})
        forget(rec["token"])
        count += 1
    return count


# ---- public view: resolve and load, with a short per-instance cache ----------

_cache: "OrderedDict[str, Tuple[float, Dict, Dict]]" = OrderedDict()
_png_cache: "OrderedDict[str, Tuple[str, bytes]]" = OrderedDict()
_cache_lock = threading.Lock()


def forget(token: str) -> None:
    with _cache_lock:
        _cache.pop(token, None)
        _png_cache.pop(token, None)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
        _png_cache.clear()


def _load_payload(rec: Dict) -> Dict:
    if rec["app"] == sources.DATAEXPLORER:
        job, result = sources.dataexplorer_stored(rec["job_id"])
        return {"result": result, "result_sha256": (job.get("result") or {}).get("sha256")}
    chunks = get_share_store().get_snapshot_chunks(rec["token"])
    if not chunks or not rec.get("snapshot"):
        raise sources.ReportUnavailable("snapshot gone")
    return unpack(chunks, rec["snapshot"])


def resolve(token: str) -> Optional[Tuple[Dict, Dict]]:
    """(record, payload) for a live share whose stored report still exists, else None.
    Reads Firestore only."""
    if not valid_token(token):
        return None
    with _cache_lock:
        hit = _cache.get(token)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return (hit[1], hit[2]) if is_live(hit[1]) else None
    rec = get_share_store().get(token)
    if not is_live(rec):
        forget(token)
        return None
    try:
        payload = _load_payload(rec)
    except sources.ReportUnavailable:
        return None
    with _cache_lock:
        _cache[token] = (time.monotonic(), rec, payload)
        _cache.move_to_end(token)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return rec, payload


# ---- URLs ----------------------------------------------------------------------

def tracked_url(share_url: str, token: str, source: str) -> str:
    query = urlencode([("utm_source", source), ("utm_medium", "link" if source == "copy" else "social"),
                       ("utm_campaign", CAMPAIGN), ("sid", token)])
    return f"{share_url}?{query}"


def share_text(rec: Dict) -> str:
    """The share's sentence; a share made before it was stored uses its title."""
    return rec.get("share_text") or rec.get("title") or ""


def channel_links(share_url: str, token: str, text: str) -> Dict[str, str]:
    """The URL each menu item uses: copy is the link itself, the rest are each
    platform's standard web share address. X and Bluesky are prefilled with the share's
    sentence (Bluesky's text ends with the link); LinkedIn and Facebook take only the URL
    and read the page's og tags."""
    t = {c: tracked_url(share_url, token, c) for c in CHANNELS}
    return {
        "copy": t["copy"],
        "linkedin": "https://www.linkedin.com/sharing/share-offsite/?url=" + quote(t["linkedin"], safe=""),
        "bluesky": "https://bsky.app/intent/compose?text=" + quote(f"{text} {t['bluesky']}", safe=""),
        "facebook": "https://www.facebook.com/sharer/sharer.php?u=" + quote(t["facebook"], safe=""),
        "x": "https://x.com/intent/post?url=" + quote(t["x"], safe="") + "&text=" + quote(text, safe=""),
    }


# ---- usage events --------------------------------------------------------------

_visit_times: deque = deque()
_visit_lock = threading.Lock()


def _visit_allowed() -> bool:
    now = time.monotonic()
    with _visit_lock:
        while _visit_times and now - _visit_times[0] > 60:
            _visit_times.popleft()
        if len(_visit_times) >= VISIT_LOGS_PER_MINUTE:
            return False
        _visit_times.append(now)
        return True


def _write_event(params: Dict, user_type: str, user_id, user_email, job_id) -> None:
    try:
        from justdata.shared.utils.analysis_cache import log_usage
        log_usage(user_type=user_type, app_name=USAGE_APP, params=params, cache_key="",
                  cache_hit=False, job_id=job_id or "", response_time_ms=0,
                  user_id=user_id, user_email=user_email, ip_address=None, user_agent=None,
                  credentials_app="")
    except Exception as e:  # noqa: BLE001 - telemetry never fails a page
        logger.warning("Share usage event not logged: %s", e)


def _log_async(*args) -> None:
    threading.Thread(target=_write_event, args=args, daemon=True).start()


def log_click(rec: Dict, channel: str, admin) -> Dict:
    params = {"event": "share_click", "channel": channel, "token": rec["token"],
              "app": rec["app"], "report_kind": rec.get("report_kind")}
    _log_async(params, admin.user_type, admin.user_id, admin.user_email, rec["job_id"])
    return params


def referrer_host(referrer: Optional[str]) -> Optional[str]:
    if not referrer:
        return None
    try:
        host = urlparse(referrer).hostname
    except ValueError:
        return None
    return host.lower()[:100] if host else None


def is_preview_agent(user_agent: Optional[str]) -> bool:
    ua = (user_agent or "").lower()
    return any(a in ua for a in PREVIEW_AGENTS)


def log_visit(rec: Dict, args, referrer: Optional[str], user_agent: Optional[str]) -> Optional[Dict]:
    """One share_visit row, or None when this instance's per-minute cap is reached.
    The user agent is read only to mark link-preview fetchers; it is not stored."""
    source = (args.get("utm_source") or "").lower()[:20] or None
    if source and source not in CHANNELS:
        source = "other"
    params = {"event": "share_visit", "utm_source": source,
              "utm_medium": (args.get("utm_medium") or "")[:20] or None,
              "utm_campaign": (args.get("utm_campaign") or "")[:40] or None,
              "token": rec["token"], "app": rec["app"], "report_kind": rec.get("report_kind"),
              "referrer_host": referrer_host(referrer), "preview_bot": is_preview_agent(user_agent)}
    if not _visit_allowed():
        return None
    _log_async(params, "public_anonymous", None, None, rec["job_id"])
    return params
