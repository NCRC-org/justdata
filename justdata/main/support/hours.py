"""When NCRC staff are away: holidays and temporary closures, for the chat window's hours notice.

The chat window already knows the weekly pattern (9 am to 5 pm ET, Monday through Friday). This module supplies the
days that are closed on top of that. The server computes them and hands them to the page, and the page checks today's
date in Eastern time against them.

Holidays follow the NCRC Employee Handbook (revised January 2025, "Time Off and Leaves of Absence", Holidays): New Year's
Day, Martin Luther King Jr. Day, Presidents' Day, Memorial Day, Juneteenth, Independence Day, Labor Day, Indigenous
Peoples' Day, Election Day (the first Tuesday in November), Veterans Day, Thanksgiving and the day after, December 25,
and the weekdays between December 25 and New Year's Day. The handbook gives names only, so the dates use the usual federal
rules (third Monday of January, and so on), and a holiday on a Saturday or Sunday is shown on the Friday before or the
Monday after, which the handbook leaves open ("usually"). The handbook does not date the "additional weekdays during the
week of July 4", so those come from EXTRA_CLOSURES below, one entry per year, from NCRC's published holiday list (2027:
L5 "NCRC 2027 Holiday Schedule (canonical)"). Add a year there when NCRC publishes it; anything else goes in
SUPPORT_CLOSED_DATES.

Temporary closures (vacation, a conference) come from the SUPPORT_CLOSED_DATES setting, separated by semicolons:
    2026-12-28..2026-12-30=Staff are at a conference.;2027-01-05=Staff are in a team meeting.
Each entry is a date or a date range, then "=" and the sentence the chat window shows. It can be changed without a code
change (update the service's environment variable).
"""
import json
import os
from datetime import date, timedelta
from typing import Dict

DEFAULT_TEMP_NOTE = "Staff are away."

# Closure weeks the handbook rules do not produce, by year: (first day, last day, name). Weekdays only are used.
# 2027: Independence Day Week, Monday June 28 to Friday July 2 (NCRC's 2027 holiday list, received 2026-12-14).
EXTRA_CLOSURES = {
    2027: ((date(2027, 6, 28), date(2027, 7, 2), "Independence Day Week"),),
}


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The nth given weekday (Monday = 0) of a month."""
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    """Saturday goes to the Friday before, Sunday to the Monday after."""
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def holidays_for_year(year: int) -> Dict[date, str]:
    """Observed closure days for one year, date -> name."""
    out: Dict[date, str] = {}

    def add(d: date, name: str, fixed: bool = False) -> None:
        shown = _observed(d) if fixed else d
        out[shown] = name + (" (observed)" if shown != d else "")

    add(date(year, 1, 1), "New Year's Day", fixed=True)
    add(_nth_weekday(year, 1, 0, 3), "Martin Luther King Jr. Day")
    add(_nth_weekday(year, 2, 0, 3), "Presidents' Day")
    add(_last_weekday(year, 5, 0), "Memorial Day")
    add(date(year, 6, 19), "Juneteenth", fixed=True)
    add(date(year, 7, 4), "Independence Day", fixed=True)
    add(_nth_weekday(year, 9, 0, 1), "Labor Day")
    add(_nth_weekday(year, 10, 0, 2), "Indigenous Peoples' Day")
    add(_nth_weekday(year, 11, 1, 1), "Election Day")
    add(date(year, 11, 11), "Veterans Day", fixed=True)
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    add(thanksgiving, "Thanksgiving Day")
    add(thanksgiving + timedelta(days=1), "the day after Thanksgiving")
    add(date(year, 12, 25), "Christmas Day", fixed=True)
    for day in range(26, 32):                      # the weekdays between December 25 and New Year's Day
        d = date(year, 12, day)
        if d.weekday() < 5 and d not in out:
            out[d] = "the year-end closure"
    for first, last, name in EXTRA_CLOSURES.get(year, ()):
        for i in range((last - first).days + 1):
            d = first + timedelta(days=i)
            if d.weekday() < 5 and d not in out:
                out[d] = name
    return out


def temporary_closures(raw: str = None) -> Dict[date, str]:
    """Parse SUPPORT_CLOSED_DATES. A bad entry is skipped, never raised, so a typo cannot take the chat window down."""
    text = os.environ.get("SUPPORT_CLOSED_DATES", "") if raw is None else raw
    out: Dict[date, str] = {}
    for entry in (text or "").split(";"):
        span, _, note = entry.partition("=")
        span, note = span.strip(), note.strip() or DEFAULT_TEMP_NOTE
        start_s, _, end_s = span.partition("..")
        try:
            start = date.fromisoformat(start_s.strip())
            end = date.fromisoformat(end_s.strip()) if end_s.strip() else start
        except ValueError:
            continue
        if end < start or (end - start).days > 366:
            continue
        for i in range((end - start).days + 1):
            out[start + timedelta(days=i)] = note
    return out


def closures(today: date = None, days_ahead: int = 400) -> Dict[str, str]:
    """ISO date -> the sentence to show, for yesterday through days_ahead from now. Temporary closures win over holidays."""
    today = today or date.today()
    start, end = today - timedelta(days=1), today + timedelta(days=days_ahead)
    found: Dict[date, str] = {}
    for year in range(start.year - 1, end.year + 2):
        for d, name in holidays_for_year(year).items():
            found[d] = f"Staff are out for {name}."
    found.update(temporary_closures())
    return {d.isoformat(): s for d, s in sorted(found.items()) if start <= d <= end}


def closures_json() -> str:
    """The closures as a JSON string for a data attribute on the chat window."""
    return json.dumps(closures(), separators=(",", ":"))
