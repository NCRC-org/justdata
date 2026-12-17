"""DataExplorer job rules on top of the shared job store (job_store.py).

- A worker heartbeats every 10 seconds; no heartbeat for 60 seconds marks a
  running job stale. A stale job is restarted from its stored request, up to 3
  attempts in all, then marked failed.
- The result is stored (gzip JSON, chunked) before the job is marked done.
- The same request by the same user returns the stored report for 90 days, only
  while the report version and the data version are current.
- A stored report is visible to its owner and to admins only.

CPU. Cloud Run gives an instance CPU only while a request is open on it. A job
therefore runs only on an instance that is holding an open progress stream:
the stream handler (blueprint.progress_handler) is the one place that starts a
queued job or restarts a stale one, on its own instance, and keeps streaming.
The one exception is the follow-up request of a report whose owner asked for an
email (report_email.py), which holds its request open the same way.
The status endpoint is read-only.

Claims. Every start (new, restart, rerun) writes a fresh `run_token` to the
record. A worker carries the token it was started with, and every write it
makes (progress, heartbeat, failure, the result and the DONE update) is a
transaction that applies only while the record still carries that token. A
superseded worker's writes are dropped and it stops at its next progress call.
Result chunks are keyed by the token, so chunks and the recorded hash always
come from one run.

Versions and expiry. There is no data-version signal in the code, so
REPORT_REVISIONS['dataexplorer'] (shared/utils/analysis_cache.py) must be
bumped whenever a change alters the figures a report holds or the data is
refreshed. Result expiry depends on a Firestore TTL policy on
result_chunks.expires_at, or a scheduled call to prune_expired().
"""
import gzip
import hashlib
import json
import logging
import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional, Tuple

from justdata.apps.dataexplorer import job_store as js
from justdata.apps.dataexplorer.job_store import (
    ACTIVE, APP, DONE, FAILED, NO_DATA, QUEUED, RUNNING, TERMINAL, JobStore, utcnow)

logger = logging.getLogger(__name__)

HEARTBEAT_INTERVAL = 10          # seconds between worker heartbeats
STALE_AFTER = 60                 # seconds without a heartbeat before a running job is stale
MAX_ATTEMPTS = 3                 # runs in all, the first included
PROGRESS_MIN_INTERVAL = 2.0      # seconds between progress writes
RESULT_RETENTION_DAYS = 90
CHUNK_BYTES = 700_000            # raw bytes per chunk; a Firestore document holds up to 1 MiB
LOCAL_CACHE_SIZE = 2             # decoded results kept in this instance's memory
MAX_RUN_SECONDS = 30 * 60        # a run older than this (from its claim) counts as stale and stops heartbeating

UNAVAILABLE = "This report is no longer available."
STALLED_FAILURE = ("This report stopped before it finished and could not be restarted after "
                   f"{MAX_ATTEMPTS} tries. Please run it again.")
TOO_LONG_FAILURE = "This report took too long and was stopped. Please try again, or narrow the geography."
AREA_NO_DATA_MESSAGE = "No HMDA data was found for the selected counties and years."
LENDER_NO_DATA_MESSAGE = "No lending activity was found for the selected lender and geography."
NO_DATA_MESSAGE = LENDER_NO_DATA_MESSAGE      # kept for older imports
NO_DATA_PREFIXES = ("No loans found", "No lending activity", "No HMDA data found")


# Failure text the analysis cores write on purpose, in plain words with no exception text
# in it. These are shown to the user as they are; any other failure text is replaced by
# the generic message and a reference id (the real text stays in the log).
SAFE_MESSAGE_PREFIXES = (
    "No HMDA data found for",                  # lender with no loans, or an area with none
    "No loans found for this lender",
    "No lending activity",
    "No lenders found in selected geography",  # nothing in the chosen comparison group and area
    "No counties selected",
    "No counties found for the selected geography",
    "Mortgage companies don't report branch offices",   # branch option, ncua_branches.REASON_*
    "No NCUA branch record was found for this lender",
    "No FDIC branch record was found for this lender",
    "No CBSAs found with",
    "This lender has loans in",                # no metro holds 1% of its loans
    "Could not find county names",
    "Data access temporarily unavailable",
    "Lender LEI is required",
    "The filters are not in a form this report accepts",
    "This report took too long and was stopped",
)
_SAFE_MESSAGE_PATTERNS = (re.compile(r"^The \w+ filter has a value this report does not accept\.$"),)
SAFE_MESSAGE_MAX_CHARS = 600


def safe_message(text) -> Optional[str]:
    """The text itself if it is on the allow-list of intended plain messages, else None."""
    text = str(text or "").strip()
    if not text or len(text) > SAFE_MESSAGE_MAX_CHARS:
        return None
    if text.startswith(SAFE_MESSAGE_PREFIXES) or any(p.match(text) for p in _SAFE_MESSAGE_PATTERNS):
        return text
    return None


def no_data_message(report_type: str) -> str:
    return AREA_NO_DATA_MESSAGE if report_type == "area" else LENDER_NO_DATA_MESSAGE


class Superseded(BaseException):
    """Raised inside a worker once another run has taken the job over. A BaseException
    on purpose: the analysis code's `except Exception` blocks must not swallow it."""


def current_report_version() -> int:
    from justdata.shared.utils.analysis_cache import REPORT_REVISIONS
    return int(REPORT_REVISIONS['dataexplorer'])


def current_data_version() -> Optional[str]:
    """The version of the data a report is built on.

    No data-version signal exists in the code today (only a "HMDA 2018 to 2024"
    label built from the requested years), so this returns None and reuse is
    limited by report version and the 90-day period alone. When a signal exists
    (for example the de_hmda table's last-modified time), return it here: a
    stored report whose data_version differs is then never reused.
    """
    return None


# ---- request fingerprint and result packing ---------------------------------

def _canonical(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _canonical(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        items = [_canonical(v) for v in value]
        if all(isinstance(i, (str, int, float)) and not isinstance(i, bool) for i in items):
            return sorted(items, key=lambda i: (str(type(i)), i))   # order of counties/years is immaterial
        return items
    return value


# Request fields that change on every click and say nothing about the report asked for.
# The page sends a fresh "timestamp" with each request, so leaving it in the fingerprint
# meant a repeat request never matched its stored report (load test, 2026-12-08).
VOLATILE_REQUEST_KEYS = ("timestamp",)


def request_hash(report_type: str, request: Dict) -> str:
    stable = {k: v for k, v in (request or {}).items() if k not in VOLATILE_REQUEST_KEYS}
    payload = json.dumps({"type": report_type, "request": _canonical(stable)}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _json_default(o):
    from decimal import Decimal
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    if hasattr(o, "to_dict") and hasattr(o, "columns"):      # a DataFrame left in a result
        logger.warning("DataExplorer result held a DataFrame; stored as records")
        return o.to_dict("records")
    for attr in ("tolist", "item"):          # numpy arrays and pandas Series, then numpy scalars
        if hasattr(o, attr):
            return getattr(o, attr)()
    logger.warning("DataExplorer result held a %s; stored as text", type(o).__name__)
    return str(o)


def pack_result(result: Dict) -> Tuple[list, Dict]:
    raw = gzip.compress(json.dumps(result, default=_json_default).encode("utf-8"))
    chunks = [raw[i:i + CHUNK_BYTES] for i in range(0, len(raw), CHUNK_BYTES)] or [b""]
    return chunks, {"chunks": len(chunks), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def unpack_result(chunks: list, meta: Dict) -> Dict:
    raw = b"".join(chunks)
    if meta.get("sha256") and hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("stored result is incomplete or corrupt")
    return json.loads(gzip.decompress(raw).decode("utf-8"))


def is_no_data_result(result: Dict) -> bool:
    """A finished run that found nothing. The cores report this as a failure with
    a message ("No HMDA data found ...", "No loans found ..."), so it is read too."""
    if result.get("no_data"):
        return True
    return str(result.get("error") or "").startswith(NO_DATA_PREFIXES)


def _aware(dt):
    if isinstance(dt, datetime) and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def identity(caller) -> Dict:
    """What is kept of a person on a record (these records are owner-only)."""
    return {"uid": getattr(caller, "user_id", None), "email": getattr(caller, "user_email", None),
            "type": getattr(caller, "user_type", None)}


class JobService:
    def __init__(self, store: JobStore, clock: Callable[[], datetime] = utcnow):
        self.store = store
        self.now = clock
        self._cache: "OrderedDict[str, Tuple[str, Dict]]" = OrderedDict()   # job_id -> (sha256, result)
        self._cache_lock = threading.Lock()

    # ---- creating and reusing -----------------------------------------------

    def new_record(self, owner, owner_type, report_type, request, job_id=None, status=QUEUED,
                   owner_email=None) -> Dict:
        now = self.now()
        who = {"uid": owner, "email": owner_email, "type": owner_type}
        return {
            "job_id": job_id or str(uuid.uuid4()), "owner": owner, "owner_type": owner_type,
            "owner_email": owner_email, "run_by": who, "run_token": uuid.uuid4().hex,
            "app": APP, "report_type": report_type, "status": status, "percent": 0,
            "step": "Starting...", "error": None, "heartbeat_at": now, "created_at": now,
            "updated_at": now, "request": request, "request_hash": request_hash(report_type, request),
            "cost": None, "attempts": 1, "run_started_at": None, "report_version": current_report_version(),
            "data_version": current_data_version(), "notified": False, "result": None,
        }

    def find_reusable(self, owner: str, report_type: str, request: Dict) -> Optional[Dict]:
        """The owner's newest stored report for this exact request, if still good."""
        if not owner:
            return None
        rows = [r for r in self.store.find_by_request(owner, request_hash(report_type, request))
                if r.get("status") == DONE and self.result_is_current(r)]
        rows.sort(key=lambda r: _aware(r.get("created_at")) or self.now(), reverse=True)
        return rows[0] if rows else None

    def result_is_current(self, rec: Dict) -> bool:
        """Stored, unexpired, and built on today's report version and data."""
        res = rec.get("result") or {}
        expires = _aware(res.get("expires_at"))
        if not res or not expires or expires <= self.now():
            return False
        return (rec.get("report_version") == current_report_version()
                and rec.get("data_version") == current_data_version())

    # ---- claims: the only ways a job starts running -------------------------

    def claim(self, job_id: str) -> Tuple[Optional[Dict], str]:
        """Take a queued job, or a stale running one, for the caller's instance.

        Returns (record, outcome): 'started' (this caller owns the run and must
        start a worker with record['run_token']), 'failed' (stale and out of
        attempts; now marked failed), or 'none'. Atomic across instances. The
        function below may run more than once if the transaction is retried, so
        it only decides from the record it is given; "did I win" is read from the
        committed record's token, never from a flag set inside the function.
        """
        token, ref = uuid.uuid4().hex, uuid.uuid4().hex[:8]
        stalled = {"message": f"{STALLED_FAILURE} Reference: {ref}", "ref": ref}
        too_long = {"message": f"{TOO_LONG_FAILURE} Reference: {ref}", "ref": ref}

        def decide(rec):
            now = self.now()
            status = rec.get("status")
            if status == QUEUED:
                return {"status": RUNNING, "run_token": token, "step": "Starting...",
                        "heartbeat_at": now, "run_started_at": now, "updated_at": now}
            if status == RUNNING and self.is_stale(rec):
                if rec.get("attempts", 1) >= MAX_ATTEMPTS:
                    failure = too_long if self.is_over_age(rec) else stalled
                    return {"status": FAILED, "run_token": token, "error": failure, "updated_at": now}
                return {"status": RUNNING, "run_token": token, "attempts": rec.get("attempts", 1) + 1,
                        "percent": 0, "step": "Restarting...", "heartbeat_at": now, "run_started_at": now,
                        "updated_at": now}
            return None

        rec = self.store.transact(job_id, decide)
        if rec is None or rec.get("run_token") != token:
            return rec, "none"
        if rec.get("status") == FAILED:
            logger.error("[ERROR] ref=%s job=%s: stopped after %s attempts", ref, job_id, MAX_ATTEMPTS)
            return rec, "failed"
        return rec, "started"

    def begin_rerun(self, job_id: str, triggered_by: Dict) -> Tuple[Optional[Dict], bool]:
        """Queue a finished report to run again on the current report version,
        keeping its id and owner and replacing the stored copy. The run itself
        starts from an open progress stream (claim). `triggered_by` is whoever
        opened it (an admin opening someone else's report), kept for usage logs."""
        token = uuid.uuid4().hex

        def decide(rec):
            if rec.get("status") != DONE:
                return None
            now = self.now()
            return {"status": QUEUED, "run_token": token, "attempts": 1, "percent": 0,
                    "step": "Waiting to rerun on the current version...", "error": None, "result": None,
                    "run_by": triggered_by, "heartbeat_at": now, "run_started_at": None, "updated_at": now,
                    "report_version": current_report_version(), "data_version": current_data_version(),
                    "cost": None}

        rec = self.store.transact(job_id, decide)
        won = bool(rec) and rec.get("run_token") == token and rec.get("status") == QUEUED
        if won:
            self._safe(lambda: self.store.delete_result(job_id))
            self._forget(job_id)
        return rec, won

    # ---- worker side --------------------------------------------------------

    def guarded_update(self, job_id: str, token: str, fields: Dict) -> bool:
        """Write fields only while the record still carries this run's token and
        is still active. True if written; False if superseded or finished."""
        applied = [False]

        def decide(rec):
            applied[0] = False                       # reset on every attempt of the transaction
            if rec.get("run_token") != token or rec.get("status") not in ACTIVE:
                return None
            applied[0] = True
            return fields

        rec = self.store.transact(job_id, decide)
        return rec is not None and applied[0]

    def run_job(self, job_id: str, runner: Callable, request: Dict, token: str,
                on_finished: Optional[Callable] = None) -> bool:
        """Run one job to the end under `token`. `runner(request, job_id, tracker)
        -> result`. Never raises. Returns True if this run's outcome was recorded."""
        from justdata.shared.utils.progress_tracker import ProgressTracker
        writer = _ProgressWriter(self, job_id, token)

        def callback(_job_id, data):
            if writer.superseded:
                raise Superseded()
            if data.get("done"):
                return                       # the run is finalized below, after the result is stored
            writer.set(int(data.get("percent") or 0), data.get("step") or "Processing...")

        try:
            began = self.guarded_update(job_id, token, {"status": RUNNING, "updated_at": self.now(),
                                                         "heartbeat_at": self.now()})
        except Exception as e:                # noqa: BLE001
            logger.warning("DataExplorer job %s could not start: %s", job_id, e)
            return False
        if not began:
            logger.warning("DataExplorer job %s run %s superseded before it began", job_id, token[:8])
            return False
        stop = threading.Event()
        threading.Thread(target=writer.heartbeat_loop, args=(stop,), daemon=True).start()
        outcome, result, internal, exc = FAILED, None, None, None
        applied = False
        try:
            try:
                tracker = ProgressTracker(job_id, callback)
                result = runner(request, job_id, tracker)
                if result.get("success"):
                    outcome = DONE
                elif is_no_data_result(result):
                    outcome = NO_DATA
                else:
                    internal = str(result.get("error") or "Failed")
            except Superseded:
                outcome = None
            except Exception as e:            # noqa: BLE001 - a job never takes the thread down
                logger.error("DataExplorer job %s failed: %s", job_id, e, exc_info=True)
                exc, internal = e, str(e)
            if outcome is not None and not writer.superseded:
                # Usage row and cost are written here, in this request's own time and before
                # the outcome is recorded: after the stream closes this instance may get no CPU.
                # A usage failure never fails the report. (If the outcome is then refused
                # because another run took over, that run logs its own row.)
                if on_finished and self._still_current(job_id, token):
                    self._safe(lambda: on_finished(outcome, result, internal))
                applied = self._finish(job_id, token, outcome, result, internal, exc)
        finally:
            stop.set()                        # the heartbeat runs until the job is marked done
        return applied

    def _still_current(self, job_id, token) -> bool:
        """False only when the record is readable and now carries another run's token."""
        rec = self._safe(lambda: self.store.get(job_id))
        return rec is None or rec.get("run_token") == token

    def _finish(self, job_id, token, outcome, result, internal, exc) -> bool:
        """Record the outcome if this run is still current. Returns True if recorded."""
        if outcome == DONE:
            try:
                chunks, meta = pack_result(result)
                expires = self.now() + timedelta(days=RESULT_RETENTION_DAYS)
                self.store.put_result(job_id, token, chunks, expires)       # store first ...
                meta.update({"stored_at": self.now(), "expires_at": expires, "token": token})
                ok = self.guarded_update(job_id, token, {                     # ... then mark done
                    "status": DONE, "percent": 100, "step": "Analysis completed!", "result": meta,
                    "error": None, "updated_at": self.now()})
            except Exception as e:            # noqa: BLE001
                return self._fail(job_id, token, str(e), e)
            if ok:
                self._remember(job_id, meta["sha256"], result)
            else:
                self._safe(lambda: self.store.delete_result(job_id, token))
            return ok
        if outcome == NO_DATA:
            shown = safe_message((result or {}).get("error"))     # keeps the hint the core wrote
            return bool(self._safe(lambda: self.guarded_update(job_id, token, {
                "status": NO_DATA, "step": "No data", "percent": 100,
                "error": {"message": shown} if shown else None, "result": None,
                "updated_at": self.now()})))
        return self._fail(job_id, token, internal, exc)

    def _fail(self, job_id, token, internal, exc) -> bool:
        """Mark the run failed with a safe message and a reference id. A message
        that already carries a reference, or is on the allow-list (safe_message),
        was written to be shown; anything else is only logged (internal), never shown."""
        from justdata.shared.utils.error_ref import user_error
        if exc is None and internal and "Reference:" in internal:
            text, ref = internal, internal.rsplit("Reference:", 1)[-1].strip()
        elif exc is None and safe_message(internal):
            text, ref = user_error(internal, context=f"job={job_id} (plain message)")
        else:
            text, ref = user_error(None, exc=exc, context=f"job={job_id} detail={internal!r}")
        return bool(self._safe(lambda: self.guarded_update(job_id, token, {
            "status": FAILED, "error": {"message": text, "ref": ref}, "updated_at": self.now()})))

    @staticmethod
    def _safe(fn):
        try:
            return fn()
        except Exception as e:               # noqa: BLE001 - store trouble must not kill a run
            logger.warning("DataExplorer job store call failed: %s", e)
            return None

    # ---- reading ------------------------------------------------------------

    def is_stale(self, rec: Dict) -> bool:
        """A running job whose worker has stopped heartbeating. A queued job is
        waiting for a stream to pick it up, not stale."""
        if rec.get("status") != RUNNING:
            return False
        if self.is_over_age(rec):
            return True
        beat = _aware(rec.get("heartbeat_at"))
        return beat is None or (self.now() - beat).total_seconds() > STALE_AFTER

    def is_over_age(self, rec: Dict) -> bool:
        """A running job claimed more than MAX_RUN_SECONDS ago, whatever its heartbeat says
        (a hung BigQuery or Claude call keeps its thread, and so its heartbeat, alive)."""
        started = _aware(rec.get("run_started_at"))
        return rec.get("status") == RUNNING and started is not None \
            and (self.now() - started).total_seconds() > MAX_RUN_SECONDS

    def needs_claim(self, rec: Optional[Dict]) -> bool:
        return bool(rec) and (rec.get("status") == QUEUED or self.is_stale(rec))

    def _remember(self, job_id, sha, result):
        with self._cache_lock:
            self._cache[job_id] = (sha, result)
            self._cache.move_to_end(job_id)
            while len(self._cache) > LOCAL_CACHE_SIZE:
                self._cache.popitem(last=False)

    def _forget(self, job_id):
        with self._cache_lock:
            self._cache.pop(job_id, None)

    def load_result(self, job_id: str, rec: Optional[Dict] = None) -> Optional[Dict]:
        """The stored result. This instance's copy is used only when its hash is
        the one the record names, so a report rerun elsewhere is never served stale."""
        rec = rec or self.store.get(job_id)
        if not rec or rec.get("status") != DONE or not self.result_is_unexpired(rec):
            return None
        meta = rec.get("result") or {}
        with self._cache_lock:
            hit = self._cache.get(job_id)
        if hit and meta.get("sha256") and hit[0] == meta["sha256"]:
            return hit[1]
        chunks = self.store.get_result_chunks(job_id, meta.get("token"))
        if not chunks:
            return None
        result = unpack_result(chunks, meta)
        self._remember(job_id, meta.get("sha256"), result)
        return result

    def result_is_unexpired(self, rec: Dict) -> bool:
        expires = _aware((rec.get("result") or {}).get("expires_at"))
        return bool(expires and expires > self.now())

    def record_cost(self, job_id: str, costs: Optional[Dict]) -> None:
        if costs:
            self._safe(lambda: self.store.update(job_id, {"cost": js.firestore_safe(dict(costs))}))

    def prune_expired(self) -> int:
        """Delete result chunks past 90 days (use if no Firestore TTL policy is set)."""
        return self.store.prune_expired_results(self.now())

    # ---- views and access ---------------------------------------------------

    @staticmethod
    def can_view(rec: Optional[Dict], uid: Optional[str], is_admin: bool) -> bool:
        return bool(rec) and (is_admin or (bool(uid) and rec.get("owner") == uid))

    def view(self, rec: Optional[Dict], base_url: str = "/dataexplorer") -> Dict:
        """The JSON the page reads. An unknown or hidden job is 'unknown'."""
        if rec is None:
            return {"success": False, "status": "unknown", "done": True, "percent": 0,
                    "step": UNAVAILABLE, "error": UNAVAILABLE, "report_url": None}
        status = rec.get("status")
        err = (rec.get("error") or {}).get("message") if status == FAILED else None
        return {"success": True, "job_id": rec["job_id"], "status": status,
                "done": status in TERMINAL, "percent": rec.get("percent") or 0,
                "step": rec.get("step") or "Processing...", "error": err,
                "no_data": status == NO_DATA, "attempts": rec.get("attempts", 1),
                "report_url": f"{base_url}/report/{rec['job_id']}" if status in (DONE, NO_DATA) else None}


class _ProgressWriter:
    """Latest progress for one run; written at most every 2 seconds, and with the
    heartbeat every 10. Every write is conditional on the run's token; the first
    refused write marks the run superseded so the worker stops."""

    def __init__(self, service: JobService, job_id: str, token: str):
        self.service, self.job_id, self.token = service, job_id, token
        self._lock = threading.Lock()
        self._percent, self._step, self._dirty, self._last = 0, "Starting...", False, 0.0
        self.superseded = False
        self._began = time.monotonic()

    def set(self, percent: int, step: str) -> None:
        with self._lock:
            changed = (percent, step) != (self._percent, self._step)
            self._percent, self._step = percent, step
            self._dirty = self._dirty or changed
        if changed and time.monotonic() - self._last >= PROGRESS_MIN_INTERVAL:
            self.flush()
        if self.superseded:
            raise Superseded()

    def flush(self) -> None:
        with self._lock:
            self._dirty, self._last = False, time.monotonic()
            percent, step = self._percent, self._step
        now = self.service.now()
        try:
            ok = self.service.guarded_update(
                self.job_id, self.token,
                {"percent": percent, "step": step, "heartbeat_at": now, "updated_at": now})
        except Exception as e:                # noqa: BLE001 - a failed write is retried next time
            logger.warning("DataExplorer job %s progress write failed: %s", self.job_id, e)
            return
        if not ok:
            self.superseded = True

    def heartbeat_loop(self, stop: threading.Event) -> None:
        # Wake at the progress interval: flush a pending change at once, and
        # write a heartbeat whenever HEARTBEAT_INTERVAL has passed without a write.
        while not stop.wait(PROGRESS_MIN_INTERVAL):
            if self.superseded or time.monotonic() - self._began > MAX_RUN_SECONDS:
                return                         # too old: stop heartbeating so the job reads as stale
            if self._dirty or time.monotonic() - self._last >= HEARTBEAT_INTERVAL:
                self.flush()


_service: Optional[JobService] = None


def get_job_service() -> JobService:
    """The process-wide service. Raises JobStoreUnavailable when deployed without Firestore."""
    global _service
    store = js.get_job_store()
    if _service is None or _service.store is not store:
        _service = JobService(store)
    return _service
