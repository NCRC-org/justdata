"""GA4 events carry no email or display name (spec 08).

analytics-events.js adds common parameters to every event. Since 2026-12-04
(Jay) no account ID is sent either, and events only fire on public pages.
"""

from pathlib import Path

JS = Path(__file__).resolve().parents[2] / "justdata/shared/web/static/js/analytics-events.js"


def test_events_send_no_email_or_display_name():
    source = JS.read_text()
    for needle in ("user_email", "user_display_name", "currentUser.email", "currentUser.displayName"):
        assert needle not in source, needle


def test_events_send_no_account_id_and_only_run_on_public_pages():
    source = JS.read_text()
    assert "firebase_uid" not in source and "currentUser.uid" not in source
    assert "data-public-analytics" in source
