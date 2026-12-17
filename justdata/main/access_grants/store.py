"""Firestore storage for access grants: access_grants_<env>, one document per person per environment.

The document id is the SHA-256 of the lowercase address. It is not an HMAC under SECRET_KEY because the address is
stored in the document anyway, so a keyed id hides nothing, and rotating the key would orphan every grant.
A grant in one environment's collection means nothing in another's.

Fields: email, name, organization, level, starts_at, ends_at, granted_by {uid, email}, reason, request_ref,
status (active, ended, revoked), history (newest last), reminders {"14": time, "3": time, "0": time}, env,
created_at, updated_at.

Every change is one transaction. Staff changes carry what the page showed ("expect"), so two staff acting on the
same grant cannot both apply: the second is told to reload.
"""
import hashlib
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

from justdata.main.access_grants import rules
from justdata.main.firestore_txn import FS_TIMEOUT, collection_suffix, read, run_in_transaction, write
from justdata.main.support.store import KNOWN_ENVS, StoreUnavailable

COLLECTION_PREFIX = "access_grants_"
LIST_CAP = 500
OK, MISSING, CHANGED, INVALID = "ok", "missing", "changed", "invalid"


def collection_name() -> str:
    return f"{COLLECTION_PREFIX}{collection_suffix()}"


def grant_key(email: str) -> str:
    return hashlib.sha256(rules.clean_email(email).encode("utf-8")).hexdigest()


def _who(staff: dict) -> dict:
    return {"uid": str((staff or {}).get("uid") or ""), "email": str((staff or {}).get("email") or "")}


def _entry(action: str, staff: dict, now: datetime, **detail) -> dict:
    return {"at": now, "by": _who(staff), "action": action, **detail}


def _with_history(grant: dict, entry: dict) -> list:
    return (list(grant.get("history") or []) + [entry])[-rules.HISTORY_MAX:]


def epoch(value) -> Optional[int]:
    moment = rules.aware(value)
    return int(moment.timestamp()) if moment else None


class GrantStore:
    def __init__(self, db):
        if db is None:
            raise StoreUnavailable("Firestore is not configured")
        self.db = db

    def _coll(self):
        return self.db.collection(collection_name())

    def _ref(self, email: str):
        return self._coll().document(grant_key(email))

    # ---------------------------------------------------------- reads (raise when Firestore cannot be read)

    def get(self, email: str) -> Optional[dict]:
        if not rules.clean_email(email):
            return None
        snap = self._ref(email).get(timeout=FS_TIMEOUT)
        return (snap.to_dict() or {}) if snap.exists else None

    def list_all(self, cap: int = LIST_CAP) -> Dict[str, dict]:
        """{email: grant} for the page that lists people."""
        out = {}
        for snap in self._coll().limit(cap).stream(timeout=FS_TIMEOUT):
            data = snap.to_dict() or {}
            if data.get("email"):
                out[data["email"]] = data
        return out

    def list_active(self, cap: int = LIST_CAP) -> List[dict]:
        """Grants whose stored status is active (a single equality filter, so no index is needed)."""
        return [s.to_dict() or {} for s in
                self._coll().where("status", "==", rules.ACTIVE).limit(cap).stream(timeout=FS_TIMEOUT)]

    # ---------------------------------------------------------- approval (inside the request's decision)

    def grant_writer(self, *, request_id: str, level: str, days: int, reason: str, staff: dict,
                     now: datetime) -> Callable:
        """The `also` step for AccessStore.decide: runs in the same transaction as the decision, creates the
        grant or extends it from today or its current end date (whichever is later), and returns what to
        record on the request. Reads before it writes."""
        def apply(txn, rec: dict) -> dict:
            email = rules.clean_email(rec.get("email"))
            ref = self._ref(email)
            snap = read(ref, txn)
            old = (snap.to_dict() or {}) if snap.exists else None
            renewal = rec.get("kind") == "renewal" and old is not None
            ends = rules.new_end(now, old.get("ends_at") if old else None, days)
            org = (rec.get("organization") or {}).get("name") or (old or {}).get("organization") or ""
            entry = _entry("renewed" if old else "granted", staff, now, level=level, ends_at=ends, days=days,
                           reason=reason, request_ref=request_id[:8])
            grant = {
                "email": email, "name": rec.get("name") or (old or {}).get("name") or "", "organization": org,
                "level": level, "starts_at": (old or {}).get("starts_at") or now, "ends_at": ends,
                "granted_by": _who(staff), "reason": reason, "request_ref": request_id[:8],
                "status": rules.ACTIVE, "history": _with_history(old or {}, entry), "reminders": {},
                "env": (old or {}).get("env") or collection_suffix(),
                "created_at": (old or {}).get("created_at") or now, "updated_at": now,
            }
            write(ref, txn, grant, create=True)
            return {"grant": {"level": level, "days": days, "ends_at": ends, "renewal": renewal}}
        return apply

    # ---------------------------------------------------------- staff changes

    def _change(self, email: str, expect: Dict[str, object], change: Callable) -> Tuple[str, Optional[dict]]:
        """One transaction: read the grant, refuse if it is not what the page showed, apply `change(grant)`
        which returns the fields to update plus a history entry."""
        ref = self._ref(email)

        def run(txn):
            snap = read(ref, txn)
            if not snap.exists:
                return MISSING, None
            grant = snap.to_dict() or {}
            if "ends_at" in expect and epoch(grant.get("ends_at")) != expect["ends_at"]:
                return CHANGED, grant
            if "level" in expect and grant.get("level") != expect["level"]:
                return CHANGED, grant
            fields, entry = change(grant)
            fields = {**fields, "history": _with_history(grant, entry), "updated_at": entry["at"]}
            write(ref, txn, fields)
            return OK, {**grant, **fields}

        return run_in_transaction(self.db, run)

    def extend(self, email: str, days: int, staff: dict, expect_ends_at: Optional[int], now: datetime):
        def change(grant):
            ends = rules.new_end(now, grant.get("ends_at"), days)
            return ({"ends_at": ends, "status": rules.ACTIVE, "reminders": {}, "box_pending": False},
                    _entry("extended", staff, now, days=days, ends_at=ends))
        return self._change(email, {"ends_at": expect_ends_at}, change)

    def end_now(self, email: str, staff: dict, expect_ends_at: Optional[int], now: datetime):
        def change(grant):
            return ({"ends_at": now, "status": rules.REVOKED, "box_pending": True},
                    _entry("ended_early", staff, now, ends_at=now))
        return self._change(email, {"ends_at": expect_ends_at}, change)

    def change_level(self, email: str, level: str, staff: dict, expect_level: str, now: datetime):
        def change(grant):
            return ({"level": level}, _entry("level_changed", staff, now, level=level, was=grant.get("level")))
        return self._change(email, {"level": expect_level}, change)

    # ---------------------------------------------------------- the daily job

    def claim_reminder(self, email: str, day: int, now: datetime, also: Tuple[int, ...] = ()) -> bool:
        """Mark one reminder (and any earlier thresholds it covers) as sent. True once, for the one caller that
        marks it. A reminder is marked before it is sent and given back if the send definitely failed."""
        ref = self._ref(email)

        def run(txn):
            snap = read(ref, txn)
            grant = (snap.to_dict() or {}) if snap.exists else {}
            sent = dict(grant.get("reminders") or {})
            if grant.get("status") != rules.ACTIVE or str(day) in sent:
                return False
            for d in (day,) + tuple(also):
                sent[str(d)] = now
            write(ref, txn, {"reminders": sent})
            return True

        return run_in_transaction(self.db, run)

    def release_reminder(self, email: str, days: Tuple[int, ...]) -> None:
        ref = self._ref(email)

        def run(txn):
            snap = read(ref, txn)
            if snap.exists:
                sent = {k: v for k, v in ((snap.to_dict() or {}).get("reminders") or {}).items()
                        if k not in {str(d) for d in days}}
                write(ref, txn, {"reminders": sent})

        run_in_transaction(self.db, run)

    def claim_over(self, email: str) -> bool:
        """Record that a grant has run out, and that its HubSpot box still has to be unticked (box_pending).
        True when there is a box to untick: a grant that has just run out, or one whose box could not be
        unticked before. An extended or renewed grant is neither, whatever the caller read earlier."""
        ref = self._ref(email)

        def run(txn):
            snap = read(ref, txn)
            grant = (snap.to_dict() or {}) if snap.exists else {}
            if grant.get("status") == rules.ACTIVE and rules.view(grant, rules.now_utc()).state == rules.ENDED:
                write(ref, txn, {"status": rules.ENDED, "box_pending": True})
                return True
            return bool(grant.get("box_pending")) and grant.get("status") in (rules.ENDED, rules.REVOKED)

        return run_in_transaction(self.db, run)

    def box_done(self, email: str) -> None:
        """The HubSpot box has been dealt with, so it is never unticked again for this grant."""
        ref = self._ref(email)

        def run(txn):
            snap = read(ref, txn)
            if snap.exists and (snap.to_dict() or {}).get("box_pending"):
                write(ref, txn, {"box_pending": False})

        run_in_transaction(self.db, run)

    def list_box_pending(self, cap: int = LIST_CAP) -> List[dict]:
        """Ended grants whose HubSpot box could not be unticked yet."""
        return [s.to_dict() or {} for s in
                self._coll().where("box_pending", "==", True).limit(cap).stream(timeout=FS_TIMEOUT)]


def delete_grants_by_email(db, email: str) -> Dict[str, int]:
    """Delete every grant for this address in every environment's collection (account deletion).
    Returns {collection: deleted}. Raises on a Firestore error."""
    counts = {}
    email = rules.clean_email(email)
    for env in KNOWN_ENVS + ("dev",):
        name = f"{COLLECTION_PREFIX}{env}"
        n = 0
        if email:
            for snap in list(db.collection(name).where("email", "==", email).stream()):
                snap.reference.delete()
                n += 1
        counts[name] = n
    return counts


_store_factory = None


def get_store() -> GrantStore:
    if _store_factory is not None:
        return _store_factory()
    from justdata.main.auth.services.firebase_client import get_firestore_client
    return GrantStore(get_firestore_client())


def set_store_factory(factory) -> None:
    """Tests replace the store; None puts the real one back."""
    global _store_factory
    _store_factory = factory
