"""Helpers the access request routes share (the public flow, staff review, renewal): JSON requests from this
site only, error answers, the store, and the matching module with its time limit."""
import logging
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from urllib.parse import urlparse

from flask import jsonify, request

from justdata.main.access_request import store as store_mod
from justdata.main.support import contact

logger = logging.getLogger(__name__)

FACTS_TIMEOUT_SECONDS = 5
SERVER_TROUBLE = "Something went wrong on our end. Please try again in a few minutes."
_facts_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="access-facts")


def clean_text(value, limit: int) -> str:
    """One clean line from anything: non-strings read as empty, never an error."""
    return contact.clean_line(value, limit)


def same_origin() -> bool:
    """The Origin (or, without one, the Referer) names this site. A request with neither is refused."""
    source = request.headers.get("Origin") or request.headers.get("Referer") or ""
    if not source:
        return False
    try:
        parsed = urlparse(source)
    except ValueError:
        return False
    # Scheme and host must both match this request. The scheme is the one after ProxyFix (X-Forwarded-Proto).
    return parsed.scheme == request.scheme and parsed.netloc.lower() == request.host.lower()


def json_request():
    """(data, error response). JSON only, from this site."""
    if not request.is_json:
        return None, (jsonify({"ok": False, "error": "Send JSON."}), 415)
    if not same_origin():
        return None, (jsonify({"ok": False, "error": "This request did not come from the JustData site."}), 403)
    data = request.get_json(silent=True)
    return (data if isinstance(data, dict) else {}), None


def bad(message: str, field: str = "", status: int = 400):
    return jsonify({"ok": False, "error": message, "field": field}), status


def open_store():
    """The access request store, or None when storage is unavailable."""
    try:
        return store_mod.get_store()
    except Exception as e:   # noqa: BLE001
        logger.warning("access request: storage unavailable (%s)", type(e).__name__)
        return None


def _matching():
    """The matching module, or None when it cannot be loaded."""
    try:
        from justdata.main.access_request import matching
        return matching
    except Exception as e:   # noqa: BLE001
        logger.warning("access request: matching unavailable (%s)", type(e).__name__)
        return None


def call_matching(name, default, *args):
    """Call a matching function. It returns `default` when matching cannot be used or raises."""
    mod = _matching()
    if mod is None:
        return default
    try:
        return getattr(mod, name)(*args)
    except Exception as e:   # noqa: BLE001
        logger.warning("access request: matching.%s failed (%s)", name, type(e).__name__)
        return default


def staff_facts(email, company_id) -> dict:
    """matching.staff_facts with a 5 second limit; {} when it is slow or fails."""
    mod = _matching()
    if mod is None:
        return {}
    future = _facts_pool.submit(mod.staff_facts, email, company_id)
    try:
        return future.result(timeout=FACTS_TIMEOUT_SECONDS) or {}
    except FutureTimeout:
        logger.warning("access request: staff facts timed out")
        return {}
    except Exception as e:   # noqa: BLE001
        logger.warning("access request: staff facts failed (%s)", type(e).__name__)
        return {}
