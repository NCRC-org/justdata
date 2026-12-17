"""What each role may download (FEATURE_PERMISSIONS, enforced by export_gate).

Testers can download reports (Excel, PDF and PowerPoint) like members: the tester
agreement lets them share PDF and Excel reports inside their own organization,
so the three Sight apps must show and serve both downloads (#289). Public users
still cannot export.

The table below is the rule. Each Sight app's /download refuses on the server
any format the role's export_formats doesn't list; before export_gate,
BranchSight checked app access only and served CSV and JSON to testers and
members. A ZIP is the workbook plus the PDF, so it needs both.
"""
import time
import io

import pytest

from justdata.main.auth import FEATURE_PERMISSIONS
from justdata.main.auth.export_gate import export_refusal

FORMATS = ("excel", "pdf", "zip", "csv", "json", "powerpoint")
NONE = set()
OFFICE = {"excel", "pdf", "zip", "powerpoint"}

EXPECTED = {
    "public_anonymous": NONE,
    "public_registered": NONE,
    "tester": OFFICE,
    "member": OFFICE,
    "member_premium": OFFICE | {"csv"},
    "non_member_org": OFFICE | {"csv"},
    "staff": OFFICE | {"csv", "json"},
    "senior_executive": OFFICE | {"csv", "json"},
    "admin": OFFICE | {"csv", "json"},
}


def test_every_role_is_pinned():
    assert set(EXPECTED) == set(FEATURE_PERMISSIONS)


@pytest.mark.parametrize("role", sorted(EXPECTED))
def test_what_each_role_may_download(role):
    allowed = {f for f in FORMATS if export_refusal(FEATURE_PERMISSIONS[role], f) is None}
    assert allowed == EXPECTED[role]


def test_tester_can_export_excel_pdf_and_powerpoint():
    perms = FEATURE_PERMISSIONS["tester"]
    assert perms["can_export"] is True
    assert perms["export_formats"] == ["excel", "pdf", "powerpoint"]


def test_tester_keeps_registered_user_limits_otherwise():
    tester = FEATURE_PERMISSIONS["tester"]
    registered = FEATURE_PERMISSIONS["public_registered"]
    for key in ("geographic_limit", "max_counties", "ai_reports"):
        assert tester[key] == registered[key]


def test_request_spellings():
    perms = FEATURE_PERMISSIONS["tester"]
    assert export_refusal(perms, "xlsx") is None
    assert export_refusal(perms, "ZIP") is None
    assert export_refusal(FEATURE_PERMISSIONS["public_registered"], "pdf")


def test_gate_script_checks_the_tester_role():
    """A HubSpot-admitted public user holds `tester`; the live gate check must
    accept that role, with the same route table as member on testing."""
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "scripts/check_tester_gate.py"
    spec = importlib.util.spec_from_file_location("check_tester_gate", path)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    assert gate.EXPECTED["tester"] == gate.EXPECTED["member"]
    assert gate.EXPECTED["tester"]["/lendsight/"] == "open"


# ---- On the server: BranchSight, the route that had no format check ---------

RESULT = {
    "metadata": {"counties": ["Lowndes County, Alabama"], "years": [2024, 2025]},
    "ai_insights": {"key_findings": "Text.", "table_narratives": {}},
    "report_data": {
        "summary": [{"Variable": "Total Branches", "2024": 4, "2025": 4, "Net Change": 0}],
        "by_bank": [], "by_county": [], "trends": [],
        "raw_data": [{"bank_name": "A BANK", "year": "2025", "uninumbr": "1", "lmict": 1, "mmct": 1}],
        "hhi": {"hhi": 5000.0, "year": 2025}, "hhi_by_year": [{"year": 2025, "hhi_value": 5000.0}],
    },
}


@pytest.fixture
def branchsight(monkeypatch):
    from justdata.main.app import create_app
    import justdata.apps.branchsight.blueprint as bp
    import justdata.apps.branchsight.pdf_report as pdf
    monkeypatch.setenv("JUSTDATA_ENV", "testing")
    monkeypatch.setattr(bp, "get_analysis_result_by_job_id", lambda job_id: RESULT)
    monkeypatch.setattr(pdf, "generate_branchsight_pdf", lambda *a: io.BytesIO(b"%PDF-1.4"))
    app = create_app()
    app.config["TESTING"] = True

    def client_as(role):
        c = app.test_client()
        with c.session_transaction() as s:
            s["user_type"] = role
            s["firebase_user"] = {"tester_checked_at": int(time.time()), "uid": "t", "email": "t@example.org", "email_verified": True}
        return c
    return client_as


@pytest.mark.parametrize("role", ["tester", "member", "staff"])
def test_branchsight_serves_only_the_roles_formats(branchsight, role):
    c = branchsight(role)
    for fmt in ("excel", "pdf", "csv", "json"):
        code = c.get(f"/branchsight/download?format={fmt}&job_id=x").status_code
        assert (code == 200) == (fmt in EXPECTED[role]), (role, fmt, code)


def test_an_unknown_format_is_left_to_the_route():
    """Not an export at all: the route answers 400 with the valid formats."""
    assert export_refusal(FEATURE_PERMISSIONS["tester"], "docx") is None
    assert export_refusal(FEATURE_PERMISSIONS["public_registered"], "docx")
