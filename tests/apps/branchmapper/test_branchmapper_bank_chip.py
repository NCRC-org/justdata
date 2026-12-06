"""BranchMapper selected-bank chip shows the loaded branch count (QA round 2,
2026-12-04; staging fix 7d96352, PR #285).

addBank() drew the chip and context bar before the branches loaded and never
redrew them, so the chip read "(0)" until the user switched views.
"""
import re
from pathlib import Path

SCRIPTS = (Path(__file__).resolve().parents[3]
           / "justdata/apps/branchmapper/templates/partials/_branchmapper_scripts.html")


def _add_bank_body():
    src = SCRIPTS.read_text(encoding="utf-8")
    start = re.search(r"async function addBank\(|function addBank\(", src).start()
    end = src.index("function removeBank(", start)
    return src[start:end]


def test_add_bank_redraws_the_chip_after_loading():
    body = _add_bank_body()
    loaded = max(body.rfind("renderBankOSCRMarkers(bank)"), body.rfind("renderBankMarkers(bank)"))
    assert loaded > 0
    after = body[loaded:]
    assert "renderBankChips();" in after and "updateContextBar();" in after
