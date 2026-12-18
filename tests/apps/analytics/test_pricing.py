"""The Pricing tab's data layer (analytics/bq/queries/pricing.py).

Rows are plain dicts, so nothing here needs BigQuery. Windows are days back from
a fixed "now"; an original run is a usage_log row with no cache hit and no error.
"""
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from justdata.apps.analytics.bq.queries import costs, pricing as P

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[3] / "justdata" / "apps" / "analytics"
TIB = 1024 ** 4


def row(app="lendsight", days_ago=1.0, bq=0.1, ai=0.2, env="testing", cache_hit=False, error=None,
        params=None, user_type="staff", queries=5, ai_calls=4):
    p = dict(params or {"counties": "Montgomery County, MD", "years": [2023, 2024]})
    p["measured"] = {"bytes_billed": int(bq / 6.25 * TIB), "queries": queries, "ai_calls": ai_calls,
                     "input_tokens": 1000 * ai_calls, "output_tokens": 200 * ai_calls}
    return {"timestamp": NOW - timedelta(days=days_ago), "app_name": app, "user_type": user_type,
            "parameters": json.dumps(p), "response_time_ms": 20000, "bigquery_cost_usd": bq,
            "ai_cost_usd": ai, "cache_hit": cache_hit, "error_message": error, "env": env}


def build(rows, ai_rows=(), jobs=None, **kw):
    kw.setdefault("billing", P._not_connected("no export"))
    kw.setdefault("anthropic", lambda by_model: P._not_connected("no key"))
    return P.build_pricing(list(rows), list(ai_rows), jobs, kw.pop("env", "all"), now=NOW, **kw)


# ---------------------------------------------------------------- windows and averages

def test_windows_are_days_back_from_now_and_nest():
    data = build([row(days_ago=5), row(days_ago=45), row(days_ago=75), row(days_ago=95)])
    s = data["summary"]["lendsight"]
    assert [s[w]["runs"] for w in ("30", "60", "90")] == [1, 2, 3]
    assert data["windows"] == [30, 60, 90]


def test_averages_use_original_runs_only():
    rows = [row(bq=0.2, ai=0.4), row(bq=0.4, ai=0.6),
            row(bq=9, ai=9, cache_hit=True),          # a cache hit is not a build
            row(bq=9, ai=9, error="boom")]            # a failed run is not a report
    w = build(rows)["summary"]["lendsight"]["30"]
    assert w["runs"] == 2 and w["measured_runs"] == 2
    assert w["bq_usd"] == pytest.approx(0.6) and w["ai_usd"] == pytest.approx(1.0)
    assert w["avg_bq_usd"] == pytest.approx(0.3) and w["avg_ai_usd"] == pytest.approx(0.5)
    assert w["avg_total_usd"] == pytest.approx(0.8) and w["total_usd"] == pytest.approx(1.6)


def test_flat_estimates_are_counted_but_never_in_dollars():
    rows = [row(bq=2.0, ai=0.3, days_ago=1), row(bq=3.0, ai=0.5, days_ago=2),   # the flat placeholder pairs
            row(bq=0.1, ai=0.2, days_ago=5),                                    # a measured run
            row(bq=0.1, ai=0.2, days_ago=40)]                                   # before measuring began (Dec 2)
    w = build(rows)["summary"]["lendsight"]["90"]
    assert w["runs"] == 4 and w["estimated_runs"] == 3 and w["measured_runs"] == 1
    assert w["bq_usd"] == pytest.approx(0.1) and w["ai_usd"] == pytest.approx(0.2)
    assert w["complete"]["runs"] == 1 and w["complete"]["estimated_runs"] == 0
    flat = [r for r in build(rows)["runs"] if r["bq_usd"] in (2.0, 3.0)]
    assert flat and all(r["measured"] is False for r in flat)


def test_estimate_rows_do_not_move_the_averages():
    measured = row(bq=0.3, ai=0.5, days_ago=1)
    est = row(bq=2.0, ai=0.3, days_ago=2)
    w = build([measured, est])["summary"]["lendsight"]["30"]
    assert w["estimated_runs"] == 1 and w["measured_runs"] == 1
    assert w["avg_bq_usd"] == pytest.approx(0.3) and w["total_usd"] == pytest.approx(0.8)


def test_combined_is_the_sum_of_the_apps():
    rows = [row("lendsight", bq=0.1, ai=0.2), row("bizsight", bq=0.01, ai=0.3),
            row("dataexplorer", bq=1.0, ai=0.0), row("mergermeter", bq=0.5, ai=0.0)]
    s = build(rows)["summary"]
    for field in ("runs", "bq_usd", "ai_usd", "total_usd"):
        assert s["combined"]["30"][field] == pytest.approx(
            sum(s[a]["30"][field] for a in build(rows)["apps"]))
    assert s["combined"]["30"]["runs"] == 4


def test_env_is_carried_on_each_run_and_the_loader_reads_the_right_dataset():
    seen = []

    class Result:
        def __init__(self, rows):
            self._rows = rows

        def result(self):
            return self._rows

    def runner(client, sql, values):
        seen.append(re.search(r"justdata-ncrc\.(\w+)\.usage_log", sql).group(1))
        return Result([])

    P.load_usage_rows(None, "testing", runner=runner)
    assert seen == ["cache_testing"]
    seen.clear()
    P.load_usage_rows(None, "production", runner=runner)
    assert seen == ["cache"]
    seen.clear()
    P.load_usage_rows(None, "all", runner=runner)
    assert sorted(seen) == ["cache", "cache_staging", "cache_testing"]
    runs = build([row(env="production"), row(env="testing")])["runs"]
    assert sorted(r["env"] for r in runs) == ["production", "testing"]
    assert P.clean_env("nonsense") == "all" and P.clean_env("Testing") == "testing"


def test_every_query_binds_values_and_reads_only():
    for name in ("pricing_usage_runs.sql", "pricing_ai_calls.sql", "pricing_jobs_total.sql",
                 "pricing_billing_export.sql"):
        sql = (ROOT / "sql_templates" / name).read_text()
        assert re.match(r"\s*(--[^\n]*\n\s*)*(WITH|SELECT)\b", sql, re.I), name
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|CREATE|DROP|MERGE)\b", sql, re.I), name


# ---------------------------------------------------------------- complete reports

def test_complete_reports_need_ai_for_the_ai_apps_and_nothing_for_the_rest():
    rows = [row("lendsight", bq=0.1, ai=0.3), row("lendsight", bq=0.1, ai=0.0),
            row("bizsight", bq=0.01, ai=0.2), row("bizsight", bq=0.01, ai=0.0),
            row("dataexplorer", bq=1.0, ai=0.0), row("branchmapper", bq=0.01, ai=0.0),
            row("mergermeter", bq=0.5, ai=0.0)]
    data = build(rows)
    assert data["apps_with_ai"] == ["lendsight", "bizsight", "branchsight"]
    s = data["summary"]
    ls = s["lendsight"]["30"]
    assert ls["runs"] == 2 and ls["complete"]["runs"] == 1
    assert ls["complete"]["avg_total_usd"] == pytest.approx(0.4)      # the run without AI is excluded
    assert ls["avg_total_usd"] == pytest.approx(0.25)                 # the all-runs figure keeps it
    assert ls["runs_with_ai"] == 1 and ls["share_with_ai"] == pytest.approx(0.5)
    assert ls["avg_ai_usd_when_ai"] == pytest.approx(0.3)
    assert s["dataexplorer"]["30"]["complete"]["runs"] == 1
    assert s["dataexplorer"]["30"]["complete"]["note"] == "no AI narratives"
    assert s["branchmapper"]["30"]["complete"]["note"] == "no AI narratives"
    assert "no AI narratives" in s["mergermeter"]["30"]["complete"]["note"]
    assert s["combined"]["30"]["complete"]["runs"] == 5               # the two runs without AI are left out


def test_median_p90_and_max():
    rows = [row("dataexplorer", bq=v, ai=0.0) for v in (1, 2, 3, 4, 10)]
    w = build(rows)["summary"]["dataexplorer"]["30"]["complete"]
    assert w["median_total_usd"] == pytest.approx(3)
    assert w["max_total_usd"] == pytest.approx(10)
    assert w["p90_total_usd"] == pytest.approx(P.percentile([1, 2, 3, 4, 10], 0.9)) == pytest.approx(7.6)


def test_runs_list_and_top_runs():
    rows = [row(bq=0.1 * i, ai=0.0, days_ago=i, app="dataexplorer") for i in range(1, 13)]
    data = build(rows)
    stamps = [r["timestamp"] for r in data["runs"]]
    assert stamps == sorted(stamps, reverse=True)
    assert len(data["top_runs"]) == 10
    assert data["top_runs"][0]["total_usd"] >= data["top_runs"][-1]["total_usd"]
    first = data["runs"][0]
    assert set(first) == {"timestamp", "app", "env", "area", "years", "user_group", "queries", "tib_billed",
                          "bq_usd", "ai_calls", "input_tokens", "output_tokens", "ai_usd", "total_usd",
                          "seconds", "measured"}
    assert first["area"] == "Montgomery County, MD" and first["years"] == "2023–2024"


def test_runs_list_is_capped_at_500():
    assert len(build([row(days_ago=1 + i / 1000) for i in range(620)])["runs"]) == 500


# ---------------------------------------------------------------- AI detail

def ai(model="claude-opus-5-5", app="lendsight", rtype="key_findings", calls=2, inp=2000, out=500, usd=0.05,
       day=date(2026, 12, 10)):
    return {"day": day, "model": model, "app_name": app, "report_type": rtype, "calls": calls,
            "input_tokens": inp, "output_tokens": out, "cost_usd": usd}


def test_ai_detail_by_model_and_section():
    d = build([row()], [ai(), ai(model="claude-haiku-5-5", rtype="table_narratives", usd=0.01),
                        ai(app="bizsight", usd=0.5)])["detail"]
    ls = d["lendsight"]
    assert {m["model"] for m in ls["models"]} == {"claude-opus-5-5", "claude-haiku-5-5"}
    opus = next(m for m in ls["models"] if m["model"] == "claude-opus-5-5")
    assert (opus["price_input_per_m"], opus["price_output_per_m"]) == (4.0, 20.0)
    assert {t["report_type"] for t in ls["report_types"]} == {"key_findings", "table_narratives"}
    assert d["combined"]["models"][0]["cost_usd"] == pytest.approx(0.55)
    assert ls["bq"]["queries"] == 5 and ls["bq"]["tib_billed"] > 0


def test_assumptions_mark_verified_prices():
    a = build([row()], [ai(), ai(model="claude-sonnet-5", usd=0.01)])["assumptions"]
    assert a["bq_usd_per_tib"] == 6.25 and a["pricing_as_of"] == "2026-12-12"
    assert a["verify"] == ["claude-sonnet-5"]          # Opus and Haiku match Anthropic's cost report
    assert a["ai_pricing"]["claude-opus-5-5"] == {"input": 4.0, "output": 20.0}


def test_ai_query_counts_distinct_calls():
    sql = (ROOT / "sql_templates" / "pricing_ai_calls.sql").read_text()
    assert "SELECT DISTINCT" in sql
    for col in ("timestamp", "model", "input_tokens", "output_tokens", "app_name", "report_type"):
        assert col in sql.split("FROM (")[1].split(")")[0]


# ---------------------------------------------------------------- reconciliation

def test_bigquery_reconciliation_and_not_connected_states():
    jobs = {"billed": int(10 / 6.25 * TIB)}
    rec = build([row(bq=2.5, ai=0.1)], [ai()], jobs)["reconciliation"]
    bq = rec["bigquery"]
    assert bq["logged_usd"] == pytest.approx(2.5) and bq["jobs_list_usd"] == pytest.approx(10)
    assert bq["unattributed_usd"] == pytest.approx(7.5) and bq["unattributed_share"] == pytest.approx(0.75)
    assert bq["billing_export"]["status"] == "not_connected"
    assert rec["anthropic"]["admin_api"]["status"] == "not_connected"
    assert set(rec["anthropic"]["logged"]) == {"input_tokens", "output_tokens", "usd"}


def test_anthropic_not_connected_without_key(monkeypatch):
    monkeypatch.delenv(P.ANTHROPIC_KEY_ENV, raising=False)
    out = P.anthropic_admin({}, NOW)
    assert out["status"] == "not_connected" and "ANTHROPIC_ADMIN_KEY" in out["message"]


class FakeHttp:
    """Stands in for requests.get: pages through the usage report, whole days in the cost report."""
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, url, params=None, headers=None, timeout=None):
        q = {}
        for k, v in params:
            q.setdefault(k, []).append(v)
        self.calls.append((url, q, headers))
        if self.fail:
            return SimpleNamespace(status_code=self.fail, json=lambda: {})
        if url.endswith("/usage_report/messages"):
            if "page" not in q:
                body = {"data": [{"starting_at": "2026-12-10T00:00:00Z", "results": [
                    {"model": "claude-opus-5-5", "uncached_input_tokens": 1000, "output_tokens": 100,
                     "cache_read_input_tokens": 0, "cache_creation": {"ephemeral_5m_input_tokens": 0}}]}],
                    "has_more": True, "next_page": "p2"}
            else:
                assert q["page"] == ["p2"]
                body = {"data": [{"starting_at": "2026-12-11T00:00:00Z", "results": [
                    {"model": "claude-opus-5-5", "uncached_input_tokens": 500, "output_tokens": 50,
                     "cache_read_input_tokens": 10},
                    {"model": "claude-sonnet-5", "uncached_input_tokens": 99999, "output_tokens": 1}]}],
                    "has_more": False}
        else:
            body = {"data": [{"results": [{"model": "claude-opus-5-5", "amount": "43.5596"},
                                          {"model": "claude-sonnet-5", "amount": "900"}]}], "has_more": False}
        return SimpleNamespace(status_code=200, json=lambda: body)


def test_anthropic_connected_compares_by_model_with_pagination_and_cents():
    logged = {"claude-opus-5-5": {"input_tokens": 1500, "output_tokens": 150, "usd": 0.0090}}
    http = FakeHttp()
    out = P.anthropic_admin(logged, NOW, key="k-test", http_get=http)
    assert out["status"] == "connected"
    m = out["by_model"][0]
    assert m["model"] == "claude-opus-5-5"
    assert m["anthropic_input_tokens"] == 1500 and m["anthropic_output_tokens"] == 150
    assert m["anthropic_usd"] == pytest.approx(0.435596, abs=1e-4)      # 43.5596 cents
    assert [x["model"] for x in out["by_model"]] == ["claude-opus-5-5"]   # only models JustData logged
    urls = [c[0] for c in http.calls]
    assert sum(u.endswith("usage_report/messages") for u in urls) == 2     # followed next_page
    assert any(u.endswith("/cost_report") for u in urls)
    url, q, headers = http.calls[0]
    assert headers["x-api-key"] == "k-test" and headers["anthropic-version"] == "2023-06-01"
    assert q["group_by[]"] == ["model"] and q["bucket_width"] == ["1d"]
    # whole closed days only: ends at today's midnight UTC, never a partial day
    assert q["ending_at"] == ["2026-12-12T00:00:00Z"] and q["starting_at"] == ["2026-11-12T00:00:00Z"]


def test_anthropic_error_never_echoes_the_key():
    out = P.anthropic_admin({"m": {"input_tokens": 1, "output_tokens": 1, "usd": 1}}, NOW,
                            key="sk-ant-admin-SECRET", http_get=FakeHttp(fail=401))
    assert out["status"] == "error" and "SECRET" not in json.dumps(out) and "401" in out["message"]


def test_anthropic_logged_totals_cover_closed_days_only():
    today = date(2026, 12, 12)
    rows = [ai(day=date(2026, 12, 11), usd=0.1), ai(day=today, usd=5.0), ai(day=date(2026, 11, 1), usd=7.0)]
    rec = build([row()], rows)["reconciliation"]["anthropic"]["logged"]
    assert rec["usd"] == pytest.approx(0.1)


class FakeField:
    def __init__(self, name, fields=()):
        self.name, self.fields = name, fields


class FakeBillingClient:
    def __init__(self, schema):
        self.schema = schema

    def get_table(self, table):
        return SimpleNamespace(schema=self.schema)


GOOD_SCHEMA = [FakeField("service", [FakeField("description")]), FakeField("sku", [FakeField("description")]),
               FakeField("cost"), FakeField("credits"), FakeField("usage_start_time"),
               FakeField("project", [FakeField("id")])]


def test_billing_export_not_connected_and_bad_names():
    assert P.billing_export(None, None)["status"] == "not_connected"
    assert P.billing_export(None, "x; DROP TABLE y")["status"] == "error"
    assert P.check_billing_table_name("proj.billing.gcp_billing_export_v1_ABC123")


def test_billing_export_connected_nets_credits_and_finds_bigquery_analysis():
    rows = [{"service": "BigQuery", "sku": "Analysis", "cost": 10.0, "credits": -6.25},
            {"service": "BigQuery", "sku": "Active Storage", "cost": 1.0, "credits": 0.0},
            {"service": "Cloud Run", "sku": "CPU", "cost": 4.0, "credits": -1.0}]
    seen = {}

    def runner(client, sql, values):
        seen["sql"], seen["values"] = sql, values
        return SimpleNamespace(result=lambda: rows)

    out = P.billing_export(FakeBillingClient(GOOD_SCHEMA), "proj.ds.export", 30, runner=runner)
    assert out["status"] == "connected"
    assert out["bigquery_analysis_usd"] == pytest.approx(3.75)           # 10 minus 6.25 credit
    assert out["bigquery_analysis_gross_usd"] == pytest.approx(10.0)
    assert out["credits_usd"] == pytest.approx(-7.25)
    assert {s["service"]: s["usd"] for s in out["by_service"]} == {"BigQuery": 4.75, "Cloud Run": 3.0}
    assert "first TiB" in out["free_tier_note"]
    assert "proj.ds.export" in seen["sql"] and seen["values"]["project"] == "justdata-ncrc"


def test_billing_export_checks_the_schema_instead_of_assuming_it():
    bad = [f for f in GOOD_SCHEMA if f.name != "credits"]
    out = P.billing_export(FakeBillingClient(bad), "proj.ds.export",
                           runner=lambda *a: pytest.fail("must not query"))
    assert out["status"] == "error" and "credits" in out["message"]


# ---------------------------------------------------------------- shape and demo

def shape(x):
    if isinstance(x, dict):
        return {k: shape(v) for k, v in x.items()}
    if isinstance(x, list):
        return [shape(x[0])] if x else []
    return None


DYNAMIC = {"labels", "ai_pricing", "summary", "detail"}


def same_keys(live, demo, path=""):
    if isinstance(live, dict):
        assert isinstance(demo, dict), path
        assert set(live) == set(demo), (path, set(live) ^ set(demo))
        for k in live:
            if k not in {"labels", "ai_pricing"}:
                same_keys(live[k], demo[k], f"{path}/{k}")
    elif isinstance(live, list) and live and demo:
        same_keys(live[0], demo[0], path + "[]")


def test_demo_file_has_the_same_keys_as_the_live_builder():
    demo = json.loads((ROOT / "demo_data" / "pricing_demo.json").read_text())
    rows = [row(a, bq=0.2, ai=0.3 if a in ("lendsight", "bizsight", "branchsight") else 0.0)
            for a in ("lendsight", "bizsight", "branchsight", "dataexplorer", "mergermeter", "branchmapper")]
    ai_rows = [ai(), ai(model="claude-haiku-5-5")]

    def anthropic(by_model):
        return P.anthropic_admin(by_model, NOW, key="k", http_get=FakeHttp())

    def runner(client, sql, values):
        return SimpleNamespace(result=lambda: [{"service": "BigQuery", "sku": "Analysis", "cost": 1.0, "credits": 0.0}])

    billing = P.billing_export(FakeBillingClient(GOOD_SCHEMA), "p.d.t", runner=runner)
    live = build(rows, ai_rows, {"billed": TIB}, billing=billing, anthropic=anthropic)
    assert set(live) == set(demo)
    same_keys(live, demo)
    assert demo["apps"] == live["apps"] and demo["windows"] == [30, 60, 90]
    for app in demo["apps"] + ["combined"]:
        assert set(demo["summary"][app]) == {"30", "60", "90"}
        assert set(demo["summary"][app]["30"]) == set(live["summary"][app]["30"])
    assert set(demo["detail"]) == set(live["detail"])


def test_not_connected_blocks_keep_the_contract_keys():
    data = build([row()])
    assert set(data["reconciliation"]["bigquery"]["billing_export"]) == {"status", "message"}
    assert set(data["reconciliation"]["anthropic"]["admin_api"]) == {"status", "message"}


# ---------------------------------------------------------------- the Cost page

def test_cost_sql_uses_labels_before_text_patterns():
    for name in ("cost_summary_by_app.sql", "cost_summary_daily.sql"):
        sql = (ROOT / "sql_templates" / name).read_text()
        assert "UNNEST(labels)" in sql and "key = 'app'" in sql and "key = 'env'" in sql
        # the label branch comes first; the old text patterns are only the ELSE
        assert sql.index("label_app = 'dataexplorer'") < sql.index("%de_hmda%")
        assert "ELSE CASE" in sql
        assert sql.index("label_app = 'dataexplorer'") < sql.index("ELSE CASE") < sql.index("%de_hmda%")
        assert "@env" in sql


def test_cost_summary_splits_by_env_and_passes_the_filter(monkeypatch):
    calls = []

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def result(self):
            return self.rows

    def fake_run(client, sql, values=None):
        calls.append(values)
        if "DATE(creation_time)" in sql:
            return Result([SimpleNamespace(date=date(2026, 12, 11), app_name="DataExplorer", env="testing",
                                           query_count=3, total_bytes=TIB, total_bytes_billed=TIB)])
        return Result([
            SimpleNamespace(app_name="DataExplorer", env="testing", query_count=3, labeled_count=3,
                            total_bytes=TIB, total_bytes_billed=TIB),
            SimpleNamespace(app_name="DataExplorer", env="production", query_count=1, labeled_count=1,
                            total_bytes=TIB, total_bytes_billed=TIB),
            SimpleNamespace(app_name="LendSight", env="testing", query_count=2, labeled_count=0,
                            total_bytes=TIB // 2, total_bytes_billed=TIB // 2)])

    monkeypatch.setattr(costs, "get_bigquery_client", lambda: object())
    monkeypatch.setattr(costs, "run_query", fake_run)
    out = costs.get_cost_summary(days=30, skip_cache=True, env="testing")
    assert all(v["env"] == "testing" for v in calls)
    assert out["env"] == "testing"
    assert out["cost_by_env"]["testing"]["query_count"] >= 5
    assert "production" in out["cost_by_env"]
    assert out["cost_by_app"]["DataExplorer"]["labeled_query_count"] >= 3
    assert costs._clean_env("x'; DROP") == "all"


def test_anthropic_usage_report_is_filtered_to_the_justdata_key_when_ids_are_set():
    logged = {"claude-opus-5-5": {"input_tokens": 1500, "output_tokens": 150, "usd": 0.0090}}
    http = FakeHttp()
    out = P.anthropic_admin(logged, NOW, key="k-test", http_get=http, key_ids=["apikey_A", "apikey_B"])
    usage_q = [c[1] for c in http.calls if c[0].endswith("/usage_report/messages")][0]
    assert usage_q["api_key_ids[]"] == ["apikey_A", "apikey_B"]
    cost_q = [c[1] for c in http.calls if c[0].endswith("/cost_report")][0]
    assert "api_key_ids[]" not in cost_q          # the cost report has no key filter
    assert out["key_filtered"] is True and out["usd_scope"] == "organization"
    assert "cannot be split by key" in out["message"]


def test_anthropic_key_ids_come_from_a_comma_separated_setting():
    assert P.anthropic_key_ids(" apikey_A, apikey_B ,,") == ["apikey_A", "apikey_B"]
    assert P.anthropic_key_ids("") == []


# ---------------------------------------------------------------- DataExplorer cost by report size
# (moved here from the DataExplorer tab, 2026-12-18: Pricing is the only page that shows cost)

def de_row(report, bq, geography_scope=None, counties=None, days_ago=1.0, **kw):
    p = {"report": report}
    if report == "lender":
        p["geography_scope"] = geography_scope
    else:
        p["area_counties"] = counties or ["00001"]
    return row(app="dataexplorer", bq=bq, ai=0.0, days_ago=days_ago, params=p, **kw)


def test_dataexplorer_cost_by_size_groups_measured_original_runs():
    rows = [de_row("lender", 0.10, "loan_cbsas"), de_row("lender", 0.30, "loan_cbsas"),
            de_row("lender", 0.05, "custom"), de_row("area", 1.20, counties=["1", "2"]),
            de_row("lender", 0.5, "all_cbsas", error="boom"),          # failed: left out
            de_row("lender", 0.0, "all_cbsas", cache_hit=True)]         # cache hit: left out
    sizes = {s["size"]: s for s in build(rows)["dataexplorer_sizes"]}
    assert set(sizes) == {"Lender, metros with 1% of loans", "Lender, one metro", "Area, 2 to 5 counties"}
    big = sizes["Lender, metros with 1% of loans"]
    assert big["runs"] == 2 and big["avg_usd"] == pytest.approx(0.20) and big["max_usd"] == pytest.approx(0.30)
    assert big["p95_usd"] == pytest.approx(0.29)
    order = [s["size"] for s in build(rows)["dataexplorer_sizes"]]
    assert order.index("Lender, one metro") < order.index("Lender, metros with 1% of loans") < order.index("Area, 2 to 5 counties")


def test_no_size_table_without_dataexplorer_runs():
    assert build([row()])["dataexplorer_sizes"] == []


def test_area_size_tolerates_missing_or_odd_county_data_and_does_not_call_it_one_county():
    odd = row(app="dataexplorer", bq=0.2, ai=0.0, params={"report": "area", "area_counties": "55079"})
    missing = row(app="dataexplorer", bq=0.4, ai=0.0, params={"report": "area"})
    empty = row(app="dataexplorer", bq=0.6, ai=0.0, params={"report": "area", "area_counties": []})
    one = de_row("area", 0.1, counties=["55079"])
    sizes = {s["size"]: s for s in build([odd, missing, empty, one])["dataexplorer_sizes"]}
    assert sizes["Area, counties not recorded"]["runs"] == 3 and sizes["Area, 1 county"]["runs"] == 1
