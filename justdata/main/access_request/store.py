"""Firestore storage for access requests, the counters behind the limits, and the testing outbox.

Collections, one per environment (the same suffix rule as main/support/store.py: testing, staging,
production, or dev when JUSTDATA_ENV is unset):
  access_requests_<env>        One document per request. Document id = sha256 hex of the token. The raw
                               token is never stored.
  access_request_limits_<env>  Counters. Document id = sha256 of kind, value and window, so no email address
                               or network address is stored.
  access_request_outbox_testing  Confirmation emails to .example and .test addresses on the testing deploy.
                               There is no collection name for any other environment.

Counter ids are HMAC-SHA256 of the same text under the app's SECRET_KEY, so a leaked collection cannot be
checked against a guessed address.

Request fields: status (pending, confirmed, approved, spam), name, email (lowercase), group, purpose,
personal_email, created_at, expires_at, purge_after (set while pending, cleared on confirm), confirmed_at,
job_title, organization {kind, company_id, name, city, state}, opt_in {value, default_checked, wording, at},
slack_posted_at, env, slack_claimed_at and slack_retries (the Slack post claim and its retries), keep_until
(confirmed records only).

Confirming is a transaction: only an unexpired pending record can become confirmed, once.
"""
import hashlib
import hmac
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

from justdata.main.access_request import config
from justdata.main.support.store import KNOWN_ENVS, StoreUnavailable, aware

logger = logging.getLogger(__name__)

OUTBOX_SHOWN = 50
UNPOSTED_SHOWN = 20         # a small batch asked of the server, never the whole backlog
FS_TIMEOUT = 5              # seconds for every Firestore call made inside a visitor's request
POST_CLAIM_SECONDS = 120    # a post younger than this is still in flight
MAX_POST_RETRIES = 3
OUTBOX_COLLECTION = "access_request_outbox_testing"

# Final states a confirmed request can reach, each only from "confirmed", once.
DECIDED = ("approved", "membership", "declined", "spam")
LIST_CAP = 300              # most records read for one staff list
HUBSPOT_CLAIM_SECONDS = 120   # a HubSpot write younger than this is still in flight


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def short_id(token_hash: str) -> str:
    """The only form of a record id that may appear in a log line."""
    return (token_hash or "")[:8]


def _suffix() -> str:
    env = os.getenv("JUSTDATA_ENV")
    return env if env in KNOWN_ENVS else "dev"


def requests_collection() -> str:
    return f"access_requests_{_suffix()}"


def limits_collection() -> str:
    return f"access_request_limits_{_suffix()}"


def outbox_collection() -> str:
    """The outbox exists on the testing deploy only. Any other environment raises."""
    if not config.is_testing():
        raise RuntimeError("The access request outbox exists only when JUSTDATA_ENV is testing")
    return OUTBOX_COLLECTION


# ---------------------------------------------------------------- transactions

_FakeRunner: Optional[Callable] = None   # tests replace the transaction runner; see set_transaction_runner


def set_transaction_runner(runner: Optional[Callable]) -> None:
    global _FakeRunner
    _FakeRunner = runner


def _run_in_transaction(db, fn: Callable):
    """Run fn(txn) in a Firestore transaction (retried on contention, so fn must be safe to repeat)."""
    if _FakeRunner is not None:
        return _FakeRunner(db, fn)
    from firebase_admin import firestore

    @firestore.transactional
    def run(txn):
        return fn(txn)

    return run(db.transaction(max_attempts=3))


def _read(ref, txn):
    return ref.get(transaction=txn, timeout=FS_TIMEOUT) if txn is not None else ref.get(timeout=FS_TIMEOUT)


def _write(ref, txn, fields: dict, create: bool = False) -> None:
    if txn is not None:
        (txn.set if create else txn.update)(ref, fields)
    elif create:
        ref.set(fields, timeout=FS_TIMEOUT)
    else:
        ref.update(fields, timeout=FS_TIMEOUT)


def _hmac_key() -> bytes:
    """The app's SECRET_KEY (the running app's own, else the environment's)."""
    key = None
    try:
        from flask import current_app
        key = current_app.secret_key
    except RuntimeError:
        key = os.getenv("SECRET_KEY")
    if isinstance(key, str):
        key = key.encode("utf-8")
    return key or b"access-request-no-key"


def window_key(seconds: int, now: Optional[datetime] = None) -> str:
    """Fixed window label such as "h:490123" for a one-hour window."""
    now = now or utcnow()
    return f"{seconds}:{int(now.timestamp() // seconds)}"


class AccessStore:
    def __init__(self, db):
        if db is None:
            raise StoreUnavailable("Firestore is not configured")
        self.db = db

    def _requests(self):
        return self.db.collection(requests_collection())

    # ---------------------------------------------------------- requests

    def create_pending(self, token_hash: str, fields: dict) -> None:
        now = fields.get("created_at") or utcnow()
        expires = fields.get("expires_at") or now + timedelta(hours=config.TOKEN_HOURS)
        record = {"status": "pending", "created_at": now, "expires_at": expires,
                  "purge_after": expires + timedelta(days=config.PURGE_DAYS_AFTER_EXPIRY),
                  "confirmed_at": None, "slack_posted_at": None, "env": config.environment(), **fields}
        record["expires_at"] = expires
        self._requests().document(token_hash).set(record, timeout=FS_TIMEOUT)

    def get(self, token_hash: str) -> Optional[dict]:
        snap = self._requests().document(token_hash).get(timeout=FS_TIMEOUT)
        return (snap.to_dict() or {}) if snap.exists else None

    def usable(self, token_hash: str, now: Optional[datetime] = None) -> Optional[dict]:
        """The record when it is pending and unexpired, else None (unknown, used and expired look the same)."""
        rec = self.get(token_hash)
        return rec if rec and _is_usable(rec, now or utcnow()) else None

    def confirm(self, token_hash: str, fields: dict, now: Optional[datetime] = None) -> Tuple[str, Optional[dict]]:
        """Confirm in one transaction. Returns ("ok", record) once, then ("unavailable", None) for every
        later call, an expired link and an unknown link."""
        now = now or utcnow()
        ref = self._requests().document(token_hash)

        def decide(txn):
            snap = _read(ref, txn)
            if not snap.exists:
                return "unavailable", None
            rec = snap.to_dict() or {}
            if not _is_usable(rec, now):
                return "unavailable", None
            update = {**fields, "status": "confirmed", "confirmed_at": now, "purge_after": None,
                      "keep_until": now + timedelta(days=round(config.CONFIRMED_KEEP_MONTHS * 30.4375)),
                      "slack_claimed_at": now, "slack_retries": 0}
            _write(ref, txn, update)
            return "ok", {**rec, **update}

        return _run_in_transaction(self.db, decide)

    def mark_slack_posted(self, token_hash: str, now: Optional[datetime] = None) -> None:
        self._requests().document(token_hash).update({"slack_posted_at": now or utcnow()}, timeout=FS_TIMEOUT)

    def purge_expired(self, now: Optional[datetime] = None, limit: int = 25) -> int:
        """Opportunistic cleanup, a few of each kind per call: unconfirmed records 7 days past their expiry,
        expired limit counters, outbox rows older than 7 days (testing only) and confirmed, posted records
        past keep_until. Returns how many were deleted."""
        now = now or utcnow()
        n = 0
        for snap in list(self._requests().where("purge_after", "<=", now).limit(limit).stream(timeout=FS_TIMEOUT)):
            if (snap.to_dict() or {}).get("status") == "pending":
                snap.reference.delete(timeout=FS_TIMEOUT)
                n += 1
        for snap in list(self._requests().where("keep_until", "<=", now).limit(limit).stream(timeout=FS_TIMEOUT)):
            rec = snap.to_dict() or {}
            if (rec.get("status") == "confirmed" and rec.get("slack_posted_at")) or rec.get("status") in DECIDED:
                snap.reference.delete(timeout=FS_TIMEOUT)
                n += 1
        for snap in list(self.db.collection(limits_collection()).where("expires_at", "<=", now)
                         .limit(limit).stream(timeout=FS_TIMEOUT)):
            snap.reference.delete(timeout=FS_TIMEOUT)
            n += 1
        if config.is_testing():
            cutoff = now - timedelta(days=config.OUTBOX_KEEP_DAYS)
            for snap in list(self.db.collection(outbox_collection()).where("created_at", "<=", cutoff)
                             .limit(limit).stream(timeout=FS_TIMEOUT)):
                snap.reference.delete(timeout=FS_TIMEOUT)
                n += 1
        return n

    # ---------------------------------------------------------- Slack post retries

    def unposted(self, limit: int = UNPOSTED_SHOWN) -> List[Tuple[str, dict]]:
        """(id, record) for confirmed requests not yet posted to Slack, oldest first."""
        rows = []
        # Two equality filters need no composite index. The batch is small and bounded; oldest first is
        # exact within the batch.
        for snap in self._requests().where("status", "==", "confirmed").where("slack_posted_at", "==", None) \
                .limit(limit).stream(timeout=FS_TIMEOUT):
            rows.append((snap.id, snap.to_dict() or {}))
        rows.sort(key=lambda r: aware(r[1].get("confirmed_at")) or datetime.min.replace(tzinfo=timezone.utc))
        return rows[:limit]

    def claim_post(self, token_hash: str, now: Optional[datetime] = None) -> Optional[dict]:
        """Take the right to retry one unposted record: not posted, not claimed in the last 2 minutes and under
        3 retries. One transaction, so two instances do not hold the claim at once (a crash after posting but before the marker can still repeat a post). Returns the record or None."""
        now = now or utcnow()
        ref = self._requests().document(token_hash)

        def decide(txn):
            snap = _read(ref, txn)
            if not snap.exists:
                return None
            rec = snap.to_dict() or {}
            claimed = aware(rec.get("slack_claimed_at"))
            if rec.get("status") != "confirmed" or rec.get("slack_posted_at") \
                    or int(rec.get("slack_retries") or 0) >= MAX_POST_RETRIES \
                    or (claimed and (now - claimed).total_seconds() < POST_CLAIM_SECONDS):
                return None
            update = {"slack_claimed_at": now, "slack_retries": int(rec.get("slack_retries") or 0) + 1}
            _write(ref, txn, update)
            return {**rec, **update}

        return _run_in_transaction(self.db, decide)

    # ---------------------------------------------------------- staff review

    def _list(self, statuses, cap: int = LIST_CAP) -> List[Tuple[str, dict]]:
        rows = []
        for status in statuses:   # one equality filter each: no composite index
            for snap in self._requests().where("status", "==", status).limit(cap).stream(timeout=FS_TIMEOUT):
                rows.append((snap.id, snap.to_dict() or {}))
        return rows

    def list_confirmed(self) -> List[Tuple[str, dict]]:
        """Every confirmed request, oldest first, whether or not its Slack post worked."""
        floor = datetime.min.replace(tzinfo=timezone.utc)
        rows = self._list(("confirmed",))
        rows.sort(key=lambda r: aware(r[1].get("confirmed_at")) or floor)
        return rows

    def list_decided(self) -> List[Tuple[str, dict]]:
        """Decided requests, newest decision first."""
        floor = datetime.min.replace(tzinfo=timezone.utc)
        rows = self._list(DECIDED)
        rows.sort(key=lambda r: aware(r[1].get("decided_at")) or floor, reverse=True)
        return rows

    def get_decided_or_confirmed(self, token_hash: str) -> Optional[dict]:
        rec = self.get(token_hash)
        return rec if rec and rec.get("status") in ("confirmed",) + DECIDED else None

    def decide(self, token_hash: str, status: str, staff: dict, note: str = "",
               now: Optional[datetime] = None) -> Tuple[str, Optional[dict]]:
        """One transaction from confirmed to one final state. ("ok", record) once; ("unavailable", None) for an
        unknown record or one already decided (two windows, a double click). Spam replaces the whole record with
        status, time, who decided and (as the document id) the reference: the person's details are gone."""
        if status not in DECIDED:
            raise ValueError("unknown decision")
        now = now or utcnow()
        ref = self._requests().document(token_hash)
        who = {"uid": str(staff.get("uid") or ""), "email": str(staff.get("email") or "")}

        def decide(txn):
            snap = _read(ref, txn)
            if not snap.exists:
                return "unavailable", None
            rec = snap.to_dict() or {}
            if rec.get("status") != "confirmed":
                return "unavailable", None
            if status == "spam":
                kept = {"status": "spam", "decided_at": now, "decided_by": who, "env": rec.get("env"),
                        "keep_until": rec.get("keep_until")}
                _write(ref, txn, kept, create=True)   # a full replacement, not an update
                return "ok", kept
            update = {"status": status, "decided_at": now, "decided_by": who, "decision_note": note}
            if status == "approved":
                update["hubspot"] = {"state": "writing", "claimed_at": now}
            _write(ref, txn, update)
            return "ok", {**rec, **update}

        return _run_in_transaction(self.db, decide)

    def claim_hubspot(self, token_hash: str, live: bool, now: Optional[datetime] = None) -> Optional[dict]:
        """Take the right to write one approved record to HubSpot (the Try again button). Allowed from
        failed, from "would_send" only when the live client is ready, and from a write that has been in flight
        for over 2 minutes. One transaction: two windows cannot both hold it. Returns the record or None."""
        now = now or utcnow()
        ref = self._requests().document(token_hash)

        def decide(txn):
            snap = _read(ref, txn)
            if not snap.exists:
                return None
            rec = snap.to_dict() or {}
            hub = rec.get("hubspot") or {}
            state = hub.get("state")
            claimed = aware(hub.get("claimed_at"))
            stale = state == "writing" and (not claimed or (now - claimed).total_seconds() >= HUBSPOT_CLAIM_SECONDS)
            if rec.get("status") != "approved" or not (state == "failed" or stale or (state == "would_send" and live)):
                return None
            update = {"hubspot": {"state": "writing", "claimed_at": now, "tries": int(hub.get("tries") or 0) + 1}}
            _write(ref, txn, update)
            return {**rec, **update}

        return _run_in_transaction(self.db, decide)

    def record_hubspot(self, token_hash: str, claimed_at: datetime, result: dict,
                       now: Optional[datetime] = None) -> bool:
        """Store the outcome, only by the holder of the claim (a late writer cannot overwrite a newer one)."""
        now = now or utcnow()
        ref = self._requests().document(token_hash)

        def decide(txn):
            snap = _read(ref, txn)
            if not snap.exists:
                return False
            rec = snap.to_dict() or {}
            hub = rec.get("hubspot") or {}
            if rec.get("status") != "approved" or hub.get("state") != "writing" \
                    or aware(hub.get("claimed_at")) != aware(claimed_at):
                return False
            _write(ref, txn, {"hubspot": {**result, "at": now, "tries": int(hub.get("tries") or 0)}})
            return True

        return _run_in_transaction(self.db, decide)

    # ---------------------------------------------------------- limits

    def _counter_ref(self, kind: str, value: str, window: str):
        doc_id = hmac.new(_hmac_key(), f"{kind}|{value}|{window}".encode("utf-8"), hashlib.sha256).hexdigest()
        return self.db.collection(limits_collection()).document(doc_id)

    def take(self, kind: str, value: str, window: str, limit: int, keep_days: int = 2) -> bool:
        """Count one use against a limit. True when it was within the limit. Shared by every instance
        (a transaction on one counter document). Raises when Firestore cannot be read: callers refuse."""
        ref = self._counter_ref(kind, value, window)
        now = utcnow()

        def decide(txn):
            snap = _read(ref, txn)
            count = int((snap.to_dict() or {}).get("count", 0)) if snap.exists else 0
            if count >= limit:
                return False
            _write(ref, txn, {"kind": kind, "count": count + 1, "updated_at": now,
                              "expires_at": now + timedelta(days=keep_days)}, create=not snap.exists)
            return True

        return _run_in_transaction(self.db, decide)

    def release(self, kind: str, value: str, window: str) -> None:
        """Give one use back (a send that failed, so the person can try again)."""
        ref = self._counter_ref(kind, value, window)

        def decide(txn):
            snap = _read(ref, txn)
            if snap.exists:
                count = int((snap.to_dict() or {}).get("count", 0))
                _write(ref, txn, {"count": max(0, count - 1)})

        _run_in_transaction(self.db, decide)


def _is_usable(rec: dict, now: datetime) -> bool:
    expires = aware(rec.get("expires_at"))
    return rec.get("status") == "pending" and bool(expires) and expires > now


class OutboxStore:
    """Confirmation emails that were stored instead of sent. Testing deploy only: every method checks."""

    def __init__(self, db):
        if db is None:
            raise StoreUnavailable("Firestore is not configured")
        self.db = db

    def add(self, to: str, subject: str, body: str, link: str, record_id: str) -> None:
        coll = outbox_collection()   # raises outside testing
        self.db.collection(coll).document().set({
            "to": to, "subject": subject, "body": body, "link": link,
            "record": record_id, "created_at": utcnow(), "env": "testing"}, timeout=FS_TIMEOUT)

    def recent(self, limit: int = OUTBOX_SHOWN) -> List[dict]:
        coll = outbox_collection()
        rows = [s.to_dict() or {} for s in self.db.collection(coll).order_by(
            "created_at", direction="DESCENDING").limit(limit).stream(timeout=FS_TIMEOUT)]
        return rows


def delete_requests_by_email(db, email: str) -> dict:
    """Delete every access request with this address in every environment's collection, and the testing
    outbox rows for it (account deletion). Returns {collection: deleted}. Raises on a Firestore error."""
    counts = {}
    email = (email or "").strip().lower()
    for env in KNOWN_ENVS + ("dev",):
        name = f"access_requests_{env}"
        n = 0
        if email:
            for snap in list(db.collection(name).where("email", "==", email).stream()):
                snap.reference.delete()
                n += 1
        counts[name] = n
    n = 0
    if email:   # the testing outbox holds the confirmation email, with its link, for this address
        for snap in list(db.collection(OUTBOX_COLLECTION).where("to", "==", email).stream()):
            snap.reference.delete()
            n += 1
    counts[OUTBOX_COLLECTION] = n
    return counts


_store_factory = None
_lock = threading.Lock()


def _firestore():
    from justdata.main.auth.services.firebase_client import get_firestore_client
    return get_firestore_client()


def get_store() -> AccessStore:
    if _store_factory is not None:
        return _store_factory()
    return AccessStore(_firestore())


def get_outbox() -> OutboxStore:
    if _store_factory is not None:
        return OutboxStore(_store_factory().db)
    return OutboxStore(_firestore())


def set_store_factory(factory) -> None:
    """Tests replace the store; None puts the real one back."""
    global _store_factory
    _store_factory = factory
