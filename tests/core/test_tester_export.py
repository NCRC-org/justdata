"""Testers can download reports (Excel and PDF) like members.

The tester agreement lets testers share PDF and Excel reports inside their own
organization, so the three Sight apps must show and serve both downloads.
"""
from justdata.main.auth import FEATURE_PERMISSIONS


def test_tester_can_export_excel_and_pdf():
    perms = FEATURE_PERMISSIONS['tester']
    assert perms['can_export'] is True
    assert 'excel' in perms['export_formats']
    assert 'pdf' in perms['export_formats']


def test_tester_keeps_registered_user_limits_otherwise():
    tester = FEATURE_PERMISSIONS['tester']
    registered = FEATURE_PERMISSIONS['public_registered']
    for key in ('geographic_limit', 'max_counties', 'ai_reports'):
        assert tester[key] == registered[key]


def test_public_users_still_cannot_export():
    assert FEATURE_PERMISSIONS['public_anonymous']['can_export'] is False
    assert FEATURE_PERMISSIONS['public_registered']['can_export'] is False
