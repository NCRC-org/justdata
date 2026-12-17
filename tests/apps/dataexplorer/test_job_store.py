"""Shared DataExplorer job state: any instance reports status and serves the result.

Instances are simulated by separate JobService objects sharing one fake store;
nothing here touches Firestore, BigQuery or the network.
"""
import json
import os
import shutil
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask import Flask

from justdata.apps.dataexplorer import blueprint as bp
from justdata.apps.dataexplorer import job_service as svc_mod
from justdata.apps.dataexplorer import job_store as js
from justdata.apps.dataexplorer.job_service import JobService
from justdata.backend.reports import Caller
from justdata.shared.utils import progress_tracker as pt

T0 = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
AREA_REQUEST = {'geography': {'counties': ['01001', '01003'], 'cbsa': '33860'}, 'years': [2023, 2024], 'filters': {}}
RESULT = {'success': True, 'report_data': {'section1': {'rows': [[1, 2.5, None], ['a', 'b']]}},
          'metadata': {'years': [2023, 2024]}, 'historical_census_data': {'01001': {'name': 'Autauga'}}}
JS_FILE = Path(__file__).resolve().parents[3] / 'justdata/apps/dataexplorer/static/js/de_job_progress.js'


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += timedelta(seconds=seconds)


class LoggingStore(js.InMemoryJobStore):
    """Records the order of writes, to prove the result is stored before done."""

    def __init__(self):
        super().__init__()
        self.log = []

    def put_result(self, job_id, token, chunks, expires_at):
        self.log.append('put_result')
        super().put_result(job_id, token, chunks, expires_at)

    def update(self, job_id, fields):
        if fields.get('status'):
            self.log.append('status:' + fields['status'])
        super().update(job_id, fields)

    def transact(self, job_id, fn):
        def spy(rec):
            upd = fn(rec)
            if upd and upd.get('status'):
                self.log.append('status:' + upd['status'])
            return upd
        return super().transact(job_id, spy)


class BrokenStore(js.InMemoryJobStore):
    def get(self, job_id):
        raise RuntimeError('firestore is down')


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(pt, '_progress_storage_dir', tmp_path)
    pt.progress_store.clear()
    pt.analysis_results_store.clear()
    yield
    js.set_job_store(None)
    svc_mod._service = None


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store():
    return LoggingStore()


@pytest.fixture
def service(store, clock):
    return JobService(store, clock)


def _create(service, owner='u1', request=None, report_type='area', **extra):
    rec = service.new_record(owner, 'staff', report_type, request or AREA_REQUEST, owner_email=f'{owner}@example.org')
    rec.update(extra)
    service.store.create(rec)
    return rec


def _run(service, rec, runner, on_finished=None):
    service.run_job(rec['job_id'], runner, rec['request'], rec['run_token'], on_finished=on_finished)
    return service.store.get(rec['job_id'])


def _ok_runner(result=RESULT):
    def runner(req, job_id, tracker):
        tracker.update_progress('querying_data', 30, 'Querying...')
        tracker.complete(success=True)          # the area core does this before it returns
        return dict(result)
    return runner


def _app():
    app = Flask(__name__)
    app.config['TESTING'] = True
    return app


def _as(monkeypatch, uid, admin=False):
    monkeypatch.setattr(bp, '_viewer', lambda: (uid, admin))


def _status_view():
    return bp.api_job_status.__wrapped__.__wrapped__


def _stream_handler():
    return bp.progress_handler.__wrapped__.__wrapped__


def _use(monkeypatch, store, clock):
    js.set_job_store(store)
    service = svc_mod._service = JobService(store, clock)
    return service


def _first_event(resp):
    chunk = next(iter(resp.response))
    return json.loads(chunk.removeprefix('data: ').strip())


# ---- second instance ---------------------------------------------------------

def test_second_instance_reads_same_status_and_result(store, clock):
    a, b = JobService(store, clock), JobService(store, clock)
    rec = _create(a)
    final = _run(a, rec, _ok_runner())
    assert final['status'] == js.DONE
    seen_by_b = b.store.get(rec['job_id'])
    assert b.view(seen_by_b) == a.view(final)
    assert b.view(seen_by_b)['report_url'] == f"/dataexplorer/report/{rec['job_id']}"
    assert not b._cache                                    # B has no copy of its own: it reads the store
    assert b.load_result(rec['job_id']) == RESULT


def test_large_result_is_chunked_and_round_trips(monkeypatch):
    monkeypatch.setattr(svc_mod, 'CHUNK_BYTES', 1000)
    big = {'success': True, 'rows': [[os.urandom(8).hex() for _ in range(20)] for _ in range(400)]}
    chunks, meta = svc_mod.pack_result(big)
    assert len(chunks) > 3 and meta['chunks'] == len(chunks)
    assert all(len(c) <= 1000 for c in chunks)
    assert svc_mod.unpack_result(chunks, meta) == big
    meta['sha256'] = 'bad'
    with pytest.raises(ValueError):
        svc_mod.unpack_result(chunks, meta)


# ---- unknown job -------------------------------------------------------------

def test_unknown_job_ends_at_once_with_clear_message(monkeypatch, store):
    js.set_job_store(store)
    _as(monkeypatch, 'u1')
    with _app().test_request_context('/'):
        resp, code = _status_view()('does-not-exist')
        body = resp.get_json()
    assert code == 404
    assert body['done'] is True and body['status'] == 'unknown'
    assert body['error'] == 'This report is no longer available.'


def test_stream_for_unknown_job_sends_one_event_and_ends(monkeypatch, store):
    js.set_job_store(store)
    _as(monkeypatch, 'u1')
    monkeypatch.setattr(bp.time, 'sleep', lambda s: pytest.fail('stream must not wait on an unknown job'))
    with _app().test_request_context('/'):
        events = list(_stream_handler()('nope').response)
    assert len(events) == 1
    payload = json.loads(events[0].removeprefix('data: ').strip())
    assert payload['done'] is True and 'no longer available' in payload['error']


# ---- CPU: only an open stream starts or restarts work ------------------------

def test_status_endpoint_is_read_only_and_never_restarts(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    _as(monkeypatch, 'u1')
    started = []
    monkeypatch.setattr(bp, '_start_worker', lambda *a, **k: started.append(a))
    stale = _create(service, status=js.RUNNING)
    queued = _create(service, status=js.QUEUED)
    clock.advance(600)
    before = {r['job_id']: store.get(r['job_id']) for r in (stale, queued)}
    with _app().test_request_context('/'):
        for rec in (stale, queued):
            for _ in range(3):
                assert _status_view()(rec['job_id'])[1] == 200
    assert not started
    assert {j: store.get(j) for j in before} == before          # nothing written at all


def test_report_post_creates_a_queued_record_and_starts_nothing(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    started = []
    monkeypatch.setattr(bp, '_start_worker', lambda *a, **k: started.append(a))
    with _app().test_request_context('/'):
        resp = bp._submit_report('area', AREA_REQUEST, Caller(user_type='staff', user_id='u1', user_email='u1@example.org'))
    rec = store.get(resp.get_json()['report_id'])
    assert rec['status'] == js.QUEUED and rec['owner_email'] == 'u1@example.org' and not started


def test_stream_starts_a_queued_job_on_its_own_instance_once(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    _as(monkeypatch, 'u1')
    started = []
    monkeypatch.setattr(bp, '_start_worker', lambda rec: started.append(rec))
    rec = _create(service, status=js.QUEUED)
    with _app().test_request_context('/'):
        first = _first_event(_stream_handler()(rec['job_id']))
        second = _first_event(_stream_handler()(rec['job_id']))     # a reload: job is alive, just follow it
    assert len(started) == 1 and started[0]['job_id'] == rec['job_id']
    assert store.get(rec['job_id'])['status'] == js.RUNNING and first['status'] == js.RUNNING
    assert second['status'] == js.RUNNING


def test_stream_restarts_a_stale_job_on_its_own_instance(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    _as(monkeypatch, 'u1')
    started = []
    monkeypatch.setattr(bp, '_start_worker', lambda rec: started.append(rec))
    rec = _create(service, status=js.RUNNING)
    old_token = rec['run_token']
    clock.advance(svc_mod.STALE_AFTER + 1)
    with _app().test_request_context('/'):
        event = _first_event(_stream_handler()(rec['job_id']))
        _first_event(_stream_handler()(rec['job_id']))               # another stream: heartbeat is fresh now
    assert len(started) == 1
    assert started[0]['attempts'] == 2 and started[0]['run_token'] != old_token
    assert event['status'] == js.RUNNING and event['step'] == 'Restarting...'


def test_stream_follows_a_live_job_without_restarting_it(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    _as(monkeypatch, 'u1')
    started = []
    monkeypatch.setattr(bp, '_start_worker', lambda rec: started.append(rec))
    rec = _create(service, status=js.RUNNING)
    clock.advance(svc_mod.STALE_AFTER - 1)
    with _app().test_request_context('/'):
        _first_event(_stream_handler()(rec['job_id']))
    assert not started


def test_stream_hides_a_job_from_other_users(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    _as(monkeypatch, 'intruder')
    started = []
    monkeypatch.setattr(bp, '_start_worker', lambda rec: started.append(rec))
    rec = _create(service, owner='owner-1', status=js.QUEUED)
    with _app().test_request_context('/'):
        event = _first_event(_stream_handler()(rec['job_id']))
    assert event['status'] == 'unknown' and not started and store.get(rec['job_id'])['status'] == js.QUEUED


# ---- stale jobs and claims ---------------------------------------------------

def test_fresh_job_is_not_claimed(service, clock):
    rec = _create(service, status=js.RUNNING)
    clock.advance(svc_mod.STALE_AFTER - 1)
    assert service.claim(rec['job_id'])[1] == 'none'


def test_stale_job_restarts_then_fails_after_three_attempts(service, clock):
    rec = _create(service, status=js.RUNNING)
    job_id = rec['job_id']
    for expected_attempts in (2, 3):
        clock.advance(svc_mod.STALE_AFTER + 1)
        got, outcome = service.claim(job_id)
        assert outcome == 'started' and got['attempts'] == expected_attempts and got['status'] == js.RUNNING
        _, again = service.claim(job_id)                      # a second instance asking right away
        assert again == 'none'

    clock.advance(svc_mod.STALE_AFTER + 1)
    got, outcome = service.claim(job_id)
    assert outcome == 'failed'
    assert got['status'] == js.FAILED and got['attempts'] == 3
    assert 'could not be restarted after 3 tries' in got['error']['message']
    assert got['error']['ref'] and got['error']['ref'] in got['error']['message']


# ---- Firestore transaction retries -------------------------------------------

class _Snap:
    def __init__(self, data):
        self.exists = data is not None
        self._d = data

    def to_dict(self):
        return dict(self._d)


class _FakeRef:
    def __init__(self, db):
        self.db = db

    def get(self, transaction=None):
        return _Snap(self.db.doc)


class _FakeTxn:
    def __init__(self, db):
        self.db, self.pending = db, None

    def update(self, ref, upd):
        self.pending = dict(upd)


class _FakeDb:
    """Just enough Firestore for FirestoreJobStore.transact."""

    def __init__(self, doc):
        self.doc = doc

    def collection(self, name):
        return self

    def document(self, job_id):
        return _FakeRef(self)

    def transaction(self):
        return _FakeTxn(self)


def _fake_transactional(competitor):
    """firestore.transactional that runs the function twice, as a retry on Aborted
    does: the first attempt is thrown away and a competing instance's write lands
    before the second."""
    def decorator(fn):
        def runner(txn):
            fn(txn)                       # attempt 1: aborted, its write is discarded
            txn.pending = None
            competitor(txn.db)
            result = fn(txn)              # attempt 2: the one that commits
            if txn.pending:
                txn.db.doc.update(txn.pending)
            return result
        return runner
    return decorator


def test_loser_of_a_retried_transaction_does_not_start_a_worker(monkeypatch, clock):
    from firebase_admin import firestore
    stale = JobService(js.InMemoryJobStore(), clock).new_record('u1', 'staff', 'area', AREA_REQUEST)
    stale.update(status=js.RUNNING, heartbeat_at=T0 - timedelta(seconds=300))
    db = _FakeDb(dict(stale))
    service = JobService(js.FirestoreJobStore(db, 'report_jobs'), clock)

    def competitor(fake_db):              # another instance claims the job between the two attempts
        fake_db.doc.update(status=js.RUNNING, run_token='other-instance', attempts=2, heartbeat_at=clock())

    monkeypatch.setattr(firestore, 'transactional', _fake_transactional(competitor))
    rec, outcome = service.claim(stale['job_id'])
    assert outcome == 'none'                                   # the loser must not start a worker
    assert rec['run_token'] == 'other-instance' and rec['attempts'] == 2


def test_winner_of_a_retried_transaction_starts_exactly_one_worker(monkeypatch, clock):
    from firebase_admin import firestore
    stale = JobService(js.InMemoryJobStore(), clock).new_record('u1', 'staff', 'area', AREA_REQUEST)
    stale.update(status=js.RUNNING, heartbeat_at=T0 - timedelta(seconds=300))
    db = _FakeDb(dict(stale))
    service = JobService(js.FirestoreJobStore(db, 'report_jobs'), clock)
    monkeypatch.setattr(firestore, 'transactional', _fake_transactional(lambda d: None))
    rec, outcome = service.claim(stale['job_id'])
    assert outcome == 'started' and rec['attempts'] == 2 and db.doc['run_token'] == rec['run_token']


def test_guarded_update_outcome_is_reset_on_each_attempt(monkeypatch, clock):
    from firebase_admin import firestore
    base = JobService(js.InMemoryJobStore(), clock).new_record('u1', 'staff', 'area', AREA_REQUEST)
    base.update(status=js.RUNNING)
    db = _FakeDb(dict(base))
    service = JobService(js.FirestoreJobStore(db, 'report_jobs'), clock)

    def takeover(fake_db):
        fake_db.doc.update(run_token='someone-else')

    monkeypatch.setattr(firestore, 'transactional', _fake_transactional(takeover))
    assert service.guarded_update(base['job_id'], base['run_token'], {'percent': 50}) is False
    assert 'percent' not in db.doc or db.doc['percent'] == 0


# ---- superseded workers ------------------------------------------------------

def _take_over(service, job_id):
    """Another instance claims the job: the record now carries a different token."""
    service.store.update(job_id, {'run_token': 'newer-run', 'attempts': 2})


def test_superseded_worker_progress_is_ignored_and_it_stops(service, store, monkeypatch):
    monkeypatch.setattr(svc_mod, 'PROGRESS_MIN_INTERVAL', 0)
    rec = _create(service)
    reached = []

    def runner(req, job_id, tracker):
        _take_over(service, job_id)
        tracker.update_progress('querying_data', 77, 'Old worker progress')   # refused, raises Superseded
        reached.append('kept running')
        return dict(RESULT)

    finished = []
    _run(service, rec, runner, on_finished=lambda *a: finished.append(a))
    now = store.get(rec['job_id'])
    assert not reached and not finished
    assert now['percent'] != 77 and now['step'] != 'Old worker progress'
    assert now['status'] == js.RUNNING and now['run_token'] == 'newer-run'


def test_superseded_worker_failure_is_ignored(service, store):
    rec = _create(service)

    def runner(req, job_id, tracker):
        _take_over(service, job_id)
        raise RuntimeError('old worker blew up')

    finished = []
    _run(service, rec, runner, on_finished=lambda *a: finished.append(a))
    now = store.get(rec['job_id'])
    assert now['status'] == js.RUNNING and now['error'] is None and not finished


def test_superseded_worker_result_is_dropped_with_its_chunks(service, store):
    rec = _create(service)
    old_token = rec['run_token']

    def runner(req, job_id, tracker):
        _take_over(service, job_id)
        return dict(RESULT)

    finished = []
    _run(service, rec, runner, on_finished=lambda *a: finished.append(a))
    now = store.get(rec['job_id'])
    assert now['status'] == js.RUNNING and now['result'] is None and not finished
    assert store.get_result_chunks(rec['job_id'], old_token) is None      # its chunks were removed


def test_chunks_and_recorded_hash_come_from_one_run(service, store):
    """Two runs write chunks for the same job; the record names the winner's token and hash."""
    rec = _create(service)
    other = dict(RESULT, metadata={'years': [1999]})
    chunks, _ = svc_mod.pack_result(other)
    store.put_result(rec['job_id'], 'loser-token', chunks, T0 + timedelta(days=90))   # a superseded worker's chunks
    final = _run(service, rec, _ok_runner())
    assert final['result']['token'] == rec['run_token']
    assert service.load_result(rec['job_id'], final) == RESULT


# ---- owner only --------------------------------------------------------------

def test_owner_and_admin_can_see_a_report_others_cannot(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    rec = _create(service, owner='owner-1', status=js.RUNNING)
    codes = {}
    with _app().test_request_context('/'):
        for who, admin in (('owner-1', False), ('someone-else', False), ('boss', True), (None, False)):
            _as(monkeypatch, who, admin)
            codes[(who, admin)] = _status_view()(rec['job_id'])[1]
    assert codes == {('owner-1', False): 200, ('someone-else', False): 404, ('boss', True): 200, (None, False): 404}


def test_result_endpoints_refuse_other_users(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    rec = _create(service, owner='owner-1')
    _run(service, rec, _ok_runner())
    with _app().test_request_context('/'):
        _as(monkeypatch, 'intruder')
        assert bp._stored_result(rec['job_id']) is None
        _as(monkeypatch, 'owner-1')
        assert bp._stored_result(rec['job_id']) == RESULT
        _as(monkeypatch, 'admin-x', True)
        assert bp._stored_result(rec['job_id']) == RESULT


def test_a_user_with_no_uid_is_refused_clearly_not_locked_out_later(monkeypatch, store, clock):
    _use(monkeypatch, store, clock)
    with _app().test_request_context('/'):
        resp, code = bp._submit_report('area', AREA_REQUEST, Caller(user_type='staff', user_id=None))
    assert code == 401 and 'sign out and sign in again' in resp.get_json()['error']
    assert not store._records


# ---- repeat requests ---------------------------------------------------------

def _done_record(service, owner='u1', **extra):
    rec = _create(service, owner=owner)
    _run(service, rec, _ok_runner())
    if extra:
        service.store.update(rec['job_id'], extra)
    return rec


def test_same_request_by_same_user_reuses_the_stored_report(service):
    rec = _done_record(service)
    reordered = {'filters': {}, 'years': [2024, 2023],
                 'geography': {'cbsa': '33860', 'counties': ['01003', '01001']}}
    hit = service.find_reusable('u1', 'area', reordered)
    assert hit and hit['job_id'] == rec['job_id']
    assert service.find_reusable('u2', 'area', reordered) is None
    assert service.find_reusable('u1', 'lender', reordered) is None
    assert service.find_reusable('u1', 'area', dict(AREA_REQUEST, years=[2023])) is None


def test_reuse_stops_when_report_version_or_data_changes_or_90_days_pass(service, clock, monkeypatch):
    _done_record(service)
    assert service.find_reusable('u1', 'area', AREA_REQUEST)
    monkeypatch.setattr(svc_mod, 'current_data_version', lambda: 'hmda-2026-12')
    assert service.find_reusable('u1', 'area', AREA_REQUEST) is None
    monkeypatch.undo()
    newer = svc_mod.current_report_version() + 1
    monkeypatch.setattr(svc_mod, 'current_report_version', lambda: newer)
    assert service.find_reusable('u1', 'area', AREA_REQUEST) is None
    monkeypatch.undo()
    clock.advance(86400 * svc_mod.RESULT_RETENTION_DAYS + 1)
    assert service.find_reusable('u1', 'area', AREA_REQUEST) is None


def test_failed_and_running_jobs_are_never_reused(service):
    _create(service, status=js.RUNNING)
    _create(service, status=js.FAILED)
    assert service.find_reusable('u1', 'area', AREA_REQUEST) is None


def test_reused_report_is_returned_and_logged_as_a_cache_hit(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    rec = _done_record(service, owner='u1')
    logged = []
    from justdata.apps.dataexplorer import usage
    monkeypatch.setattr(usage, 'log_report', lambda *a, **k: logged.append((a, k)))
    with _app().test_request_context('/'):
        resp = bp._submit_report('area', AREA_REQUEST, Caller(user_type='staff', user_id='u1', user_email='u1@example.org'))
        again = bp._submit_report('area', AREA_REQUEST, Caller(user_type='staff', user_id='u2'))
    assert resp.get_json() == {'success': True, 'report_id': rec['job_id'], 'reused': True}
    assert logged[0][1]['cache_hit'] is True and logged[0][0][3] == rec['job_id'] and len(logged) == 1
    assert again.get_json()['report_id'] != rec['job_id']


def test_opening_an_older_version_queues_a_rerun_under_the_stream_not_a_short_request(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    rec = _done_record(service, owner='owner-1')
    service.store.update(rec['job_id'], {'report_version': 0})
    _as(monkeypatch, 'boss', True)
    started = []
    monkeypatch.setattr(bp, '_start_worker', lambda r: started.append(r))
    monkeypatch.setattr(bp, 'render_template', lambda name, **k: 'PROGRESS:' + name)
    from justdata.backend import reports
    monkeypatch.setattr(reports, 'identify_caller',
                        lambda: Caller(user_type='admin', user_id='boss', user_email='boss@example.org'))
    with _app().test_request_context('/'):
        page = bp.show_report.__wrapped__(rec['job_id'])
        bp.show_report.__wrapped__(rec['job_id'])
    assert page == 'PROGRESS:area_report_progress.html'
    now = store.get(rec['job_id'])
    assert now['status'] == js.QUEUED and now['result'] is None and not started        # no detached thread
    assert now['owner'] == 'owner-1' and now['run_by']['uid'] == 'boss'
    assert now['report_version'] == svc_mod.current_report_version()
    assert store.get_result_chunks(rec['job_id'], rec['run_token']) is None
    # the stream then starts it, logged under the admin who opened it
    with _app().test_request_context('/'):
        _first_event(_stream_handler()(rec['job_id']))
    assert len(started) == 1
    who = bp._caller_for_record(started[0])
    assert (who.user_id, who.user_email, who.user_type) == ('boss', 'boss@example.org', 'admin')
    assert started[0]['owner'] == 'owner-1'


def test_restarted_job_keeps_the_requesters_email(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    rec = _create(service, owner='u1', status=js.RUNNING)
    clock.advance(120)
    claimed, outcome = service.claim(rec['job_id'])
    who = bp._caller_for_record(claimed)
    assert outcome == 'started' and who.user_email == 'u1@example.org' and who.user_id == 'u1'


# ---- stale local copy --------------------------------------------------------

def test_instance_does_not_serve_an_old_copy_after_a_rerun_elsewhere(store, clock):
    a, b = JobService(store, clock), JobService(store, clock)
    rec = _create(a)
    _run(a, rec, _ok_runner())
    first = a.load_result(rec['job_id'])
    assert first == RESULT and a._cache                         # A now holds a local copy

    # B reruns the report and stores a different result
    store.update(rec['job_id'], {'report_version': 0})
    queued, won = b.begin_rerun(rec['job_id'], {'uid': 'u1', 'email': None, 'type': 'staff'})
    assert won
    claimed, outcome = b.claim(rec['job_id'])
    assert outcome == 'started'
    newer = dict(RESULT, metadata={'years': [2025]})
    b.run_job(rec['job_id'], _ok_runner(newer), claimed['request'], claimed['run_token'])
    assert a.load_result(rec['job_id']) == newer                # A reads the store, not its old copy


# ---- Area stores before done, no_data, failures ------------------------------

def test_result_is_stored_before_the_job_is_marked_done(service, store):
    rec = _create(service)

    def runner(req, job_id, tracker):
        tracker.complete(success=True)           # the core's own "done" must not mark the job done
        assert store.get(job_id)['status'] != js.DONE
        return dict(RESULT)

    _run(service, rec, runner)
    assert store.log.index('put_result') < store.log.index('status:done')
    assert store.log.count('status:done') == 1
    final = store.get(rec['job_id'])
    assert final['result']['chunks'] >= 1 and final['result']['expires_at'] > final['result']['stored_at']


AREA_NO_DATA = 'No HMDA data found for the selected counties and years.'
LENDER_NO_DATA = ('No HMDA data found for Test Bank (LEI: X) in selected geography (3 counties). '
                  'The lender may not have originated loans matching the selected filters in this geography.')


NO_LOANS = 'No loans found for this lender with the selected filters. Please try different filters.'


@pytest.mark.parametrize('report_type,error,expected', [
    ('area', AREA_NO_DATA, AREA_NO_DATA),
    ('lender', LENDER_NO_DATA, LENDER_NO_DATA),
    ('lender', NO_LOANS, NO_LOANS),
    ('lender', 'No loans found: SELECT secret FROM t', svc_mod.LENDER_NO_DATA_MESSAGE),   # not allow-listed
])
def test_no_data_runs_are_recorded_as_no_data_with_the_right_wording(monkeypatch, store, clock, report_type, error, expected):
    service = _use(monkeypatch, store, clock)
    rec = _create(service, report_type=report_type)
    final = _run(service, rec, lambda req, job_id, tracker: {'success': False, 'error': error})
    assert final['status'] == js.NO_DATA and final['result'] is None
    assert service.view(final)['no_data'] is True and service.view(final)['done'] is True
    _as(monkeypatch, 'u1')
    shown = {}
    monkeypatch.setattr(bp, 'render_template', lambda name, **k: shown.update(k) or 'PAGE')
    with _app().test_request_context('/'):
        page = bp.show_report.__wrapped__(rec['job_id'])
    assert page == ('PAGE', 200) and shown['error'] == expected


def test_no_data_flag_in_the_result_is_still_honoured(service):
    rec = _create(service)
    final = _run(service, rec, lambda req, job_id, tracker: {'success': False, 'no_data': True, 'error': 'x'})
    assert final['status'] == js.NO_DATA


def test_early_no_data_check_is_recorded(monkeypatch, store, clock):
    _use(monkeypatch, store, clock)
    bp._record_no_data_job('lender', {'lender': {'lei': 'X'}},
                           Caller(user_type='staff', user_id='u1', user_email='u1@example.org'), 'job-nd')
    rec = store.get('job-nd')
    assert rec['status'] == js.NO_DATA and rec['owner'] == 'u1' and rec['report_type'] == 'lender'


def test_failed_run_stores_safe_message_and_keeps_exception_text_internal(service):
    rec = _create(service)
    internal = []

    def boom(req, job_id, tracker):
        raise RuntimeError('secret-table-name')

    final = _run(service, rec, boom, on_finished=lambda outcome, result, text: internal.append(text))
    assert final['status'] == js.FAILED
    assert 'secret-table-name' not in json.dumps(final['error'], default=str)
    assert final['error']['ref'] in final['error']['message']
    assert internal == ['secret-table-name']                    # kept for the internal usage row


def test_failed_result_without_a_reference_is_not_shown_to_the_user(service):
    rec = _create(service)
    final = _run(service, rec, lambda req, job_id, tracker: {
        'success': False, 'error': 'An error occurred during analysis: table `x.y` not found'})
    assert 'table' not in final['error']['message'] and final['error']['ref'] in final['error']['message']


@pytest.mark.parametrize('text', [
    'No HMDA data found for Test Bank (LEI: X) in selected geography (3 counties).',
    'No lenders found in selected geography (12 GEOIDs). This may indicate: 1) No HMDA data.',
    'No counties selected for custom geography. Please select at least one county.',
    'This lender has loans in 40 metros, but none holds 1% or more of its loans. Try the Nationwide option instead.',
    'The occupancy filter has a value this report does not accept.',
    'Lender LEI is required',
])
def test_allow_listed_plain_messages_are_shown_as_written(service, text):
    assert svc_mod.safe_message(text) == text
    rec = _create(service)
    final = _run(service, rec, lambda req, job_id, tracker: {'success': False, 'error': text})
    if final['status'] == js.FAILED:
        assert final['error']['message'].startswith(text) and final['error']['ref'] in final['error']['message']


@pytest.mark.parametrize('text', [
    'An error occurred during analysis: table `x.y` not found',
    'Query error: 403 Access Denied: Table hdma1-242116.x',
    'Unknown geography_scope: foo',
    'The occupancy filter has a value this report does not accept. SELECT 1',
    'No HMDA data found for ' + 'x' * 700,
    '', None,
])
def test_other_failure_text_is_not_on_the_allow_list(service, text):
    assert svc_mod.safe_message(text) is None


def test_plain_message_with_an_exception_is_still_generic(service):
    rec = _create(service)

    def boom(req, job_id, tracker):
        raise ValueError('No counties selected, but this came from an exception')

    final = _run(service, rec, boom)
    assert 'exception' not in final['error']['message']


def test_failed_result_with_a_reference_passes_through(service):
    rec = _create(service)
    final = _run(service, rec, lambda req, job_id, tracker: {'success': False, 'error': 'Query failed. Reference: ab12cd34'})
    assert final['status'] == js.FAILED and final['error']['ref'] == 'ab12cd34'


def test_report_page_error_has_no_exception_text(monkeypatch, store, clock):
    service = _use(monkeypatch, store, clock)
    rec = _done_record(service)
    _as(monkeypatch, 'u1')

    def explode(*a, **k):
        raise RuntimeError('secret-template-detail')

    monkeypatch.setattr(bp, 'render_template', explode)
    with _app().test_request_context('/'):
        html, code = bp.show_report.__wrapped__(rec['job_id'])
    assert code == 500 and 'secret-template-detail' not in html


# ---- store trouble is not "unknown job" --------------------------------------

def test_store_read_error_is_a_retryable_503_on_status_stream_and_page(monkeypatch, clock):
    js.set_job_store(BrokenStore())
    svc_mod._service = JobService(js.get_job_store(), clock)
    _as(monkeypatch, 'u1')
    with _app().test_request_context('/'):
        resp, code = _status_view()('abc')
        assert code == 503 and resp.get_json()['retry'] is True and resp.get_json()['status'] == 'unavailable'
        resp, code = _stream_handler()('abc')
        assert code == 503 and resp.get_json()['retry'] is True
        html, code = bp.show_report.__wrapped__('abc')
        assert code == 503
        with pytest.raises(bp.StoreUnavailable):
            bp._stored_result('abc')


def test_all_lenders_route_returns_503_when_the_store_is_down(monkeypatch, clock):
    js.set_job_store(BrokenStore())
    svc_mod._service = JobService(js.get_job_store(), clock)
    _as(monkeypatch, 'u1')
    with _app().test_request_context('/'):
        resp, code = bp.report_all_lenders.__wrapped__('abc')
    assert code == 503


def test_deployed_service_without_firestore_refuses_instead_of_using_memory(monkeypatch):
    from justdata.main.auth.services import firebase_client
    monkeypatch.setattr(firebase_client, 'get_firestore_client', lambda: None)
    js.set_job_store(None)
    monkeypatch.delenv('JUSTDATA_ENV', raising=False)
    monkeypatch.setenv('K_SERVICE', 'justdata-testing')
    with pytest.raises(js.JobStoreUnavailable):
        js.get_job_store()
    with pytest.raises(js.JobStoreUnavailable):          # the failure was not cached
        js.get_job_store()
    monkeypatch.delenv('K_SERVICE')
    monkeypatch.setenv('JUSTDATA_ENV', 'testing')
    with pytest.raises(js.JobStoreUnavailable):
        js.get_job_store()
    monkeypatch.delenv('JUSTDATA_ENV')
    assert isinstance(js.get_job_store(), js.InMemoryJobStore)     # local development only


def test_starting_a_report_without_firestore_on_cloud_tells_the_user(monkeypatch):
    from justdata.main.auth.services import firebase_client
    monkeypatch.setattr(firebase_client, 'get_firestore_client', lambda: None)
    monkeypatch.setenv('K_SERVICE', 'justdata')
    js.set_job_store(None)
    svc_mod._service = None
    with _app().test_request_context('/'):
        resp, code = bp._submit_report('area', AREA_REQUEST, Caller(user_type='staff', user_id='u1'))
    assert code == 503 and resp.get_json()['retry'] is True


# ---- record shape, expiry, environment ---------------------------------------

def test_record_has_the_agreed_fields(service):
    rec = service.new_record('u1', 'staff', 'lender', {'lender': {'lei': 'X'}}, owner_email='u1@example.org')
    for key in ('job_id', 'owner', 'owner_email', 'run_by', 'run_token', 'app', 'report_type', 'status', 'percent',
                'step', 'error', 'heartbeat_at', 'created_at', 'updated_at', 'request', 'cost', 'attempts',
                'report_version', 'notified', 'result'):
        assert key in rec
    assert rec['app'] == 'dataexplorer' and rec['notified'] is False and rec['attempts'] == 1
    assert rec['report_version'] == svc_mod.current_report_version()


def test_owner_records_are_queryable(service):
    _create(service, owner='u1')
    _create(service, owner='u2')
    assert len(service.store.list_by_owner('u1')) == 1


def test_firestore_list_by_owner_uses_equality_only_and_sorts_here():
    from types import SimpleNamespace
    calls = []

    class Query:
        def where(self, *a, **k):
            calls.append(('where', a))
            return self

        def order_by(self, *a, **k):
            calls.append(('order_by', a))
            return self

        def limit(self, n):
            calls.append(('limit', n))
            return self

        def stream(self):
            old = datetime(2026, 1, 1, tzinfo=timezone.utc)
            return [SimpleNamespace(to_dict=lambda t=t, i=i: {'job_id': i, 'created_at': t})
                    for i, t in (('old', old), ('new', old + timedelta(days=5)))]

    db = SimpleNamespace(collection=lambda name: Query())
    rows = js.FirestoreJobStore(db, 'report_jobs_testing').list_by_owner('u1')
    assert [r['job_id'] for r in rows] == ['new', 'old']
    assert [c[0] for c in calls] == ['where', 'limit'] and calls[1][1] == 200


def test_expired_chunks_are_pruned_and_the_record_stays(service, clock):
    rec = _done_record(service)
    clock.advance(86400 * 91)
    assert service.prune_expired() >= 1
    assert service.store.get(rec['job_id']) is not None
    assert service.load_result(rec['job_id']) is None


def test_collection_follows_justdata_env(monkeypatch):
    for env in ('testing', 'staging', 'production'):
        monkeypatch.setenv('JUSTDATA_ENV', env)
        assert js.collection_name() == f'report_jobs_{env}'
    monkeypatch.setenv('JUSTDATA_ENV', 'something-else')
    assert js.collection_name() == 'report_jobs_dev'
    monkeypatch.delenv('JUSTDATA_ENV')
    assert js.collection_name() == 'report_jobs_dev'
    assert set(js.ALL_COLLECTIONS) >= {'report_jobs_testing', 'report_jobs_staging',
                                       'report_jobs_production', 'report_jobs_dev', 'report_jobs'}


def test_cost_is_recorded_on_the_job(service):
    rec = _create(service)
    service.record_cost(rec['job_id'], {'bytes_billed': 10, 'queries': 2, 'total': 0.01})
    assert service.store.get(rec['job_id'])['cost']['queries'] == 2


def test_progress_is_visible_to_the_other_instance(service, store, monkeypatch):
    monkeypatch.setattr(svc_mod, 'PROGRESS_MIN_INTERVAL', 0)
    rec = _create(service)
    seen = {}

    def runner(req, job_id, tracker):
        tracker.update_progress('querying_data', 42, 'Querying counties (3/9)')
        seen.update(store.get(job_id))
        return dict(RESULT)

    _run(service, rec, runner)
    assert seen['percent'] == 42 and seen['step'] == 'Querying counties (3/9)' and seen['status'] == js.RUNNING


# ---- the progress page's logic (Node) ----------------------------------------

def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


HARNESS = """
const P = require(%r);
const timers = []; const sources = []; const log = {errors: [], redirects: [], updates: []};
class FakeES { constructor(url){ this.url = url; this.readyState = 0; this.closed = false; sources.push(this); }
  close(){ this.closed = true; this.readyState = 2; } }
let reply = () => ({ok: true, status: 200, redirected: false, json: async () => ({status: 'running', percent: 5, step: 's', done: false})});
const page = P.create({jobId: 'J', fetch: async (url) => reply(url), EventSource: FakeES,
  setTimeout: (fn, ms) => { timers.push({fn, ms}); return timers.length; }, clearTimeout: () => {},
  ui: {update: (p, s) => log.updates.push([p, s]), error: (m) => log.errors.push(m), redirect: (u) => log.redirects.push(u)}});
const tick = () => new Promise(r => setImmediate(r));
async function runTimers(){ const due = timers.splice(0); for (const t of due) { t.fn(); await tick(); await tick(); } }
""" % str(JS_FILE).replace('\\', '/')


def test_page_reopens_the_stream_with_backoff_when_it_drops():
    out = _node(HARNESS + """
      (async () => {
        page.start(); const first = sources[0]; first.readyState = 1;
        first.onerror(); await tick(); await tick();
        const delays = timers.map(t => t.ms);
        await runTimers();
        sources[sources.length - 1].onerror(); await tick(); await tick();
        console.log(JSON.stringify({count: sources.length, firstClosed: first.closed, urls: sources.map(s => s.url),
          delays, reconnects: page.state().reconnects, errors: log.errors, secondDelay: timers[timers.length - 1].ms}));
      })();""")
    assert out['count'] == 2 and out['firstClosed'] and out['urls'][0] == '/dataexplorer/progress/J'
    assert out['errors'] == [] and out['reconnects'] == 2 and out['secondDelay'] == 2000


def test_page_stops_polling_and_reconnecting_on_401_and_403():
    for status in (401, 403):
        out = _node(HARNESS + """
          (async () => {
            reply = () => ({ok: false, status: %d, redirected: false, json: async () => ({})});
            page.start(); sources[0].onerror(); await tick(); await tick();
            const before = sources.length; await runTimers(); await runTimers();
            console.log(JSON.stringify({errors: log.errors, stopped: page.state().stopped,
              reopened: sources.length > before, closed: sources[0].closed}));
          })();""" % status)
        assert out['stopped'] and not out['reopened'] and out['closed']
        assert len(out['errors']) == 1 and 'Sign in again' in out['errors'][0]


def test_page_treats_a_redirect_to_sign_in_as_signed_out():
    out = _node(HARNESS + """
      (async () => {
        reply = () => ({ok: true, status: 200, redirected: true, json: async () => { throw new Error('html'); }});
        page.start(); sources[0].onerror(); await tick(); await tick();
        console.log(JSON.stringify({errors: log.errors, stopped: page.state().stopped}));
      })();""")
    assert out['stopped'] and 'Sign in again' in out['errors'][0]


def test_non_ok_replies_do_not_reset_the_failure_counter():
    out = _node(HARNESS + """
      (async () => {
        reply = () => ({ok: false, status: 503, redirected: false, json: async () => ({status: 'running', percent: 1})});
        for (let i = 0; i < 3; i++) { await page._checkStatus(); }
        const afterBad = page.state().failures;
        reply = () => ({ok: true, status: 200, redirected: false, json: async () => ({status: 'running', percent: 9, step: 'x', done: false})});
        await page._checkStatus();
        console.log(JSON.stringify({afterBad, afterGood: page.state().failures}));
      })();""")
    assert out == {'afterBad': 3, 'afterGood': 0}


def test_page_gives_up_after_many_failed_status_checks_with_a_message():
    out = _node(HARNESS + """
      (async () => {
        reply = () => ({ok: false, status: 503, redirected: false, json: async () => ({})});
        for (let i = 0; i < 25; i++) { await page._checkStatus(); }
        console.log(JSON.stringify({errors: log.errors, stopped: page.state().stopped}));
      })();""")
    assert out['stopped'] and 'Connection lost' in out['errors'][0]


def test_page_shows_the_unknown_job_message_and_redirects_when_done():
    out = _node(HARNESS + """
      (async () => {
        reply = () => ({ok: false, status: 404, redirected: false, json: async () => ({status: 'unknown', done: true,
          error: 'This report is no longer available.'})});
        await page._checkStatus();
        console.log(JSON.stringify({errors: log.errors}));
      })();""")
    assert out['errors'] == ['This report is no longer available.']
    out = _node(HARNESS + """
      (async () => {
        page.start();
        sources[0].onmessage({data: JSON.stringify({percent: 100, step: 'done', done: true, error: null, report_url: '/dataexplorer/report/J'})});
        console.log(JSON.stringify({redirects: log.redirects, errors: log.errors, stopped: page.state().stopped}));
      })();""")
    assert out == {'redirects': ['/dataexplorer/report/J'], 'errors': [], 'stopped': True}


# ---- review round: age limit, usage ordering, stream, BaseException, cache, JSON, Firestore shapes ---

def _claimed_running(service, store, clock, attempts=1):
    rec = _create(service)
    store.update(rec['job_id'], {'status': js.RUNNING, 'attempts': attempts, 'run_started_at': clock(),
                                 'heartbeat_at': clock()})
    return rec


def test_a_hung_run_with_a_fresh_heartbeat_is_stale_after_the_maximum_run_age(service, store, clock):
    rec = _claimed_running(service, store, clock)
    clock.advance(svc_mod.MAX_RUN_SECONDS - 5)
    store.update(rec['job_id'], {'heartbeat_at': clock()})
    assert not service.is_stale(store.get(rec['job_id']))
    clock.advance(10)
    store.update(rec['job_id'], {'heartbeat_at': clock()})            # the hung thread still heartbeats
    assert service.is_stale(store.get(rec['job_id']))
    new, outcome = service.claim(rec['job_id'])
    assert outcome == 'started' and new['attempts'] == 2 and new['run_started_at'] == clock()


def test_a_run_past_the_age_limit_with_attempts_used_up_fails_with_a_plain_message(service, store, clock):
    rec = _claimed_running(service, store, clock, attempts=svc_mod.MAX_ATTEMPTS)
    clock.advance(svc_mod.MAX_RUN_SECONDS + 1)
    store.update(rec['job_id'], {'heartbeat_at': clock()})
    new, outcome = service.claim(rec['job_id'])
    assert outcome == 'failed' and new['status'] == js.FAILED
    assert new['error']['message'].startswith(svc_mod.TOO_LONG_FAILURE) and new['error']['ref'] in new['error']['message']
    assert svc_mod.safe_message(svc_mod.TOO_LONG_FAILURE) == svc_mod.TOO_LONG_FAILURE


def test_the_heartbeat_loop_stops_once_the_run_is_too_old(service, monkeypatch):
    rec = _create(service)
    writer = svc_mod._ProgressWriter(service, rec['job_id'], rec['run_token'])
    monkeypatch.setattr(svc_mod, 'MAX_RUN_SECONDS', -1)
    monkeypatch.setattr(svc_mod, 'PROGRESS_MIN_INTERVAL', 0.01)
    flushed = []
    writer.flush = lambda: flushed.append(1)
    stop = threading.Event()
    t = threading.Thread(target=writer.heartbeat_loop, args=(stop,))
    t.start()
    t.join(2)
    assert not t.is_alive() and not flushed


def test_usage_and_cost_are_written_before_the_job_is_marked_done(service, store):
    rec = _create(service)
    _run(service, rec, _ok_runner(), on_finished=lambda *a: store.log.append('usage'))
    assert store.log.index('usage') < store.log.index('status:done')


def test_a_usage_failure_never_fails_the_report(service, store):
    rec = _create(service)

    def boom(*a):
        raise RuntimeError('bigquery insert failed')

    final = _run(service, rec, _ok_runner(), on_finished=boom)
    assert final['status'] == js.DONE


def test_the_progress_stream_is_capped_below_the_request_timeout():
    assert bp.STREAM_MAX_SECONDS < 1920 and bp.STREAM_MAX_SECONDS == 1800


def test_superseded_is_not_an_exception_so_analysis_code_cannot_swallow_it(service, store):
    assert issubclass(svc_mod.Superseded, BaseException) and not issubclass(svc_mod.Superseded, Exception)
    rec = _create(service)
    reached = []

    def runner(req, job_id, tracker):
        _take_over(service, job_id)
        try:
            tracker.update_progress('q', 50, 'x')
            svc_mod.JobService._safe(lambda: None)
            tracker.update_progress('q', 60, 'y')        # the writer refuses: raises Superseded
        except Exception:                                  # the analysis code's own broad catch
            reached.append('swallowed')
        reached.append('after')
        return dict(RESULT)

    final = _run(service, rec, runner)
    assert 'swallowed' not in reached and final['status'] == js.RUNNING


def test_job_code_has_no_broad_base_exception_handler():
    root = Path(__file__).resolve().parents[3] / 'justdata/apps/dataexplorer'
    for name in ('job_service.py', 'job_store.py'):
        text = (root / name).read_text(encoding='utf-8')
        assert 'except BaseException' not in text and '\n        except:' not in text


def test_only_two_decoded_results_are_kept_per_instance(service):
    ids = [_done_record(service)['job_id'] for _ in range(4)]
    for job_id in ids:
        assert service.load_result(job_id)
    assert svc_mod.LOCAL_CACHE_SIZE == 2 and len(service._cache) == 2


# JSON round trip

def _area_result():
    import numpy as np
    import pandas as pd
    from decimal import Decimal
    return {'success': True,
            'report_data': {'section1': {'rows': [{'name': 'Autauga', 'loans': np.int64(120), 'share': np.float64(12.5),
                                                  'median': Decimal('151000.50'), 'gap': np.nan}],
                                         'years': np.array([2023, 2024]), 'mix': pd.Series([1, 2, 3])},
                            'section2': {'years': [2023, 2024], 'by_race': {'Black': np.float64(3.1)}}},
            'metadata': {'years': (2023, 2024), 'generated_at': datetime(2026, 12, 8, 9, 0), 'flags': {'a', }},
            'tables': {}, 'census_data': {'01001': {'demographics': {'total_population': np.int64(55000)}}},
            'historical_census_data': {'01001': {'time_periods': {'acs': {'data_year': 2023}}}}}


def _lender_result():
    import numpy as np
    import pandas as pd
    return {'success': True,
            'report_data': {'lender_background': {'name': 'Test Bank', 'assets': np.int64(10**10)},
                            'peers': pd.DataFrame({'lei': ['A', 'B'], 'volume': [1.5, np.nan]})},
            'metadata': {'lender': {'lei': 'X'}, 'years': [2023, 2024]},
            'all_metros_data': [{'cbsa': '33860', 'loans': np.int64(4), 'pct': np.float64(0.25)}],
            'peer_data': [{'lei': 'A', 'values': np.array([1.0, 2.0])}]}


@pytest.mark.parametrize('make', [_area_result, _lender_result])
def test_realistic_results_round_trip_through_the_store(service, make):
    rec = _create(service)
    final = _run(service, rec, _ok_runner(make()))
    assert final['status'] == js.DONE, final.get('error')
    service._cache.clear()                                   # read it back from the stored chunks
    back = service.load_result(rec['job_id'], final)
    assert back['success'] is True
    json.dumps(back)                                         # plain JSON all the way down
    assert svc_mod.unpack_result(store_chunks(service, rec, final), final['result']) == back
    if make is _area_result:
        row = back['report_data']['section1']['rows'][0]
        assert row['loans'] == 120 and row['median'] == 151000.5 and back['report_data']['section1']['years'] == [2023, 2024]
        assert back['metadata']['years'] == [2023, 2024] and back['metadata']['generated_at'].startswith('2026-12-08')
    else:
        assert back['report_data']['peers'][0] == {'lei': 'A', 'volume': 1.5}
        assert back['peer_data'][0]['values'] == [1.0, 2.0]


def store_chunks(service, rec, final):
    return service.store.get_result_chunks(rec['job_id'], final['result']['token'])


def test_numpy_decimal_series_and_dataframe_values_are_converted(caplog):
    import numpy as np
    import pandas as pd
    from decimal import Decimal
    chunks, meta = svc_mod.pack_result({'a': np.array([1, 2]), 'b': pd.Series([3, 4]), 'c': Decimal('1.5'),
                                        'd': np.int64(7), 'e': pd.Timestamp('2026-12-08')})
    out = svc_mod.unpack_result(chunks, meta)
    assert out['a'] == [1, 2] and out['b'] == [3, 4] and out['c'] == 1.5 and out['d'] == 7
    assert out['e'].startswith('2026-12-08')
    with caplog.at_level('WARNING'):
        chunks, meta = svc_mod.pack_result({'df': pd.DataFrame({'x': [1, 2]})})
    assert svc_mod.unpack_result(chunks, meta)['df'] == [{'x': 1}, {'x': 2}]
    assert 'DataFrame' in caplog.text                       # loud, not a printed table


def test_an_unknown_object_in_a_result_is_logged(caplog):
    with caplog.at_level('WARNING'):
        svc_mod.pack_result({'x': object()})
    assert 'stored as text' in caplog.text


# Firestore value shapes

class _Snap:
    def __init__(self, data):
        self._d = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._d)


class _FakeDoc:
    def __init__(self, db, key):
        self.db, self.key = db, key

    def create(self, data):
        _assert_firestore_ok(data)
        self.db.docs[self.key] = dict(data)

    def get(self, transaction=None):
        return _Snap(self.db.docs.get(self.key))

    def update(self, fields):
        _assert_firestore_ok(fields)
        self.db.docs[self.key].update(fields)


class _FakeFirestore:
    def __init__(self):
        self.docs = {}

    def collection(self, name):
        db = self
        class C:
            def document(self, key):
                return _FakeDoc(db, key)
            def where(self, *a):
                return self
            def stream(self):
                return [_Snap(d) for d in db.docs.values()]
        return C()


def _assert_firestore_ok(value, in_list=False):
    """Firestore rejects an array directly inside an array, and numpy or Decimal values."""
    from decimal import Decimal
    if isinstance(value, dict):
        for k, v in value.items():
            assert isinstance(k, str) and k != ''
            _assert_firestore_ok(v)
    elif isinstance(value, list):
        assert not in_list, 'nested array'
        for v in value:
            _assert_firestore_ok(v, in_list=True)
    else:
        assert not isinstance(value, Decimal) and type(value).__module__ != 'numpy'


def test_the_wizard_payload_is_stored_as_json_text_and_comes_back_whole(service, monkeypatch):
    nested = {'geography': {'counties': ['01001'], 'pairs': [[1, 2], [3]]}, 'years': [2023], 'filters': {'': 1, 'x': [[1]]}}
    rec = service.new_record('u1', 'staff', 'area', nested, owner_email='u1@example.org')
    fs = _FakeFirestore()
    store = js.FirestoreJobStore(fs, 'report_jobs_testing')
    store.create(rec)                                        # the fake refuses nested arrays
    stored = next(iter(fs.docs.values()))
    assert 'request' not in stored and json.loads(stored['request_json']) == nested
    assert store.get(rec['job_id'])['request'] == nested
    assert store.find_by_request('u1', rec['request_hash'])[0]['request'] == nested


def test_cost_values_from_numpy_and_decimal_are_converted_before_writing(service, monkeypatch):
    import numpy as np
    from decimal import Decimal
    rec = service.new_record('u1', 'staff', 'area', AREA_REQUEST)
    fs = _FakeFirestore()
    store = js.FirestoreJobStore(fs, 'report_jobs_testing')
    store.create(rec)
    JobService(store, lambda: T0).record_cost(rec['job_id'], {'bytes_billed': np.int64(5), 'total': Decimal('0.02'),
                                                              'tags': np.array([1, 2])})
    cost = fs.docs[rec['job_id']]['cost']
    assert cost == {'bytes_billed': 5, 'total': 0.02, 'tags': [1, 2]}


# the page: could not start, one check at a time

HARNESS2 = HARNESS.replace("const page = P.create({jobId: 'J',", "let nowMs = 0; log.stuck = [];\nconst page = P.create({jobId: 'J', now: () => nowMs,").replace(
    "ui: {update:", "ui: {stuck: (m) => log.stuck.push(m), update:")


def test_page_says_it_could_not_start_when_queued_for_a_minute_with_no_stream_message():
    out = _node(HARNESS2 + """
      (async () => {
        reply = () => ({ok: true, status: 200, redirected: false, json: async () => ({status: 'queued', percent: 0, step: 'Starting...', done: false})});
        page.start();
        await page._checkStatus(); const early = log.stuck.length;
        nowMs = 61000; await page._checkStatus();
        console.log(JSON.stringify({early, stuck: log.stuck, errors: log.errors, stopped: page.state().stopped}));
      })();""")
    assert out['early'] == 0 and out['stopped'] and out['errors'] == []
    assert out['stuck'] == ['This report could not start. Please reload the page.']


def test_page_does_not_give_up_on_a_queued_job_once_the_stream_has_spoken():
    out = _node(HARNESS2 + """
      (async () => {
        reply = () => ({ok: true, status: 200, redirected: false, json: async () => ({status: 'queued', percent: 0, done: false})});
        page.start(); sources[0].readyState = 1;
        sources[0].onmessage({data: JSON.stringify({status: 'running', percent: 3, step: 's', done: false})});
        nowMs = 120000; await page._checkStatus();
        console.log(JSON.stringify({stuck: log.stuck}));
      })();""")
    assert out['stuck'] == []


def test_a_dropped_stream_and_the_poll_loop_share_one_status_check():
    out = _node(HARNESS2 + """
      (async () => {
        let calls = 0;
        reply = () => { calls++; return {ok: false, status: 503, redirected: false, json: async () => ({})}; };
        page.start();
        const a = page._checkStatus(), b = page._checkStatus();
        await a; await b;
        console.log(JSON.stringify({calls, failures: page.state().failures}));
      })();""")
    assert out == {'calls': 1, 'failures': 1}


def test_request_hash_ignores_the_page_timestamp():
    """The page stamps every request with the click time; a repeat request must
    still match its stored report (load test, 2026-12-08)."""
    from justdata.apps.dataexplorer.job_service import request_hash
    base = {"analysis_type": "lender", "lender": {"lei": "WV0OVGBTLUP1XIUJE722"},
            "geography_scope": "loan_cbsas", "comparison_group": "mortgage", "filters": {"actionTaken": "origination"}}
    a = dict(base, timestamp="2026-12-08T20:01:00.000Z")
    b = dict(base, timestamp="2026-12-08T20:05:30.000Z")
    assert request_hash("lender", a) == request_hash("lender", b)
    assert request_hash("lender", a) != request_hash("lender", dict(b, comparison_group="banks"))
