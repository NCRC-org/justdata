"""Shared helpers for the access grant tests: putting a grant in a fake database and reading it back."""
from datetime import timedelta

from justdata.main.access_grants import rules, store as gs


def put_grant(db, email="pat@example.org", level="tester", ends_in_days=30, env="testing", status="active", **over):
    """Write a grant straight into the fake database. ends_in_days may be negative (already over)."""
    now = rules.now_utc()
    ends = rules.end_of_day(rules.eastern_date(now) + timedelta(days=ends_in_days))
    grant = {"email": email.lower(), "name": "Pat Doe", "organization": "Example Housing Alliance", "level": level,
             "starts_at": now - timedelta(days=10), "ends_at": ends, "granted_by": {"uid": "a1", "email": "a@ncrc.example"},
             "reason": "Reporter covering lending", "request_ref": "abcd1234", "status": status, "history": [],
             "reminders": {}, "env": env, "created_at": now, "updated_at": now}
    grant.update(over)
    db.docs[(f"access_grants_{env}", gs.grant_key(email))] = grant
    return grant


def read_grant(db, email="pat@example.org", env="testing"):
    return db.docs.get((f"access_grants_{env}", gs.grant_key(email)))
