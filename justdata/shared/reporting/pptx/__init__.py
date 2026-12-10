"""The PowerPoint export shared by BizSight, LendSight and BranchSight (Jay,
2026-12-10): one builder for every app. An app's pptx_slides.py only picks
its slides and maps its stored result into the shared specs
(shared_slides.py); everything drawn (charts, colors, type, layout, the
mark, notes) is decided here. The /download routes call pptx_download.

    !!! Raise EXPORT_REVISION in shared/reporting/export_store.py whenever
    !!! this package or an app's pptx_slides.py changes what a deck holds:
    !!! finished decks are stored and served again until it changes.

Builds share no mutable state (a fresh Presentation per call, the logo read
once as bytes), so concurrent downloads cannot meet.
"""

from io import BytesIO
from typing import Any, Callable, Dict

from justdata.shared.reporting.pptx.spec import DeckSpec


def build_deck(spec: DeckSpec) -> BytesIO:
    """The deck as .pptx bytes."""
    from justdata.shared.reporting.pptx.deck import build
    return build(spec)


def pptx_download(app: str, job_id: str, result: Dict[str, Any], deck_spec: Callable[[Dict[str, Any]], DeckSpec],
                  download_name: str):
    """The Flask response for a /download?format=powerpoint request: the
    app's deck_spec applied to the stored result, built by the one shared
    builder, or the deck already stored for this job (export_store). The deck
    holds no narrative text, so it is stored even while narratives are
    pending."""
    from justdata.shared.reporting import export_store
    return export_store.send(app, job_id, 'powerpoint', lambda: build_deck(deck_spec(result)).getvalue(),
                             download_name)
