"""Narrative sections written side by side (narrative/runner.py, weave.weave)."""

import threading
import time

import pytest

from justdata.shared.analysis.narrative import weave as W
from justdata.shared.analysis.narrative.runner import FAILED, OK, SKIPPED, Task, run_parallel


def _sleeper(value, seconds=0.0, log=None):
    def run(inputs):
        if log is not None:
            log.append(("start", value, dict(inputs)))
        time.sleep(seconds)
        if log is not None:
            log.append(("end", value))
        return value
    return run


def test_independent_sections_run_at_the_same_time():
    tasks = [Task(str(i), _sleeper(i, 0.3)) for i in range(4)]
    t0 = time.monotonic()
    out = run_parallel(tasks, workers=4)
    assert time.monotonic() - t0 < 0.9          # four 0.3 s sections, not 1.2 s one after another
    assert [o.status for o in out.values()] == [OK] * 4
    assert [o.value for o in out.values()] == [0, 1, 2, 3]


def test_a_section_that_reads_others_runs_after_them_and_gets_their_text():
    log = []
    tasks = [Task("overview", lambda inputs: ("overview from", inputs), after=("a", "b")),
             Task("a", _sleeper("text a", 0.2, log)),
             Task("b", _sleeper("text b", 0.05, log))]
    out = run_parallel(tasks, workers=3)
    assert out["overview"].status == OK
    assert out["overview"].value == ("overview from", {"a": "text a", "b": "text b"})
    assert list(out) == ["overview", "a", "b"]  # outcomes in the order given


def test_dependent_section_never_starts_before_its_inputs_end():
    order = []
    lock = threading.Lock()

    def mark(name, seconds):
        def run(_inputs):
            with lock:
                order.append(f"start {name}")
            time.sleep(seconds)
            with lock:
                order.append(f"end {name}")
            return name
        return run
    run_parallel([Task("a", mark("a", 0.15)), Task("b", mark("b", 0.05)),
                  Task("c", mark("c", 0.0), after=("a", "b"))], workers=4)
    assert order.index("start c") > order.index("end a")
    assert order.index("start c") > order.index("end b")


def test_a_failed_section_does_not_fail_the_others():
    def boom(_inputs):
        raise RuntimeError("model overloaded")
    out = run_parallel([Task("bad", boom), Task("good", _sleeper("fine")),
                        Task("after_bad", lambda inputs: inputs, after=("bad",))])
    assert out["bad"].status == FAILED and "model overloaded" in out["bad"].error
    assert out["good"].status == OK and out["good"].value == "fine"
    # A section reading a failed one still runs, with None for it.
    assert out["after_bad"].status == OK and out["after_bad"].value == {"bad": None}


def test_a_cycle_is_skipped_not_hung():
    out = run_parallel([Task("a", lambda i: 1, after=("b",)), Task("b", lambda i: 2, after=("a",)),
                        Task("c", lambda i: 3)])
    assert out["c"].status == OK
    assert out["a"].status == SKIPPED and out["b"].status == SKIPPED


def test_unknown_inputs_and_duplicate_keys_are_refused():
    with pytest.raises(ValueError):
        run_parallel([Task("a", lambda i: 1, after=("missing",))])
    with pytest.raises(ValueError):
        run_parallel([Task("a", lambda i: 1), Task("a", lambda i: 2)])


def test_stage_timings_from_sections_reach_the_run():
    """Each section runs in a copy of the caller's context, so the AI call
    records (perf.record_stage) land in the run's stage list."""
    from justdata.shared.utils.perf import perf_stages, record_stage, start_perf
    start_perf("lendsight")
    run_parallel([Task(k, (lambda k: lambda i: record_stage({"stage": f"ai:{k}", "ms": 1}))(k)) for k in "abc"])
    assert sorted(s["stage"] for s in perf_stages()) == ["ai:a", "ai:b", "ai:c"]


# ---- weave() on top of the runner -------------------------------------------------

def _sections(n):
    return [W.WeaveSection(f"s{i}", f"Section {i}", "about", [], {"year": "2024"}, {}, facts={"f1": "x"})
            for i in range(n)]


def test_weave_writes_sections_side_by_side(monkeypatch):
    running, peak, lock = [0], [0], threading.Lock()

    def one(section, ask, retries, ask_last, verify):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.2)
        with lock:
            running[0] -= 1
        return f"text {section.key}", [], 1
    monkeypatch.setattr(W, "weave_one", one)
    t0 = time.monotonic()
    out = W.weave(_sections(6), lambda p, e: "", app="test")
    assert out == {f"s{i}": f"text s{i}" for i in range(6)}
    assert peak[0] == 6 and time.monotonic() - t0 < 0.8


def test_a_slow_section_still_gets_its_text(monkeypatch):
    """No time limit (Jay, 2026-12-08): a section that takes far longer than
    the others is waited for, and the run returns every section's text."""
    def one(section, ask, retries, ask_last, verify):
        time.sleep(1.5 if section.key == "s1" else 0.01)
        return f"text {section.key}", [], 1
    monkeypatch.setattr(W, "weave_one", one)
    out = W.weave(_sections(3), lambda p, e: "", app="test")
    assert out == {"s0": "text s0", "s1": "text s1", "s2": "text s2"}


def test_weave_has_no_deadline_or_call_limits():
    import inspect
    for name in ("DEADLINE_S", "CALL_TIMEOUT_S", "CALL_RETRIES"):
        assert not hasattr(W, name), name
    assert "stop_at" not in inspect.signature(W.weave_one).parameters
    assert "deadline_s" not in inspect.signature(W.weave).parameters
    assert "deadline_s" not in inspect.signature(run_parallel).parameters


def test_a_section_gets_every_attempt(monkeypatch):
    """Each section is still tried len(WEAVE_EFFORTS) times before code's own
    sentences are used (the rule before this change)."""
    calls = []

    def ask(prompt, effort):
        calls.append(effort)
        return "not a valid narrative"
    text, problems, attempts = W.weave_one(_sections(1)[0], ask)
    assert text == "" and problems
    assert attempts == len(W.WEAVE_EFFORTS) == 6 and tuple(calls) == W.WEAVE_EFFORTS


def test_calls_over_the_instance_cap_wait_their_turn(monkeypatch):
    """The instance-wide cap queues calls: with 2 slots and 6 sections every
    section is written, never more than 2 calls at once, none fails."""
    monkeypatch.setattr(W, "_CALL_SLOTS", threading.BoundedSemaphore(2))
    running, peak, lock = [0], [0], threading.Lock()

    def ask(prompt, effort):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.1)
        with lock:
            running[0] -= 1
        return "draft"
    monkeypatch.setattr(W, "check", lambda raw, section: [])
    monkeypatch.setattr(W, "fill", lambda raw, section: f"text {section.key}")
    out = W.weave(_sections(6), ask, app="test")
    assert out == {f"s{i}": f"text s{i}" for i in range(6)}
    assert peak[0] == 2


def test_analyzers_keep_the_client_defaults():
    """The weave calls pass no timeout or retry override: the client defaults
    the narratives used before."""
    import inspect
    from justdata.apps.bizsight.ai_analysis import BizSightAnalyzer
    from justdata.apps.branchsight.analysis import BranchSightAnalyzer
    from justdata.apps.lendsight.analysis import LendSightAnalyzer
    from justdata.shared.analysis.ai_provider import AIAnalyzer
    for cls in (LendSightAnalyzer, BizSightAnalyzer, BranchSightAnalyzer):
        assert "timeout" not in inspect.getsource(cls.weave), cls.__name__
    assert "timeout" not in inspect.signature(AIAnalyzer._call_ai).parameters
