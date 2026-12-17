"""Access overlay for the early access sites: testing, and staging when
EARLY_ACCESS_SITE=true (shared/core/environment.py). Where this file says
"testing", read "an early access site".

The external-tester deploy (`justdata-testing`) shows non-staff users exactly
four apps: the three Sight apps and DataExplorer (added 2026-12-08, Jay).
Rather than edit ACCESS_MATRIX, which staging and production share, this overlay rewrites a matrix row at read time, and only when
JUSTDATA_ENV == "testing". Every access check goes through
get_access_row() in main/auth/__init__.py, which calls overlay_row(), so the
route gate, the nav drawer and the /apps launcher cannot disagree.

D2 is resolved (Jad, 2026-10-07): MergerMeter is staff-only on every deploy;
since 2026-10-27 it is admin-only (spec 05 line 2). The overlay does not touch
it; ACCESS_MATRIX already hides it from everyone but admin.

The global staff-only gate (check_privileged_access in main/app.py) reads
testing_gate_admits() below: on the testing deploy it also admits TESTER_ROLES,
and anyone on the exact TESTING_PUBLIC_PATHS.

On the testing deploy, for every non-staff role:
  - apps outside TESTER_APPS resolve to "hidden" (not shown, not even locked)
  - tester gets the four TESTER_APPS as "full", and every other tester role
    gets TESTING_ONLY_APPS (DataExplorer) as "full" (its matrix row elsewhere is
    public_registered's, so production opens nothing for it)
  - for the public roles (not TESTER_ROLES), all four TESTER_APPS resolve to
    "locked": the global gate never lets them open an app, so the drawer,
    launcher and landing roster must not show one as open (LendSight is
    'limited' for public_registered in the matrix)
Staff roles (PRIVILEGED_ROLES) are never touched.

A signed-in public_registered user may also open /apps itself on the testing
deploy (TESTING_REGISTERED_PATHS), to see the locked tools and request access.
"""

from justdata.shared.core.environment import is_early_access_site

# The three Sight apps plus DataExplorer, the premium card (Jay, 2026-12-08).
# ACCESS_MATRIX keeps DataExplorer hidden from every non-staff role, so it is
# open to testers on the testing deploy only. MergerMeter is admin-only (D2,
# then spec 05 line 2) and is not a tester app.
TESTER_APPS = ("lendsight", "bizsight", "branchsight", "dataexplorer")

# Apps whose ACCESS_MATRIX row hides them from members too: on the testing deploy
# every tester role gets them as "full", not only the `tester` role. The Sight
# apps keep whatever the matrix gives member, member_premium and non_member_org.
TESTING_ONLY_APPS = ("dataexplorer",)

# Non-staff roles admitted as external testers. non_member_org is included
# because not every tester org (fair-lending orgs, researchers) is an NCRC member.
# tester (spec 08) is the role sign-in gives an admitted tester; its matrix row
# is public_registered's, so the overlay opens the TESTER_APPS for it.
TESTER_ROLES = ("member", "member_premium", "non_member_org", "tester")


# Paths anyone may open on the testing deploy, matched exactly (never as a
# prefix: "/" as a prefix would exempt every route). The landing page, the
# two pages it and the footer link to, the page a refused sign-in lands on,
# and the verification email's landing page (an unverified account has no
# session). /verify-email is open on every deploy (EXEMPT_PATHS in main/app.py).
TESTING_PUBLIC_PATHS = frozenset({
    "/", "/about", "/contact", "/access-refused", "/email-verified",
    "/account-deleted",   # shown signed out, right after Delete account
    "/access-ended",      # shown signed out, when an access grant has ended
})

# Extra exact paths for a signed-in public_registered user on the testing
# deploy: the launcher, where every tool shows locked with the request-access
# panel. Signed-out visitors stay blocked. Decided by Jad 2026-10-07.
# A signed-in registered user's own account page and its two actions (spec 14).
TESTING_REGISTERED_PATHS = frozenset({"/apps", "/account", "/api/account/profile",
                                      "/api/account/sign-out-everywhere",
                                      "/api/account/delete"})   # Delete account (2026-12-04)


def overlay_row(app_name: str, row: dict, staff_roles) -> dict:
    """Return the matrix row for app_name with the testing overlay applied.

    Outside JUSTDATA_ENV=testing the row is returned unchanged.
    """
    if not is_early_access_site():
        return row
    out = dict(row)
    for role in set(out) | set(TESTER_ROLES):
        if role in staff_roles:
            continue
        if app_name not in TESTER_APPS:
            out[role] = "hidden"
        elif role == "tester" or (app_name in TESTING_ONLY_APPS and role in TESTER_ROLES):
            out[role] = "full"
        elif role not in TESTER_ROLES:
            out[role] = "locked"
    return out


def testing_gate_admits(path: str, user_type: str, signed_in: bool = False) -> bool:
    """True if the global staff-only gate should let this request through
    because of the testing deploy: a tester role (TESTER_ROLES), an exact
    TESTING_PUBLIC_PATHS match for anyone, or an exact TESTING_REGISTERED_PATHS
    match for a signed-in public_registered user. Always False off the testing
    deploy, so staging and production keep the staff-only gate unchanged.
    Routes still apply their own require_access checks after this.
    """
    if not is_early_access_site():
        return False
    if path in TESTING_PUBLIC_PATHS or user_type in TESTER_ROLES:
        return True
    return signed_in and user_type == "public_registered" and path in TESTING_REGISTERED_PATHS


def is_tester(user_type: str) -> bool:
    """A tester role on the testing deploy (can open the four tester apps)."""
    return is_early_access_site() and user_type in TESTER_ROLES


# Testing site: every session must have passed the tester check (spec 08
# addendum, 2026-12-01). login.py stamps the session user when it admits
# someone; a session without the stamp (opened before the check covered staff)
# or a token for a different user than the stamped session is signed out.
TESTER_STAMP = "tester_checked_at"


def testing_session_ok(user: dict, session_user: dict) -> bool:
    """On the testing deploy, True only if the stamped session belongs to
    this user. Always True elsewhere."""
    if not is_early_access_site() or not user:
        return True
    stamped = session_user or {}
    return bool(stamped.get(TESTER_STAMP)) and stamped.get("uid") == user.get("uid")

