"""
Auth login / session routes.

Routes:
- GET  /status              — Current authentication status, user, permissions
- POST /login               — Store user session after Firebase frontend auth
- POST /logout              — Clear user session
- GET  /verification-status — Email-verification state for the current user
- POST /email-verified      — Called after user verifies email; updates user type
"""

import time
from datetime import datetime
from firebase_admin import auth as firebase_auth
from flask import Blueprint, request, jsonify, session

from justdata.main.auth.services.firebase_client import (
    get_firebase_app,
    get_firestore_client,
    verify_firebase_token,
    get_user_doc,
)
from justdata.main.auth import (
    get_current_user,
    set_session_user,
    clear_session_user,
    get_user_type,
    set_user_type,
    get_user_permissions,
    get_visible_apps,
    get_tier_info,
    create_or_update_user_doc,
    determine_user_type,
    log_activity,
    is_allowlisted_email,
    ADMIN_EMAILS,
)
from justdata.main.auth.access_overlay import TESTER_STAMP, is_early_access_site
from justdata.main.auth.session_keys import clear_app_session
from justdata.main.auth.session_revocation import is_revoked

login_bp = Blueprint("auth_login", __name__)


def _refusal_response(admission, email):
    """The 403 a refused testing-site sign-in gets, with the page the browser goes to."""
    from justdata.main.access_grants.admission import PAGE_ENDED, PAGE_UNAVAILABLE
    from justdata.main.access_grants.session_check import remember_ended
    if admission.page == PAGE_ENDED:
        remember_ended(session, admission.ended_on)
        redirect = '/access-ended'
        reason = PAGE_ENDED
    else:
        reason = 'unavailable' if admission.page == PAGE_UNAVAILABLE else 'not_listed'
        staff = '&who=staff' if email.lower().endswith('@ncrc.org') else ''
        redirect = f'/access-refused?reason={reason}{staff}'
    return jsonify({
        'error': 'Not on the early access list',
        'code': 'tester_not_authorized',
        'reason': reason,
        'redirect': redirect,
    }), 403


@login_bp.route('/status', methods=['GET'])
def auth_status():
    """Get current authentication status and user info."""
    user = get_current_user()
    user_type = get_user_type()
    permissions = get_user_permissions(user_type)

    # Get loginCount from Firestore for first-time user detection
    login_count = None
    if user and user.get('uid'):
        user_doc = get_user_doc(user.get('uid'))
        if user_doc:
            login_count = user_doc.get('loginCount', 0)

    return jsonify({
        'authenticated': user is not None,
        'user': user,
        'user_type': user_type,
        'permissions': permissions,
        'visible_apps': get_visible_apps(user_type),
        'tier_info': get_tier_info(user_type),
        'login_count': login_count
    })


@login_bp.route('/login', methods=['POST'])
def auth_login():
    """
    Store user session after Firebase frontend authentication.
    Creates or updates user document in Firestore.
    """
    data = request.get_json()
    if not data:
        return jsonify({'error': 'No data provided'}), 400

    id_token = data.get('idToken')
    user_data = data.get('user', {})

    if not id_token:
        return jsonify({'error': 'No ID token provided'}), 400

    # Verify the token (requires Firebase Admin credentials in env)
    if not get_firebase_app():
        return jsonify({
            'error': 'Server configuration error: Firebase credentials not set.',
            'code': 'firebase_not_configured',
            'hint': 'Set FIREBASE_CREDENTIALS_JSON or FIREBASE_CREDENTIALS in .env (Firebase Console → Project settings → Service accounts → Generate new private key).'
        }), 503
    decoded = verify_firebase_token(id_token)
    if not decoded:
        return jsonify({'error': 'Invalid or expired token'}), 401
    # Issued before the user signed out of all devices (spec 14): the browser
    # must sign in again. auth.js signs Firebase out on this code.
    if is_revoked(decoded.get('uid'), decoded.get('iat')):
        clear_session_user()
        return jsonify({'error': 'Signed out on all devices', 'code': 'session_revoked'}), 401

    # Create or update user in Firestore
    uid = decoded.get('uid')
    email = decoded.get('email')
    display_name = user_data.get('displayName', decoded.get('name', ''))
    photo_url = user_data.get('photoURL', decoded.get('picture'))
    email_verified = decoded.get('email_verified', False)
    auth_provider = decoded.get('firebase', {}).get('sign_in_provider', 'unknown')
    organization = user_data.get('organization')
    first_name = user_data.get('firstName')
    last_name = user_data.get('lastName')

    firestore_user = create_or_update_user_doc(
        uid=uid,
        email=email,
        display_name=display_name,
        photo_url=photo_url,
        email_verified=email_verified,
        auth_provider=auth_provider,
        organization=organization,
        first_name=first_name,
        last_name=last_name
    )

    user_type = firestore_user.get('userType', 'public_registered')

    # A password account proves nothing about the address until it is
    # verified (email_verified comes from the signed Firebase token). Until
    # then it gets no session: on every deploy for an admin address, and on the testing site for anyone not staff,
    # before the tester list is checked.
    if auth_provider == 'password' and not email_verified and (
            is_allowlisted_email(email) or is_early_access_site()):
        clear_session_user()
        print(f"[auth] email not verified uid={uid}")
        return jsonify({
            'error': 'Email not verified',
            'code': 'email_not_verified',
            'redirect': '/verify-email',
        }), 403

    # Testing site: every sign-in is admitted by an active access grant or by the HubSpot tester check, staff
    # included; an ncrc.org address alone admits no one (spec 08 addendum, 2026-12-01). The role still comes
    # from the verified domain and the lists. A refusal keeps the Firebase account and the user record, and
    # opens no session. The two ADMIN_EMAILS accounts are admitted on a verified email only when the HubSpot
    # check itself fails. The rule is access_grants.rules.decide.
    tester_checked_at = None
    admission = None
    if is_early_access_site():
        # Imported here: access_grants imports this package, so a top-level import would be circular.
        from justdata.main.access_grants.admission import admit
        admin_fallback = bool(email_verified) and email.lower() in {e.lower() for e in ADMIN_EMAILS}
        admission = admit(uid, email, email_verified, firestore_user, user_type, admin_fallback=admin_fallback)
        if not admission.admitted:
            clear_session_user()
            return _refusal_response(admission, email)
        user_type = admission.user_type
        tester_checked_at = int(time.time())

    # Store user in session
    user = {
        'uid': uid,
        'email': email,
        'name': display_name or email.split('@')[0],
        'picture': photo_url,
        'email_verified': email_verified,
        'provider': auth_provider,
        'signed_in_at': int(time.time()),
    }
    if tester_checked_at:
        # Testing site: this session passed the tester check (see TESTER_STAMP).
        user[TESTER_STAMP] = tester_checked_at
    if admission and admission.grant_ends:
        # Opened by an access grant: the session stops when the grant does (access_grants/session_check.py).
        from justdata.main.access_grants.session_keys import STAMP_CHECKED, STAMP_ENDS
        user[STAMP_ENDS], user[STAMP_CHECKED] = admission.grant_ends, tester_checked_at
    # A new sign-in starts with no page state from whoever used this browser
    # before (BZ-022).
    clear_app_session()
    set_session_user(user)

    set_user_type(user_type)

    # Log login activity
    log_activity(uid, email, 'login', metadata={'authProvider': auth_provider})

    # Check if user needs to verify email (for @ncrc.org email/password users)
    needs_verification = (
        email.lower().endswith('@ncrc.org') and
        auth_provider == 'password' and
        not email_verified
    )

    # Check if user needs to provide organization (non-NCRC users without org)
    needs_organization = firestore_user.get('needsOrganization', False)
    # Also check if organization is empty for non-NCRC users
    if not email.lower().endswith('@ncrc.org') and not firestore_user.get('organization'):
        needs_organization = True

    return jsonify({
        'success': True,
        'user': user,
        'user_type': user_type,
        'permissions': get_user_permissions(user_type),
        'needs_email_verification': needs_verification,
        'needs_organization': needs_organization,
        'organization': firestore_user.get('organization')
    })


@login_bp.route('/logout', methods=['POST'])
def auth_logout():
    """Clear user session on logout."""
    clear_session_user()
    return jsonify({
        'success': True,
        'message': 'Logged out successfully'
    })


@login_bp.route('/verification-status', methods=['GET'])
def get_verification_status():
    """
    Get current user's email verification status.
    Returns whether the user needs to verify their email for full access.
    """
    user = get_current_user()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401

    email = user.get('email', '')
    email_verified = user.get('email_verified', False)
    auth_provider = user.get('provider', 'unknown')

    # Determine if user needs verification
    is_ncrc_email = email.lower().endswith('@ncrc.org')
    is_email_password = auth_provider == 'password'
    needs_verification = is_ncrc_email and is_email_password and not email_verified

    # Get current and potential user type
    current_type = get_user_type()
    potential_type = 'staff' if is_ncrc_email and email_verified else current_type

    return jsonify({
        'email': email,
        'email_verified': email_verified,
        'auth_provider': auth_provider,
        'needs_verification': needs_verification,
        'is_ncrc_email': is_ncrc_email,
        'current_user_type': current_type,
        'potential_user_type': potential_type,
        'message': 'Verify your email to get staff access' if needs_verification else None
    })


@login_bp.route('/email-verified', methods=['POST'])
def handle_email_verified():
    """
    Called after user verifies their email.
    Updates their user type if they're @ncrc.org.
    """
    user = get_current_user()
    if not user:
        return jsonify({'error': 'Not authenticated'}), 401

    uid = user.get('uid')
    email = user.get('email', '')
    auth_provider = user.get('provider', 'unknown')

    if not uid:
        return jsonify({'error': 'Missing user ID'}), 400

    # Read the flag from Firebase itself; the caller's word is not enough
    if not get_firebase_app():
        return jsonify({'error': 'Authentication service not available'}), 503
    try:
        record = firebase_auth.get_user(uid)
    except firebase_auth.UserNotFoundError:
        return jsonify({'error': 'Not authenticated'}), 401
    if not record.email_verified:
        return jsonify({'error': 'Email not verified', 'email_verified': False}), 403
    email = record.email or email

    db = get_firestore_client()
    if not db:
        return jsonify({'error': 'Database not available'}), 500

    try:
        # Update user document
        user_ref = db.collection('users').document(uid)
        update_data = {
            'emailVerified': True,
            'emailVerifiedAt': datetime.utcnow()
        }

        # If @ncrc.org user, upgrade to staff
        if email.lower().endswith('@ncrc.org'):
            new_type = determine_user_type(email, True, auth_provider=auth_provider)
            update_data['userType'] = new_type

            # Update session
            set_user_type(new_type)

            # Log the upgrade
            log_activity(uid, email, 'email_verified_upgrade', metadata={
                'new_user_type': new_type
            })
        else:
            new_type = get_user_type()

        user_ref.update(update_data)

        # Update session user
        session_user = session.get('firebase_user', {})
        session_user['email_verified'] = True
        set_session_user(session_user)

        return jsonify({
            'success': True,
            'user_type': new_type,
            'permissions': get_user_permissions(new_type),
            'message': 'Email verified successfully!' + (
                ' You now have staff access.' if email.lower().endswith('@ncrc.org') else ''
            )
        })

    except Exception as e:
        print(f"Error handling email verification: {e}")
        return jsonify({'error': str(e)}), 500
