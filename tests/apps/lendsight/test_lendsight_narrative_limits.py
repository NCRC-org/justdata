"""LendSight's one model call, the overview, has a token ceiling with room for
two short paragraphs (Hillsborough on testing, 2026-10-13: replies cut off at
max_tokens failed). Section narratives no longer call the model."""

import ast
import inspect

from justdata.apps.lendsight.analysis import LendSightAnalyzer
from justdata.shared.analysis.narrative.generate import OVERVIEW_MAX_TOKENS


def test_overview_ceiling():
    assert OVERVIEW_MAX_TOKENS >= 400
    src = inspect.getsource(LendSightAnalyzer.generate_overview)
    assert "max_tokens=OVERVIEW_MAX_TOKENS" in src


def test_no_other_model_calls():
    tree = ast.parse(inspect.getsource(LendSightAnalyzer))
    methods = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert methods == {"__init__", "generate_overview"}
