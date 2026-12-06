"""Narrative facts, templates and validation (Jay, 2026-12-04).

The failing examples are the QA findings from the 2026-12-04 round: numbers
the page does not show, a misnamed program, causal language, an HHI with two
decimals and a direction claim the data do not support."""

import pytest

from justdata.shared.analysis.narrative import templates as T
from justdata.shared.analysis.narrative.banned import banned_phrases
from justdata.shared.analysis.narrative.facts import Fact, FactSet, hhi_facts, rank_facts, share_table_facts
from justdata.shared.analysis.narrative.glossary import hhi_band, unknown_terms
from justdata.shared.analysis.narrative.validator import validate

YEARS = [2020, 2021, 2022, 2023, 2024]


def _row(metric, values, pop, change):
    return dict({"Metric": metric, "Population Share (%)": pop, "Change Over Time (2020-2024)": change},
                **{str(y): v for y, v in zip(YEARS, values)})


@pytest.fixture
def fs():
    facts = FactSet("lendsight", "Hillsborough County, Florida", YEARS)
    share_table_facts(facts, "race", [
        _row("Total Loans", ["25,510", "24,000", "20,000", "18,000", "15,701"], "", "-38.5%"),
        _row("Black", ["8.0%", "8.0%", "7.5%", "7.0%", "6.0%"], "17.0%", "-2.0pp"),
        _row("White", ["60.0%", "59.0%", "58.0%", "57.0%", "56.0%"], "48.0%", "-4.0pp"),
        _row("Native American", ["0.1%", "0.1%", "0.1%", "0.1%", "0.1%"], "0.3%", "0.0pp"),
    ], YEARS)
    share_table_facts(facts, "borrower_income", [
        _row("Total Loans", ["25,510", "24,000", "20,000", "18,000", "15,701"], "", "-38.5%"),
        _row("Low to Moderate Income Borrowers", ["30.0%", "30.0%", "29.0%", "28.0%", "27.0%"], "40.0%", "-3.0pp"),
    ], YEARS)
    rank_facts(facts, "lender", [("ROCKET MORTGAGE", 1204, "1,204"), ("JPMORGAN CHASE BANK", 980, "980")],
               "count", 2024, "Loans made by lender", n=15701)
    hhi_facts(facts, "hhi", {2020: 420.5, 2024: 455.48}, "mortgage lending")
    return facts


def codes(text, facts):
    return {v.code for v in validate(text, facts)}


# ---- glossary and banned phrases -------------------------------------------

def test_glossary_knows_ppp_and_rejects_a_misnamed_program():
    assert unknown_terms("The Paycheck Protection Program (PPP) ran in those years.") == []
    assert "Pandemic Protection Program" in unknown_terms("Loans rose under the Pandemic Protection Program.")
    assert unknown_terms("Pandemic Protection Program (PPP) loans") != []
    assert "XYZ" in unknown_terms("The XYZ share rose.")
    assert unknown_terms("HMDA, CRA, LMI, MMCT, HHI and SOD figures") == []


def test_hhi_bands_follow_doj_ftc():
    assert hhi_band(1499) == "unconcentrated"
    assert hhi_band(1500) == hhi_band(2500) == "moderately concentrated"
    assert hhi_band(2501) == "highly concentrated"


@pytest.mark.parametrize("phrase", ["due to", "because", "reflecting", "likely", "suggests", "driven by",
                                    "persistent", "structural", "barriers", "discrimination", "redlining",
                                    "disinvestment", "algorithmic", "underserved", "fewer choices", "pandemic",
                                    "teachers", "nurses", "service workers", "dramatic", "sharply", "striking",
                                    "significant", "notable", "substantial", "considerably", "merger"])
def test_banned_phrases(phrase):
    assert banned_phrases(f"Lending changed, {phrase} the data.")


def test_conditional_phrases_need_a_fact_flag():
    assert banned_phrases("A merger took place.")
    assert not banned_phrases("A merger took place.", allow={"merger"})
    assert banned_phrases("The difference is significant.")
    assert not banned_phrases("The difference is significant.", allow={"significance_test"})
    assert not banned_phrases("The national share was 46.1%.", allow={"national_benchmark"})


# ---- validator: QA findings must fail --------------------------------------

def test_good_paragraph_passes(fs):
    text = ("Originated mortgage loans in Hillsborough County, Florida went from 25,510 in 2020 to 15,701 in 2024, "
            "a decrease of 38.5%. The total fell every year. In 2024, 6.0% of loans went to Black borrowers, "
            "below the 17.0% Black share of the population.\n\n"
            "ROCKET MORTGAGE made the most loans in 2024, 1,204 loans. The HHI for mortgage lending was 455 in "
            "2024, which is unconcentrated.")
    assert validate(text, fs) == []


def test_counts_not_on_the_page_fail(fs):
    assert "number" in codes("LMI borrowers fell from 1,428 to 603.", fs)


def test_pandemic_protection_program_fails(fs):
    found = codes("Lending rose under the Pandemic Protection Program.", fs)
    assert {"term", "banned"} <= found


def test_redlining_explanation_fails(fs):
    assert "banned" in codes("The gap traces back to redlining.", fs)


def test_two_decimal_hhi_fails_and_branchsight_hhi_values_fail():
    branch = FactSet("branchsight", "Lowndes County, Alabama", [2020, 2024])
    hhi_facts(branch, "hhi", {2020: 4000.0, 2024: 4455.48}, "deposits", show_value=False)
    assert "number" in codes("Deposits had an HHI of 4,455.48 in 2024.", branch)
    assert "number" in codes("Deposits had an HHI of 4,455 in 2024.", branch)
    assert validate("Deposits were highly concentrated in 2024.", branch) == []


def test_declined_each_year_against_a_flat_year_fails(fs):
    # LMI borrowers: 30.0% in 2020 and 2021 (flat), then lower.
    assert "direction" in codes("The share of loans to LMI borrowers declined each year.", fs)
    assert "direction" in codes("Black lending declined each year.", fs)  # 8.0% in 2020 and 2021


def test_population_comparison_must_match(fs):
    assert "comparison" in codes("In 2024, Black borrowers received 6.0% of loans, above their population share.", fs)
    assert "comparison" in codes("White borrowers received 56.0% of loans, below their population share.", fs)


def test_rank_must_match_the_measure(fs):
    assert "rank" in codes("JPMORGAN CHASE BANK made the most loans in 2024.", fs)
    assert "rank" in codes("ROCKET MORTGAGE lent the largest dollar amount in 2024.", fs)
    assert validate("ROCKET MORTGAGE made the most loans in 2024.", fs) == []


def test_unknown_lender_fails(fs):
    assert "name" in codes("WELLS FARGO BANK made 980 loans in 2024.", fs)


def test_years_outside_the_report_fail(fs):
    assert "year" in codes("Loans were higher in 2019.", fs)


def test_small_samples_fail(fs):
    # A change resting on 12 loans: kept in the facts, flagged small, never stated.
    fs.add(Fact("race.hopi.change", "Hawaiian/Pacific Islander, change in share", 3.7, "3.7 percentage points",
                "pp", (2020, 2024), n=12))
    assert "small_sample" in codes("The Hawaiian and Pacific Islander share rose 3.7 percentage points.", fs)
    assert fs.get("race.native_american.change").small      # about 25 loans


def test_outside_knowledge_fails(fs):
    assert "banned" in codes("Hillsborough County is the least populated county in the US.", fs)
    assert "banned" in codes("NCRC research shows national trends moved the same way.", fs)
    assert "banned" in codes("Teachers, nurses and service workers buy homes here.", fs)


def test_style_rules(fs):
    assert "style" in codes("Loans fell \u2014 a lot.", fs)
    assert "style" in codes("Loans went to Black borrowers, White borrowers, and LMI borrowers.", fs)
    long = "Loans " + " ".join(["went"] * 31) + "."
    assert "style" in codes(long, fs)
    assert "style" in codes("Shares were 6.0%, 56.0%, 17.0%, 30.0%, 48.0%, 2.0% and 12.0% in 2024.", fs)
    assert "style" in codes("We found 1,204 loans.", fs)


def test_dollar_shares_must_be_dollar_shares():
    biz = FactSet("bizsight", "Cook County, Illinois", [2025])
    biz.add(Fact("a", "Loans to Businesses Under $1M Revenue (% of Total), 2025", 49.0, "49.0%", "pct", (2025,)))
    biz.add(Fact("b", "Amount to Businesses Under $1M Revenue (% of Total), 2025", 34.0, "34.0%", "pct", (2025,)))
    biz.add(Fact("c", "Total loan amount, 2025", 3e8, "$300.0M", "dollars", (2025,)))
    assert "measure" in codes("In 2025, 49.0% of loan dollars went to small businesses.", biz)
    assert validate("In 2025, 34.0% of loan dollars went to small businesses.", biz) == []
    assert "number" in codes("Loans totaled $300M in 2025.", biz)
    assert validate("Loans totaled $300.0M in 2025.", biz) == []


# ---- templates ---------------------------------------------------------------

def test_small_sample_rule():
    assert "too few loans" in T.share_vs_population(2024, "5.0%", "loans", "Black borrowers", n=12)
    assert "too few loans" in T.total_change("loans", "X County", 2020, "12", 2024, "20", n=12)
    assert "too few" in T.share_trend("Black borrowers", "loans", 2020, "5.0%", 2024, "6.0%", n=29)
    assert "too few" not in T.share_trend("Black borrowers", "loans", 2020, "5.0%", 2024, "6.0%", n=30)


@pytest.mark.parametrize("years, shown", [([2020, 2021, 2022, 2023, 2024], True), ([2021, 2022], True),
                                           ([2022, 2023, 2024, 2025, 2026], False), ([2018, 2019, 2020, 2021], False),
                                           ([2024], False)])
def test_census_note_only_when_2021_and_2022_are_in_range(years, shown):
    assert bool(T.census_note(years)) is shown


def test_hhi_band_wording():
    assert "1,234, which is unconcentrated under the DOJ/FTC bands" in T.hhi(2024, 1234.4, "X County", "mortgage lending")
    assert "moderately concentrated" in T.hhi(2024, 2000, "X County", "mortgage lending")
    text = T.hhi(2024, 4455.48, "X County", "deposits", show_value=False)
    assert "highly concentrated" in text and "4,455" not in text
    assert T.hhi(2024, 420.5, "X", "m").count("421")      # rounds half up, as the page does


def test_templates_follow_the_style_rules():
    text = T.paragraphs([
        T.total_change("originated mortgage loans", "X County", 2020, "100", 2024, "90", "-10.0%", "down"),
        T.share_vs_population(2024, "6.0%", "loans", "Black borrowers", population="17.0%",
                              population_noun="Black share of the population", compare="below"),
        T.top_by("amount", "BANK A", "$80.0M", 2024),
        T.branch_counts(2024, "X County", "35", "4", "9", "6"),
        T.bank_change("Bank A", 2020, 2024, "10", -2, 0, 1),
        T.census_note([2020, 2024]),
    ])
    assert "\u2014" not in text and ", and " not in text
    assert not banned_phrases(text)
    for s in text.replace("\n\n", " ").split(". "):
        assert len(s.split()) <= 30, s


def test_join_has_no_oxford_comma():
    assert T.join(["a", "b", "c"]) == "a, b and c"
    assert T.ap(4) == "four" and T.ap("12") == "12" and T.ap("1,204") == "1,204"


# ---- live-model calibration (2026-12-04) -------------------------------------

def test_loan_share_and_dollar_share_in_one_sentence_pass():
    from tests.shared.test_narrative_overview import bizsight_result
    from justdata.apps.bizsight.ai_analysis import build_facts
    from justdata.shared.analysis.narrative.validator import validate
    facts = build_facts(bizsight_result(), "Cook County, Illinois", "Illinois", [2021, 2022, 2023, 2024, 2025])
    ok = "In 2025, loans to businesses with under $1M in revenue made up 49.0% of total loans and 34.0% of total loan amount."
    assert [v for v in validate(ok, facts) if v.code == "measure"] == []
    bad = "In 2025, businesses with under $1M in revenue received 49.0% of the dollar amount."
    assert [v for v in validate(bad, facts) if v.code == "measure"]


def test_minus_sign_on_a_change_is_flagged():
    from justdata.shared.analysis.narrative.validator import _check_style
    out = []
    _check_style("Loans fell to 15,701, a change of -38.5%.", out)
    assert any("decrease" in v.detail for v in out)


def test_hhi_with_only_end_years_never_says_every_year():
    from justdata.shared.analysis.narrative.facts import FactSet, hhi_facts
    fs = FactSet(app="lendsight", place="X County, Y", years=[2020, 2021, 2022, 2023, 2024])
    hhi_facts(fs, "hhi", {2020: 420.5, 2024: 455.48}, "mortgage lending")
    d = fs.get("hhi.direction")
    assert d.direction is None and "every year" not in d.display and d.display == "higher in 2024 than in 2020"


def test_oxford_comma_flags_lists_not_joined_clauses():
    from justdata.shared.analysis.narrative.validator import _OXFORD
    assert _OXFORD.search("Loans went to Black borrowers, White borrowers, and LMI borrowers.")
    assert _OXFORD.search("Shares were 6.0%, 56.0%, and 17.0% in 2024.")
    assert not _OXFORD.search("Loans went to Black, White and Asian borrowers.")
    assert not _OXFORD.search("Truist Bank operated 10 branches in 2024, the most of any bank, "
                              "and Regions Bank operated 8 branches, the second most.")


def test_mixed_direction_wording_is_not_an_every_year_claim():
    from tests.shared.test_narrative_overview import lendsight_report
    from justdata.apps.lendsight.analysis import build_facts
    from justdata.shared.analysis.narrative.validator import validate
    fs = build_facts(lendsight_report(), ["Hillsborough County, Florida"], [2020, 2021, 2022, 2023, 2024])
    text = "Total loans rose from 25,510 in 2020 to 15,701 in 2024 and did not move in one direction every year."
    assert not [v for v in validate(text, fs) if v.code == "direction"]
    assert [v for v in validate("Total loans rose every year to 15,701 in 2024.", fs) if v.code == "direction"]


def test_race_names_are_capitalized():
    from justdata.shared.analysis.narrative.validator import _check_style
    out = []
    _check_style("In 2025, white borrowers received 52.1% of loans.", out)
    assert any("capitalize White" in v.detail for v in out)
    out = []
    _check_style("In 2025, White borrowers received 52.1% of loans.", out)
    assert not out


def test_no_population_comparison_when_expected_count_is_under_five():
    import pandas as pd
    from justdata.shared.analysis.narrative.facts import FactSet, share_table_facts
    from justdata.shared.analysis.narrative.validator import validate
    rows = [{"Metric": "Total Loans", "2024": "66", "2025": "66", "Population Share (%)": ""},
            {"Metric": "Hispanic", "2024": "3.0%", "2025": "3.3%", "Population Share (%)": "1.2%"},
            {"Metric": "Black", "2024": "40.0%", "2025": "41.0%", "Population Share (%)": "72.0%"}]
    fs = FactSet(app="lendsight", place="Lowndes County, Alabama", years=[2024, 2025])
    share_table_facts(fs, "race", rows, [2024, 2025])
    assert fs.get("race.hispanic.2025").compare is None      # 66 x 1.2% = 0.8 expected
    assert fs.get("race.black.2025").compare == "below"      # 66 x 72% = 47.5 expected
    v = validate("Hispanic borrowers received 3.3% of loans in 2025, above their population share.", fs)
    assert any(x.code == "population" or "population" in x.detail for x in v)
