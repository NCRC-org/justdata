"""Shared storage for DataExplorer report jobs.

One Firestore document per job (`report_jobs/{job_id}`, or `report_jobs_testing`
when JUSTDATA_ENV=testing) holds the job's status, progress, request and
result location. The finished result is stored gzip-compressed in chunks in the
subcollection `result_chunks`, so any Cloud Run instance can report a job's
status and serve its report, not only the instance that ran it.

This module is storage only: an abstract interface, an in-memory fake used by
tests and local runs without Firestore, and the Firestore implementation. The
rules (heartbeat, stale restart, reuse, ownership) live in job_service.py.

Record fields (the future "Your reports" page reads these):
    job_id, owner (Firebase uid), owner_type (role at request time), app
    ('dataexplorer'), report_type ('lender' | 'area'), status
    (queued | running | done | failed | no_data), percent, step, error
    ({message, ref} or None), heartbeat_at, created_at, updated_at, request
    (the posted wizard data), request_hash, cost ({bytes_billed, queries,
    bigquery, ai, total} or None), attempts, report_version, data_version,
    notified (True once the "report is ready" email went out; report_email.py also
    keeps notify_pending, notify_base_url, notify_attempts, notify_claimed_at), result ({chunks, bytes,
    sha256, stored_at, expires_at} or None).

Operations notes. There is no data-version signal, so REPORT_REVISIONS['dataexplorer']
(shared/utils/analysis_cache.py) must be bumped whenever a change alters the figures a
report holds, or the data is refreshed in a way reports should not outlive; stored reports
are reused and reopened only while it matches. Result expiry depends on a Firestore TTL
policy on result_chunks.expires_at, or a scheduled call to JobService.prune_expired().

Expiry. Each chunk document carries `expires_at` (90 days after the result was
stored). A Firestore TTL policy on the collection group `result_chunks`, field
`expires_at`, deletes expired chunks and leaves the job record in place (a TTL
on the record itself would delete it, which the product rules forbid). The app
also refuses an expired result (record.result.expires_at) and
`prune_expired_results` deletes expired chunks if the TTL policy is not set.

Admin setup (nothing here is created by the app; an admin does it in the Firestore console):
- TTL policy: collection group `result_chunks`, field `expires_at`. One policy covers the
  chunk subcollections under every environment's collection (report_jobs_testing, _staging,
  _production, _dev). It is cleanup only; the app works without it.
- Single-field index exemption: collection group `result_chunks`, field `data`, disable
  ascending, descending and array indexing (and `token`, `index` need no change). Firestore
  indexes every field by default, and the chunk bytes should not be indexed.
- No composite index is needed for anything the app calls today. find_by_request uses two
  equality filters and list_by_owner (the account page's "Your reports") uses one equality
  filter on owner, both served by Firestore's automatic single-field indexes. list_by_owner
  sorts newest first in Python, so it needs no index on created_at.
Equivalent firestore.indexes.json fieldOverrides entry:
  {"collectionGroup": "result_chunks", "fieldPath": "data", "indexes": []}
"""
import abc
import copy
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

APP = "dataexplorer"
CHUNKS = "result_chunks"

QUEUED, RUNNING, DONE, FAILED, NO_DATA = "queued", "running", "done", "failed", "no_data"
ACTIVE = (QUEUED, RUNNING)
TERMINAL = (DONE, FAILED, NO_DATA)


class JobStoreUnavailable(Exception):
    """The shared job store cannot be reached or is not configured. Retryable."""


KNOWN_ENVS = ("testing", "staging", "production")
DEV_ENV = "dev"                                      # JUSTDATA_ENV unset (a local run)
# One collection per environment, so a report built on staging is never served on
# production. The plain `report_jobs` collection (an earlier layout) never received data
# from a deployed site; it is still listed for account deletion, in case a local run
# with Firestore credentials wrote to it.
LEGACY_COLLECTION = "report_jobs"
ENV_COLLECTIONS = tuple(f"report_jobs_{e}" for e in KNOWN_ENVS + (DEV_ENV,))
# Sign-in accounts are shared by every deploy, so account deletion covers all of them.
ALL_COLLECTIONS = ENV_COLLECTIONS + (LEGACY_COLLECTION,)
OWNER_FIELD = "owner"                                # Firebase uid on every job record
DELETE_BATCH = 400                                   # under Firestore's 500 writes per batch


def collection_name() -> str:
    """This deploy's collection: report_jobs_<JUSTDATA_ENV> for testing, staging and
    production, report_jobs_dev when it is unset or anything else (read at call time)."""
    env = os.getenv("JUSTDATA_ENV")
    return f"report_jobs_{env if env in KNOWN_ENVS else DEV_ENV}"


def delete_owner_jobs(db, collection: str, owner: str):
    """Delete every job record `owner` holds in `collection`, with each job's result
    chunks (a subcollection is not deleted with its parent). Chunks go first, in
    batches, then the record, so a failure partway leaves a record that a rerun
    finds again. Returns (jobs deleted, chunks deleted). Raises on any Firestore error."""
    if not owner:
        raise ValueError("owner is required")
    jobs = chunks = 0
    for snap in list(db.collection(collection).where(OWNER_FIELD, "==", owner).stream()):
        refs = [d.reference for d in snap.reference.collection(CHUNKS).stream()]
        for i in range(0, len(refs), DELETE_BATCH):
            batch = db.batch()
            for ref in refs[i:i + DELETE_BATCH]:
                batch.delete(ref)
            batch.commit()
        chunks += len(refs)
        snap.reference.delete()
        jobs += 1
    return jobs, chunks


def firestore_safe(value):
    """Plain Firestore values: numpy and Decimal numbers become Python numbers, sets and
    tuples become lists, anything unknown becomes text. Dict keys become text."""
    from decimal import Decimal
    if value is None or isinstance(value, (bool, int, float, str, bytes, datetime)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(k): firestore_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [firestore_safe(v) for v in value]
    for attr in ("tolist", "item"):                    # numpy arrays and scalars, pandas Series
        if hasattr(value, attr):
            return firestore_safe(getattr(value, attr)())
    return str(value)


def encode_record(record: Dict) -> Dict:
    """The record as Firestore stores it. The wizard payload comes from the browser and
    may hold an array inside an array or an odd key, which Firestore rejects, so it is
    stored as one JSON text field (request_json) and rebuilt on read."""
    import json
    out = firestore_safe(record)
    if "request" in out:
        out["request_json"] = json.dumps(record.get("request"), default=str)
        del out["request"]
    return out


def decode_record(data: Optional[Dict]) -> Optional[Dict]:
    import json
    if data is None:
        return None
    data = dict(data)
    if "request_json" in data:
        data["request"] = json.loads(data.pop("request_json"))
    return data


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _newest_first(rows: List[Dict]) -> List[Dict]:
    """Rows sorted by created_at, newest first; a missing or naive time sorts as oldest or UTC."""
    floor = datetime.min.replace(tzinfo=timezone.utc)

    def key(r):
        t = r.get("created_at")
        if not isinstance(t, datetime):
            return floor
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)

    return sorted(rows, key=key, reverse=True)


class JobStore(abc.ABC):
    """What the job service needs from storage."""

    @abc.abstractmethod
    def create(self, record: Dict) -> None:
        """Insert a new job record. Raises ValueError if the id exists."""

    @abc.abstractmethod
    def get(self, job_id: str) -> Optional[Dict]:
        """The record, or None."""

    @abc.abstractmethod
    def update(self, job_id: str, fields: Dict) -> None:
        """Merge fields into the record (no-op if it does not exist)."""

    @abc.abstractmethod
    def transact(self, job_id: str, fn: Callable[[Dict], Optional[Dict]]) -> Optional[Dict]:
        """Atomically read the record, call fn(record) -> fields to write (or
        None to write nothing), and return the record as it stands afterwards.
        Returns None if the record does not exist. Two instances calling this
        at once are serialized, so only one sees a given state."""

    @abc.abstractmethod
    def find_by_request(self, owner: str, request_hash: str) -> List[Dict]:
        """Records for this owner and request hash (equality query only, so no
        composite index is needed); the caller picks the newest."""

    @abc.abstractmethod
    def list_by_owner(self, owner: str, limit: int = 200) -> List[Dict]:
        """Up to `limit` of an owner's records, newest first (the account page's "Your
        reports"). Reads by owner equality only, so no composite index is needed, and sorts
        in Python. Past `limit` records, which ones are read is not defined."""

    @abc.abstractmethod
    def put_result(self, job_id: str, token: str, chunks: List[bytes], expires_at: datetime) -> None:
        """Write one run's result chunks. Chunks are keyed by the run token, so a
        superseded worker's chunks never overwrite the current run's."""

    @abc.abstractmethod
    def get_result_chunks(self, job_id: str, token: str) -> Optional[List[bytes]]:
        """That run's chunks in order, or None if there are none."""

    @abc.abstractmethod
    def delete_result(self, job_id: str, token: Optional[str] = None) -> None:
        """Delete one run's chunks, or all of the job's chunks when token is None."""

    @abc.abstractmethod
    def prune_expired_results(self, now: datetime) -> int:
        """Delete result chunks whose expires_at has passed; return how many."""


class InMemoryJobStore(JobStore):
    """A fake with Firestore's semantics, for tests and for local runs with no
    Firestore credentials. Shared by "instances" in a test by sharing the object."""

    def __init__(self):
        self._lock = threading.RLock()
        self._records: Dict[str, Dict] = {}
        self._chunks: Dict[str, List[Dict]] = {}

    def create(self, record):
        with self._lock:
            if record["job_id"] in self._records:
                raise ValueError("job exists")
            self._records[record["job_id"]] = copy.deepcopy(record)

    def get(self, job_id):
        with self._lock:
            rec = self._records.get(job_id)
            return copy.deepcopy(rec) if rec is not None else None

    def update(self, job_id, fields):
        with self._lock:
            if job_id in self._records:
                self._records[job_id].update(copy.deepcopy(fields))

    def transact(self, job_id, fn):
        with self._lock:
            rec = self._records.get(job_id)
            if rec is None:
                return None
            upd = fn(copy.deepcopy(rec))
            if upd:
                rec.update(copy.deepcopy(upd))
            return copy.deepcopy(rec)

    def find_by_request(self, owner, request_hash):
        with self._lock:
            return [copy.deepcopy(r) for r in self._records.values()
                    if r.get("owner") == owner and r.get("request_hash") == request_hash]

    def list_by_owner(self, owner, limit=200):
        with self._lock:
            rows = [copy.deepcopy(r) for r in self._records.values() if r.get("owner") == owner]
        return _newest_first(rows)[:limit]

    def put_result(self, job_id, token, chunks, expires_at):
        with self._lock:
            docs = [d for d in self._chunks.get(job_id, []) if d["token"] != token]
            docs += [{"token": token, "index": i, "data": bytes(c), "expires_at": expires_at}
                     for i, c in enumerate(chunks)]
            self._chunks[job_id] = docs

    def get_result_chunks(self, job_id, token):
        with self._lock:
            docs = [d for d in self._chunks.get(job_id, []) if d["token"] == token]
            return [d["data"] for d in sorted(docs, key=lambda d: d["index"])] if docs else None

    def delete_result(self, job_id, token=None):
        with self._lock:
            if token is None:
                self._chunks.pop(job_id, None)
            else:
                self._chunks[job_id] = [d for d in self._chunks.get(job_id, []) if d["token"] != token]

    def prune_expired_results(self, now):
        removed = 0
        with self._lock:
            for job_id in list(self._chunks):
                keep = [d for d in self._chunks[job_id] if d["expires_at"] > now]
                removed += len(self._chunks[job_id]) - len(keep)
                if keep:
                    self._chunks[job_id] = keep
                else:
                    del self._chunks[job_id]
        return removed


class FirestoreJobStore(JobStore):
    """Firestore implementation. `db` is a google.cloud.firestore Client (the
    app's existing client from main/auth/services/firebase_client.py)."""

    def __init__(self, db, collection: Optional[str] = None):
        self._db = db
        self._collection = collection or collection_name()

    def _ref(self, job_id):
        return self._db.collection(self._collection).document(job_id)

    def create(self, record):
        from google.api_core.exceptions import AlreadyExists
        try:
            self._ref(record["job_id"]).create(encode_record(record))
        except AlreadyExists as e:
            raise ValueError("job exists") from e

    def get(self, job_id):
        snap = self._ref(job_id).get()
        return decode_record(snap.to_dict()) if snap.exists else None

    def update(self, job_id, fields):
        from google.api_core.exceptions import NotFound
        try:
            self._ref(job_id).update(firestore_safe(fields))
        except NotFound:
            pass

    def transact(self, job_id, fn):
        from firebase_admin import firestore

        ref = self._ref(job_id)

        @firestore.transactional
        def run(txn):
            snap = ref.get(transaction=txn)
            if not snap.exists:
                return None
            rec = decode_record(snap.to_dict())
            upd = fn(dict(rec))
            if upd:
                txn.update(ref, firestore_safe(upd))
                rec.update(upd)
            return rec

        return run(self._db.transaction())

    def find_by_request(self, owner, request_hash):
        q = (self._db.collection(self._collection)
             .where("owner", "==", owner).where("request_hash", "==", request_hash))
        return [decode_record(d.to_dict()) for d in q.stream()]

    def list_by_owner(self, owner, limit=200):
        # Equality on owner only (automatic single-field index), capped, sorted here.
        # Ordering in the query would need a composite index on owner and created_at.
        q = self._db.collection(self._collection).where(OWNER_FIELD, "==", owner).limit(limit)
        return _newest_first([decode_record(d.to_dict()) for d in q.stream()])

    def put_result(self, job_id, token, chunks, expires_at):
        sub = self._ref(job_id).collection(CHUNKS)
        for i, data in enumerate(chunks):
            sub.document(f"{token}_{i:05d}").set(
                {"token": token, "index": i, "data": bytes(data), "expires_at": expires_at})

    def get_result_chunks(self, job_id, token):
        docs = list(self._ref(job_id).collection(CHUNKS).where("token", "==", token).stream())
        if not docs:
            return None
        rows = sorted((d.to_dict() for d in docs), key=lambda r: r.get("index", 0))
        return [bytes(r["data"]) for r in rows]

    def delete_result(self, job_id, token=None):
        sub = self._ref(job_id).collection(CHUNKS)
        query = sub if token is None else sub.where("token", "==", token)
        for d in query.stream():
            d.reference.delete()

    def prune_expired_results(self, now):
        removed = 0
        for d in self._db.collection_group(CHUNKS).where("expires_at", "<", now).stream():
            d.reference.delete()
            removed += 1
        return removed


_store: Optional[JobStore] = None
_store_lock = threading.Lock()


def on_cloud() -> bool:
    """Running as a deployed service (Cloud Run, or any JUSTDATA_ENV deploy)."""
    return bool(os.getenv("K_SERVICE") or os.getenv("JUSTDATA_ENV"))


def get_job_store() -> JobStore:
    """The process-wide store: Firestore when the app has a client.

    Deployed (K_SERVICE or JUSTDATA_ENV set) a missing Firestore client raises
    JobStoreUnavailable, so the user and the log see the problem; a per-instance
    memory store there would bring back "Processing... 0%" on another instance.
    Only local development falls back to memory. A failed start is not cached:
    the next call tries again.
    """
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
        except Exception as e:
            logger.error("DataExplorer job store: Firestore client failed (%s)", type(e).__name__)
        if db is not None:
            _store = FirestoreJobStore(db)
        elif on_cloud():
            logger.error("DataExplorer job store: no Firestore client on a deployed service; "
                         "reports cannot be started or read until Firestore credentials are set")
            raise JobStoreUnavailable("The report store is not available.")
        else:
            logger.warning("DataExplorer job store: no Firestore client; using in-memory store "
                           "(local development only; jobs are per process)")
            _store = InMemoryJobStore()
        return _store


def set_job_store(store: Optional[JobStore]) -> None:
    """Replace the process-wide store (tests)."""
    global _store
    _store = store
