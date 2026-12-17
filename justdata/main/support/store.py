"""Firestore storage for support chat conversations.

One collection per environment, the same way report_jobs_<env> and
report_shares_<env> keep deploys apart in the shared Firestore database:
support_conversations_testing, _staging, _production, or _dev when
JUSTDATA_ENV is unset. Sign-in accounts are shared by every deploy, so account
deletion clears the person's conversations in all of them.

Conversation document (auto ID):
  uid, user_email, user_name, organization, user_type, page_url,
  slack_channel, slack_thread_ts, status ("open"), env,
  created_at, updated_at, last_seen_at, last_notice_at
Messages subcollection "messages", one document per message:
  sender ("user" or "staff"), name, text, at, slack_ts
  Document IDs: "u-<uuid>" for user messages, "s-<slack ts>" for staff replies.
  A staff reply is written with create(), so a second delivery of the same
  Slack message fails the create and is ignored (the dedupe).
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

KNOWN_ENVS = ("testing", "staging", "production")
DEV_ENV = "dev"
CHAT_SITES = ("testing", "staging")   # the sites with the chat button; they share one Slack app and channel
COLLECTION_PREFIX = "support_conversations_"
ALL_COLLECTIONS = tuple(f"{COLLECTION_PREFIX}{e}" for e in KNOWN_ENVS + (DEV_ENV,))
MESSAGES = "messages"
DELETE_BATCH = 400


class StoreUnavailable(Exception):
    """Firestore is not configured or could not be reached."""


def collection_name() -> str:
    import os
    env = os.getenv("JUSTDATA_ENV")
    return f"{COLLECTION_PREFIX}{env if env in KNOWN_ENVS else DEV_ENV}"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt):
    if isinstance(dt, datetime) and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _is_already_exists(e: Exception) -> bool:
    try:
        from google.api_core import exceptions as gexc
        if isinstance(e, (gexc.AlreadyExists, gexc.Conflict)):
            return True
    except ImportError:   # pragma: no cover
        pass
    return type(e).__name__ in ("AlreadyExists", "Conflict")


class SupportStore:
    def __init__(self, db, env: Optional[str] = None):
        """env: another site's name, to work in its collection; None for this site's own."""
        if db is None:
            raise StoreUnavailable("Firestore is not configured")
        self.db = db
        self.env = env

    def _coll(self):
        return self.db.collection(f"{COLLECTION_PREFIX}{self.env}" if self.env else collection_name())

    # ---------------------------------------------------------- conversations

    def user_conversations(self, uid: str) -> List[dict]:
        """Every conversation the user has on this deploy, newest first.
        Equality on uid only, so no composite index is needed."""
        rows = []
        for snap in self._coll().where("uid", "==", uid).stream():
            data = snap.to_dict() or {}
            data["id"] = snap.id
            rows.append(data)
        rows.sort(key=lambda r: aware(r.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc),
                  reverse=True)
        return rows

    def current_conversation(self, uid: str, idle_days: int) -> Optional[dict]:
        """The open conversation the next message joins, or None to start a new one."""
        cutoff = utcnow() - timedelta(days=idle_days)
        for conv in self.user_conversations(uid):
            if conv.get("status") != "open":
                continue
            updated = aware(conv.get("updated_at"))
            if updated and updated >= cutoff:
                return conv
            return None
        return None

    def latest_conversation(self, uid: str) -> Optional[dict]:
        convs = self.user_conversations(uid)
        return convs[0] if convs else None

    def create_conversation(self, fields: dict) -> str:
        now = utcnow()
        conv_id = uuid.uuid4().hex
        record = {"status": "open", "created_at": now, "updated_at": now,
                  "last_seen_at": now, "last_notice_at": None, **fields}
        self._coll().document(conv_id).set(record)
        return conv_id

    def get_conversation(self, conv_id: str) -> Optional[dict]:
        snap = self._coll().document(conv_id).get()
        if not snap.exists:
            return None
        data = snap.to_dict() or {}
        data["id"] = conv_id
        return data

    def find_by_thread(self, thread_ts: str) -> Optional[dict]:
        for snap in self._coll().where("slack_thread_ts", "==", thread_ts).stream():
            data = snap.to_dict() or {}
            data["id"] = snap.id
            return data
        return None

    def locate_thread(self, thread_ts: str):
        """(store, conversation) for a Slack thread, or (None, None). Slack sends every reply to one site, the
        testing one, so the other chat site's conversations are looked at too and the reply is saved there."""
        others = [e for e in CHAT_SITES if f"{COLLECTION_PREFIX}{e}" != collection_name()]
        for store in [self] + [SupportStore(self.db, e) for e in others]:
            conv = store.find_by_thread(thread_ts)
            if conv:
                return store, conv
        return None, None

    def touch(self, conv_id: str, **fields) -> None:
        self._coll().document(conv_id).update({"updated_at": utcnow(), **fields})

    # ---------------------------------------------------------- messages

    def add_user_message(self, conv_id: str, name: str, text: str) -> dict:
        msg = {"sender": "user", "name": name, "text": text, "at": utcnow(), "slack_ts": None}
        ref = self._coll().document(conv_id).collection(MESSAGES).document(f"u-{uuid.uuid4().hex}")
        ref.set(msg)
        self.touch(conv_id)
        return msg

    def add_staff_message(self, conv_id: str, slack_ts: str, name: str, text: str) -> Optional[dict]:
        """Store a staff reply. Returns None when this Slack message is already
        stored (a repeated delivery)."""
        msg = {"sender": "staff", "name": name, "text": text, "at": utcnow(), "slack_ts": slack_ts}
        ref = self._coll().document(conv_id).collection(MESSAGES).document(f"s-{slack_ts}")
        try:
            ref.create(msg)
        except Exception as e:
            if _is_already_exists(e):
                return None
            raise
        self.touch(conv_id, last_staff_reply_at=msg["at"])
        return msg

    def messages(self, conv_id: str) -> List[dict]:
        rows = [s.to_dict() or {} for s in
                self._coll().document(conv_id).collection(MESSAGES).stream()]
        rows.sort(key=lambda m: aware(m.get("at")) or datetime.min.replace(tzinfo=timezone.utc))
        return rows

    def user_messages_since(self, uid: str, since: datetime) -> int:
        """User messages sent on this deploy since `since`, for the rate limit."""
        count = 0
        for conv in self.user_conversations(uid):
            updated = aware(conv.get("updated_at"))
            if updated and updated < since:
                continue
            for m in self.messages(conv["id"]):
                at = aware(m.get("at"))
                if m.get("sender") == "user" and at and at >= since:
                    count += 1
        return count

    def mark_seen(self, conv: dict, min_gap_seconds: int = 30) -> None:
        """The user's page just checked in (tab visible). Written at most every min_gap_seconds, so the 3 to 8 second
        polling of an open chat window costs a write only now and then."""
        now = utcnow()
        last = aware(conv.get("last_seen_at"))
        if last and (now - last).total_seconds() < min_gap_seconds:
            return
        self._coll().document(conv["id"]).update({"last_seen_at": now})

    @staticmethod
    def notice_skip_reason(conv: dict, presence_seconds: int, repeat_seconds: int, now=None) -> Optional[str]:
        """Why a notice email should NOT go out now, or None when it may. Two rules: no email while the user is here
        (their page checked in within presence_seconds), and one email per absence (none if one went out after they last
        looked), except a reminder after repeat_seconds if they never came back."""
        now = now or utcnow()
        seen, noticed = aware(conv.get("last_seen_at")), aware(conv.get("last_notice_at"))
        if seen and (now - seen).total_seconds() < presence_seconds:
            return "the user is on the page"
        if noticed and (not seen or noticed >= seen) and (now - noticed).total_seconds() < repeat_seconds:
            return "already emailed since they last looked"
        return None

    def claim_notice(self, conv_id: str, presence_seconds: int, repeat_seconds: int):
        """(True, None) and the time is recorded when a notice email may go out now, else (False, reason)."""
        conv = self.get_conversation(conv_id)
        if not conv:
            return False, "no conversation"
        reason = self.notice_skip_reason(conv, presence_seconds, repeat_seconds)
        if reason:
            return False, reason
        self._coll().document(conv_id).update({"last_notice_at": utcnow()})
        return True, None


def delete_user_conversations(db, uid: str) -> Dict[str, int]:
    """Delete every support conversation `uid` has, with its messages, in every
    environment's collection. Messages go first, so a failure partway leaves a
    conversation a rerun finds again. Slack messages are not touched. Returns
    {collection: conversations deleted}. Raises on any Firestore error."""
    if not uid:
        raise ValueError("uid is required")
    counts: Dict[str, int] = {}
    for name in ALL_COLLECTIONS:
        n = 0
        for snap in list(db.collection(name).where("uid", "==", uid).stream()):
            ref = snap.reference
            refs = [d.reference for d in ref.collection(MESSAGES).stream()]
            for i in range(0, len(refs), DELETE_BATCH):
                batch = db.batch()
                for r in refs[i:i + DELETE_BATCH]:
                    batch.delete(r)
                batch.commit()
            ref.delete()
            n += 1
        counts[name] = n
    return counts


_store_factory = None


def get_store() -> SupportStore:
    """The Firestore store. Tests replace it with set_store_factory()."""
    if _store_factory is not None:
        return _store_factory()
    from justdata.main.auth.services.firebase_client import get_firestore_client
    return SupportStore(get_firestore_client())


def set_store_factory(factory) -> None:
    global _store_factory
    _store_factory = factory
