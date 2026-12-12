"""Start the Area Report's Census housing fetch early, on a background thread.

The housing fetch (housing_fetch.py, with its bracket pass) waits on the Census API
for about a minute for a 25-county area, while the BigQuery loan queries run for a
similar time. run_area_analysis (core.py) starts the fetch before those queries and
the report builder joins it where the housing tables are built, so the two waits
overlap and the report sees the same data as a fetch made at that point.

A fetch that raises or does not finish in time gives an empty result, the same as a
Census table that does not answer: the housing tables then show their blank or dash
values and the report still finishes. Nothing here raises to the caller.

The thread runs inside a copy of the caller's context (contextvars), so a value the
caller set before starting it, such as the tract scope, is visible in the thread. The
thread does not touch Flask's request context.
"""
import contextvars
import logging
import threading
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# Join limit in seconds. A 25-county area takes about a minute; this is generous so a
# slow Census day still finishes, and only a hung fetch is given up on.
HOUSING_JOIN_TIMEOUT = 900


class HousingPrefetch:
    def __init__(self, geoids: List[str], fetch: Callable[[List[str]], Dict[str, Any]]):
        self.geoids = list(geoids)
        self._fetch = fetch
        self._result: Optional[Dict[str, Any]] = None
        self._error: Optional[BaseException] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> 'HousingPrefetch':
        ctx = contextvars.copy_context()
        self._thread = threading.Thread(
            target=ctx.run, args=(self._work,), name='area-housing-prefetch', daemon=True)
        self._thread.start()
        return self

    def _work(self) -> None:
        try:
            self._result = self._fetch(self.geoids)
        except BaseException as e:  # noqa: BLE001 - nothing may escape the thread
            self._error = e

    def matches(self, geoids: List[str]) -> bool:
        return sorted(geoids or []) == sorted(self.geoids)

    def result(self, timeout: float = HOUSING_JOIN_TIMEOUT) -> Dict[str, Any]:
        """The housing data, or {} if the fetch failed or timed out (logged)."""
        if self._thread is None:
            return {}
        self._thread.join(timeout)
        if self._thread.is_alive():
            logger.error("Housing data fetch did not finish in %s seconds; "
                         "housing tables will be left blank", timeout)
            return {}
        if self._error is not None:
            logger.error("Housing data fetch failed: %r; housing tables will be left blank", self._error)
            return {}
        return self._result or {}


def start_housing_prefetch(geoids: List[str],
                           fetch: Optional[Callable[[List[str]], Dict[str, Any]]] = None) -> Optional[HousingPrefetch]:
    """Start the fetch in the background. Returns None if it cannot be started, and the
    report then fetches the housing data itself, as it did before."""
    try:
        if fetch is None:
            from justdata.apps.dataexplorer.report_builder.housing_fetch import (
                fetch_acs_housing_data_parallel as fetch)
        return HousingPrefetch(geoids, fetch).start()
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not start the housing prefetch: %s", e)
        return None
