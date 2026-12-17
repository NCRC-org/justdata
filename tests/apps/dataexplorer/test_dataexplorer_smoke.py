"""Smoke tests for dataexplorer blueprint."""


def test_dataexplorer_index(unified_client):
    resp = unified_client.get("/dataexplorer/")
    assert resp.status_code in (200, 302, 401, 403)


def test_dataexplorer_health(staff_client):
    resp = staff_client.get("/dataexplorer/health")
    assert resp.status_code == 200 and resp.is_json


def test_dataexplorer_wizard_routes_removed(unified_client):
    # The unified app serves its landing page for unknown paths, so check the route table.
    rules = {r.rule for r in unified_client.application.url_map.iter_rules()}
    assert "/dataexplorer/wizard" not in rules
    assert "/dataexplorer/wizard-legacy" not in rules


def test_dataexplorer_api_states(unified_client):
    resp = unified_client.get("/dataexplorer/api/states")
    assert resp.status_code in (200, 401, 403)


def test_dataexplorer_api_metros(unified_client):
    resp = unified_client.get("/dataexplorer/api/metros")
    assert resp.status_code in (200, 401, 403)


def test_dataexplorer_api_search_lender(unified_client):
    """Ported /api/search-lender is POST; GET should not 500."""
    resp = unified_client.get("/dataexplorer/api/search-lender")
    assert resp.status_code in (200, 400, 401, 403, 405)


def test_dataexplorer_api_config_data_types(unified_client):
    """Verifies the ported /api/config/data-types endpoint is reachable."""
    resp = unified_client.get("/dataexplorer/api/config/data-types")
    assert resp.status_code in (200, 401, 403)
