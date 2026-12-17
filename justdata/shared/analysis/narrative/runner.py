"""Run a report's narrative sections side by side (2026-12-08).

Each section's narrative is one task. Tasks with no inputs start at once, up
to `workers` at a time; a task that names other tasks in `after` starts only
when all of them have finished, and receives their values. There is no time
limit: every task runs until it returns (Jay, 2026-12-08: the text always
builds). A task that raises is reported as "failed" and the others go on, so
one section's error never costs the others their text.

Each task runs in a copy of the caller's context, so the run's stage timings
(perf.record_stage) and job labels (query_context) reach the run that asked.
"""
import contextvars
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Sequence

OK, FAILED, SKIPPED = "ok", "failed", "skipped"


@dataclass
class Task:
    """One narrative to write. run(inputs) gets {key of each task in after:
    its value, or None when that task failed}."""
    key: str
    run: Callable[[Dict[str, Any]], Any]
    after: Sequence[str] = ()


@dataclass
class Outcome:
    key: str
    status: str
    value: Any = None
    error: str = ""
    ms: int = 0


def run_parallel(tasks: Sequence[Task], workers: int = 6,
                 clock: Callable[[], float] = time.monotonic) -> Dict[str, Outcome]:
    """{task key: Outcome} for every task, in the order given."""
    tasks = list(tasks)
    keys = [t.key for t in tasks]
    if len(set(keys)) != len(keys):
        raise ValueError("task keys must be unique")
    unknown = sorted({a for t in tasks for a in t.after if a not in keys})
    if unknown:
        raise ValueError(f"unknown task inputs: {unknown}")
    if not tasks:
        return {}
    outcomes: Dict[str, Outcome] = {}
    waiting: List[Task] = list(tasks)
    running: Dict[Any, tuple] = {}
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(tasks))), thread_name_prefix="narrative") as pool:
        while waiting or running:
            for t in [t for t in waiting if all(a in outcomes for a in t.after)]:
                waiting.remove(t)
                inputs = {a: outcomes[a].value if outcomes[a].status == OK else None for a in t.after}
                ctx = contextvars.copy_context()
                running[pool.submit(ctx.run, t.run, inputs)] = (t, clock())
            if not running:
                # Whatever is left waits on a task that can never finish (a cycle).
                for t in waiting:
                    outcomes[t.key] = Outcome(t.key, SKIPPED, error="its inputs never finished")
                break
            done, _ = wait(list(running), return_when=FIRST_COMPLETED)
            for fut in done:
                t, started = running.pop(fut)
                ms = round((clock() - started) * 1000)
                try:
                    outcomes[t.key] = Outcome(t.key, OK, fut.result(), ms=ms)
                except Exception as exc:  # one section failing never fails the report
                    outcomes[t.key] = Outcome(t.key, FAILED, error=repr(exc), ms=ms)
    return {k: outcomes[k] for k in keys}
