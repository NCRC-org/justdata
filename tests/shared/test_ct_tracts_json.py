"""ct_tracts.json holds Connecticut tracts only (the 2010 source table once carried
six Massachusetts tracts filed under Connecticut planning regions)."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((ROOT / "justdata" / "shared" / "data" / "ct_tracts.json").read_text(encoding="utf-8"))


def _build_module():
    spec = importlib.util.spec_from_file_location("build_ct_tracts_json", ROOT / "scripts" / "build_ct_tracts_json.py")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except ImportError:
        pytest.skip("google-cloud-bigquery not installed")
    return mod


@pytest.mark.parametrize("section", ["tracts_2020", "tracts_2010"])
def test_every_tract_key_is_connecticut(section):
    assert DATA[section]
    bad = [k for k in DATA[section] if not k.startswith("09")]
    assert bad == []


def test_known_massachusetts_tracts_absent():
    for tract in ("25013813101", "25013813102", "25013813303", "25013813500", "25027754100", "25027757500"):
        assert tract not in DATA["tracts_2010"]


def test_build_script_filter_and_assertion():
    mod = _build_module()
    kept = mod.only_connecticut({"09110528100": "09110", "25013813101": "09110"})
    assert kept == {"09110528100": "09110"}
    mod.assert_connecticut_only({"tracts_2010": kept})
    with pytest.raises(AssertionError):
        mod.assert_connecticut_only({"tracts_2010": {"25027754100": "09150"}})
