"""PDF cover label names the app that built the PDF (QA round 2, 2026-12-04:
BizSight and BranchSight covers said "LendSight Report")."""
from types import SimpleNamespace

import pytest

from justdata.shared.pdf import base_report


class RecordingCanvas:
    def __init__(self):
        self.text = []

    def drawCentredString(self, x, y, s):
        self.text.append(s)

    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.mark.parametrize("app_name, label", [
    ("BizSight — Small Business Lending Analysis", "BizSight Report"),
    ("BranchSight — Branch Access Analysis", "BranchSight Report"),
    ("LendSight", "LendSight Report"),
])
def test_cover_says_the_right_app(app_name, label):
    canvas = RecordingCanvas()
    base_report._draw_cover(canvas, SimpleNamespace(app_name=app_name))
    assert label in canvas.text
    assert all("LendSight" not in t for t in canvas.text) or app_name == "LendSight"
