"""Delete a JustData account and everything tied to it (Jay, 2026-12-04).

One routine, keyed by Firebase UID, used by "Delete account" on Your account
and by the admin delete in Administration. Plan:
L5 Projects/JustData -- Account deletion, DataExplorer usage analytics and
admin recovery -- plan 2026-12-04.

Deletion is immediate (no grace period; Jay, 2026-12-04). Rows are deleted, not
anonymized. The sign-in account goes last, so a failure partway leaves the
person able to sign in and the routine can be run again.

Access requests (Firestore access_requests_<env>, renewal requests included) and access grants
(access_grants_<env>) whose email matches the account's are deleted in every environment's collection, the same
way. Their Slack posts follow Slack's retention.

Support chat conversations (Firestore support_conversations_<env>, with their
messages) are deleted too, in every environment's collection. Their copies in
NCRC's Slack workspace are not; they follow Slack's retention.

DataExplorer stored reports (Firestore report_jobs and report_jobs_testing, with
their result chunks) are deleted too, in both collections. So are share links
(report_shares_<env>): every share the person made and every share of their
DataExplorer reports, with the stored copies and preview images.

Open sessions on other browsers end within about a minute: a marker with the UID
and the time only is written to deleted_accounts and kept.

Kept on purpose: the shared report cache (no person is attached to a cached
report once their usage rows are gone), Cloud request logs (they expire on
their own schedule) and HubSpot (Jay: the contact and the tester box are
NCRC's, so a deleted tester who signs up again is still authorized).
Google's own Analytics deletion request is tabled; the BigQuery export rows
are deleted here.

Sign-in accounts and user records are shared by every deploy, so a deletion on
any site removes the person everywhere, and their usage rows are deleted from
every site's dataset (shared/core/environment.py).

Admins (ADMIN_EMAILS or a stored admin role) are never deleted by this routine.
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

from justdata.shared.core import environment

logger = logging.getLogger(__name__)

PROJECT = "justdata-ncrc"
CACHE_DATASETS = tuple(environment.CACHE_DATASETS.values())   # every site
BACKFILL_TABLE = f"{PROJECT}.firebase_analytics.backfilled_events"
GA_EXPORT_DATASET = f"{PROJECT}.analytics_521852976"
DELETION_LOG = "account_deletions"   # Firestore collection: one record per deletion, no email


class AdminAccountError(Exception):
    """Admin accounts are not deleted by this routine."""


@dataclass
class DeletionResult:
    uid: str
    counts: Dict[str, int] = field(default_factory=dict)
    skipped: Dict[str, str] = field(default_factory=dict)   # store -> why (table missing, no access)
    failed: Dict[str, str] = field(default_factory=dict)    # store -> error class
    account_deleted: bool = False

    @property
    def ok(self) -> bool:
        return self.account_deleted and not self.failed


def is_admin_account(uid: str, email: Optional[str], user_doc: Optional[dict]) -> bool:
    from justdata.main.auth import ADMIN_EMAILS
    listed = {e.lower() for e in ADMIN_EMAILS}
    if email and email.lower() in listed:
        return True
    return bool(user_doc and user_doc.get("userType") == "admin")


def _bq_delete(client, table: str, column: str, uid: str,
               email_column: Optional[str] = None, email: Optional[str] = None) -> int:
    """Delete rows for this UID and, where the table stores an email, for this
    email too: earlier accounts under the same address leave rows with another
    UID, and a deleted person's old reports must not outlive them (Jay, 2026-12-04)."""
    from google.cloud import bigquery
    where = f"{column} = @uid"
    params = [bigquery.ScalarQueryParameter("uid", "STRING", uid)]
    if email_column and email:
        where += f" OR LOWER({email_column}) = LOWER(@email)"
        params.append(bigquery.ScalarQueryParameter("email", "STRING", email))
    job = client.query(f"DELETE FROM `{table}` WHERE {where}",
                       job_config=bigquery.QueryJobConfig(query_parameters=params))
    job.result()
    return job.num_dml_affected_rows or 0


def _skip_reason(e: Exception) -> Optional[str]:
    """Why a store can be passed over rather than failing the deletion, or None.
    A table that doesn't exist holds nothing. A dataset this deploy's account
    can't write (the live `cache` from the testing site, for example) is
    recorded in the deletion log for an admin to clear by hand."""
    from google.api_core import exceptions as gexc
    if isinstance(e, gexc.NotFound):
        return "not found"
    if isinstance(e, gexc.Forbidden):
        return "no access from this site"
    return None


def _bigquery_steps(client, uid: str, email: Optional[str] = None) -> List[tuple]:
    """(store label, callable returning a count) for every BigQuery store.
    Tables that store an email are matched on the UID or the email."""
    steps = []
    for ds in CACHE_DATASETS:
        steps.append((f"{ds}.usage_log", lambda ds=ds: _bq_delete(
            client, f"{PROJECT}.{ds}.usage_log", "user_id", uid, "user_email", email)))
        steps.append((f"{ds}.signin_refusals",
                      lambda ds=ds: _bq_delete(client, f"{PROJECT}.{ds}.signin_refusals", "uid", uid)))
    steps.append(("firebase_analytics.backfilled_events", lambda: _bq_delete(
        client, BACKFILL_TABLE, "user_id", uid, "user_email", email)))
    steps.append(("Google Analytics export", lambda: _delete_ga_export(client, uid)))
    return steps


def _delete_ga_export(client, uid: str) -> int:
    """The Analytics export is one table per day, and DML can't target a wildcard.
    Find the days holding this user's events with one scan, then delete per day."""
    from google.cloud import bigquery
    find = client.query(
        f"SELECT DISTINCT _TABLE_SUFFIX AS day FROM `{GA_EXPORT_DATASET}.events_*` WHERE user_id = @uid",
        job_config=bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("uid", "STRING", uid)]))
    days = [r["day"] for r in find.result()]
    return sum(_bq_delete(client, f"{GA_EXPORT_DATASET}.events_{day}", "user_id", uid) for day in days)


def _firestore_activity(db, uid: str, email: Optional[str] = None) -> int:
    """Activity entries by UID, and by email for earlier accounts at the same address."""
    queries = [("uid", uid)] + [("email", e) for e in dict.fromkeys(filter(None, [email, (email or "").lower()]))]
    seen = set()
    for field_name, value in queries:
        for doc in db.collection("activity").where(field_name, "==", value).stream():
            key = getattr(doc.reference, "key", None) or getattr(doc.reference, "id", None) or id(doc.reference)
            if key in seen:
                continue
            seen.add(key)
            doc.reference.delete()
    return len(seen)


def delete_account(uid: str, requested_by: str, *, email: Optional[str] = None,
                   bigquery_client=None, db=None, firebase_auth=None,
                   bigquery_steps: Optional[Callable] = None) -> DeletionResult:
    """Delete the account and every record of it. requested_by is 'self' or the
    admin's UID. Raises AdminAccountError for an admin. The keyword arguments
    other than email exist for tests."""
    if not uid:
        raise ValueError("uid is required")
    if db is None:
        from justdata.main.auth.services.firebase_client import get_firestore_client
        db = get_firestore_client()
    if firebase_auth is None:
        from firebase_admin import auth as firebase_auth
    user_ref = db.collection("users").document(uid) if db is not None else None
    snap = user_ref.get() if user_ref is not None else None
    user_doc = snap.to_dict() if snap is not None and snap.exists else None
    if email is None:
        try:
            email = firebase_auth.get_user(uid).email
        except Exception:
            email = (user_doc or {}).get("email")
    if is_admin_account(uid, email, user_doc):
        raise AdminAccountError("Admin accounts can't be deleted this way.")

    result = DeletionResult(uid=uid)

    # 1. BigQuery: usage history, refusals, analytics copies.
    if bigquery_client is None:
        from justdata.shared.utils.bigquery_client import get_bigquery_client
        bigquery_client = get_bigquery_client(PROJECT)
    for store, run in (bigquery_steps or _bigquery_steps)(bigquery_client, uid, email):
        try:
            result.counts[store] = run()
        except Exception as e:
            reason = _skip_reason(e)
            if reason:
                result.skipped[store] = reason
            else:
                logger.warning("Account deletion: %s failed for %s: %s", store, uid, e)
                result.failed[store] = type(e).__name__

    # 2. Firestore: activity, DataExplorer reports, then the user record.
    if db is not None:
        try:
            result.counts["activity"] = _firestore_activity(db, uid, email)
        except Exception as e:
            logger.warning("Account deletion: activity failed for %s: %s", uid, e)
            result.failed["activity"] = type(e).__name__

        # Share links: every share this person made (a former admin), and every share of
        # their DataExplorer reports, with the stored copies and preview images.
        try:
            from justdata.shared.sharing.store import delete_account_shares
            for collection, n in delete_account_shares(db, uid).items():
                result.counts[collection] = n
            from justdata.shared.sharing.service import clear_cache
            clear_cache()
        except Exception as e:
            logger.warning("Account deletion: share links failed for %s: %s", uid, e)
            result.failed["report_shares"] = type(e).__name__

        # Support chat conversations and their messages, in every environment's collection.
        # The copies already posted to NCRC's Slack are not deleted here.
        try:
            from justdata.main.support.store import delete_user_conversations
            for collection, n in delete_user_conversations(db, uid).items():
                result.counts[collection] = n
        except Exception as e:
            logger.warning("Account deletion: support chat failed for %s: %s", uid, e)
            result.failed["support_conversations"] = type(e).__name__

        # Access requests (renewals too) and access grants for this account's address, in every environment's
        # collection. With the grant gone, the same address is not let straight back in.
        if email:
            try:
                from justdata.main.access_grants.store import delete_grants_by_email
                from justdata.main.access_request.store import delete_requests_by_email
                for deleter in (delete_requests_by_email, delete_grants_by_email):
                    for collection, n in deleter(db, email).items():
                        result.counts[collection] = n
            except Exception as e:
                logger.warning("Account deletion: access requests and grants failed for %s: %s", uid,
                               type(e).__name__)
                result.failed["access_requests"] = type(e).__name__

        # DataExplorer reports: every job record and its stored result, in both collections.
        from justdata.apps.dataexplorer.job_store import ALL_COLLECTIONS, delete_owner_jobs
        for collection in ALL_COLLECTIONS:
            try:
                jobs, chunks = delete_owner_jobs(db, collection, uid)
                result.counts[collection] = jobs
                result.counts[f"{collection}/result_chunks"] = chunks
            except Exception as e:
                logger.warning("Account deletion: %s failed for %s: %s", collection, uid, e)
                result.failed[collection] = type(e).__name__

    # Stop before the account itself if anything failed, so it can be retried.
    if result.failed:
        _log(db, result, requested_by)
        return result

    if user_ref is not None:
        # First, so a browser still signed in to this account is signed out (within about a minute).
        from justdata.main.auth.session_revocation import mark_deleted
        mark_deleted(db, uid)
        user_ref.delete()
        result.counts["user record"] = 1 if user_doc else 0

    # 3. The sign-in account, last.
    try:
        firebase_auth.delete_user(uid)
    except Exception as e:
        if type(e).__name__ != "UserNotFoundError":
            logger.warning("Account deletion: sign-in account failed for %s: %s", uid, e)
            result.failed["sign-in account"] = type(e).__name__
            _log(db, result, requested_by)
            return result
    result.account_deleted = True
    _log(db, result, requested_by)
    return result


def _log(db, result: DeletionResult, requested_by: str) -> None:
    """One record per deletion: UID, time, who asked, counts. No email."""
    if db is None:
        return
    try:
        db.collection(DELETION_LOG).add({
            "uid": result.uid, "requestedBy": requested_by, "at": datetime.now(timezone.utc),
            "counts": result.counts, "skipped": result.skipped, "failed": result.failed,
            "accountDeleted": result.account_deleted,
        })
    except Exception as e:
        logger.warning("Account deletion: could not write the deletion log for %s: %s", result.uid, e)
