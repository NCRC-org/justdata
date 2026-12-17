"""The nightly HubSpot sync copies HubSpot into BigQuery and never writes to HubSpot (Jay, 2026-12-17)."""
import httpx
import pytest

from justdata.apps.hubspot import daily_sync


class FakeJob:
    def result(self):
        return []


class FakeBQ:
    def __init__(self):
        self.queries, self.inserted = [], {}

    def query(self, sql, *a, **k):
        self.queries.append(sql)
        return FakeJob()

    def insert_rows_json(self, table, rows):
        self.inserted.setdefault(table, []).extend(rows)
        return []


class FakeGeocoder:
    def __init__(self, client):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: (None, None)


@pytest.fixture
def run(monkeypatch):
    requests, bq = [], FakeBQ()

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/companies"):
            return httpx.Response(200, json={"results": [{"id": "1", "properties": {"name": "Test CDC", "domain": "cdc.example"}}]})
        return httpx.Response(200, json={"results": [{"id": "9", "properties": {"email": "a@cdc.example"}}]})

    real_client = httpx.Client
    monkeypatch.setattr(daily_sync.httpx, "Client", lambda **k: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(daily_sync, "get_bigquery_client", lambda **k: bq)
    monkeypatch.setattr(daily_sync, "CompanyAddressGeocoder", FakeGeocoder)
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "test-token")
    monkeypatch.setenv("JUSTDATA_PROJECT_ID", "test-project")
    daily_sync.HubSpotDailySync().run()
    return requests, bq


def test_companies_and_contacts_are_still_copied(run):
    _, bq = run
    assert [r["name"] for r in bq.inserted["test-project.hubspot.companies"]] == ["Test CDC"]
    assert [r["email"] for r in bq.inserted["test-project.hubspot.contacts"]] == ["a@cdc.example"]


def test_hubspot_is_only_read(run):
    requests, bq = run
    assert requests and {r.method for r in requests} == {"GET"}
    assert not any("usage_log" in q for q in bq.queries)
