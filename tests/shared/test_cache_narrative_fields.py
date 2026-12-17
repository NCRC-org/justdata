"""BizSight and BranchSight store the overview, its source and the
per-section sources with the report (2026-12-06). The cache kept a fixed list
of narrative fields without them, so the report page and PDF, which load from
the cache, showed no overview and no AI captions."""

import pytest

from justdata.shared.utils.analysis_cache import extract_sections

AI = {"overview": "Overview text.", "overview_source": "ai",
      "section_sources": {"hhi_trends_discussion": "ai"}, "hhi_trends_discussion": "HHI text."}


@pytest.mark.parametrize("app,extra", [
    ("bizsight", {"county_summary_table": [], "comparison_table": [], "top_lenders_table": []}),
    ("branchsight", {}),
])
def test_overview_and_sources_are_stored(app, extra):
    sections = {s["section_name"]: s for s in extract_sections(app, dict(extra, ai_insights=AI))}
    assert sections["overview"]["section_data"] == {"text": "Overview text."}
    assert sections["overview_source"]["section_data"] == {"text": "ai"}
    assert sections["section_sources"]["section_data"] == {"hhi_trends_discussion": "ai"}
    assert "text" not in sections["section_sources"]["section_data"]       # restored as a dict
