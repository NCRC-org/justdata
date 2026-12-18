"""The cost audit (apps/analytics/bq/queries/cost_audit.py): per-run BigQuery check,
dark spend, Anthropic variance and the budget table. Plain rows, no BigQuery."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from justdata.apps.analytics.bq.queries import cost_audit as ca

TIB = 1024 ** 4
NOW = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)
OLD = (NOW - timedelta(hours=3)).isoformat()


def usage(job_id, bytes_billed, app="dataexplorer", ts=OLD, error=None, queries=5, measured=True, **extra):
    params = {"measured": {"bytes_billed": bytes_billed, "queries": queries}} if measured else {}
    return {"timestamp": ts, "app_name": app, "job_id": job_id, "error_message": error,
            "env": "staging", "parameters": json.dumps(params), **extra}


def jobs(job_id, billed, n=5):
    return {"run_label": ca.run_label(job_id), "label_app": "dataexplorer", "label_env": "staging",
            "jobs": n, "billed": billed}


def test_a_run_whose_logged_bytes_equal_billed_bytes_matches():
    out = ca.run_audit([usage("A-1", 10 * 1024 ** 3)], [jobs("A-1", 10 * 1024 ** 3)], NOW)
    assert out["runs_checked"] == 1 and out["by_app"]["dataexplorer"]["matched"] == 1
    assert out["worst"] == [] and not out["by_app"]["dataexplorer"]["flag"]


def test_the_dataexplorer_defect_shape_is_flagged_as_under_logged():
    """Truist, 2026-12-18: 36 GB logged, 199 GB billed (5.5 times). The audit must name it."""
    logged, billed = 36 * 1024 ** 3, 199 * 1024 ** 3
    out = ca.run_audit([usage("T-1", logged, queries=6)], [jobs("T-1", billed, n=45)], NOW)
    a = out["by_app"]["dataexplorer"]
    assert a["under_logged"] == 1 and a["flag"] is True
    assert a["billed_to_logged"] == pytest.approx(5.53, abs=0.01)
    worst = out["worst"][0]
    assert worst["status"] == "under_logged" and worst["billed_jobs"] == 45 and worst["logged_jobs"] == 6
    assert worst["gap_usd"] == pytest.approx(ca.usd(billed - logged), abs=1e-6)


def test_small_differences_inside_the_tolerance_still_match():
    billed = 100 * 1024 ** 3
    out = ca.run_audit([usage("B-1", int(billed * 0.99))], [jobs("B-1", billed)], NOW)
    assert out["by_app"]["dataexplorer"]["matched"] == 1


def test_a_run_too_new_to_judge_is_not_counted():
    fresh = (NOW - timedelta(minutes=3)).isoformat()
    out = ca.run_audit([usage("C-1", 5, ts=fresh)], [], NOW)
    assert out["runs_checked"] == 0 and out["runs_not_yet_judged"] == 1


def test_logged_bytes_with_no_matching_jobs_are_flagged():
    out = ca.run_audit([usage("D-1", 5 * 1024 ** 3)], [], NOW)
    assert out["by_app"]["dataexplorer"]["no_jobs_found"] == 1


def test_zero_logged_and_no_jobs_is_its_own_finding_not_a_match():
    """A run with no labelled query at all may be a thread that lost its label."""
    out = ca.run_audit([usage("E-1", 0, queries=0)], [], NOW)
    assert out["runs_checked"] == 0 and out["runs_with_no_queries"] == 1
    assert out["by_app"]["dataexplorer"]["matched"] == 0 and out["by_app"]["dataexplorer"]["no_queries"] == 1


def test_the_same_run_id_in_another_environment_is_not_matched():
    other_env = {**jobs("H-1", 9 * 1024 ** 3), "label_env": "production"}
    out = ca.run_audit([usage("H-1", 9 * 1024 ** 3)], [other_env], NOW)
    assert out["by_app"]["dataexplorer"]["no_jobs_found"] == 1


def test_one_run_under_two_app_labels_is_added_not_overwritten():
    a = jobs("I-1", 4 * 1024 ** 3, n=2)
    b = {**jobs("I-1", 6 * 1024 ** 3, n=3), "label_app": "analytics"}
    out = ca.run_audit([usage("I-1", 10 * 1024 ** 3)], [a, b], NOW)
    assert out["by_app"]["dataexplorer"]["matched"] == 1


def test_rows_from_before_metering_are_counted_as_unmetered_not_judged():
    out = ca.run_audit([usage("F-1", 0, measured=False)], [jobs("F-1", TIB)], NOW)
    assert out["runs_checked"] == 0 and out["unmetered_runs"] == 1


def test_failed_runs_are_audited_too():
    out = ca.run_audit([usage("G-1", 1024 ** 3, error="MemoryError")], [jobs("G-1", 9 * 1024 ** 3)], NOW)
    a = out["by_app"]["dataexplorer"]
    assert a["failed_runs"] == 1 and a["under_logged"] == 1


def test_run_label_matches_the_label_the_app_puts_on_jobs():
    from justdata.shared.utils.query_context import _label
    jid = "8A9FC0FD-1234-4abc-9DEF-0123456789ab"
    assert ca.run_label(jid) == _label(jid)


def test_dark_spend_sums_unlabeled_jobs_by_account_and_day():
    out = ca.dark_spend([
        {"day": "2026-12-18", "account": "dataexplorer@x.iam", "jobs": 39, "billed": 163 * 1024 ** 3},
        {"day": "2026-12-17", "account": "analytics@x.iam", "jobs": 4, "billed": 1024 ** 3},
    ])
    assert out["by_account"][0]["account"] == "dataexplorer@x.iam"
    assert out["unlabeled_usd"] == pytest.approx(ca.usd(164 * 1024 ** 3), abs=1e-3)
    assert [d["day"] for d in out["by_day"]] == ["2026-12-18", "2026-12-17"]


def admin(**model):
    base = {"model": "claude-opus-5-5", "logged_input_tokens": 1000, "logged_output_tokens": 500,
            "anthropic_input_tokens": 1000, "anthropic_output_tokens": 500,
            "usd_difference": 0.0, "usd_difference_share": 0.0}
    base.update(model)
    return {"status": "connected", "by_model": [base]}


def test_ai_variance_passes_when_logged_and_billed_agree():
    assert ca.ai_variance(admin())["flags"] == []


def test_ai_variance_flags_a_dollar_gap_over_tolerance():
    out = ca.ai_variance(admin(usd_difference=0.8, usd_difference_share=0.09))
    assert out["flags"][0]["model"] == "claude-opus-5-5"


def test_ai_variance_flags_anthropic_billing_tokens_nothing_logged():
    out = ca.ai_variance(admin(logged_input_tokens=0, logged_output_tokens=0, usd_difference=1.2,
                               usd_difference_share=None))
    assert out["flags"] and out["flags"][0]["usd_difference_share"] == 1.0


def test_ai_variance_compares_input_and_output_separately():
    """Opposite gaps that cancel in a combined total must still flag."""
    out = ca.ai_variance(admin(anthropic_input_tokens=1100, anthropic_output_tokens=400))
    assert out["flags"]


def test_ai_variance_flags_a_token_gap_even_when_dollars_agree():
    out = ca.ai_variance(admin(anthropic_output_tokens=900))
    assert out["flags"] and out["flags"][0]["token_difference_share"] > 0.02


def test_ai_variance_reports_not_connected_without_flagging():
    out = ca.ai_variance({"status": "not_connected", "message": "No key."})
    assert out["status"] == "not_connected" and out["flags"] == []


def test_budget_table_reports_mean_p95_highest_and_breaches():
    rows = [{"app_name": "lendsight", "total_cost_usd": c} for c in (0.3, 0.4, 0.5, 0.9)]
    rows += [{"app_name": "lendsight", "total_cost_usd": 0.0, "cache_hit": True},
             {"app_name": "lendsight", "total_cost_usd": 0.2, "error_message": "x"}]
    out = ca.budget_status(rows, {"lendsight": 0.8})["lendsight"]
    assert out["runs"] == 4 and out["failed_runs"] == 1
    assert out["highest_usd"] == 0.9 and out["runs_over_budget"] == 1 and out["status"] == "over_budget"
    assert out["mean_usd"] == pytest.approx(0.525)


def test_budget_counts_measured_zero_cost_runs_and_skips_no_data_answers():
    rows = [{"app_name": "dataexplorer", "total_cost_usd": 0.0, "parameters": json.dumps({"measured": {"bytes_billed": 0}})},
            {"app_name": "dataexplorer", "total_cost_usd": 0.4, "parameters": json.dumps({"measured": {"bytes_billed": 9}})},
            {"app_name": "dataexplorer", "total_cost_usd": 0.0, "error_message": "no_data"}]
    out = ca.budget_status(rows, {})["dataexplorer"]
    assert out["runs"] == 2 and out["failed_runs"] == 0 and out["mean_usd"] == pytest.approx(0.2)


def test_budget_table_says_so_when_no_budget_is_set():
    out = ca.budget_status([{"app_name": "bizsight", "total_cost_usd": 0.3}], {})["bizsight"]
    assert out["status"] == "no_budget_set" and out["budget_usd"] is None


def test_dark_spend_query_shows_only_service_accounts():
    from justdata.apps.analytics.sql_loader import load_sql
    text = load_sql("cost_audit_unlabeled.sql")
    assert "gserviceaccount.com" in text and "a person (not shown)" in text


def test_loaders_select_no_user_identity():
    from justdata.apps.analytics.sql_loader import load_sql
    for name in ("cost_audit_usage_runs.sql", "cost_audit_run_jobs.sql"):
        text = load_sql(name).lower()
        for banned in ("user_id", "ip_address", "user_agent"):
            assert banned not in text
    assert "user_email" not in load_sql("cost_audit_usage_runs.sql").lower()


def test_get_cost_audit_loads_runs_jobs_and_unlabeled_spend_with_no_identity(monkeypatch):
    from justdata.apps.analytics.bq import client as bqc
    from justdata.apps.analytics.bq.queries import pricing
    seen = []

    class Rows:
        def __init__(self, rows): self.rows = rows
        def result(self): return [type("R", (), {"items": lambda s, r=r: r.items()})() for r in self.rows]

    def runner(client, sql, values=None):
        seen.append(sql)
        if "usage_log" in sql:
            return Rows([{"timestamp": OLD, "app_name": "dataexplorer", "job_id": "X-1",
                          "parameters": json.dumps({"measured": {"bytes_billed": 1024 ** 3, "queries": 2}}),
                          "total_cost_usd": 0.2}])
        if "'job'" in sql and "GROUP BY run_label" in sql:
            return Rows([{"run_label": ca.run_label("X-1"), "label_app": "dataexplorer", "label_env": "staging",
                          "jobs": 2, "billed": 1024 ** 3}])
        return Rows([])

    bqc._cache.clear()
    monkeypatch.setattr(pricing, "get_pricing", lambda env="all", skip_cache=False: {
        "reconciliation": {"anthropic": {"admin_api": {"status": "not_connected", "message": "No key."}}}})
    out = ca.get_cost_audit(env="staging", days=7, skip_cache=True, runner=runner, client=object())
    assert out["runs"]["runs_checked"] == 1 and out["runs"]["by_app"]["dataexplorer"]["matched"] == 1
    assert out["ai"]["status"] == "not_connected" and out["dark_spend"]["unlabeled_usd"] == 0
    assert any("cache_staging" in q for q in seen)
    assert not any(w in q.lower() for q in seen for w in ("user_id", "ip_address", "user_agent"))


def test_dollars_are_not_judged_when_tokens_are_filtered_to_one_key():
    """The cost report is organization-wide, so a dollar gap says nothing about JustData's key."""
    org_wide = {**admin(usd_difference=5.0, usd_difference_share=0.9), }
    api = {"status": "connected", "usd_scope": "organization", "by_model": [org_wide["by_model"][0]]}
    assert ca.ai_variance(api)["flags"] == []
    api["by_model"][0]["anthropic_output_tokens"] = 900        # tokens still are
    assert ca.ai_variance(api)["flags"]


def test_runs_with_no_labelled_query_are_shown_and_flag_the_app_when_many():
    """Codex round 2: 'no queries' runs must not leave an app looking 100 percent matched."""
    runs = [usage("N-%d" % i, 0, queries=0) for i in range(3)] + [usage("M-1", 1024 ** 3)]
    out = ca.run_audit(runs, [jobs("M-1", 1024 ** 3)], NOW)
    a = out["by_app"]["dataexplorer"]
    assert a["no_queries"] == 3 and a["matched"] == 1 and a["no_queries_share"] == 0.75
    assert a["flag"] is True and out["runs_with_no_queries"] == 3


def test_an_app_with_only_no_query_runs_still_appears():
    out = ca.run_audit([usage("O-1", 0, queries=0)], [], NOW)
    assert out["by_app"]["dataexplorer"]["no_queries"] == 1 and out["by_app"]["dataexplorer"]["flag"] is True


def test_the_ai_result_says_when_dollars_were_not_judged():
    api = {"status": "connected", "usd_scope": "organization", "message": "Dollars are organization-wide.",
           "by_model": [admin()["by_model"][0]]}
    out = ca.ai_variance(api)
    assert out["dollars_judged"] is False and "organization-wide" in out["message"] and out["flags"] == []
    assert ca.ai_variance(admin())["dollars_judged"] is True


def test_a_run_with_unfinished_queries_is_never_a_plain_match():
    """Codex round 3: equal bytes with unsettled queries means the logged cost is a floor."""
    row = usage("U-1", 5 * 1024 ** 3)
    row["parameters"] = json.dumps({"measured": {"bytes_billed": 5 * 1024 ** 3, "queries": 3, "unsettled_queries": 1}})
    out = ca.run_audit([row], [jobs("U-1", 5 * 1024 ** 3)], NOW)
    a = out["by_app"]["dataexplorer"]
    assert a["matched"] == 0 and a["unsettled"] == 1 and a["flag"] is True
    assert out["worst"] == [] or out["worst"][0]["status"] == "unsettled"
