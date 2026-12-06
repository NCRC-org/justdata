"""The overview flow in each app with a stubbed model (Jay, 2026-12-04):
a good overview passes on the first call; a bad one is retried once with its
violations and then replaced by the template overview. The log line carries
codes and counts, never the text."""

import json

import pandas as pd
import pytest

LS_YEARS = [2020, 2021, 2022, 2023, 2024]
BS_YEARS = [2021, 2022, 2023, 2024, 2025]
BAD = ("LMI borrowers fell from 1,428 to 603 because of the Pandemic Protection Program, "
       "which traces back to redlining.")


class Stub:
    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def __call__(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return self.replies[min(len(self.prompts), len(self.replies)) - 1]


def _ls_table(rows):
    out = []
    for metric, values, pop, change in rows:
        row = {"Metric": metric, "Population Share (%)": pop, "Change Over Time (2020-2024)": change}
        row.update({str(y): v for y, v in zip(LS_YEARS, values)})
        out.append(row)
    return pd.DataFrame(out)


def lendsight_report():
    total = ("Total Loans", ["25,510", "24,000", "20,000", "18,000", "15,701"], "", "-38.5%")
    return {
        "demographic_overview": _ls_table([total, ("Black", ["8.0%", "8.0%", "7.5%", "7.0%", "6.0%"], "17.0%", "-2.0pp")]),
        "income_borrowers": _ls_table([total, ("Low to Moderate Income Borrowers",
                                               ["30.0%", "29.0%", "28.0%", "27.0%", "26.0%"], "40.0%", "-4.0pp")]),
        "income_tracts": _ls_table([total, ("Low to Moderate Income Census Tracts",
                                            ["20.0%", "21.0%", "22.0%", "22.0%", "22.3%"], "25.0%", "+2.3pp")]),
        "minority_tracts": _ls_table([total, ("Majority Minority Census Tracts",
                                              ["30.0%", "31.0%", "40.0%", "41.0%", "42.0%"], "45.0%", "+12.0pp")]),
        "top_lenders_detailed": pd.DataFrame([
            {"Lender Name": "ROCKET MORTGAGE", "Lender Type": "Mortgage Company", "Total Loans": "1,204"},
            {"Lender Name": "JPMORGAN CHASE BANK", "Lender Type": "Bank or Affiliate", "Total Loans": "980"}]),
        "market_concentration": [{"Loan Purpose": "All Loans", "2020": 420.5, "2024": 455.48}],
    }


def lendsight_analyzer(stub):
    from justdata.apps.lendsight.analysis import LendSightAnalyzer
    analyzer = object.__new__(LendSightAnalyzer)
    analyzer._call_ai = stub
    return analyzer


def bizsight_result():
    def row(variable, values):
        return dict({"Variable": variable}, **{str(y): v for y, v in zip(BS_YEARS, values)})
    return {
        "county_summary_table": [row("Total Loans", [5000, 4800, 4700, 4600, 4500]),
                                 row("Loans to Businesses Under $1M Revenue (% of Total)", [45.0, 46.0, 47.0, 48.0, 49.0]),
                                 row("Total loan amount", [361200000, 350000000, 340000000, 330000000, 300000000]),
                                 row("Amount to Businesses Under $1M Revenue (% of Total)", [30.0, 31.0, 32.0, 33.0, 34.0])],
        "comparison_table": [{"Metric": "Total Loans", "County (2025)": 4500, "State (2025)": 200000,
                              "National (2025)": 8000000}],
        "top_lenders_table": [{"Lender Name": "AMERICAN EXPRESS NATIONAL BANK", "Num Total": 1200, "Amt Total": 30000000},
                              {"Lender Name": "JPMORGAN CHASE BANK", "Num Total": 900, "Amt Total": 80000000}],
        "hhi_by_year": [{"year": y, "hhi_value": v} for y, v in zip(BS_YEARS, [517, 520, 530, 540, 560])],
    }


def bizsight_analyzer(stub):
    from justdata.apps.bizsight.ai_analysis import BizSightAnalyzer

    class FakeAI:
        def generate_text(self, prompt, **kwargs):
            return stub(prompt, **kwargs)
    analyzer = object.__new__(BizSightAnalyzer)
    analyzer.ai = FakeAI()
    return analyzer


def branchsight_report():
    years = [str(y) for y in LS_YEARS]
    rows = [("Total Branches", [40, 38, 37, 36, 35], -5), ("LMI Only Branches", [5, 5, 4, 4, 4], -1),
            ("MMCT Only Branches", [3, 4, 8, 8, 9], 6), ("Both LMICT/MMCT Branches", [6, 6, 6, 6, 6], 0)]
    return {
        "summary": pd.DataFrame([dict({"Variable": v, "Net Change": n}, **dict(zip(years, vals))) for v, vals, n in rows]),
        "by_bank": pd.DataFrame([{"Bank Name": "Truist Bank", "Total Branches": 10, "Net Change": -2,
                                  "Acquired": 0, "Transferred Out": 1},
                                 {"Bank Name": "Regions Bank", "Total Branches": 8, "Net Change": 1,
                                  "Acquired": 1, "Transferred Out": 0}]),
        "hhi_by_year": [{"year": y, "hhi_value": v} for y, v in zip(LS_YEARS, [4000, 4100, 4200, 4300, 4455.48])],
    }


def branchsight_analyzer(stub):
    from justdata.apps.branchsight.analysis import BranchSightAnalyzer
    analyzer = object.__new__(BranchSightAnalyzer)
    analyzer._call_ai = stub
    return analyzer


def run_lendsight(stub):
    from justdata.apps.lendsight.analysis import build_narratives
    return build_narratives(lendsight_report(), ["Hillsborough County, Florida"], LS_YEARS, lendsight_analyzer(stub))


def run_bizsight(stub):
    from justdata.apps.bizsight.ai_analysis import build_narratives
    return build_narratives(bizsight_result(), "Cook County, Illinois", "Illinois", BS_YEARS, bizsight_analyzer(stub))


def run_branchsight(stub):
    from justdata.apps.branchsight.analysis import build_narratives
    return build_narratives(branchsight_report(), ["Lowndes County, Alabama"], LS_YEARS, branchsight_analyzer(stub))


GOOD = {
    "lendsight": (run_lendsight,
                  "Originated mortgage loans in Hillsborough County, Florida went from 25,510 in 2020 to 15,701 in "
                  "2024, a decrease of 38.5%. ROCKET MORTGAGE made the most loans in 2024, 1,204 loans.\n\n"
                  "In 2024, 6.0% of loans went to Black borrowers, below their share of the population. "
                  "The market was unconcentrated in 2024."),
    "bizsight": (run_bizsight,
                 "Small business loans in Cook County, Illinois went from 5,000 in 2021 to 4,500 in 2025, a decrease "
                 "of 10.0%. AMERICAN EXPRESS NATIONAL BANK made the most loans in 2025. JPMORGAN CHASE BANK lent the "
                 "largest dollar amount, $80.0M."),
    "branchsight": (run_branchsight,
                    "Lowndes County, Alabama had 35 bank branches in 2024, down from 40 in 2020. Truist Bank had the "
                    "most branches in 2024. Deposits were highly concentrated in 2024."),
}


@pytest.mark.parametrize("app", sorted(GOOD))
def test_good_overview_passes_on_the_first_call(app, capsys):
    run, text = GOOD[app]
    stub = Stub(text)
    out = run(stub)
    assert out["overview"] == text and out["overview_source"] == "ai"
    assert len(stub.prompts) == 1
    prompt = stub.prompts[0]
    assert "Use ONLY the facts below" in prompt and "Restate them" in prompt
    # The removed instructions: the redlining passage, NCRC report references, national patterns.
    # ("redlining" itself appears only in the list of words the model may not use.)
    for gone in ("effects persist", "legally banned", "MUST reference", "MUST include a hypertext",
                 "Racial Wealth Gap", "national patterns from NCRC", "http"):
        assert gone.lower() not in prompt.lower(), gone
    log = [json.loads(l.split("] ", 1)[1]) for l in capsys.readouterr().out.splitlines()
           if l.startswith("[narrative-validate]")]
    assert log == [{"app": app, "job": log[0]["job"], "attempt": 1, "outcome": "pass", "violations": {}}]


@pytest.mark.parametrize("app", sorted(GOOD))
def test_bad_overview_is_retried_once_then_replaced(app, capsys):
    run, _ = GOOD[app]
    stub = Stub(BAD, BAD)
    out = run(stub)
    assert len(stub.prompts) == 2
    assert "IT BROKE THESE RULES" in stub.prompts[1] and "1,428" in stub.prompts[1]
    assert out["overview_source"] == "template" and out["overview"].strip()
    assert "1,428" not in out["overview"] and "redlining" not in out["overview"]
    printed = capsys.readouterr().out
    lines = [l for l in printed.splitlines() if l.startswith("[narrative-validate]")]
    assert [json.loads(l.split("] ", 1)[1])["outcome"] for l in lines] == ["fail", "fail", "template"]
    assert all("1,428" not in l and "redlining" not in l for l in lines)   # codes only, no text


@pytest.mark.parametrize("app", sorted(GOOD))
def test_retry_that_fixes_the_draft_is_used(app):
    run, text = GOOD[app]
    stub = Stub(BAD, text)
    out = run(stub)
    assert out["overview"] == text and out["overview_source"] == "ai" and len(stub.prompts) == 2


@pytest.mark.parametrize("app", sorted(GOOD))
def test_model_error_falls_back_to_the_template(app):
    run, _ = GOOD[app]

    def broken(prompt, **kwargs):
        raise RuntimeError("API down")
    out = run(broken)
    assert out["overview_source"] == "template" and out["overview"].strip()
