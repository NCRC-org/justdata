#!/usr/bin/env python3
"""
Admin recovery: check, and if needed repair, the JustData admin accounts.

Use it when an admin (an address on ADMIN_EMAILS) can't get into JustData.
For each admin address it reports, and with --apply repairs:

  - Firebase sign-in account: missing, or disabled. --apply re-enables a
    disabled account. A missing account is recreated by signing in with
    Google; the admin role follows from ADMIN_EMAILS on that sign-in.
  - Firestore user record: missing, or a role other than admin. --apply sets
    userType to admin.
  - "Sign out of all devices" (sessionsRevokedAt): reported only. It signs out
    sessions opened before that time; a fresh sign-in works.
  - HubSpot tester box (testing site, since PR #292): reported only, when
    HUBSPOT_ACCESS_TOKEN is set. If it shows unticked, tick it in HubSpot.

Dry run by default; pass --apply to make the changes. Run from the repo root
on a machine with the JustData Firebase credentials in .env
(FIREBASE_CREDENTIALS_JSON), as for the other scripts here.

    python scripts/admin_recovery.py
    python scripts/admin_recovery.py --apply
    python scripts/admin_recovery.py --email someone@ncrc.org          # one address only

Admins can't be deleted by Delete account or by Administration
(main/auth/services/account_deletion.py), so this script is for accidents
outside the app: a disabled account in the Firebase console, an edited user
record, an unticked HubSpot box.
"""

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

env_file = REPO_ROOT / '.env'
if env_file.exists():
    from dotenv import load_dotenv
    load_dotenv(env_file)


def check(email, apply, firebase_auth, db, tester_check=None):
    """Report (and with apply, repair) one admin address. Returns a list of lines."""
    out = [email]
    try:
        record = firebase_auth.get_user_by_email(email)
    except firebase_auth.UserNotFoundError:
        out.append("  sign-in account: none. Sign in with Google to recreate it; the admin role follows.")
        return out
    uid = record.uid
    if record.disabled:
        if apply:
            firebase_auth.update_user(uid, disabled=False)
            out.append("  sign-in account: was disabled, re-enabled")
        else:
            out.append("  sign-in account: DISABLED (run with --apply to re-enable)")
    else:
        out.append("  sign-in account: active")

    ref = db.collection('users').document(uid)
    snap = ref.get()
    doc = snap.to_dict() if snap.exists else None
    role = (doc or {}).get('userType')
    if role != 'admin':
        if apply:
            ref.set({'userType': 'admin'}, merge=True)
            out.append(f"  user record: role was {role or 'missing'}, set to admin")
        else:
            out.append(f"  user record: role is {role or 'missing'} (run with --apply to set admin)")
    else:
        out.append("  user record: admin")
    if doc and doc.get('sessionsRevokedAt'):
        out.append("  signed out of all devices earlier; a fresh sign-in works")

    if tester_check is not None:
        result = tester_check(email)
        if result.authorized:
            out.append("  HubSpot tester box: ticked")
        elif result.reason in ('token_missing', 'hubspot_unavailable'):
            out.append(f"  HubSpot tester box: could not check ({result.reason})")
        else:
            out.append(f"  HubSpot tester box: NOT ticked ({result.reason}). Tick it in HubSpot.")
    return out


def main(argv=None):
    import os
    from firebase_admin import auth as firebase_auth
    from justdata.main.auth import ADMIN_EMAILS
    from justdata.main.auth.services.firebase_client import get_firebase_app, get_firestore_client

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='make the repairs (default: report only)')
    parser.add_argument('--email', help='check one admin address only')
    args = parser.parse_args(argv)

    if not get_firebase_app():
        print("Firebase credentials not found. Set FIREBASE_CREDENTIALS_JSON in .env.")
        return 1
    db = get_firestore_client()
    emails = [args.email] if args.email else list(ADMIN_EMAILS)
    listed = {e.lower() for e in ADMIN_EMAILS}
    if args.email and args.email.lower() not in listed:
        print(f"{args.email} is not on ADMIN_EMAILS; this script only repairs admin accounts.")
        return 1

    tester_check = None
    if os.getenv('HUBSPOT_ACCESS_TOKEN'):
        from justdata.main.auth.services.tester_access import check_tester_access
        tester_check = check_tester_access

    print("Applying repairs." if args.apply else "Report only. Run with --apply to repair.")
    for email in emails:
        print("\n".join(check(email, args.apply, firebase_auth, db, tester_check)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
