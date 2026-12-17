"""Tables first, text after: the narrative half (Jay, 2026-12-08).

An app's run_analysis builds its tables, then calls narratives_now_or_later.
With a model available and defer=True it returns at once with the pending
view (the narrative keys code writes on its own, such as Key Findings, and
none of the keys the model writes), plus a Deferred that writes the rest.
The blueprint stores the tables (shared/utils/staged_results.py), then calls
finish_result, which runs the Deferred and returns the complete result.

Without a model, or with defer=False (scripts, tests), the narratives are
written straight away as before.

`inputs` is what the app's narratives are written from, in JSON form
(json_inputs). It is stored with the tables, so another instance can write the
narratives again if this one goes away (staged_results.py); each app's
core.rebuild_narratives(inputs) does that.
"""
import json
import logging
from typing import Any, Callable, Dict, Optional, Tuple

from justdata.shared.utils.perf import perf_stages, timed

logger = logging.getLogger(__name__)

# Key under which run_analysis hands the Deferred to its blueprint. Removed by
# take_deferred before the result is stored.
LATER_KEY = '_narratives_later'


def pending_view(code_insights: Dict[str, Any]) -> Dict[str, Any]:
    """The narrative keys the page shows while the model writes: keys that
    only code writes stay; every key the model may write (those in
    section_sources, also inside table_narratives) and the overview are left
    out, so the page shows its "being written" note there."""
    sources = code_insights.get('section_sources') or {}
    out: Dict[str, Any] = {}
    for key, value in code_insights.items():
        if key in sources or key.startswith('overview'):
            continue
        if key in ('table_narratives', 'table_introductions') and isinstance(value, dict):
            value = {k: v for k, v in value.items() if k not in sources}
        out[key] = value
    out['section_sources'] = {}
    return out


class Deferred:
    """The model's part of a run's narratives, written later. finish() never
    raises: if writing fails it returns code's own text for every section,
    the same text a section shows today when its narrative fails a check."""

    def __init__(self, write: Callable[[], Dict[str, Any]], code_insights: Dict[str, Any], stage: str,
                 inputs: Optional[Dict[str, Any]] = None):
        self.write = write
        self.code_insights = code_insights
        self.stage = stage
        self.inputs = inputs

    def finish(self) -> Dict[str, Any]:
        try:
            with timed(self.stage):
                return self.write()
        except Exception as exc:
            logger.exception("deferred narratives failed")
            print(f"[narrative] deferred narratives failed, code's text kept: {exc!r}", flush=True)
            return self.code_insights


def narratives_now_or_later(build: Callable[[Any], Dict[str, Any]], analyzer: Any, stage: str,
                            defer: bool = False, inputs: Optional[Callable[[], Dict[str, Any]]] = None
                            ) -> Tuple[Dict[str, Any], Optional[Deferred]]:
    """(ai_insights to store now, Deferred or None). build(analyzer) is the
    app's build_narratives; build(None) writes code's text only, with no
    model call. inputs() gives the JSON inputs to store for a restart."""
    if analyzer is None or not defer:
        with timed(stage):
            return build(analyzer), None
    code = build(None)
    return pending_view(code), Deferred(lambda: build(analyzer), code, stage,
                                        inputs() if inputs is not None else None)


def json_inputs(value: Any) -> Any:
    """value as it reads back from BigQuery JSON: frames as lists of row dicts,
    numpy numbers as Python numbers, NaN and infinity as None, keys as text."""
    from justdata.shared.utils.analysis_cache import _json_for_bigquery

    def plain(v):
        if hasattr(v, 'to_dict') and hasattr(v, 'columns'):     # pandas DataFrame
            return [plain(r) for r in v.to_dict('records')]
        if isinstance(v, dict):
            return {str(k): plain(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [plain(x) for x in v]
        return v
    return json.loads(_json_for_bigquery(plain(value)))


def attach_deferred(result: Dict[str, Any], deferred: Optional[Deferred]) -> Dict[str, Any]:
    if deferred is not None:
        result[LATER_KEY] = deferred
    return result


def take_deferred(result: Dict[str, Any]) -> Optional[Deferred]:
    """Remove and return the run's Deferred (None when its narratives are written)."""
    return result.pop(LATER_KEY, None) if isinstance(result, dict) else None


def finish_result(result: Dict[str, Any], deferred: Deferred) -> Dict[str, Any]:
    """A copy of result with the finished narratives and the run's final
    stage timings (the narrative stage included)."""
    full = dict(result)
    full['ai_insights'] = deferred.finish()
    if isinstance(full.get('metadata'), dict):
        full['metadata'] = dict(full['metadata'], perf=perf_stages())
    return full
