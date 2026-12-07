"""BizSight and BranchSight: the same two narrative layers as LendSight
(2026-12-07). Every figure in these sentences is computed by code."""
from justdata.apps.bizsight import ai_analysis as biz
from justdata.apps.branchsight import analysis as br
from justdata.shared.analysis.narrative.facts import Fact, FactSet
from justdata.shared.analysis.narrative.explain import check_explanation
from justdata.shared.pdf import narrative_block as nb


def biz_facts(loans=(2709, 2656), dollars=(95_661_000, 64_685_000)):
    fs = FactSet("bizsight", "Yuma County", [2021, 2025])
    for y, n, d in zip((2021, 2025), loans, dollars):
        fs.add(Fact(f"loans.{y}", "Total Loans", n, f"{n:,}", "count", (y,), n=n))
        fs.add(Fact(f"amount.{y}", "Total loan amount", d, "$", "dollars", (y,), n=n))
    for place, n, d in (("county", loans[1], dollars[1]), ("state", 175_246, 4_800_000_000),
                        ("national", 8_567_144, 271_600_000_000)):
        fs.add(Fact(f"compare.{place}.total_loans", "Total Loans", n, f"{n:,}", "count", (2025,), n=n))
        fs.add(Fact(f"compare.{place}.total_loan_amount", "Total loan amount", d, "$", "dollars", (2025,), n=n))
    return fs


def test_average_loan_is_dollars_over_loans_in_round_words():
    claims = {c.id: c for c in biz.average_claims(biz_facts(), "Arizona")}
    text = claims["average.compare"].variants[0]
    # 64,685,000 / 2,656 = 24,354; 4.8B / 175,246 = 27,390; 271.6B / 8,567,144 = 31,703
    assert "about $24,000" in text and "about $27,000 in Arizona" in text and "about $32,000 nationally" in text
    assert "fell from about $35,000 in 2021 to about $24,000 in 2025" in claims["average.change"].variants[0]


def test_no_average_on_fewer_than_30_loans():
    assert biz.average_claims(biz_facts(loans=(20, 25)), "Arizona") == []


def test_headline_is_whole_percentages_for_loans_and_dollars():
    c = biz.overview_total_claim(biz_facts(), "Arizona")
    assert c.variants[0].startswith("Between 2021 and 2025, the number of small business loans in Yuma County, "
                                    "Arizona, fell 2%, and the dollars lent fell 32%.")


def test_lender_average_range_names_the_set_it_covers():
    rows = [{"Lender Name": n, "Num Total": t, "Amt Total": d} for n, t, d in (
        ("Card Bank", 600, 2_000_000), ("Local Bank", 100, 15_000_000), ("Mid Bank", 200, 6_000_000),
        ("Tiny Bank", 10, 9_000_000))]
    [c] = biz.lender_size_claims({"top_lenders_table": rows}, 2025)
    assert "the three of the four lenders with the most loans that made 30 or more" in c.variants[0]
    assert "about $3,300 at Card Bank" in c.variants[0] and "about $150,000 at Local Bank" in c.variants[0]


def branch_facts(total=37, lmi_only=5, mmct_only=2, both=3):
    fs = FactSet("branchsight", "Richmond City, Virginia", [2022, 2026])
    for k, v in (("total", total), ("lmi_only", lmi_only), ("mmct_only", mmct_only), ("both", both)):
        fs.add(Fact(f"branches.{k}.2026", k, v, str(v), "count", (2026,)))
    return fs


def test_branch_shares_count_a_tract_that_is_both_in_each():
    [c] = br.share_claims(branch_facts())
    assert "eight of the 37 branches in Richmond City, Virginia, 21.6%, were in low- and moderate-income" in c.variants[0]
    assert "five, 13.5%, were in majority-minority tracts" in c.variants[0]


def test_no_branch_shares_under_30_branches():
    assert br.share_claims(branch_facts(total=12, lmi_only=2, mmct_only=1, both=1)) == []


def test_bank_changes_count_new_banks_apart():
    rows = [{"Bank Name": "A", "Net Change": 1}, {"Bank Name": "B", "Net Change": -3},
            {"Bank Name": "C", "Net Change": 0}, {"Bank Name": "D", "Net Change": "New to this county"}]
    [c] = br.bank_change_claim(branch_facts(), {"by_bank": rows})
    assert c.variants[0] == ("Of the four banks with branches in Richmond City, Virginia, in 2026, one had more "
                             "branches in 2026 than in 2022, one had fewer, one had the same number and one was "
                             "new to the area.")


def test_bizsight_placeholders_read_as_subjects_and_hold_codes_figures():
    item = biz.ExplainItem("comparison_number_discussion", "Table", "x",
                           [biz.Direction(("low-income census tracts",), "below", token="low", level_text={
                               "below": "held a smaller share of loans in the county than across Arizona"})])
    assert check_explanation("{low} {low.level}, which a reader can see in the rows above.", item,
                             sentence_only=True) == []
    assert check_explanation("Low-income tracts got fewer loans here than they did across Arizona.", item,
                             sentence_only=True)


def test_the_narrative_block_is_shared_and_never_strands_the_note():
    pieces = nb.narrative_block("One.\n\nTwo.", ai=True, explanation="Plain words.")
    assert len(pieces) == 3                       # two paragraphs and the explanation, the note with the last


def test_every_branch_report_says_how_booked_deposits_can_throw_off_the_hhi():
    """No threshold decides it (Jay, 2026-12-07): the note is in every report with an HHI."""
    fs = branch_facts()
    fs.add(Fact("hhi.2026", "HHI", 4455, "4,455", "hhi", (2026,)))
    assert "throw off the HHI" in br.booked_note(fs, {})
    assert br.booked_note(branch_facts(), {}) == ""


def test_bizsight_narrative_names_lenders_in_proper_case():
    result = {"county_summary_table": [], "comparison_table": [], "hhi_by_year": [],
              "top_lenders_table": [{"Lender Name": "AMERICAN EXPRESS NATIONAL BANK", "Num Total": 1200, "Amt Total": 3e7},
                                    {"Lender Name": "JPMORGAN CHASE BANK", "Num Total": 900, "Amt Total": 8e7}]}
    out = biz.build_narratives(result, "Cook County", "Illinois", [2021, 2025], None)
    text = out["top_lenders_number_discussion"]
    assert "American Express National Bank" in text and "AMERICAN EXPRESS" not in text
