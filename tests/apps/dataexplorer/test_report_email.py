"""Email when a DataExplorer report is done: opt-in, one email, and the follow-up that
restarts a lost run. No mail, Cloud Tasks, Firestore or BigQuery is touched."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask import Flask

from justdata.apps.dataexplorer import blueprint as bp
from justdata.apps.dataexplorer import job_service as svc_mod
from justdata.apps.dataexplorer import job_store as js
from justdata.apps.dataexplorer import report_email as mail
from justdata.apps.dataexplorer.job_service import JobService
from justdata.main.support import notify

ROOT = Path(__file__).resolve().parents[3]
JS_FILE = ROOT / 'justdata/apps/dataexplorer/static/js/de_job_email.js'
BASE = 'https://site.example/'
LENDER = {'lender': {'name': 'NAVY FEDERAL CREDIT UNION', 'lei': 'X'}, 'geography_scope': 'all_cbsas',
          'comparison_group': 'peers', 'filters': {}}


class Clock:
    t = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += timedelta(seconds=seconds)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def svc(clock):
    store = js.InMemoryJobStore()
    js.set_job_store(store)
    service = svc_mod._service = JobService(store, clock)
    yield service
    js.set_job_store(None)
    svc_mod._service = None


@pytest.fixture
def sent(monkeypatch):
    """Mail that went out. Set sent.ok = False to make Graph refuse."""
    class Sent(list):
        ok = True
    box = Sent()

    def send(to, subject, body, content_type='HTML', source=''):
        if box.ok:
            box.append({'to': to, 'subject': subject, 'body': body, 'type': content_type})
        return box.ok
    monkeypatch.setattr(notify, 'send_message', send)
    monkeypatch.setattr(notify, 'configured', lambda: None)
    return box


def _job(svc, **fields):
    rec = svc.new_record('u1', 'staff', 'lender', LENDER, owner_email='u1@example.org')
    rec.update(fields)
    svc.store.create(rec)
    return rec['job_id'], rec


def _run(svc, rec, result):
    svc.run_job(rec['job_id'], lambda *a: dict(result), rec['request'], rec['run_token'])


# ---- one email, with the right words -----------------------------------------

def test_finished_report_sends_one_email_to_the_owner(svc, sent):
    job, rec = _job(svc)
    mail.request_email(svc, job, True, BASE)
    _run(svc, rec, {'success': True, 'report_data': {}})
    assert mail.deliver(svc, job) and mail.deliver(svc, job)
    assert len(sent) == 1
    m = sent[0]
    assert m['to'] == ['u1@example.org'] and m['type'] == 'Text'
    assert m['subject'] == 'Your JustData report is ready'
    assert f'https://site.example/dataexplorer/report/{job}' in m['body']
    assert 'Navy Federal' in m['body'] and 'nationwide' in m['body'] and 'available until' in m['body']
    after = svc.store.get(job)
    assert after['notified'] is True and after['notify_pending'] is False


def test_no_email_unless_asked_or_after_cancelling(svc, sent):
    job, rec = _job(svc)
    mail.request_email(svc, job, True, BASE)
    mail.request_email(svc, job, False, BASE)
    _run(svc, rec, {'success': True})
    assert mail.deliver(svc, job) and not sent


def test_failed_and_no_data_reports_say_so(svc, sent):
    for result, subject in (({'success': False, 'error': 'secret table name'}, 'could not be completed'),
                            ({'success': False, 'error': 'No loans found for this lender'}, 'found no data')):
        job, rec = _job(svc)
        mail.request_email(svc, job, True, BASE)
        _run(svc, rec, result)
        assert mail.deliver(svc, job)
        assert subject in sent[-1]['subject'] and 'secret' not in sent[-1]['body']
        assert '/report/' not in sent[-1]['body']


def test_running_report_sends_nothing(svc, sent):
    job, _ = _job(svc, status=js.RUNNING)
    mail.request_email(svc, job, True, BASE)
    assert mail.deliver(svc, job) is False and not sent


def test_refused_mail_is_retried_three_times_and_not_in_parallel(svc, sent, clock):
    job, rec = _job(svc)
    mail.request_email(svc, job, True, BASE)
    _run(svc, rec, {'success': True})
    sent.ok = False
    assert mail.deliver(svc, job) is False
    assert mail.deliver(svc, job) is False
    assert svc.store.get(job)['notify_attempts'] == 1            # the second call met the first one's lock
    for _ in range(2):
        clock.advance(mail.SEND_LOCK_SECONDS + 1)
        assert mail.deliver(svc, job) is False
    clock.advance(mail.SEND_LOCK_SECONDS + 1)
    assert mail.deliver(svc, job) is True                        # given up
    assert svc.store.get(job)['notify_pending'] is False and not svc.store.get(job)['notified']


def test_a_finished_report_refuses_the_request(svc, sent):
    job, _ = _job(svc, status=js.DONE)
    assert not mail.request_email(svc, job, True, BASE).get('notify_pending')


# ---- the worker and the stream -----------------------------------------------

def test_the_worker_sends_the_email_when_the_run_ends(svc, sent, monkeypatch):
    job, _ = _job(svc)
    mail.request_email(svc, job, True, BASE)
    monkeypatch.setattr(bp, '_runner_for', lambda kind: lambda *a: {'success': True})
    monkeypatch.setattr('justdata.apps.dataexplorer.usage.log_report_now', lambda *a, **k: None)
    claimed, _outcome = svc.claim(job)
    bp._start_worker(claimed).join(10)
    assert svc.store.get(job)['status'] == js.DONE and len(sent) == 1


def test_a_run_out_of_attempts_sends_the_failure_email(svc, sent, clock):
    job, _ = _job(svc, status=js.RUNNING, attempts=svc_mod.MAX_ATTEMPTS)
    mail.request_email(svc, job, True, BASE)
    clock.advance(svc_mod.STALE_AFTER + 1)
    assert bp._claim_and_start(svc, svc.store.get(job))['status'] == js.FAILED
    assert len(sent) == 1 and 'could not be completed' in sent[0]['subject']


# ---- the follow-up task ------------------------------------------------------

def _app():
    app = Flask(__name__)
    app.secret_key = 'test-key'
    app.add_url_rule('/follow', view_func=bp.follow_report, methods=['POST'])
    return app


def _follow(job, key='test-key'):
    return _app().test_client().post('/follow', headers={mail.TOKEN_HEADER: mail.sign(key, job)})


def test_follow_up_refuses_a_missing_or_forged_header(svc, sent, monkeypatch):
    monkeypatch.setattr(bp, '_start_worker', lambda rec: pytest.fail('must not start'))
    job, _ = _job(svc)
    mail.request_email(svc, job, True, BASE)
    assert _app().test_client().post('/follow').status_code == 401
    assert _follow(job, key='other-key').status_code == 401


def test_follow_up_leaves_a_healthy_run_alone_and_asks_to_be_called_again(svc, sent, monkeypatch):
    monkeypatch.setattr(bp, '_start_worker', lambda rec: pytest.fail('must not start'))
    job, _ = _job(svc, status=js.RUNNING)
    mail.request_email(svc, job, True, BASE)
    assert _follow(job).status_code == 409 and not sent


def test_follow_up_restarts_a_lost_run_waits_for_it_and_emails(svc, sent, clock, monkeypatch):
    monkeypatch.setattr(bp, '_runner_for', lambda kind: lambda *a: {'success': True})
    monkeypatch.setattr('justdata.apps.dataexplorer.usage.log_report_now', lambda *a, **k: None)
    job, _ = _job(svc, status=js.RUNNING)
    mail.request_email(svc, job, True, BASE)
    clock.advance(svc_mod.STALE_AFTER + 1)
    assert _follow(job).status_code == 200
    assert svc.store.get(job)['attempts'] == 2 and len(sent) == 1


def test_follow_up_never_starts_a_report_nobody_asked_to_be_emailed(svc, sent, monkeypatch):
    monkeypatch.setattr(bp, '_start_worker', lambda rec: pytest.fail('must not start'))
    job, _ = _job(svc)
    assert _follow(job).status_code == 200
    assert _follow('gone').status_code == 200


def test_the_task_is_for_this_site_and_carries_a_signed_header(monkeypatch, clock):
    posted = []

    class Ok:
        status_code = 200
    monkeypatch.setattr(mail, '_post_task', lambda url, body: posted.append((url, body)) or Ok())
    monkeypatch.delenv('REPORT_TASK_QUEUE', raising=False)
    assert mail.schedule_follow_up('k', 'J', BASE, clock()) is False and not posted
    monkeypatch.setenv('REPORT_TASK_QUEUE', 'q')
    assert mail.schedule_follow_up('k', 'J', BASE, clock()) is True
    task = posted[0][1]['task']
    assert posted[0][0].endswith('/queues/q/tasks') and task['scheduleTime'] == '2026-12-16T12:02:00Z'
    assert task['httpRequest']['url'] == 'https://site.example/dataexplorer/internal/follow-report'
    assert mail.verified_job_id('k', task['httpRequest']['headers'][mail.TOKEN_HEADER]) == 'J'
    monkeypatch.setattr(mail, '_post_task', lambda *a: (_ for _ in ()).throw(RuntimeError('down')))
    assert mail.schedule_follow_up('k', 'J', BASE, clock()) is False


def test_the_main_app_lets_the_task_through_and_nothing_wider():
    from justdata.main.app import EXEMPT_PATHS
    assert [p for p in EXEMPT_PATHS if p.startswith('/dataexplorer')] == [mail.FOLLOW_PATH]
    rules = (ROOT / 'justdata/apps/dataexplorer/blueprint.py').read_text(encoding='utf-8')
    assert "route('/internal/follow-report', methods=['POST'])" in rules


# ---- the button --------------------------------------------------------------

def _ask(monkeypatch, job, body, uid='u1', admin=False):
    monkeypatch.setattr(bp, '_viewer', lambda: (uid, admin))
    app = Flask(__name__)
    app.secret_key = 'k'
    with app.test_request_context('/', method='POST', json=body, base_url=BASE):
        out = bp.api_job_email.__wrapped__.__wrapped__(job)
    resp, code = out if isinstance(out, tuple) else (out, 200)
    return code, resp.get_json()


def test_only_the_owner_can_ask_and_the_page_cannot_name_an_address(svc, sent, monkeypatch):
    tasks = []
    monkeypatch.setattr(mail, 'schedule_follow_up', lambda *a: tasks.append(a))
    job, _ = _job(svc)
    assert _ask(monkeypatch, job, {'on': True}, uid='u2')[0] == 404
    assert _ask(monkeypatch, job, {'on': True}, uid='boss', admin=True)[0] == 403
    assert _ask(monkeypatch, job, {'on': 'yes'})[0] == 400
    assert not svc.store.get(job).get('notify_pending') and not tasks
    code, body = _ask(monkeypatch, job, {'on': True, 'email': 'other@example.org'})
    assert code == 200 and body == {'success': True, 'finished': False, 'on': True} and len(tasks) == 1
    rec = svc.store.get(job)
    assert rec['owner_email'] == 'u1@example.org' and rec['notify_base_url'] == 'https://site.example'
    assert _ask(monkeypatch, job, {'on': False})[1]['on'] is False and len(tasks) == 1


def test_asking_after_the_report_finished_says_so(svc, sent, monkeypatch):
    job, _ = _job(svc, status=js.DONE)
    assert _ask(monkeypatch, job, {'on': True})[1] == {'success': True, 'finished': True, 'on': False}


def test_button_shows_only_to_the_owner_where_mail_is_set_up(svc, sent, monkeypatch):
    shown = []
    monkeypatch.setattr(bp, 'render_template', lambda name, **kw: shown.append(kw['email_offer']))
    _id, rec = _job(svc)
    for uid in ('u1', 'boss'):
        monkeypatch.setattr(bp, '_viewer', lambda uid=uid: (uid, uid == 'boss'))
        bp._progress_page(rec)
    monkeypatch.setattr(bp, '_viewer', lambda: ('u1', False))
    monkeypatch.setattr(notify, 'configured', lambda: 'missing')
    bp._progress_page(rec)
    assert shown == [{'email': 'u1@example.org', 'on': False}, None, None]


def test_the_page_renders_with_and_without_the_button():
    from jinja2 import Environment, FileSystemLoader
    env = Environment(loader=FileSystemLoader(str(ROOT / 'justdata/apps/dataexplorer/templates')), autoescape=True)
    from flask.json.provider import DefaultJSONProvider
    from markupsafe import Markup
    env.filters['tojson'] = lambda v: Markup(DefaultJSONProvider(Flask('x')).dumps(v))
    page = env.get_template('area_report_progress.html')
    ctx = {'job_id': 'J', 'url_for': lambda *a, **k: '/x'}
    with_it = page.render(email_offer={'email': 'u1@example.org', 'on': True}, **ctx)
    assert 'id="emailButton"' in with_it and '"u1@example.org"' in with_it and re.search(r'on: true', with_it)
    assert 'id="emailButton"' not in page.render(email_offer=None, **ctx)


def test_button_script_turns_on_off_and_reports_a_failure():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    script = """
    const E = require(%r); const log = []; const sent = []; let reply;
    const t = E.create({jobId: 'J', email: 'a@b.org', on: false,
      fetch: async (u, o) => { sent.push([u, o.body]); return reply(JSON.parse(o.body)); },
      ui: {button: x => log.push(x), note: x => log.push(x)}});
    const ok = b => ({ok: true, json: async () => ({on: b.on})});
    (async () => {
      reply = ok; await t.toggle(); await t.toggle();
      reply = () => ({ok: false}); await t.toggle();
      console.log(JSON.stringify({log, sent}));
    })();""" % str(JS_FILE).replace('\\', '/')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out['sent'][0] == ['/dataexplorer/api/job/J/email', '{"on":true}'] and out['sent'][1][1] == '{"on":false}'
    assert 'a@b.org' in out['log'][3] and out['log'][4] == "Email me when it's ready" and 'could not' in out['log'][-1]
