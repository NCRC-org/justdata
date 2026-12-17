"""Delete account (Jay, 2026-12-04): the shared routine, the Your account flow,
the admin delete, Google Analytics on public pages only, and admin recovery.
Firebase, Firestore and BigQuery are faked."""
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from justdata.main import account as account_mod
from justdata.main.account import history
from justdata.main.auth import session_revocation
from justdata.main.auth.services import account_deletion as ad

PKG = Path(__file__).resolve().parents[2] / "justdata"


# ------------------------------------------------------------------ fakes

class FakeDoc:
    def __init__(self, store, coll, key):
        self.store, self.coll, self.key = store, coll, key

    def get(self):
        data = self.store.data.get(self.coll, {}).get(self.key)
        return SimpleNamespace(exists=data is not None, to_dict=lambda: dict(data or {}))

    def set(self, value, merge=False):
        coll = self.store.data.setdefault(self.coll, {})
        coll[self.key] = {**(coll.get(self.key) or {}), **value} if merge else dict(value)

    def delete(self):
        self.store.order.append(f"firestore:{self.coll}")
        self.store.data.get(self.coll, {}).pop(self.key, None)


class FakeColl:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def document(self, key):
        return FakeDoc(self.store, self.name, key)

    def where(self, field, op, value):
        rows = [(k, v) for k, v in self.store.data.get(self.name, {}).items() if v.get(field) == value]
        return SimpleNamespace(stream=lambda: [SimpleNamespace(reference=FakeDoc(self.store, self.name, k))
                                               for k, _ in rows])

    def add(self, value):
        self.store.data.setdefault(self.name, {})[f"log{len(self.store.data.get(self.name, {}))}"] = value


class FakeDb:
    def __init__(self, data):
        self.data, self.order = data, []

    def collection(self, name):
        return FakeColl(self, name)


class FakeAuth:
    class UserNotFoundError(Exception):
        pass

    def __init__(self, db, email="pat@example.org"):
        self.db, self.email, self.deleted = db, email, []

    def get_user(self, uid):
        return SimpleNamespace(email=self.email)

    def delete_user(self, uid):
        self.db.order.append("auth")
        self.deleted.append(uid)


def _db():
    return FakeDb({
        "users": {"u1": {"email": "pat@example.org", "userType": "tester"}},
        "activity": {"a1": {"uid": "u1", "email": "pat@example.org"}, "a2": {"uid": "other"},
                     # an earlier account at the same address
                     "a3": {"uid": "old-uid", "email": "Pat@Example.org"}, "a4": {"uid": "old-uid", "email": "pat@example.org"}},
    })


def _steps(order, fail=None):
    def steps(client, uid, email=None):
        out = []
        for store in ("cache_testing.usage_log", "cache.usage_log", "Google Analytics export"):
            def run(store=store):
                order.append(f"bq:{store}")
                if fail and store in fail:
                    raise fail[store]
                return 2
            out.append((store, run))
        return out
    return steps


# ------------------------------------------------------------------ the routine

def test_deletes_everything_sign_in_account_last_and_logs_no_email():
    db = _db()
    auth = FakeAuth(db)
    result = ad.delete_account("u1", "self", bigquery_client=object(), db=db, firebase_auth=auth,
                               bigquery_steps=_steps(db.order))
    assert result.ok and result.account_deleted
    assert db.order[-1] == "auth" and db.order.index("firestore:users") < db.order.index("auth")
    assert "u1" not in db.data["users"]
    # This person's activity, including an earlier account at the same address
    # (a3's email differs only in case and is stored as written, so it stays: Firestore
    # matches exactly; usage rows in BigQuery are matched without case).
    assert sorted(db.data["activity"]) == ["a2", "a3"]
    assert result.counts["cache.usage_log"] == 2 and result.counts["activity"] == 2
    log = next(iter(db.data[ad.DELETION_LOG].values()))
    assert log["uid"] == "u1" and log["requestedBy"] == "self" and log["accountDeleted"] is True
    assert "pat@example.org" not in repr(log)


@pytest.mark.parametrize("email,doc_type", [("jrichardson@ncrc.org", "staff"), ("x@example.org", "admin")])
def test_admins_are_never_deleted(email, doc_type):
    db = FakeDb({"users": {"u1": {"userType": doc_type}}})
    auth = FakeAuth(db, email=email)
    with pytest.raises(ad.AdminAccountError):
        ad.delete_account("u1", "self", bigquery_client=object(), db=db, firebase_auth=auth,
                          bigquery_steps=_steps(db.order))
    assert auth.deleted == [] and "u1" in db.data["users"] and db.order == []


def test_a_failure_stops_before_the_account_so_it_can_be_retried():
    db = _db()
    auth = FakeAuth(db)
    result = ad.delete_account("u1", "self", bigquery_client=object(), db=db, firebase_auth=auth,
                               bigquery_steps=_steps(db.order, fail={"cache.usage_log": RuntimeError("boom")}))
    assert not result.ok and result.failed == {"cache.usage_log": "RuntimeError"}
    assert auth.deleted == [] and "u1" in db.data["users"]


# ---- DataExplorer stored reports (report_jobs and report_jobs_testing, with chunks)

class _Ref:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def collection(self, name):
        return _JobColl(self.db, self.path + (name,))

    def delete(self):
        if self.db.fail_on == "job":
            raise RuntimeError("firestore down")
        self.db.docs.pop(self.path, None)
        self.db.order.append("firestore:job")


class _JobColl:
    def __init__(self, db, path, owner=None):
        self.db, self.path, self.owner = db, path, owner

    def where(self, field, op, value):
        return _JobColl(self.db, self.path, owner=(field, value))

    def stream(self):
        n = len(self.path)
        out = []
        for p, data in list(self.db.docs.items()):
            if len(p) == n + 1 and p[:n] == self.path and (
                    self.owner is None or data.get(self.owner[0]) == self.owner[1]):
                out.append(SimpleNamespace(reference=_Ref(self.db, p), to_dict=lambda d=data: d))
        return out


class JobsDb(FakeDb):
    def __init__(self, data, docs):
        super().__init__(data)
        self.docs, self.fail_on, self.batches = docs, None, []

    def collection(self, name):
        from justdata.apps.dataexplorer.job_store import ALL_COLLECTIONS
        if name in ALL_COLLECTIONS:
            return _JobColl(self, (name,))
        return super().collection(name)

    def batch(self):
        db = self
        class B:
            def __init__(self):
                self.refs = []
            def delete(self, ref):
                self.refs.append(ref)
            def commit(self):
                if db.fail_on == "batch":
                    raise RuntimeError("firestore down")
                assert len(self.refs) <= 500
                db.batches.append(len(self.refs))
                for r in self.refs:
                    db.docs.pop(r.path, None)
        return B()


def _jobs_db(n_chunks=3):
    docs = {}
    from justdata.apps.dataexplorer.job_store import ALL_COLLECTIONS
    for coll in ALL_COLLECTIONS:
        docs[(coll, "j1")] = {"owner": "u1"}
        docs[(coll, "jo")] = {"owner": "other"}
        for i in range(n_chunks):
            docs[(coll, "j1", "result_chunks", f"c{i}")] = {"data": b"x"}
            docs[(coll, "jo", "result_chunks", f"c{i}")] = {"data": b"x"}
    return JobsDb({"users": {"u1": {"email": "pat@example.org", "userType": "tester"}}}, docs)


def test_account_deletion_removes_dataexplorer_jobs_and_chunks_in_both_collections():
    db = _jobs_db()
    result = ad.delete_account("u1", "self", bigquery_client=object(), db=db, firebase_auth=FakeAuth(db),
                               bigquery_steps=_steps(db.order))
    assert result.ok
    from justdata.apps.dataexplorer.job_store import ALL_COLLECTIONS
    assert len(ALL_COLLECTIONS) >= 5
    for coll in ALL_COLLECTIONS:
        assert result.counts[coll] == 1 and result.counts[f"{coll}/result_chunks"] == 3
    assert sorted(db.docs) == sorted(p for p in db.docs if p[1] == "jo")   # only the other user's remain
    assert len([p for p in db.docs if p[1] == "jo"]) == 4 * len(ALL_COLLECTIONS)   # job + 3 chunks each


def test_dataexplorer_chunks_are_deleted_in_batches_under_the_limit(monkeypatch):
    from justdata.apps.dataexplorer import job_store
    monkeypatch.setattr(job_store, "DELETE_BATCH", 2)
    db = _jobs_db(n_chunks=5)
    ad.delete_account("u1", "self", bigquery_client=object(), db=db, firebase_auth=FakeAuth(db),
                      bigquery_steps=_steps(db.order))
    assert db.batches and max(db.batches) <= 2 and sum(db.batches) == 5 * len(__import__("justdata.apps.dataexplorer.job_store", fromlist=["x"]).ALL_COLLECTIONS)


@pytest.mark.parametrize("fail_on", ["job", "batch"])
def test_a_dataexplorer_deletion_error_is_recorded_and_the_account_stays(fail_on):
    db = _jobs_db()
    db.fail_on = fail_on
    auth = FakeAuth(db)
    result = ad.delete_account("u1", "self", bigquery_client=object(), db=db, firebase_auth=auth,
                               bigquery_steps=_steps(db.order))
    from justdata.apps.dataexplorer.job_store import ALL_COLLECTIONS
    assert not result.ok and result.failed == {c: "RuntimeError" for c in ALL_COLLECTIONS}
    assert auth.deleted == [] and "u1" in db.data["users"]


def test_an_admin_is_refused_before_any_dataexplorer_job_is_touched():
    db = _jobs_db()
    db.data["users"]["u1"]["userType"] = "admin"
    before = dict(db.docs)
    with pytest.raises(ad.AdminAccountError):
        ad.delete_account("u1", "self", bigquery_client=object(), db=db, firebase_auth=FakeAuth(db),
                          bigquery_steps=_steps(db.order))
    assert db.docs == before


def test_both_delete_paths_use_the_shared_routine():
    for rel in ("main/account/__init__.py", "main/auth/routes/users.py"):
        assert "account_deletion import AdminAccountError, delete_account" in (PKG / rel).read_text(encoding="utf-8")


def test_missing_tables_and_unwritable_datasets_are_skipped_not_fatal():
    from google.api_core import exceptions as gexc
    db = _db()
    auth = FakeAuth(db)
    result = ad.delete_account("u1", "self", bigquery_client=object(), db=db, firebase_auth=auth,
                               bigquery_steps=_steps(db.order, fail={
                                   "Google Analytics export": gexc.NotFound("no dataset"),
                                   "cache.usage_log": gexc.Forbidden("no access")}))
    assert result.ok
    assert result.skipped == {"Google Analytics export": "not found", "cache.usage_log": "no access from this site"}


def test_real_bigquery_steps_bind_the_uid():
    seen = []

    class Job:
        num_dml_affected_rows = 1

        def result(self):
            return []

    class Client:
        def query(self, sql, job_config=None):
            seen.append((sql, {p.name: p.value for p in job_config.query_parameters}))
            return Job()

    steps = ad._bigquery_steps(Client(), "u1", "Pat@Example.org")
    for _, run in steps:
        run()
    assert all(params.get("uid") == "u1" and "u1" not in sql and "Pat@" not in sql for sql, params in seen)
    by_email = [sql for sql, params in seen if params.get("email") == "Pat@Example.org"]
    assert len(by_email) == 4     # each site's usage log and the backfill table store the email
    assert all("LOWER(user_email) = LOWER(@email)" in sql for sql in by_email)
    tables = " ".join(sql for sql, _ in seen)
    for t in ("cache_testing.usage_log", "cache_staging.usage_log", "cache.usage_log", "cache_testing.signin_refusals",
              "cache_staging.signin_refusals",
              "firebase_analytics.backfilled_events", "analytics_521852976.events_*"):
        assert t in tables


# ------------------------------------------------------------------ Your account

@pytest.fixture
def page_fakes(monkeypatch):
    session_revocation._cache.clear()
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    monkeypatch.setattr(account_mod, "get_user_doc", lambda uid: {})
    monkeypatch.setattr(account_mod, "_auth_record", lambda uid: SimpleNamespace(
        display_name="Pat Doe", email="pat@example.org", email_verified=True,
        provider_data=[SimpleNamespace(provider_id="google.com")]))
    monkeypatch.setattr(history, "fetch_rows", lambda uid: [])
    monkeypatch.setattr(session_revocation, "get_firestore_client", lambda: None)
    calls = []
    monkeypatch.setattr(ad, "delete_account",
                        lambda uid, requested_by, email=None: calls.append((uid, requested_by)) or
                        SimpleNamespace(ok=True))
    return calls


def _sign_in(client, user_type, uid="acct-uid"):
    with client.session_transaction() as sess:
        sess["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": uid, "email": "pat@example.org", "name": "Pat Doe",
                                 "email_verified": True, "provider": "google.com", "signed_in_at": int(time.time())}
        sess["user_type"] = user_type


def _fresh_token(monkeypatch, uid="acct-uid", age=10):
    from justdata.main.auth.services import firebase_client
    monkeypatch.setattr(firebase_client, "verify_firebase_token",
                        lambda tok: {"uid": uid, "auth_time": int(time.time()) - age} if tok == "tok" else None)


@pytest.mark.parametrize("role", ["tester", "staff", "public_registered"])
def test_delete_section_for_everyone_but_admins(unified_client, page_fakes, role):
    _sign_in(unified_client, role)
    body = unified_client.get("/account").get_data(as_text=True)
    assert 'id="delete"' in body and 'href="#delete"' in body and "account-delete.js" in body
    assert 'data-reauth="google"' in body


def test_no_delete_section_for_admins(unified_client, page_fakes):
    _sign_in(unified_client, "admin")
    body = unified_client.get("/account").get_data(as_text=True)
    assert 'id="delete"' not in body and "account-delete.js" not in body


def test_delete_needs_the_word_a_fresh_sign_in_and_no_admin(unified_client, page_fakes, monkeypatch):
    _fresh_token(monkeypatch)
    _sign_in(unified_client, "tester")
    r = unified_client.post("/api/account/delete", json={"id_token": "tok", "confirm": "nope"})
    assert r.status_code == 400 and page_fakes == []
    r = unified_client.post("/api/account/delete", json={"id_token": "bad", "confirm": "DELETE"})
    assert r.status_code == 401 and r.get_json()["code"] == "reauth_required" and page_fakes == []
    _fresh_token(monkeypatch, age=3600)
    r = unified_client.post("/api/account/delete", json={"id_token": "tok", "confirm": "DELETE"})
    assert r.status_code == 401 and page_fakes == []
    _fresh_token(monkeypatch, uid="someone-else")
    r = unified_client.post("/api/account/delete", json={"id_token": "tok", "confirm": "DELETE"})
    assert r.status_code == 401 and page_fakes == []
    _fresh_token(monkeypatch)
    _sign_in(unified_client, "admin")
    r = unified_client.post("/api/account/delete", json={"id_token": "tok", "confirm": "DELETE"})
    assert r.status_code == 403 and page_fakes == []


def test_delete_runs_the_routine_and_signs_out(unified_client, page_fakes, monkeypatch):
    _fresh_token(monkeypatch)
    _sign_in(unified_client, "tester")
    r = unified_client.post("/api/account/delete", json={"id_token": "tok", "confirm": "delete"})
    assert r.status_code == 200 and r.get_json() == {"success": True, "redirect": "/account-deleted"}
    assert page_fakes == [("acct-uid", "self")]
    with unified_client.session_transaction() as sess:
        assert "firebase_user" not in sess
    page = unified_client.get("/account-deleted")
    assert page.status_code == 200 and "Your account was deleted" in page.get_data(as_text=True)


def test_a_failed_deletion_says_the_account_still_exists(unified_client, page_fakes, monkeypatch):
    _fresh_token(monkeypatch)
    monkeypatch.setattr(ad, "delete_account", lambda *a, **k: SimpleNamespace(ok=False))
    _sign_in(unified_client, "tester")
    r = unified_client.post("/api/account/delete", json={"id_token": "tok", "confirm": "DELETE"})
    assert r.status_code == 502 and "still exists" in r.get_json()["error"]
    with unified_client.session_transaction() as sess:
        assert "firebase_user" in sess


# ------------------------------------------------------------------ Google Analytics

def test_google_analytics_only_on_public_pages(unified_client, page_fakes):
    home = unified_client.get("/").get_data(as_text=True)
    assert "firebase-analytics-compat.js" in home and 'data-public-analytics="1"' in home
    _sign_in(unified_client, "tester")
    account = unified_client.get("/account").get_data(as_text=True)
    assert "firebase-analytics-compat.js" not in account and "data-public-analytics" not in account


def test_no_account_id_goes_to_google_analytics():
    js = PKG / "shared" / "web" / "static" / "js"
    assert "setUserId" not in (js / "auth.js").read_text(encoding="utf-8")
    events = (js / "analytics-events.js").read_text(encoding="utf-8")
    assert "firebase_uid" not in events and "data-public-analytics" in events
    for path in PKG.joinpath("apps").rglob("*.html"):
        assert "firebase-analytics-compat.js" not in path.read_text(encoding="utf-8"), path


# ------------------------------------------------------------------ admin recovery

def test_recovery_reports_then_repairs_an_admin():
    import importlib.util
    spec = importlib.util.spec_from_file_location("admin_recovery", PKG.parent / "scripts" / "admin_recovery.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    db = FakeDb({"users": {"u9": {"userType": "staff", "sessionsRevokedAt": 5}}})

    class Auth:
        UserNotFoundError = FakeAuth.UserNotFoundError

        def __init__(self):
            self.disabled = True

        def get_user_by_email(self, email):
            return SimpleNamespace(uid="u9", disabled=self.disabled)

        def update_user(self, uid, disabled):
            self.disabled = disabled

    auth = Auth()
    unticked = lambda email: SimpleNamespace(authorized=False, reason="not_authorized")  # noqa: E731
    report = "\n".join(mod.check("jrichardson@ncrc.org", False, auth, db, unticked))
    assert "DISABLED" in report and "role is staff" in report and "NOT ticked" in report
    assert auth.disabled and db.data["users"]["u9"]["userType"] == "staff"
    report = "\n".join(mod.check("jrichardson@ncrc.org", True, auth, db, None))
    assert "re-enabled" in report and "set to admin" in report
    assert not auth.disabled and db.data["users"]["u9"]["userType"] == "admin"
