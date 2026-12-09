"""Tables first, text after, in the page (app_report.js narrative states,
app_narratives.js waiting). Run under node with small fakes for the DOM,
EventSource and fetch."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[2] / "justdata" / "shared" / "web" / "static" / "js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def _node(script: str):
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


SLOT = """
function slot() {
  var target = { hidden: true, innerHTML: '' };
  var block = { hidden: true, querySelector: function (s) { return s === '[data-narrative-text]' ? target : null; } };
  return { block: block, target: target };
}
"""


def test_an_empty_slot_shows_the_writing_note_then_the_text():
    script = f"""
      globalThis.AppStates = {{ NARRATIVE_MISSING: 'missing' }};
      require({json.dumps(str(JS / 'app_report.js'))});
      {SLOT}
      var s = slot(), out = {{}};
      AppReport.setNarrativeState('pending');
      AppReport.narrative(s.block, '', false);
      out.pending = s.target.innerHTML; out.pendingShown = !s.block.hidden;
      AppReport.setNarrativeState(null);
      AppReport.narrative(s.block, 'The text.', true);
      out.filled = s.target.innerHTML;
      var m = slot();
      AppReport.narrative(m.block, '', true);
      out.missing = m.target.innerHTML;
      process.stdout.write(JSON.stringify(out));
    """
    out = _node(script)
    assert "app-narrative-pending" in out["pending"] and "Writing the summary for this section" in out["pending"]
    assert out["pendingShown"] is True
    assert out["filled"] == "<p>The text.</p>"
    assert "missing" in out["missing"]          # no state: the usual line


def _wait_script(stream_event, bodies):
    return f"""
      var bodies = {json.dumps(bodies)}, reads = 0, sources = [];
      globalThis.AppRun = {{ getJSON: function (url) {{
        var b = bodies[Math.min(reads, bodies.length - 1)]; reads++;
        return Promise.resolve({{ status: 200, body: b }});
      }} }};
      globalThis.EventSource = function (url) {{ this.url = url; this.closed = false; sources.push(this); }};
      EventSource.prototype.close = function () {{ this.closed = true; }};
      require({json.dumps(str(JS / 'app_narratives.js'))});
      var result = {{}};
      AppNarratives.wait({{ baseUrl: '/lendsight', jobId: 'j1', pollMs: 5,
        onReady: function (body) {{ result.ready = body; finish(); }} }});
      function finish() {{
        result.url = sources[0].url; result.closed = sources[0].closed; result.reads = reads;
        process.stdout.write(JSON.stringify(result));
      }}
      sources[0].onmessage({{ data: JSON.stringify({{ narratives: {json.dumps(stream_event)} }}) }});
    """


def test_done_event_reads_the_report_once():
    out = _node(_wait_script("done", [{"success": True, "narratives_pending": False, "ai_insights": {"overview": "x"}}]))
    assert out["url"] == "/lendsight/progress/j1?narratives=1"
    assert out["ready"]["ai_insights"] == {"overview": "x"} and out["reads"] == 1 and out["closed"] is True


def test_unknown_event_polls_the_shared_record_until_the_text_is_in():
    pending = {"success": True, "narratives_pending": True}
    done = {"success": True, "narratives_pending": False, "ai_insights": {"overview": "x"}}
    out = _node(_wait_script("unknown", [pending, pending, done]))
    assert out["ready"]["ai_insights"] == {"overview": "x"} and out["reads"] == 3


def test_a_failed_or_dropped_writer_never_ends_the_wait():
    """No failure state: after a "failed" event (the final write did not land)
    the page keeps reading the shared record until the text is in, which a
    restart on another instance provides."""
    pending = {"success": True, "narratives_pending": True}
    done = {"success": True, "narratives_pending": False, "ai_insights": {"overview": "x"}}
    out = _node(_wait_script("failed", [pending, pending, pending, done]))
    assert out["ready"]["ai_insights"] == {"overview": "x"} and out["reads"] == 4


def test_no_failure_text_is_left_in_the_page_scripts():
    for name in ("app_report.js", "app_run.js", "app_narratives.js"):
        text = (JS / name).read_text(encoding="utf-8")
        assert "could not be written" not in text and "could not be prepared" not in text, name
        assert "onFailed" not in text and "narratives_failed" not in text, name


def test_page_loads_the_waiting_module():
    page = (JS.parents[1] / "templates" / "app_page.html").read_text()
    assert page.index("js/app_report.js") < page.index("js/app_narratives.js") < page.index("js/app_run.js")
    for name in ("app_narratives.js", "app_run.js", "app_report.js"):
        assert len((JS / name).read_text().splitlines()) < 300, name
