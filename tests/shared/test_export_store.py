"""The shared export store (Jay, 2026-12-10): a Sight report's PDF, Excel and
PowerPoint are built once and served again, per environment, job, report
revision and export revision; never while narratives are pending; a storage
failure never fails the download. GCS is faked at the bucket."""

from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest

from justdata.shared.reporting import export_store as X
from justdata.shared.utils import gcs_storage


class FakeBlob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name

    @property
    def time_created(self):
        return self.bucket.created.get(self.name)

    def upload_from_string(self, data, content_type=None):
        if self.bucket.fail_writes:
            raise RuntimeError('write refused')
        self.bucket.files[self.name] = bytes(data)
        self.bucket.created[self.name] = datetime.now(timezone.utc)
        self.bucket.types[self.name] = content_type

    def download_as_bytes(self):
        return self.bucket.files[self.name]


class FakeBucket:
    def __init__(self):
        self.files, self.created, self.types = {}, {}, {}
        self.fail_writes = self.fail_reads = False

    def blob(self, name):
        return FakeBlob(self, name)

    def get_blob(self, name):
        if self.fail_reads:
            raise RuntimeError('read refused')
        return FakeBlob(self, name) if name in self.files else None


@pytest.fixture
def bucket(monkeypatch):
    b = FakeBucket()
    monkeypatch.setenv('JUSTDATA_EXPORT_STORE', 'on')
    monkeypatch.delenv('JUSTDATA_ENV', raising=False)     # the testing deploy changes sign-in
    monkeypatch.setattr(gcs_storage, 'get_bucket', lambda bucket_name=None: b)
    return b


def counter(payload=b'%PDF-built'):
    calls = []

    def build():
        calls.append(1)
        return payload
    build.calls = calls
    return build


# ---- the store ---------------------------------------------------------------

def test_keys_name_environment_app_job_and_both_revisions(monkeypatch):
    from justdata.shared.utils.analysis_cache import REPORT_REVISIONS
    monkeypatch.setenv('JUSTDATA_ENV', 'testing')
    testing = X.blob_path('lendsight', 'job-1', 'pdf')
    assert testing == f"exports/testing/lendsight/job-1/r{REPORT_REVISIONS['lendsight']}-x{X.EXPORT_REVISION}/pdf.pdf"
    monkeypatch.setenv('JUSTDATA_ENV', 'production')
    assert X.blob_path('lendsight', 'job-1', 'pdf') != testing
    monkeypatch.delenv('JUSTDATA_ENV')
    assert X.blob_path('lendsight', 'job-1', 'xlsx').startswith('exports/local/lendsight/job-1/')
    assert X.blob_path('lendsight', 'job-1', 'pptx').endswith('/powerpoint.pptx')
    assert X.blob_path('lendsight', '../other', 'pdf') is None and X.blob_path('lendsight', '', 'pdf') is None


def test_second_request_is_served_without_building(bucket):
    build = counter()
    assert X.get_or_build('bizsight', 'job-1', 'pdf', build) == b'%PDF-built'
    assert X.get_or_build('bizsight', 'job-1', 'pdf', build) == b'%PDF-built'
    assert len(build.calls) == 1
    (name,) = bucket.files
    assert bucket.types[name] == 'application/pdf'


def test_another_job_or_revision_builds_anew(bucket, monkeypatch):
    build = counter()
    X.get_or_build('bizsight', 'job-1', 'pdf', build)
    X.get_or_build('bizsight', 'job-2', 'pdf', build)
    assert len(build.calls) == 2
    from justdata.shared.utils import analysis_cache
    monkeypatch.setitem(analysis_cache.REPORT_REVISIONS, 'bizsight', 999)
    X.get_or_build('bizsight', 'job-1', 'pdf', build)
    assert len(build.calls) == 3
    monkeypatch.setattr(X, 'EXPORT_REVISION', X.EXPORT_REVISION + 1)
    X.get_or_build('bizsight', 'job-1', 'pdf', build)
    assert len(build.calls) == 4


def test_a_file_older_than_90_days_is_rebuilt(bucket):
    build = counter()
    X.get_or_build('branchsight', 'job-1', 'excel', build)
    (name,) = bucket.files
    bucket.created[name] = datetime.now(timezone.utc) - timedelta(days=X.MAX_AGE_DAYS + 1)
    X.get_or_build('branchsight', 'job-1', 'excel', build)
    assert len(build.calls) == 2


def test_storage_failures_still_return_the_built_file(bucket):
    bucket.fail_writes = bucket.fail_reads = True
    build = counter()
    assert X.get_or_build('lendsight', 'job-1', 'pdf', build) == b'%PDF-built'
    assert X.get_or_build('lendsight', 'job-1', 'pdf', build) == b'%PDF-built'
    assert len(build.calls) == 2 and not bucket.files


def test_store_false_neither_reads_nor_writes(bucket):
    build = counter()
    X.get_or_build('lendsight', 'job-1', 'pdf', build, store=False)
    X.get_or_build('lendsight', 'job-1', 'pdf', build, store=False)
    assert len(build.calls) == 2 and not bucket.files


def test_pending_or_orphaned_narratives_are_not_complete():
    assert X.complete({'report_data': {}})
    assert not X.complete({'narratives_pending': True})
    assert not X.complete({'narratives_orphaned': True})


# ---- every app, every format ---------------------------------------------------

def _login(client):
    with client.session_transaction() as s:
        s['user_type'] = 'staff'
        s['firebase_user'] = {'uid': 't', 'email': 't@example.org', 'email_verified': True}


def _app_client(monkeypatch, app, stored):
    from justdata.main.app import create_app
    import importlib
    bp = importlib.import_module(f'justdata.apps.{app}.blueprint')
    monkeypatch.setattr(bp, 'get_analysis_result_by_job_id', lambda job_id: stored)
    flask_app = create_app()
    flask_app.config['TESTING'] = True
    c = flask_app.test_client()
    _login(c)
    return c


def _wire(monkeypatch, app):
    """Count the real builders' calls; return (stored result, counts)."""
    import importlib
    counts = {'pdf': 0, 'excel': 0, 'powerpoint': 0}
    from justdata.shared.reporting import pptx as P

    real_build = P.build_deck

    def deck(spec):
        counts['powerpoint'] += 1
        return real_build(spec)
    monkeypatch.setattr(P, 'build_deck', deck)

    def pdf(*a, **k):
        counts['pdf'] += 1
        return BytesIO(b'%PDF-1.4 test')

    def xlsx(result_or_data, path, metadata=None):
        counts['excel'] += 1
        open(path, 'wb').write(b'PK\x03\x04xlsx')

    if app == 'lendsight':
        from tests.apps.lendsight.test_lendsight_pptx import result
        stored = result()
        monkeypatch.setattr(importlib.import_module('justdata.apps.lendsight.pdf_report'), 'generate_lendsight_pdf', pdf)
        monkeypatch.setattr(importlib.import_module('justdata.apps.lendsight.report_builder'),
                            'save_mortgage_excel_report', xlsx)
    elif app == 'bizsight':
        from tests.apps.bizsight.test_bizsight_pptx import result
        stored = result()
        monkeypatch.setattr(importlib.import_module('justdata.apps.bizsight.pdf_report'), 'generate_bizsight_pdf', pdf)
        monkeypatch.setattr(importlib.import_module('justdata.apps.bizsight.excel_export'),
                            'save_bizsight_excel_report', xlsx)
    else:
        from tests.apps.branchsight.test_branchsight_pptx import result
        stored = result(['Montgomery County, Maryland'])
        bp = importlib.import_module('justdata.apps.branchsight.blueprint')
        monkeypatch.setattr(importlib.import_module('justdata.apps.branchsight.pdf_report'),
                            'generate_branchsight_pdf', pdf)

        def workbook(report_data, metadata):
            counts['excel'] += 1
            return b'PK\x03\x04xlsx'
        monkeypatch.setattr(bp, '_workbook_bytes', workbook)
    return stored, counts


MIMES = {'pdf': 'application/pdf', 'excel': X.XLSX_MIME, 'powerpoint': X.PPTX_MIME}


@pytest.mark.parametrize('app', ['lendsight', 'bizsight', 'branchsight'])
@pytest.mark.parametrize('fmt', ['pdf', 'excel', 'powerpoint'])
def test_each_app_and_format_builds_once_then_serves_the_stored_file(bucket, monkeypatch, app, fmt):
    stored, counts = _wire(monkeypatch, app)
    client = _app_client(monkeypatch, app, stored)
    first = client.get(f'/{app}/download?format={fmt}&job_id=job-{app}')
    second = client.get(f'/{app}/download?format={fmt}&job_id=job-{app}')
    assert first.status_code == 200 and second.status_code == 200, first.data[:200]
    assert first.mimetype == MIMES[fmt] and second.mimetype == MIMES[fmt]
    assert first.data == second.data
    assert counts[fmt] == 1
    assert any(f'/{app}/job-{app}/' in name and name.endswith(f'/{fmt}.{X.FORMATS[fmt][0]}') for name in bucket.files)


@pytest.mark.parametrize('app', ['lendsight', 'bizsight', 'branchsight'])
def test_nothing_is_stored_while_narratives_are_pending(bucket, monkeypatch, app):
    stored, counts = _wire(monkeypatch, app)
    stored = dict(stored, narratives_pending=True)
    client = _app_client(monkeypatch, app, stored)
    for fmt in ('pdf', 'excel'):
        assert client.get(f'/{app}/download?format={fmt}&job_id=job-p').status_code == 409
    assert counts['pdf'] == counts['excel'] == 0
    assert not [n for n in bucket.files if n.endswith(('pdf.pdf', 'excel.xlsx'))]


@pytest.mark.parametrize('app', ['lendsight', 'bizsight', 'branchsight'])
def test_orphaned_narratives_build_but_do_not_store(bucket, monkeypatch, app):
    stored, counts = _wire(monkeypatch, app)
    stored = dict(stored, narratives_orphaned=True)
    client = _app_client(monkeypatch, app, stored)
    for _ in range(2):
        assert client.get(f'/{app}/download?format=pdf&job_id=job-o').status_code == 200
    assert counts['pdf'] == 2 and not [n for n in bucket.files if n.endswith('pdf.pdf')]


def test_a_failed_save_still_downloads(bucket, monkeypatch):
    bucket.fail_writes = True
    stored, counts = _wire(monkeypatch, 'lendsight')
    client = _app_client(monkeypatch, 'lendsight', stored)
    resp = client.get('/lendsight/download?format=pdf&job_id=job-f')
    assert resp.status_code == 200 and resp.data == b'%PDF-1.4 test'
