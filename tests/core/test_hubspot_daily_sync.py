"""The nightly HubSpot sync copies HubSpot into BigQuery and never writes to HubSpot (Jay, 2026-12-17).

Each table is replaced by one load job, so readers never see it empty or half filled, and a
copy that is empty or sharply smaller is refused with the old table kept."""
import httpx
import pytest

from justdata.apps.hubspot import daily_sync


class FakeJob:
    def __init__(self, rows=None, error=None):
        self._rows, self._error = rows or [], error

    def result(self):
        if self._error:
            raise self._error
        return self._rows


class FakeBQ:
    def __init__(self, counts=None, load_error=None):
        self.counts = counts or {}
        self.load_error = load_error
        self.queries, self.loaded, self.configs = [], {}, {}

    def query(self, sql, *a, **k):
        self.queries.append(sql)
        for table, n in self.counts.items():
            if f"`{table}`" in sql and "COUNT(*)" in sql:
                return FakeJob([{"n": n}])
        return FakeJob([{"n": 0}])

    def load_table_from_json(self, rows, table, job_config=None):
        self.configs[table] = job_config
        if self.load_error:
            return FakeJob(error=self.load_error)
        self.loaded[table] = list(rows)
        return FakeJob()

    def insert_rows_json(self, table, rows):  # the old non-atomic path must never be used
        raise AssertionError("rows must be replaced by a load job, not streamed in")


class FakeGeocoder:
    def __init__(self, client):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: (None, None)


def run_sync(monkeypatch, bq, n_companies=1, n_contacts=1):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/companies"):
            results = [{"id": str(i), "properties": {"name": f"Test CDC {i}", "domain": "cdc.example"}} for i in range(n_companies)]
        else:
            results = [{"id": str(i), "properties": {"email": f"a{i}@cdc.example"}} for i in range(n_contacts)]
        return httpx.Response(200, json={"results": results})

    real_client = httpx.Client
    monkeypatch.setattr(daily_sync.httpx, "Client", lambda **k: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(daily_sync, "get_bigquery_client", lambda **k: bq)
    monkeypatch.setattr(daily_sync, "CompanyAddressGeocoder", FakeGeocoder)
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "test-token")
    monkeypatch.setenv("JUSTDATA_PROJECT_ID", "test-project")
    daily_sync.HubSpotDailySync().run()
    return requests


@pytest.fixture
def run(monkeypatch):
    bq = FakeBQ()
    return run_sync(monkeypatch, bq), bq


def test_companies_and_contacts_are_still_copied(run):
    _, bq = run
    assert [r["name"] for r in bq.loaded["test-project.hubspot.companies"]] == ["Test CDC 0"]
    assert [r["email"] for r in bq.loaded["test-project.hubspot.contacts"]] == ["a0@cdc.example"]


def test_hubspot_is_only_read(run):
    requests, bq = run
    assert requests and {r.method for r in requests} == {"GET"}
    assert not any("usage_log" in q for q in bq.queries)


def test_tables_are_replaced_by_one_load_job_with_the_current_schema(run):
    _, bq = run
    assert not any("TRUNCATE" in q.upper() or "DELETE" in q.upper() for q in bq.queries)
    for table, schema in (("companies", daily_sync.COMPANIES_SCHEMA), ("contacts", daily_sync.CONTACTS_SCHEMA)):
        cfg = bq.configs[f"test-project.hubspot.{table}"]
        assert cfg.write_disposition == "WRITE_TRUNCATE"
        assert cfg.create_disposition == "CREATE_NEVER"
        assert not cfg.autodetect
        assert [(f.name, f.field_type, f.mode) for f in cfg.schema] == schema
    # the live column order, so the replace does not reorder the table
    assert [f.name for f in bq.configs["test-project.hubspot.companies"].schema][:11] == [
        "hubspot_company_id", "name", "domain", "membership_status", "current_membership_status",
        "city", "state", "country", "industry", "phone", "synced_at",
    ]


def test_row_keys_match_the_schema(run):
    _, bq = run
    for table, schema in (("companies", daily_sync.COMPANIES_SCHEMA), ("contacts", daily_sync.CONTACTS_SCHEMA)):
        row = bq.loaded[f"test-project.hubspot.{table}"][0]
        assert set(row) == {n for n, _, _ in schema}


def test_load_failure_exits_with_error_and_attempts_nothing_else_destructive(monkeypatch, caplog):
    bq = FakeBQ(load_error=RuntimeError("quota exceeded"))
    with pytest.raises(RuntimeError, match="sync failed"):
        run_sync(monkeypatch, bq)
    assert bq.loaded == {}
    assert not any("TRUNCATE" in q.upper() for q in bq.queries)
    assert "old table kept" in caplog.text


def test_zero_rows_is_refused_and_old_table_kept(monkeypatch):
    bq = FakeBQ(counts={"test-project.hubspot.companies": 500, "test-project.hubspot.contacts": 900})
    with pytest.raises(RuntimeError, match="0 rows"):
        run_sync(monkeypatch, bq, n_companies=0, n_contacts=0)
    assert bq.loaded == {} and not bq.configs


def test_sharp_drop_is_refused_but_other_table_still_updates(monkeypatch):
    bq = FakeBQ(counts={"test-project.hubspot.companies": 100, "test-project.hubspot.contacts": 3})
    with pytest.raises(RuntimeError, match="under 80%"):
        run_sync(monkeypatch, bq, n_companies=79, n_contacts=3)
    assert "test-project.hubspot.companies" not in bq.loaded
    assert len(bq.loaded["test-project.hubspot.contacts"]) == 3


def test_exactly_eighty_percent_is_accepted(monkeypatch):
    bq = FakeBQ(counts={"test-project.hubspot.companies": 100, "test-project.hubspot.contacts": 1})
    run_sync(monkeypatch, bq, n_companies=80)
    assert len(bq.loaded["test-project.hubspot.companies"]) == 80


def test_growth_is_accepted(monkeypatch):
    bq = FakeBQ(counts={"test-project.hubspot.companies": 10, "test-project.hubspot.contacts": 1})
    run_sync(monkeypatch, bq, n_companies=25)
    assert len(bq.loaded["test-project.hubspot.companies"]) == 25
