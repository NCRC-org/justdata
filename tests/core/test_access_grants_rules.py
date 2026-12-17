"""The rules of access grants: who is admitted, what a grant's dates mean, which levels exist and when a reminder
is due. No storage and no Flask."""
import itertools
from datetime import datetime, timedelta, timezone

import pytest

from justdata.main.access_grants import levels, rules
from justdata.main.access_grants.check_reasons import (
    AUTHORIZED, HUBSPOT_UNAVAILABLE, NO_CONTACT, NOT_AUTHORIZED, TOKEN_MISSING)
from justdata.main.auth import PRIVILEGED_ROLES, VALID_USER_TYPES

NOW = datetime(2026, 12, 17, 15, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------ admission: every combination

GRANTS = (rules.ACTIVE, rules.ENDED, rules.REVOKED, rules.NONE, rules.UNREADABLE)
HUBSPOT = (None, AUTHORIZED, NOT_AUTHORIZED, NO_CONTACT, TOKEN_MISSING, HUBSPOT_UNAVAILABLE)


def oracle(f):
    """The rule written out a second way, as a list of ways in. Admitted if any way applies."""
    ways = []
    if f.grant == rules.ACTIVE and f.email_verified:
        ways.append(rules.SOURCE_GRANT)
    if f.recent_hubspot_ok:
        ways.append(rules.SOURCE_RECENT)
    if f.hubspot == AUTHORIZED:
        ways.append(rules.SOURCE_HUBSPOT)
    if f.admin_fallback and f.hubspot in (TOKEN_MISSING, HUBSPOT_UNAVAILABLE):
        ways.append(rules.SOURCE_FALLBACK)
    return ways


@pytest.mark.parametrize("verified,grant,recent,hubspot,fallback",
                         list(itertools.product((True, False), GRANTS, (True, False), HUBSPOT, (True, False))))
def test_admission_every_combination(verified, grant, recent, hubspot, fallback):
    facts = rules.Facts(email_verified=verified, grant=grant, recent_hubspot_ok=recent, hubspot=hubspot,
                        admin_fallback=fallback)
    decision = rules.decide(facts)
    ways = oracle(facts)
    assert decision.admitted == bool(ways)
    if ways:
        assert decision.source == ways[0]          # the cheapest way in is the one recorded
    else:
        assert decision.reason                      # a refusal always says why
        if grant == rules.UNREADABLE:
            assert decision.reason == rules.REFUSE_GRANT_UNREADABLE


def test_the_documented_table():
    def d(**kw):
        base = dict(email_verified=True, grant=rules.NONE, recent_hubspot_ok=False, hubspot=None, admin_fallback=False)
        return rules.decide(rules.Facts(**{**base, **kw}))
    assert d(grant=rules.ACTIVE).source == rules.SOURCE_GRANT
    assert d(hubspot=AUTHORIZED).source == rules.SOURCE_HUBSPOT
    assert d(grant=rules.ACTIVE, hubspot=AUTHORIZED).source == rules.SOURCE_GRANT      # both: the grant is read first
    assert not d(hubspot=NO_CONTACT).admitted and d(hubspot=NO_CONTACT).reason == NO_CONTACT
    assert not d(grant=rules.ACTIVE, email_verified=False, hubspot=NOT_AUTHORIZED).admitted
    assert d(grant=rules.ENDED, hubspot=NOT_AUTHORIZED).reason == "grant_ended"
    assert d(grant=rules.REVOKED, hubspot=NOT_AUTHORIZED).reason == "grant_revoked"
    assert d(grant=rules.ENDED, hubspot=AUTHORIZED).admitted                           # the box is unaffected
    assert d(grant=rules.UNREADABLE, hubspot=AUTHORIZED).admitted                      # HubSpot still admits
    assert d(grant=rules.UNREADABLE, hubspot=NOT_AUTHORIZED).reason == rules.REFUSE_GRANT_UNREADABLE
    assert d(admin_fallback=True, hubspot=HUBSPOT_UNAVAILABLE).source == rules.SOURCE_FALLBACK
    assert not d(admin_fallback=True, hubspot=NOT_AUTHORIZED).admitted


def test_hubspot_is_asked_only_when_nothing_cheaper_admits():
    assert not rules.hubspot_needed(rules.ACTIVE, True, False)
    assert not rules.hubspot_needed(rules.NONE, True, True)
    assert rules.hubspot_needed(rules.ACTIVE, False, False)      # an unverified address does not count
    assert rules.hubspot_needed(rules.ENDED, True, False)
    assert rules.hubspot_needed(rules.UNREADABLE, True, False)


# ------------------------------------------------------------------ dates and state

def grant(ends, status="active", **over):
    return {"ends_at": ends, "status": status, **over}


def test_a_grant_runs_through_the_end_of_its_last_day_in_eastern_time():
    end = rules.end_of_day(datetime(2027, 3, 17).date())
    assert rules.view(grant(end), datetime(2027, 3, 17, 20, 0, tzinfo=timezone.utc)).active       # 4 pm ET
    assert not rules.view(grant(end), datetime(2027, 3, 18, 4, 30, tzinfo=timezone.utc)).active   # past midnight ET
    assert rules.view(grant(end), datetime(2027, 3, 17, 12, 0, tzinfo=timezone.utc)).days_left == 0


def test_state_and_days_left():
    ends = rules.end_of_day(datetime(2026, 12, 20).date())
    v = rules.view(grant(ends), NOW)
    assert (v.state, v.days_left) == (rules.ACTIVE, 3)
    assert rules.view(grant(ends, status="revoked"), NOW).state == rules.REVOKED
    assert rules.view(grant(ends, status="ended"), NOW).state == rules.ENDED
    assert rules.view(grant(NOW - timedelta(minutes=1)), NOW).state == rules.ENDED
    assert rules.view(None, NOW).state == rules.NONE
    assert rules.view({"status": "active"}, NOW).state == rules.ENDED       # no end date is never open-ended


def test_extending_counts_from_today_or_the_current_end_whichever_is_later():
    soon = rules.end_of_day(datetime(2026, 12, 20).date())
    past = rules.end_of_day(datetime(2026, 12, 1).date())
    assert rules.eastern_date(rules.new_end(NOW, soon, 90)) == datetime(2027, 3, 20).date()
    assert rules.eastern_date(rules.new_end(NOW, past, 90)) == datetime(2027, 3, 17).date()
    assert rules.eastern_date(rules.new_end(NOW, None, 90)) == datetime(2027, 3, 17).date()


def test_reminders_come_at_14_and_3_days_and_on_the_day_and_only_while_active():
    def due(days_ahead, sent=()):
        end = rules.end_of_day(rules.eastern_date(NOW) + timedelta(days=days_ahead))
        return rules.reminders_due(grant(end, reminders={str(d): NOW for d in sent}), NOW)
    assert due(30) == [] and due(15) == []
    assert due(14) == [14] and due(14, sent=[14]) == []
    assert due(3) == [14, 3] and due(3, sent=[14]) == [3]
    assert due(0) == [14, 3, 0]
    assert rules.reminders_due(grant(NOW - timedelta(days=1)), NOW) == []
    assert rules.reminders_due(grant(NOW + timedelta(days=2), status="revoked"), NOW) == []


# ------------------------------------------------------------------ levels

def test_only_non_staff_levels_that_exist_can_be_granted():
    offered = rules.grantable_levels(VALID_USER_TYPES)
    assert set(offered) == {"member", "member_premium", "non_member_org", "tester"}
    assert not set(offered) & set(PRIVILEGED_ROLES)
    assert {o["key"] for o in levels.options()} == set(offered)
    assert all(o["description"] and o["label"] for o in levels.options())


@pytest.mark.parametrize("account,granted,expected", [
    ("public_registered", "member", "member"), ("tester", "non_member_org", "non_member_org"),
    ("staff", "member", "staff"), ("senior_executive", "tester", "senior_executive"), ("admin", "member", "admin"),
    ("member_premium", "tester", "member_premium"), ("member", "member_premium", "member")])
def test_a_grant_never_changes_staff_and_never_replaces_a_member_level(account, granted, expected):
    assert rules.level_for_session(account, granted) == expected


def test_the_suggested_level_follows_the_group():
    assert rules.default_level("member_staff") == "member"
    assert rules.default_level("partner") == "non_member_org"
    assert rules.default_level("journalist") == rules.default_level("") == "tester"


def test_the_email_is_matched_exactly_in_lowercase():
    assert rules.clean_email("  Pat@Example.ORG ") == "pat@example.org"
    assert rules.clean_email("pat+news@example.org") != rules.clean_email("pat@example.org")
    assert rules.clean_email(None) == ""
