"""The three apps' report text from structured claims, end to end with a stub
model (Jay, 2026-12-06): every sentence shown is one code wrote; a well-formed
selection is used, a bad one is retried and then replaced by code's own
selection, and nothing the model adds beyond the fixed connectors reaches the
page."""

import json
import re

import pandas as pd
import pytest

from justdata.shared.analysis.narrative.claims import CONNECTORS

LS_YEARS = [2020, 2021, 2022, 2023, 2024]
BS_YEARS = [2021, 2022, 2023, 2024, 2025]
BAD = ("LMI borrowers fell from 1,428 to 603 because of the Pandemic Protection Program, "
       "which traces back to redlining.")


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
        **ls_comparison(),
    }


def ls_comparison(metro=True):
    """Section 3 entries as core builds them, from a comparison query row
    (Jay, 2026-12-10): Hillsborough beside the rest of the Tampa metro, Florida
    and the nation."""
    from justdata.apps.lendsight.comparison import build_comparison
    row = {"cbsa_code": "45300", "cbsa_name": "Tampa-St. Petersburg-Clearwater, FL", "metro_micro": "1",
           "other_counties": 3 if metro else 0}
    for area, total, black, lmi in (("county", 15701, 0.06, 0.26), ("metro", 22388, 0.05, 0.24),
                                    ("state", 235699, 0.087, 0.21), ("national", 3008243, 0.08, 0.28)):
        demo = int(total * 0.9)
        row.update({f"{area}_total": total, f"{area}_loans_with_demographic_data": demo,
                    f"{area}_black_originations": int(demo * black), f"{area}_white_originations": int(demo * 0.5),
                    f"{area}_hispanic_originations": int(demo * 0.3), f"{area}_asian_originations": int(demo * 0.05),
                    f"{area}_native_american_originations": 10, f"{area}_hopi_originations": 5,
                    f"{area}_multi_racial_originations": 25,
                    f"{area}_income_reported_originations": int(total * 0.95),
                    f"{area}_low_income_borrower_reported_originations": int(total * 0.95 * lmi / 3),
                    f"{area}_moderate_income_borrower_reported_originations": int(total * 0.95 * lmi * 2 / 3),
                    f"{area}_low_income_tract_originations": int(total * 0.05),
                    f"{area}_moderate_income_tract_originations": int(total * 0.17),
                    f"{area}_mmct_originations": int(total * 0.42)})
    return build_comparison(row, None, "Hillsborough County, Florida", LS_YEARS, None)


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

        def _call_ai(self, prompt, **kwargs):          # the woven narrative's call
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



# LendSight's second call writes "What this means" paragraphs (2026-12-06);
# the claim-selection tests count only the selection calls.
EXPLAIN_MARKER = "What this paragraph should help the reader see"


def claim_calls(ask):
    return [c for c in ask.calls if EXPLAIN_MARKER not in c]


def first_claims_model(join=""):
    """A stub model that picks one claim per section: the required one, else
    the first whose first wording names a year. A section that asks for at
    least N claims (the overview, 2026-12-07) gets N: the required one, then
    the next ones that name a year, each opening a paragraph up to three."""
    calls = []

    def ask(prompt, **kwargs):
        calls.append(prompt)
        out, key, least, spare = {}, None, {}, {}
        for line in prompt.splitlines():
            m = re.match(r"### (\S+)(?:.*choose (\d+) to)?", line)
            if m:
                key = m.group(1)
                least[key] = int(m.group(2) or 1)
                continue
            m = re.match(r"- (\S+?)(?: \*(?: \(required\))?)? \| v0: (.*)$", line)
            if not (m and key):
                continue
            entry = {"id": m.group(1), "v": 0, "join": join, "new_paragraph": False}
            picked = out.setdefault(key, [])
            if "(required)" in line:
                picked.insert(0, entry)
                if len(picked) > least[key]:
                    picked.pop()
            elif re.search(r"\b20\d\d\b", m.group(2)) and len(picked) < least[key]:
                picked.append(entry)
            elif picked and least[key] > 1:
                spare.setdefault(key, []).append(entry)
        for k, picked in out.items():
            # Short of the minimum: wordings without a year go last, after a
            # sentence about one year.
            picked.extend(spare.get(k, [])[:max(0, least[k] - len(picked))])
        for picked in out.values():
            for i, entry in enumerate(picked):
                entry["new_paragraph"] = 0 < i < 3
        return json.dumps({k: v for k, v in out.items() if v})
    ask.calls = calls
    return ask


def run(app, ask):
    if app == "lendsight":
        from justdata.apps.lendsight.analysis import build_narratives
        return build_narratives(lendsight_report(), ["Hillsborough County, Florida"], LS_YEARS,
                                lendsight_analyzer(ask) if ask else None)
    if app == "bizsight":
        from justdata.apps.bizsight.ai_analysis import build_narratives
        return build_narratives(bizsight_result(), "Cook County, Illinois", "Illinois", BS_YEARS,
                                bizsight_analyzer(ask) if ask else None)
    from justdata.apps.branchsight.analysis import build_narratives
    return build_narratives(branchsight_report(), ["Lowndes County, Alabama"], LS_YEARS,
                            branchsight_analyzer(ask) if ask else None)


def texts(out):
    keys = [k for k in out if k.endswith("_discussion") or k == "overview"]
    return {k: out[k] for k in keys if isinstance(out[k], str)} | dict(out.get("table_narratives") or {})


APPS = ("lendsight", "bizsight", "branchsight")


def woven_model(extra=""):
    """A stub model for the woven narrative (2026-12-07): it writes the
    prompt's statement slots as sentences and adds general ones. A section
    with no statement slots (LendSight's share tables use figure slots) gets a
    draft with none, which fails, so that section keeps code's sentences."""
    calls = []

    def ask(prompt, **kwargs):
        calls.append((prompt, kwargs))
        if prompt.startswith("You check one section"):
            return '{"ok": true}'   # the second model's check passes
        slots = re.findall(r"^  \{(f\d+)\} -> ", prompt, flags=re.M)
        must = re.search(r"must use \{(f\d+)\}", prompt)
        chosen = ([must.group(1)] if must else []) + [k for k in slots if not must or k != must.group(1)]
        body = " ".join("{%s}." % k for k in chosen[:3])
        return (body + extra + " Reading the section this way shows what it holds. A reader can check each "
                "statement against the table. The table has the rest. It is worth a look.")
    ask.calls = calls
    return ask


@pytest.mark.parametrize("app", APPS)
def test_a_woven_narrative_that_passes_is_shown(app):
    ask = woven_model()
    out = run(app, ask)
    assert out["overview_source"] == "woven" and out["overview_woven"].strip()
    assert out["overview"].startswith(out["overview_intro"]) and out["overview"].endswith(out["overview_woven"])
    assert "woven" in out["section_sources"].values() and "ai" not in out["section_sources"].values()
    # Every call is the woven narrative's, Claude Opus 5.5 by effort, or the
    # second model's check of a narrative that passed code's checks.
    writes = [k for p, k in ask.calls if not p.startswith("You check one section")]
    checks = [k for p, k in ask.calls if p.startswith("You check one section")]
    assert writes and all(k.get("model") == "claude-opus-5-5" and k.get("effort") in ("low", "medium", "high")
                          for k in writes)
    assert checks and all(k.get("model") == "claude-haiku-5-5" for k in checks)


@pytest.mark.parametrize("app", APPS)
def test_model_down_means_code_selection_everywhere(app):
    def down(prompt, **kwargs):
        raise RuntimeError("model error")
    out = run(app, down)
    assert out["overview_source"] == "template" and out["overview"].strip()
    assert set(out["section_sources"].values()) == {"template"}
    # The BizSight sample has no dollar comparison rows, so that section has no claims.
    assert all(t.strip() for k, t in texts(out).items() if k != "comparison_amount_discussion")


@pytest.mark.parametrize("app", APPS)
def test_words_the_model_adds_never_reach_the_page(app):
    out = run(app, woven_model(extra=" This happened because of redlining."))
    assert out["overview_source"] == "template" and not out["overview_woven"]
    assert set(out["section_sources"].values()) == {"template"}
    assert all("redlining" not in t for t in texts(out).values())


def test_connectors_are_the_only_model_words():
    assert "Because of redlining," not in CONNECTORS


def test_no_tract_change_claim_starts_before_2022():
    from justdata.apps.lendsight.analysis import build_facts, report_claims
    fs = build_facts(lendsight_report(), ["Hillsborough County, Florida"], LS_YEARS)
    for sec in report_claims(fs):
        if sec.key in ("income_tracts_discussion", "minority_tracts_discussion"):
            for c in sec.claims:
                if c.id.endswith(".change"):
                    assert all("2020" not in v and "2021" not in v for v in c.variants), c.variants


def small_county_report():
    """A county with too few loans in the last year for any share comparison."""
    report = lendsight_report()
    total = ("Total Loans", ["30", "26", "21", "18", "14"], "", "-53.3%")
    report["demographic_overview"] = _ls_table([total, ("Black", ["10.0%", "7.7%", "9.5%", "5.6%", "7.1%"], "5.0%", "-2.9pp")])
    report["income_borrowers"] = _ls_table([total, ("Low to Moderate Income Borrowers",
                                                    ["40.0%", "38.5%", "42.9%", "38.9%", "35.7%"], "45.0%", "-4.3pp")])
    report["income_tracts"] = _ls_table([total, ("Low to Moderate Income Census Tracts",
                                                 ["50.0%", "46.2%", "47.6%", "50.0%", "50.0%"], "60.0%", "+0.0pp")])
    report["minority_tracts"] = _ls_table([total, ("Majority Minority Census Tracts",
                                                   ["0.0%", "0.0%", "0.0%", "0.0%", "0.0%"], "0.0%", "+0.0pp")])
    return report


def test_a_county_with_too_few_loans_says_so_in_every_share_table():
    # Jay, 2026-12-07: for counties like McDowell County, explain that there are
    # too few loans to provide meaningful analysis.
    from justdata.apps.lendsight.analysis import build_facts, report_claims
    fs = build_facts(small_county_report(), ["McDowell County, West Virginia"], LS_YEARS)
    by_key = {s.key: s for s in report_claims(fs)}
    for key in ("demographic_overview_discussion", "income_borrowers_discussion",
                "income_tracts_discussion", "minority_tracts_discussion"):
        claims = by_key[key].claims
        assert [c.id.endswith(".too_few") for c in claims] == [True], (key, [c.id for c in claims])
        text = claims[0].variants[0]
        assert "14 home loans in McDowell County, West Virginia, too few to compare" in text
        assert "fewer than 30 loans" in text


def test_a_too_few_section_is_woven_from_its_one_statement():
    from justdata.apps.lendsight.analysis import build_narratives
    ask = woven_model()
    out = build_narratives(small_county_report(), ["McDowell County, West Virginia"], LS_YEARS, lendsight_analyzer(ask))
    for key in ("demographic_overview_discussion", "income_borrowers_discussion"):
        assert out["section_sources"][key] == "woven", out["section_sources"]
        assert "too few to compare" in texts(out)[key]


def test_a_large_county_without_comparisons_is_never_called_too_few():
    # Bexar County, TX, built without population shares (2026-12-07): its
    # 32,088 loans must not be called too few to compare.
    from justdata.apps.lendsight.analysis import build_facts, report_claims
    report = lendsight_report()
    for key in ("demographic_overview", "income_borrowers", "income_tracts", "minority_tracts"):
        report[key] = report[key].drop(columns=["Population Share (%)"])
    fs = build_facts(report, ["Bexar County, Texas"], LS_YEARS)
    assert not any(c.id.endswith(".too_few") for s in report_claims(fs) for c in s.claims)


def test_a_county_with_no_loans_in_the_last_year_says_so():
    # Oglala Lakota County, SD, 2025: no purchase loans at all (2026-12-07).
    from justdata.apps.lendsight.analysis import build_facts, report_claims
    report = small_county_report()
    for key in ("demographic_overview", "income_borrowers", "income_tracts", "minority_tracts"):
        report[key].loc[report[key]["Metric"] == "Total Loans", "2024"] = "—"
        for col in ("2024",):
            report[key].loc[report[key]["Metric"] != "Total Loans", col] = "—"
    fs = build_facts(report, ["Oglala Lakota County, South Dakota"], LS_YEARS)
    by_key = {s.key: s for s in report_claims(fs)}
    text = by_key["demographic_overview_discussion"].claims[0].variants[0]
    assert text.startswith("Lenders reported no home loans in Oglala Lakota County, South Dakota in 2024")

