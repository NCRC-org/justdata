"""LendSight's one model call chooses and orders code-written claims
(2026-12-06). Its token ceiling leaves room for every section's selection;
replies cut off at max_tokens failed before (Hillsborough on testing,
2026-10-13)."""

import ast
import inspect

from justdata.apps.lendsight.analysis import LendSightAnalyzer
from justdata.shared.analysis.narrative.claims import CLAIMS_MAX_TOKENS


def test_claims_ceiling():
    assert CLAIMS_MAX_TOKENS >= 1500
    assert "max_tokens=CLAIMS_MAX_TOKENS" in inspect.getsource(LendSightAnalyzer.compose)


def test_no_other_model_calls():
    tree = ast.parse(inspect.getsource(LendSightAnalyzer))
    methods = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    # compose chooses code's sentences; explain writes the checked "What this
    # means" paragraphs (2026-12-06); weave writes the share tables' woven
    # narratives on Claude Opus 5.5 at low effort (2026-12-07). Nothing else
    # calls the model. write and verify are weave's writer and its second-model
    # check (2026-12-07).
    assert methods == {"__init__", "compose", "explain", "weave", "write", "verify"}
    src = inspect.getsource(LendSightAnalyzer.weave)
    assert "model=WEAVE_MODEL" in src and "model=VERIFY_MODEL" in src and "verify=verify" in src
