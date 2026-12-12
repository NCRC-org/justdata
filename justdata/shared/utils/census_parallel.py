"""Run per-county Census work on a bounded thread pool.

The Census helpers fetch one county at a time and each county needs several
requests, so a 29-county metro spent minutes waiting on the network one request
after another. map_in_order runs the same per-county function on a few threads
and hands the results back in the order of the input, so callers build the same
dictionaries in the same order as the old serial loops.

Used by get_census_data_for_geoids, get_adult_population_demographics_for_geoids
(DataExplorer, BizSight, BranchSight) and the Area Report housing fetch.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Sequence, TypeVar

from justdata.shared.utils.query_context import in_current_context

T = TypeVar('T')
R = TypeVar('R')

# Census API requests at once. The API throttles by key and address, and a
# handful of parallel requests per report stays far below its limits.
CENSUS_MAX_WORKERS = 8

# Smallest gap between two task starts across all threads, in seconds. It spreads
# the first burst of requests instead of firing eight at the same instant.
CENSUS_MIN_START_GAP = 0.05


class _StartGate:
    """Shared rate limit: lets one task start per min_gap seconds."""

    def __init__(self, min_gap: float):
        self._min_gap = min_gap
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self._min_gap
        delay = start - now
        if delay > 0:
            time.sleep(delay)


def map_in_order(func: Callable[[T], R], items: Sequence[T],
                 max_workers: int = CENSUS_MAX_WORKERS,
                 min_start_gap: float = CENSUS_MIN_START_GAP) -> List[R]:
    """[func(item) for item in items], run on up to max_workers threads.

    Results come back in the order of items. An exception in func is raised
    here for the first failing item, as the serial loop would have raised it.
    With one item or one worker it runs inline on the calling thread."""
    items = list(items)
    if len(items) <= 1 or max_workers <= 1:
        return [func(item) for item in items]
    gate = _StartGate(min_start_gap)

    def run(item):
        gate.wait()
        return func(item)

    run = in_current_context(run)

    with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as pool:
        return list(pool.map(run, items))
