"""Storage for admin share links.

One Firestore document per share, keyed by its token, in `report_shares_<env>`
(report_shares_testing, _staging, _production, or _dev when JUSTDATA_ENV is unset),
the same per-environment pattern as DataExplorer's report_jobs_<env>.

Record fields:
    token, app ('dataexplorer' | 'lendsight' | 'bizsight' | 'branchsight'), job_id,
    job_key ('<app>:<job_id>', for the reuse and revoke lookups), report_kind, title,
    description, created_by (Firebase uid of the admin), report_owner (the DataExplorer
    report's owner uid, for account deletion; None for Sight reports), created_at,
    expires_at, revoked (bool), revoked_at, revoked_by,
    snapshot ({chunks, bytes, sha256} or None), preview ({chunks, bytes, sha256} or None).

Two subcollections hold bytes, chunked under Firestore's 1 MiB document limit:
`snapshot_chunks` (a Sight report's data, gzip JSON, copied when the share is made, so the
public page never reads BigQuery) and `preview_chunks` (the 1200x630 social preview PNG,
drawn when the share is made, so a visitor never causes rendering). A DataExplorer report
is read from its own job store.

Admin setup (optional, cleanup only; nothing here is created by the app): Firestore TTL
policies on collection groups `snapshot_chunks` and `preview_chunks`, field `expires_at`.

Account deletion (main/auth/services/account_deletion.py) calls delete_account_shares,
which deletes every share a person created, and every share of their DataExplorer reports,
with the chunks, in every environment's collection.
"""
import abc
import copy
import gzip
import hashlib
import json
import logging
import os
import threading
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

KNOWN_ENVS = ("testing", "staging", "production")
ALL_COLLECTIONS = tuple(f"report_shares_{e}" for e in KNOWN_ENVS + ("dev",))
SNAPSHOT = "snapshot_chunks"
PREVIEW = "preview_chunks"
SUBCOLLECTIONS = (SNAPSHOT, PREVIEW)
CHUNK_BYTES = 700_000


class ShareStoreUnavailable(Exception):
    """Firestore is not configured on a deployed service."""


def collection_name() -> str:
    env = os.getenv("JUSTDATA_ENV")
    return f"report_shares_{env if env in KNOWN_ENVS else 'dev'}"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt):
    if isinstance(dt, datetime) and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _json_default(o):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    for attr in ("tolist", "item"):
        if hasattr(o, attr):
            return getattr(o, attr)()
    return str(o)


def chunk_bytes(raw: bytes) -> Tuple[List[bytes], Dict]:
    chunks = [raw[i:i + CHUNK_BYTES] for i in range(0, len(raw), CHUNK_BYTES)] or [b""]
    return chunks, {"chunks": len(chunks), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def join_chunks(chunks: List[bytes], meta: Dict) -> bytes:
    raw = b"".join(chunks)
    if meta.get("sha256") and hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("stored bytes are incomplete or corrupt")
    return raw


def pack(payload: Dict) -> Tuple[List[bytes], Dict]:
    return chunk_bytes(gzip.compress(json.dumps(payload, default=_json_default).encode("utf-8")))


def unpack(chunks: List[bytes], meta: Dict) -> Dict:
    return json.loads(gzip.decompress(join_chunks(chunks, meta)).decode("utf-8"))


class ShareStore(abc.ABC):
    @abc.abstractmethod
    def create(self, record: Dict) -> None: ...

    @abc.abstractmethod
    def get(self, token: str) -> Optional[Dict]: ...

    @abc.abstractmethod
    def update(self, token: str, fields: Dict) -> None: ...

    @abc.abstractmethod
    def find(self, job_key: str) -> List[Dict]:
        """Every share of one report (equality on job_key only, so no composite index)."""

    @abc.abstractmethod
    def put_chunks(self, token: str, sub: str, chunks: List[bytes], expires_at: Optional[datetime]) -> None: ...

    @abc.abstractmethod
    def get_chunks(self, token: str, sub: str) -> Optional[List[bytes]]: ...

    # Sight report data
    def put_snapshot(self, token, chunks, expires_at):
        self.put_chunks(token, SNAPSHOT, chunks, expires_at)

    def get_snapshot_chunks(self, token):
        return self.get_chunks(token, SNAPSHOT)


class InMemoryShareStore(ShareStore):
    """Tests and local runs without Firestore."""

    def __init__(self):
        self._lock = threading.RLock()
        self._records: Dict[str, Dict] = {}
        self._chunks: Dict[Tuple[str, str], List[bytes]] = {}

    def create(self, record):
        with self._lock:
            if record["token"] in self._records:
                raise ValueError("share exists")
            self._records[record["token"]] = copy.deepcopy(record)

    def get(self, token):
        with self._lock:
            rec = self._records.get(token)
            return copy.deepcopy(rec) if rec is not None else None

    def update(self, token, fields):
        with self._lock:
            if token in self._records:
                self._records[token].update(copy.deepcopy(fields))

    def find(self, job_key):
        with self._lock:
            return [copy.deepcopy(r) for r in self._records.values() if r.get("job_key") == job_key]

    def put_chunks(self, token, sub, chunks, expires_at):
        with self._lock:
            self._chunks[(token, sub)] = [bytes(c) for c in chunks]

    def get_chunks(self, token, sub):
        with self._lock:
            chunks = self._chunks.get((token, sub))
            return list(chunks) if chunks else None

    def delete_for_account(self, uid: str) -> int:
        with self._lock:
            gone = [t for t, r in self._records.items() if uid and uid in (r.get("created_by"), r.get("report_owner"))]
            for t in gone:
                self._records.pop(t, None)
                for sub in SUBCOLLECTIONS:
                    self._chunks.pop((t, sub), None)
            return len(gone)


class FirestoreShareStore(ShareStore):
    def __init__(self, db, collection: Optional[str] = None):
        self._db = db
        self._collection = collection or collection_name()

    def _ref(self, token):
        return self._db.collection(self._collection).document(token)

    def create(self, record):
        from google.api_core.exceptions import AlreadyExists
        try:
            self._ref(record["token"]).create(record)
        except AlreadyExists as e:
            raise ValueError("share exists") from e

    def get(self, token):
        snap = self._ref(token).get()
        return snap.to_dict() if snap.exists else None

    def update(self, token, fields):
        from google.api_core.exceptions import NotFound
        try:
            self._ref(token).update(fields)
        except NotFound:
            pass

    def find(self, job_key):
        q = self._db.collection(self._collection).where("job_key", "==", job_key).limit(100)
        return [d.to_dict() for d in q.stream()]

    def put_chunks(self, token, sub, chunks, expires_at):
        coll = self._ref(token).collection(sub)
        for i, data in enumerate(chunks):
            doc = {"index": i, "data": bytes(data)}
            if expires_at is not None:
                doc["expires_at"] = expires_at
            coll.document(f"{i:05d}").set(doc)

    def get_chunks(self, token, sub):
        docs = list(self._ref(token).collection(sub).stream())
        if not docs:
            return None
        rows = sorted((d.to_dict() for d in docs), key=lambda r: r.get("index", 0))
        return [bytes(r["data"]) for r in rows]


OWNER_FIELDS = ("created_by", "report_owner")


def delete_account_shares(db, uid: str) -> Dict[str, int]:
    """Delete every share `uid` created, and every share of a DataExplorer report `uid`
    owns, with their chunk subcollections, in every environment's collection. Chunks go
    first, so a failure partway leaves a record a rerun finds again. Returns
    {collection: shares deleted}. Raises on any Firestore error (the caller records it
    and stops before deleting the sign-in account)."""
    if not uid:
        raise ValueError("uid is required")
    counts: Dict[str, int] = {}
    for name in ALL_COLLECTIONS:
        seen = set()
        for field in OWNER_FIELDS:
            for snap in list(db.collection(name).where(field, "==", uid).stream()):
                ref = snap.reference
                key = getattr(ref, "path", None) or getattr(ref, "key", None) or getattr(snap, "id", None) or id(ref)
                if key in seen:
                    continue
                seen.add(key)
                for sub in SUBCOLLECTIONS:
                    sub_coll = getattr(ref, "collection", None)
                    if sub_coll is None:
                        continue
                    for doc in list(sub_coll(sub).stream()):
                        doc.reference.delete()
                ref.delete()
        counts[name] = len(seen)
    return counts


_store: Optional[ShareStore] = None
_store_lock = threading.Lock()


def get_share_store() -> ShareStore:
    """Firestore when the app has a client; memory only for local development."""
    global _store
    if _store is not None:
        return _store
    with _store_lock:
        if _store is not None:
            return _store
        db = None
        try:
            from justdata.main.auth.services.firebase_client import get_firestore_client
            db = get_firestore_client()
        except Exception as e:  # noqa: BLE001
            logger.error("Share store: Firestore client failed (%s)", type(e).__name__)
        if db is not None:
            _store = FirestoreShareStore(db)
        elif os.getenv("K_SERVICE") or os.getenv("JUSTDATA_ENV"):
            raise ShareStoreUnavailable("The share store is not available.")
        else:
            logger.warning("Share store: no Firestore client; using in-memory store (local only)")
            _store = InMemoryShareStore()
        return _store


def set_share_store(store: Optional[ShareStore]) -> None:
    """Replace the process-wide store (tests)."""
    global _store
    _store = store
