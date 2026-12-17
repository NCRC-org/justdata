"""The confirmed request, posted to #justdata-support through contact.deliver (an email to the channel).

Everything a visitor typed is escaped. The reply link is built only from an address that passes valid_email,
the way support/contact.py does it.
"""
import html
from urllib.parse import quote

from justdata.main.support import config as support_config
from justdata.main.support.contact import STAFF_NOTE, sent_at, clean_line

MEMBER_NOTE = ("This organization is an active member. Member organizations get access through their "
               "staff list, so check that list before approving.")
LAPSED_NOTE = "This organization's membership has lapsed."

# The statuses that count as a current member. Taken from apps/hubspot/membership.py so the two never drift;
# this copy is used only if that module cannot be imported.
_FALLBACK_ACTIVE = frozenset({"CURRENT", "GRACE PERIOD", "LIFETIME MEMBER", "NATIONAL PARTNER", "RECIPROCAL"})


def normalize_status(status) -> str:
    return " ".join(str(status or "").split()).upper()


def active_statuses() -> frozenset:
    try:
        from justdata.apps.hubspot.membership import _ACTIVE_MEMBERSHIP
        return frozenset(normalize_status(s) for s in _ACTIVE_MEMBERSHIP)
    except Exception:   # noqa: BLE001
        return _FALLBACK_ACTIVE


def membership_note(status) -> str:
    """The extra staff line for a membership status: current members, then lapsed, else none."""
    norm = normalize_status(status)
    if norm in active_statuses():
        return MEMBER_NOTE
    if norm == "LAPSED":
        return LAPSED_NOTE
    return ""


def _yes_no_unknown(value) -> str:
    return "Unknown" if value is None else ("Yes" if value else "No")


def domain_line(record: dict, match) -> str:
    """The staff line saying whether the email's domain fits the organization. match is
    matching.email_matches_company's answer (True, False or None)."""
    if record.get("personal_email"):
        return "Personal address"
    if (record.get("organization") or {}).get("kind") != "matched":
        return "Not checked (new organization)"
    return "Unknown" if match is None else ("Yes" if match else "No")


def organization_line(org: dict) -> str:
    org = org or {}
    if org.get("kind") == "matched":
        place = ", ".join(p for p in (org.get("city"), org.get("state")) if p)
        return f"{org.get('name', '')}" + (f" ({place})" if place else "") + " (matched to an existing organization)"
    return f"{org.get('name', '')} (new organization, typed by the person)"


def _assemble(name: str, email: str, subject: str, lines: list, notes: list, review_url: str):
    """(subject, html body): the lines, any staff notes, the review link and the reply link."""
    esc = html.escape
    reply_label = f"Reply to {name.split(' ')[0]}" if name else "Reply to the requester"
    parts = [f"<p><strong>{esc(STAFF_NOTE.format(reply=reply_label))}</strong></p>",
             "<p>" + "<br>".join(f"{esc(k)}: {esc(str(v))}" for k, v in lines) + "</p>"]
    for note in notes:
        parts.append(f"<p><strong>{esc(note)}</strong></p>")
    if review_url:   # the staff review page: an address and the reference only, no personal data
        parts.append(f'<p><a href="{esc(review_url, quote=True)}">Review this request</a></p>')
    channel = support_config.channel_email()
    if email and channel:
        href = (f"mailto:{quote(email, safe='@')}?bcc={quote(channel, safe='@')}"
                f"&subject={quote('Re: ' + subject, safe='')}")
        parts.append(f'<p><a href="{esc(href, quote=True)}">{esc(reply_label)}</a></p>')
    return subject, "".join(parts)


def build(record: dict, facts: dict, groups: dict, now=None, domain_match=None, ref: str = "", review_url: str = ""):
    """(subject, html body). domain_match is matching.email_matches_company's answer for staff. ref is the
    first 8 characters of the record id: the same reference on two posts means a repeat."""
    name = clean_line(record.get("name"), 100)
    email = support_config.valid_email(record.get("email"))
    subject = f"JustData access request from {name or 'a visitor'}"
    opt = (record.get("opt_in") or {})
    facts = facts or {}

    lines = [
        ("Name", name),
        ("Email", email or "(not valid)"),
        ("Group", groups.get(record.get("group"), "") or "Not given"),
        ("Purpose", clean_line(record.get("purpose"), 600) or "Not given"),
        ("Job title", clean_line(record.get("job_title"), 120) or "Not given"),
        ("Organization", organization_line(record.get("organization"))),
        ("Wants NCRC updates", "Yes" if opt.get("value") else "No"),
        ("Email domain matches this organization", domain_line(record, domain_match)),
    ]
    if record.get("personal_email"):
        lines.append(("Flag", "Personal email address"))
    lines.append(("Already in HubSpot", _yes_no_unknown(facts.get("contact_exists"))))
    lines.append(("Membership status", clean_line(facts.get("membership_status"), 60) or "Unknown"))
    lines.append(("Sent", sent_at(now)))
    if ref:
        lines.append(("Reference", ref))
    note = membership_note(facts.get("membership_status"))
    return _assemble(name, email, subject, lines, [note] if note else [], review_url)


def build_renewal(record: dict, now=None, ref: str = "", review_url: str = ""):
    """(subject, html body) for a renewal request. Everything shown comes from the grant on file and the three
    answers the person gave, each cleaned to one line."""
    name = clean_line(record.get("name"), 100)
    email = support_config.valid_email(record.get("email"))
    subject = f"JustData access renewal request from {name or 'a visitor'}"
    r = record.get("renewal") or {}
    lines = [
        ("Name", name),
        ("Email", email or "(not valid)"),
        ("Organization on file", clean_line((record.get("organization") or {}).get("name"), 150) or "Not given"),
        ("Still at that organization", "Yes" if r.get("still_there") else "No"),
        ("Where now", clean_line(r.get("now_at"), 150) or "Not given"),
        ("Used JustData for", clean_line(r.get("used_for"), 600)),
        ("Needs next", clean_line(r.get("needs_next"), 600)),
        ("Reports run", "Unknown" if r.get("reports_run") is None else str(r.get("reports_run"))),
        ("Times renewed before", str(r.get("renewals", 0))),
        ("Sent", sent_at(now)),
    ]
    if ref:
        lines.append(("Reference", ref))
    return _assemble(name, email, subject, lines, [], review_url)
