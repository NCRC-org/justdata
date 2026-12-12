"""One store for the Sight apps' finished downloads (Jay, 2026-12-10): the
PDF, Excel workbook and PowerPoint of a stored report are built once, saved
in GCS and served again instead of rebuilt, for BizSight, LendSight and
BranchSight alike.

Key: exports/<JUSTDATA_ENV or local>/<app>/<job_id>/r<report revision>-x<EXPORT_REVISION>/<format>.<ext>
so testing, staging and production never share a file, and a change to the
report's figures (REPORT_REVISIONS in shared/utils/analysis_cache.py) or to
the export code (EXPORT_REVISION below) gets a fresh file.

    !!! Raise EXPORT_REVISION whenever the PDF, Excel or PowerPoint builder
    !!! code changes what a file holds (apps/*/pdf_report.py, pdf_charts.py,
    !!! excel_export.py, report_builder*, shared/pdf/, shared/reporting/pptx/,
    !!! apps/*/pptx_slides.py). Files built by the old code are not served
    !!! after the bump. This mirrors how REPORT_REVISIONS is raised for data.

A stored file is served for MAX_AGE_DAYS from its creation; older counts as
missing and is rebuilt. (A bucket lifecycle rule deleting exports/ after 90
days keeps the bucket from growing; that is a bucket setting, not code.)

What is stored: only complete, user-independent files. None of the three
formats holds the user's name, email or role. A PDF or Excel file is never
built while the run's narratives are pending (the routes refuse with 409
first), and store=False is passed for anything built from an unfinished
result. Two first downloads at once may both build; the last write wins with
the same content. Every storage failure is logged and the built file is
still returned.
"""

import os
import re
from io import BytesIO
from typing import Callable, Optional

# Raise on any builder change (see the module docstring).
EXPORT_REVISION = 5
MAX_AGE_DAYS = 90
PREFIX = 'exports'

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
PPTX_MIME = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
FORMATS = {
    'pdf': ('pdf', 'application/pdf'),
    'excel': ('xlsx', XLSX_MIME),
    'powerpoint': ('pptx', PPTX_MIME),
}
_ALIASES = {'xlsx': 'excel', 'pptx': 'powerpoint'}
_SAFE = re.compile(r'^[A-Za-z0-9_-]{1,100}$')


def enabled() -> bool:
    """JUSTDATA_EXPORT_STORE=off turns the store off (the test suite does)."""
    return (os.getenv('JUSTDATA_EXPORT_STORE') or 'on').strip().lower() not in ('off', '0', 'false', 'no')


def environment() -> str:
    return (os.getenv('JUSTDATA_ENV') or 'local').strip() or 'local'


def report_revision(app: str) -> Optional[int]:
    from justdata.shared.utils.analysis_cache import REPORT_REVISIONS
    return REPORT_REVISIONS.get(app)


def blob_path(app: str, job_id: str, fmt: str, report_rev: Optional[int] = None,
              export_rev: Optional[int] = None) -> Optional[str]:
    """The file's key, or None for a job id that is not a plain token (it is
    never stored then)."""
    fmt = _ALIASES.get(fmt, fmt)
    if fmt not in FORMATS or not _SAFE.match(str(job_id or '')) or not _SAFE.match(app):
        return None
    rr = report_revision(app) if report_rev is None else report_rev
    xr = EXPORT_REVISION if export_rev is None else export_rev
    ext = FORMATS[fmt][0]
    return f'{PREFIX}/{environment()}/{app}/{job_id}/r{rr}-x{xr}/{fmt}.{ext}'


def fetch(app: str, job_id: str, fmt: str) -> Optional[bytes]:
    """A stored file that is fresh, or None."""
    path = blob_path(app, job_id, fmt)
    if not path or not enabled():
        return None
    try:
        from justdata.shared.utils import gcs_storage
        return gcs_storage.download_bytes(path, max_age_days=MAX_AGE_DAYS)
    except Exception as exc:
        print(f'[export-store] read failed for {path}: {exc!r}', flush=True)
        return None


def save(app: str, job_id: str, fmt: str, data: bytes) -> bool:
    path = blob_path(app, job_id, fmt)
    if not path or not data or not enabled():
        return False
    try:
        from justdata.shared.utils import gcs_storage
        return bool(gcs_storage.upload_bytes(path, data, FORMATS[_ALIASES.get(fmt, fmt)][1]))
    except Exception as exc:
        print(f'[export-store] save failed for {path}: {exc!r}', flush=True)
        return False


def get_or_build(app: str, job_id: str, fmt: str, build: Callable[[], bytes], store: bool = True) -> bytes:
    """The stored file, or a freshly built one (saved when store is True)."""
    if store:
        hit = fetch(app, job_id, fmt)
        if hit:
            return hit
    data = build()
    if store:
        save(app, job_id, fmt, data)
    return data


def complete(result) -> bool:
    """A result whose narratives are written: its PDF and Excel may be stored."""
    return isinstance(result, dict) and not result.get('narratives_pending') and \
        not result.get('narratives_orphaned')


def send(app: str, job_id: str, fmt: str, build: Callable[[], bytes], download_name: str, store: bool = True):
    """The Flask download response, from the store or built now."""
    from flask import send_file
    fmt = _ALIASES.get(fmt, fmt)
    data = get_or_build(app, job_id, fmt, build, store)
    return send_file(BytesIO(data), as_attachment=True, download_name=download_name, mimetype=FORMATS[fmt][1])
