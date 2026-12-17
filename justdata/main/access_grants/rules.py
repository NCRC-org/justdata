"""The rules of access grants, with no storage and no Flask: who is admitted, what a grant's dates and state
mean, which levels can be granted, and when a reminder is due.

Everything that decides something about a grant lives here so the sign-in, the session check, the reminder
job and the staff pages cannot disagree. Dates are whole days in Eastern time: a grant "runs until March 17,
2027" through the end of that day.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from justdata.main.access_grants import check_reasons as ta

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:   # noqa: BLE001 - no time zone data on this machine: fixed UTC-5
    ET = timezone(timedelta(hours=-5))

# ---------------------------------------------------------------- lengths, levels, reminders

DEFAULT_DAYS = 90
LENGTH_CHOICES = (30, 90, 180, 365)
REASON_MAX = 300
REMINDER_DAYS = (14, 3, 0)          # days before the end date; 0 is the day it ends
HISTORY_MAX = 100

# Levels staff can grant. Staff, senior executive and admin are never granted, and public_registered opens
# nothing on the testing site, so it is not offered either.
NOT_GRANTABLE = ("public_anonymous", "public_registered", "staff", "senior_executive", "admin")
# Roles a grant never changes. A grant's level is also never applied over a member level already on the account.
PROTECTED_ROLES = ("staff", "senior_executive", "admin")
KEEP_EXISTING = ("member", "member_premium", "non_member_org")

DEFAULT_LEVEL_BY_GROUP = {"member_staff": "member", "partner": "non_member_org"}
FALLBACK_LEVEL = "tester"

# Grant states. A grant's stored status is active, ended (ran out) or revoked (ended early by staff).
ACTIVE, ENDED, REVOKED, NONE, UNREADABLE = "active", "ended", "revoked", "none", "unreadable"

EXPORT_NAMES = {"excel": "Excel", "pdf": "PDF", "powerpoint": "PowerPoint", "csv": "CSV", "json": "JSON"}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def aware(value) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def clean_email(email) -> str:
    """The one form an address is matched in: lowercase, trimmed, nothing else. "+tag" is part of the address."""
    return email.strip().lower() if isinstance(email, str) else ""


def end_of_day(day: date) -> datetime:
    """The last second of an Eastern calendar day, in UTC."""
    return datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=ET).astimezone(timezone.utc)


def eastern_date(moment: datetime) -> date:
    return aware(moment).astimezone(ET).date()


def new_end(now: datetime, current_end: Optional[datetime], days: int) -> datetime:
    """Extending counts from today or from the current end date, whichever is later."""
    start = eastern_date(now)
    current = aware(current_end)
    if current is not None and eastern_date(current) > start:
        start = eastern_date(current)
    return end_of_day(start + timedelta(days=days))


# ---------------------------------------------------------------- state of one grant

@dataclass(frozen=True)
class GrantView:
    state: str                       # active, ended, revoked, none
    ends_at: Optional[datetime]
    days_left: Optional[int]         # whole Eastern days to the end date; negative after it

    @property
    def active(self) -> bool:
        return self.state == ACTIVE


def view(grant: Optional[dict], now: datetime) -> GrantView:
    """The state of a stored grant at `now`. A missing grant is "none"."""
    if not grant:
        return GrantView(NONE, None, None)
    ends = aware(grant.get("ends_at"))
    if ends is None:
        return GrantView(ENDED, None, None)
    days = (eastern_date(ends) - eastern_date(now)).days
    if grant.get("status") == REVOKED:
        return GrantView(REVOKED, ends, days)
    if grant.get("status") == ENDED or ends <= now:
        return GrantView(ENDED, ends, days)
    return GrantView(ACTIVE, ends, days)


def reminders_due(grant: dict, now: datetime) -> list:
    """Reminder thresholds (14, 3, 0) that have come and have not been sent, for an active grant."""
    v = view(grant, now)
    if not v.active:
        return []
    sent = grant.get("reminders") or {}
    return [d for d in REMINDER_DAYS if v.days_left <= d and str(d) not in sent]


# ---------------------------------------------------------------- levels

def default_level(group: str) -> str:
    return DEFAULT_LEVEL_BY_GROUP.get(group, FALLBACK_LEVEL)


def grantable_levels(valid_types) -> list:
    """Levels that exist in the access matrix and may be granted, in the matrix's order."""
    return [t for t in valid_types if t not in NOT_GRANTABLE]


def level_for_session(account_type: str, grant_level: str) -> str:
    """The role to use while a grant is active. Staff, senior executive and admin accounts are never changed,
    and a member level already on the account (set by an admin or from a membership) is kept. The role is
    applied to the session only, never written to the users record, which production reads too."""
    if account_type in PROTECTED_ROLES or account_type in KEEP_EXISTING:
        return account_type
    return grant_level


# ---------------------------------------------------------------- who is admitted

HUBSPOT_ASKED = (ta.AUTHORIZED, ta.NO_CONTACT, ta.NOT_AUTHORIZED, ta.TOKEN_MISSING, ta.HUBSPOT_UNAVAILABLE)
SOURCE_GRANT, SOURCE_RECENT, SOURCE_HUBSPOT, SOURCE_FALLBACK = "grant", "recent_check", "hubspot", "admin_fallback"
REFUSE_GRANT_UNREADABLE = "grant_unreadable"


@dataclass(frozen=True)
class Facts:
    email_verified: bool
    grant: str                        # active, ended, revoked, none or unreadable
    recent_hubspot_ok: bool           # a HubSpot authorization checked in the last few minutes is on the account
    hubspot: Optional[str] = None     # tester_access reason, or None when HubSpot was not asked
    admin_fallback: bool = False      # a verified named admin address


@dataclass(frozen=True)
class Decision:
    admitted: bool
    source: str = ""                  # who admitted: grant, recent_check, hubspot, admin_fallback
    reason: str = ""                  # when refused: a tester_access reason, grant_ended, grant_revoked or grant_unreadable


def hubspot_needed(grant: str, email_verified: bool, recent_hubspot_ok: bool) -> bool:
    """HubSpot is asked only when nothing cheaper admits the person."""
    return not ((grant == ACTIVE and email_verified) or recent_hubspot_ok)


def decide(f: Facts) -> Decision:
    """The one admission rule for the testing site. A person is admitted by an active grant on a verified
    address, or by HubSpot (a recent authorization or a fresh check), or as a named admin when the HubSpot
    check itself failed. Otherwise the refusal says why. A grant that cannot be read refuses anyone HubSpot
    does not admit (fail closed)."""
    if f.grant == ACTIVE and f.email_verified:
        return Decision(True, SOURCE_GRANT)
    if f.recent_hubspot_ok:
        return Decision(True, SOURCE_RECENT)
    if f.hubspot == ta.AUTHORIZED:
        return Decision(True, SOURCE_HUBSPOT)
    if f.admin_fallback and f.hubspot in ta.UNAVAILABLE_REASONS:
        return Decision(True, SOURCE_FALLBACK, f.hubspot)
    if f.grant == UNREADABLE:
        return Decision(False, reason=REFUSE_GRANT_UNREADABLE)
    if f.hubspot in ta.UNAVAILABLE_REASONS or f.hubspot is None:
        return Decision(False, reason=f.hubspot or ta.HUBSPOT_UNAVAILABLE)
    if f.grant in (ENDED, REVOKED):
        return Decision(False, reason=f"grant_{f.grant}")
    return Decision(False, reason=f.hubspot)
