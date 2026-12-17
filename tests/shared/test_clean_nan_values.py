"""The lender Excel export sends NaN-free JSON (QA follow-up F2, 2026-12-04)."""
import json
import math

import pandas as pd

from justdata.shared.utils.json_utils import clean_nan_values


def test_nested_nan_and_inf_become_null():
    data = {"rows": [{"2023_Diff_Tested": float("nan"), "x": 1}, {"y": [1, 2, float("inf")]}],
            "t": (1, 2), "s": "text", "n": None, "ok": True}
    out = clean_nan_values(data)
    assert out["rows"][0]["2023_Diff_Tested"] is None and out["rows"][1]["y"] == [1, 2, None]
    assert out["s"] == "text" and out["ok"] is True
    json.loads(json.dumps(out, allow_nan=False))


def test_dataframes_inside_become_records():
    df = pd.DataFrame([{"a": 1.0, "b": "x"}, {"a": math.nan, "b": None}])
    out = clean_nan_values({"df": df})
    assert out["df"] == [{"a": 1.0, "b": "x"}, {"a": None, "b": None}]
