"""Several trainees download PowerPoints at once (Jay, 2026-12-10: 4 or 5 in a
training session; one worker, 16 threads per instance). Concurrent builds
must give the same decks as builds alone (finished files are then kept in
the shared export store, tested in test_export_store.py)."""

from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip('pptx')

from justdata.shared.reporting import pptx as P
from tests.shared.pptx_checks import open_deck


def _fixtures():
    from tests.apps.bizsight.test_bizsight_pptx import result as biz
    from tests.apps.branchsight.test_branchsight_pptx import result as branch
    from tests.apps.lendsight.test_lendsight_pptx import result as lend
    from justdata.apps.bizsight.pptx_slides import deck_spec as biz_spec
    from justdata.apps.branchsight.pptx_slides import deck_spec as branch_spec
    from justdata.apps.lendsight.pptx_slides import deck_spec as lend_spec
    return [
        (lend_spec, lend()),
        (lend_spec, lend('District of Columbia, District of Columbia')),
        (biz_spec, biz()),
        (biz_spec, biz('Holmes County, Mississippi', state='Mississippi', loans=214, metro=None)),
        (branch_spec, branch(['Montgomery County, Maryland'])),
    ]


def _content(data: bytes):
    """Slide text, chart series values and notes text of a deck."""
    prs, _ = open_deck(data)
    out = []
    for slide in prs.slides:
        texts = [sh.text_frame.text for sh in slide.shapes if sh.has_text_frame]
        charts = [[(s.name, list(s.values)) for s in sh.chart.plots[0].series] for sh in slide.shapes if sh.has_chart]
        out.append((texts, charts, slide.notes_slide.notes_text_frame.text))
    return out


def test_five_concurrent_builds_match_builds_alone():
    jobs = _fixtures()
    alone = [_content(P.build_deck(spec(r)).getvalue()) for spec, r in jobs]
    with ThreadPoolExecutor(max_workers=5) as pool:
        together = list(pool.map(lambda job: _content(P.build_deck(job[0](job[1])).getvalue()), jobs * 2))
    assert together == alone + alone
