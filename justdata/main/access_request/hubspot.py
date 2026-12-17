"""What an approved access request would write to HubSpot, and the clients that can (or cannot) write it.

Nothing here runs for real yet. The default client records what it WOULD have sent on the request and sends
nothing. The live client refuses unless ALL of these hold, checked when it is built and again before every call:

  JUSTDATA_ENV                    is exactly "production"
  ACCESS_HUBSPOT_WRITE            is exactly "live"
  ACCESS_HUBSPOT_WRITE_TOKEN      is set (its own HubSpot private app token; HUBSPOT_ACCESS_TOKEN is never read)
  ACCESS_HUBSPOT_LEGAL_BASIS      is set (the value for the portal's required hs_legal_basis property; no default,
                                  the owner has not chosen one)
  ACCESS_HUBSPOT_UPDATES_PROPERTY is set (the contact property that holds the NCRC updates choice; see below)

Properties this code is SURE exist in HubSpot (standard): email, firstname, lastname, jobtitle, hs_legal_basis,
and on companies name, city, state. On notes: hs_note_body, hs_timestamp.
Properties it is NOT sure about, so it never invents a name for them:
  * where the updates choice is stored: the name comes from ACCESS_HUBSPOT_UPDATES_PROPERTY
  * where the "JustData access request" source label is stored as a field: the name comes from
    ACCESS_HUBSPOT_SOURCE_PROPERTY (optional; the label is always in the note)
  * hs_additional_emails (used to find a person by a second address) and the association type ids
    (note to contact 202, note to company 190, contact to company 1) are from HubSpot's published defaults and
    must be checked against the portal before the first live write.

This code never reads, sets or mentions justdata_tester_authorized. Staff tick that box by hand.
Existing contacts are never changed: they get a note only, so a filled field and a past unsubscribe are safe.
No test and no code path here calls HubSpot unless the live gate above is open.
"""
import html
import logging
import os
from datetime import datetime, timezone
from typing import Callable, List, Optional

import httpx

logger = logging.getLogger(__name__)

SOURCE_LABEL = "JustData access request"
API = "https://api.hubapi.com"
TIMEOUT = 10

# HubSpot's published default association type ids. VERIFY against the portal before going live.
ASSOC_NOTE_TO_CONTACT = 202
ASSOC_NOTE_TO_COMPANY = 190
ASSOC_CONTACT_TO_COMPANY = 1


class WriteRefused(Exception):
    """The live client was asked to write and the gate is not open. Carries the names of what is missing."""

    def __init__(self, missing: List[str]):
        super().__init__("HubSpot write refused: " + ", ".join(missing))
        self.missing = missing


# ------------------------------------------------------------------ settings

def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def write_mode() -> str:
    return _env("ACCESS_HUBSPOT_WRITE")


def legal_basis() -> str:
    return _env("ACCESS_HUBSPOT_LEGAL_BASIS")


def updates_property() -> str:
    return _env("ACCESS_HUBSPOT_UPDATES_PROPERTY")


def source_property() -> str:
    return _env("ACCESS_HUBSPOT_SOURCE_PROPERTY")


def _write_token() -> str:
    # Its own setting. HUBSPOT_ACCESS_TOKEN (the nightly sync's token) is never used here.
    return _env("ACCESS_HUBSPOT_WRITE_TOKEN")


def gate_problems() -> List[str]:
    """What stops the live client from writing. Empty means the gate is open. Names only, never values."""
    problems = []
    if os.environ.get("JUSTDATA_ENV") != "production":
        problems.append("JUSTDATA_ENV is not production")
    if write_mode() != "live":
        problems.append("ACCESS_HUBSPOT_WRITE is not live")
    if not _write_token():
        problems.append("ACCESS_HUBSPOT_WRITE_TOKEN is not set")
    if not legal_basis():
        problems.append("ACCESS_HUBSPOT_LEGAL_BASIS is not set")
    if not updates_property():
        problems.append("ACCESS_HUBSPOT_UPDATES_PROPERTY is not set")
    return problems


def live_ready() -> bool:
    return not gate_problems()


# ------------------------------------------------------------------ what would be written

def split_name(full: str):
    """(first, last): the first word is the first name, the rest is the last name. Staff can fix it in HubSpot."""
    parts = (full or "").split()
    if not parts:
        return "", ""
    return parts[0], " ".join(parts[1:])


def _yes_no(value) -> str:
    return "Yes" if value else "No"


def note_body(record: dict, ref: str, when: Optional[datetime] = None) -> str:
    """The HubSpot note (HTML, everything a person typed is escaped). Same for new and existing people."""
    esc = html.escape
    org = record.get("organization") or {}
    opt = record.get("opt_in") or {}
    day = (when or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    lines = [
        f"{SOURCE_LABEL}, approved {day}.",
        f"Group: {record.get('group') or 'Not given'}",
        f"Purpose: {record.get('purpose') or 'Not given'}",
        f"Job title given: {record.get('job_title') or 'Not given'}",
        f"Organization given: {org.get('name') or 'Not given'} "
        f"({'matched to an existing organization' if org.get('kind') == 'matched' else 'new organization'})",
        f"Wants NCRC updates: {_yes_no(opt.get('value'))}",
        f"Reference: {ref}",
    ]
    return "<br>".join(esc(str(line)) for line in lines)


def build_plan(record: dict, ref: str, client: "HubSpotClient", when: Optional[datetime] = None) -> dict:
    """The exact list of writes for this request, after the lookups the client can do. Raises what the client
    raises when a lookup fails (the caller records "failed" and offers Try again).

    New person:      [create_company if the organization is new and has no match,] create_contact (associated
                     with the company), create_note on the contact.
    Existing person: create_note on the contact. Nothing else, so no filled field and no past unsubscribe changes.
    """
    email = (record.get("email") or "").strip().lower()
    org = record.get("organization") or {}
    opt = record.get("opt_in") or {}
    ops: List[dict] = []
    contact_id = client.find_contact(email)
    body = note_body(record, ref, when)
    if contact_id:
        ops.append({"op": "create_note", "body": body, "contact": contact_id})
        return {"person": "existing", "lookup": client.lookup_note, "ops": ops}

    company_ref = None
    if org.get("kind") == "matched" and org.get("company_id"):
        company_ref = str(org["company_id"])
    elif org.get("name"):
        company_ref = client.find_company(org["name"])
        if not company_ref:
            ops.append({"op": "create_company", "key": "company", "unless_found_by_name": True,
                        "properties": {"name": org["name"]}})
            company_ref = "$company"
    first, last = split_name(record.get("name") or "")
    props = {"email": email, "firstname": first, "lastname": last, "jobtitle": record.get("job_title") or "",
             "hs_legal_basis": legal_basis() or "(ACCESS_HUBSPOT_LEGAL_BASIS, no default)"}
    if updates_property():
        props[updates_property()] = "true" if opt.get("value") else "false"
    if source_property():
        props[source_property()] = SOURCE_LABEL
    contact = {"op": "create_contact", "key": "contact", "properties": props}
    if company_ref:
        contact["company"] = company_ref
    ops.append(contact)
    ops.append({"op": "create_note", "body": body, "contact": "$contact"})
    return {"person": "new", "lookup": client.lookup_note, "ops": ops,
            "updates_choice": {"value": bool(opt.get("value")), "wording": opt.get("wording") or "",
                               "at": opt.get("at").isoformat() if hasattr(opt.get("at"), "isoformat") else ""}}


# ------------------------------------------------------------------ clients

class HubSpotClient:
    """The interface. find_* are read-only lookups; execute performs the ops of a plan."""
    live = False
    lookup_note = ""

    def find_contact(self, email: str) -> Optional[str]:
        raise NotImplementedError

    def find_company(self, name: str) -> Optional[str]:
        raise NotImplementedError

    def execute(self, plan: dict) -> dict:
        raise NotImplementedError


class DryRunClient(HubSpotClient):
    """Sends nothing, to anyone. execute returns what would have been sent. find_contact cannot look in HubSpot,
    so it answers from the hint the caller gives (the nightly copy), and the plan says so."""
    live = False

    def __init__(self, contact_exists_hint: Optional[bool] = None):
        self.hint = contact_exists_hint
        self.lookup_note = ("Not looked up in HubSpot (dry run). Used the nightly copy: "
                            + {True: "person found", False: "person not found", None: "unknown"}[self.hint])
        self.sent = []   # always stays empty; a test asserts it

    def find_contact(self, email):
        return "(existing contact)" if self.hint else None

    def find_company(self, name):
        return None

    def execute(self, plan):
        return {"state": "would_send", "would_send": plan}


def _http(method: str, path: str, token: str, body: Optional[dict] = None) -> httpx.Response:
    """The only function in this module that touches the network. Tests replace it."""
    return httpx.request(method, API + path, json=body, timeout=TIMEOUT,
                         headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})


class LiveClient(HubSpotClient):
    """Writes to HubSpot. Refuses to be built, and refuses every call, unless the whole gate is open."""
    live = True
    lookup_note = "Looked up in HubSpot by email, including second addresses"

    def __init__(self):
        self._check()

    @staticmethod
    def _check():
        problems = gate_problems()
        if problems:
            raise WriteRefused(problems)

    def _call(self, method, path, body=None) -> dict:
        self._check()   # again, before every request
        resp = _http(method, path, _write_token(), body)
        if resp.status_code >= 300:
            raise RuntimeError(f"HubSpot answered {resp.status_code}")
        return resp.json() if resp.content else {}

    def find_contact(self, email):
        data = self._call("POST", "/crm/v3/objects/contacts/search", {
            "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ", "value": email}]},
                             {"filters": [{"propertyName": "hs_additional_emails", "operator": "EQ",
                                           "value": email}]}],
            "properties": ["email"], "limit": 1})
        results = data.get("results") or []
        return str(results[0]["id"]) if results else None

    def find_company(self, name):
        data = self._call("POST", "/crm/v3/objects/companies/search", {
            "filterGroups": [{"filters": [{"propertyName": "name", "operator": "EQ", "value": name}]}],
            "properties": ["name"], "limit": 1})
        results = data.get("results") or []
        return str(results[0]["id"]) if results else None

    def execute(self, plan):
        ids = {}
        resolve = lambda v: ids.get(v[1:], v) if isinstance(v, str) and v.startswith("$") else v  # noqa: E731
        for op in plan["ops"]:
            kind = op["op"]
            if kind == "create_company":
                made = self._call("POST", "/crm/v3/objects/companies", {"properties": op["properties"]})
                ids[op["key"]] = str(made["id"])
            elif kind == "create_contact":
                body = {"properties": op["properties"]}
                if op.get("company"):
                    body["associations"] = [{
                        "to": {"id": resolve(op["company"])},
                        "types": [{"associationCategory": "HUBSPOT_DEFINED",
                                   "associationTypeId": ASSOC_CONTACT_TO_COMPANY}]}]
                made = self._call("POST", "/crm/v3/objects/contacts", body)
                ids[op["key"]] = str(made["id"])
            elif kind == "create_note":
                self._call("POST", "/crm/v3/objects/notes", {
                    "properties": {"hs_note_body": op["body"],
                                   "hs_timestamp": datetime.now(timezone.utc).isoformat()},
                    "associations": [{
                        "to": {"id": resolve(op["contact"])},
                        "types": [{"associationCategory": "HUBSPOT_DEFINED",
                                   "associationTypeId": ASSOC_NOTE_TO_CONTACT}]}]})
        return {"state": "written", "contact_id": ids.get("contact") or "", "company_id": ids.get("company") or ""}


_client_factory: Optional[Callable] = None


def set_client_factory(factory: Optional[Callable]) -> None:
    """Tests replace the client; None puts the real choice back."""
    global _client_factory
    _client_factory = factory


def get_client(contact_exists_hint: Optional[bool] = None) -> HubSpotClient:
    """The live client only when the whole gate is open, else the dry-run client. Never raises."""
    if _client_factory is not None:
        return _client_factory(contact_exists_hint)
    if live_ready():
        try:
            return LiveClient()
        except WriteRefused:
            pass
    return DryRunClient(contact_exists_hint)


def write_request(record: dict, ref: str, contact_exists_hint: Optional[bool] = None,
                  when: Optional[datetime] = None) -> dict:
    """Build the plan and run it with whichever client is allowed. Returns the result dict stored on the request:
    {"state": "would_send", "would_send": plan} or {"state": "written", ids...}. Raises on a failed call."""
    client = get_client(contact_exists_hint)
    plan = build_plan(record, ref, client, when)
    return client.execute(plan)
