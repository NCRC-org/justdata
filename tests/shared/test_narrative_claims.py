"""Report text from structured claims (Jay, 2026-12-06).

Code writes every factual sentence; the model only picks, orders and joins
them. These tests pin the wording code produces (direction from the sign,
above or below from the values, bands from the HHI, ties named together, no
tract change across the 2022 boundary) and every rule the model's selection
must pass."""

import json

from justdata.shared.analysis.narrative.claims import (
    CONNECTORS, Claim, ClaimSection, check, compose, default_picks, hhi_claims, rank_claims, render,
    share_claims, vary_openings)
from justdata.shared.analysis.narrative.facts import Fact, FactSet


def share_facts(years=(2021, 2022, 2025)):
    fs = FactSet("lendsight", "Montgomery County, Maryland", list(years))
    for y, white, lmi in zip(years, (47.3, 47.0, 46.3), (20.1, 23.6, 22.6)):
        fs.add(Fact(f"race.white.{y}", f"White, share of loans, {y}", white, f"{white}%", "pct", (y,), n=8016))
        fs.add(Fact(f"tract.lmi.{y}", f"LMI tracts, share of loans, {y}", lmi, f"{lmi}%", "pct", (y,), n=8016))
    fs.get(f"race.white.{years[-1]}").compare = "above"
    fs.get(f"tract.lmi.{years[-1]}").compare = "below"
    fs.add(Fact("race.white.population", "White, population share", 39.5, "39.5%", "pct"))
    fs.add(Fact("tract.lmi.population", "LMI tracts, population share", 27.9, "27.9%", "pct"))
    return fs


def test_share_claim_states_the_comparison_the_values_support():
    claims = share_claims(share_facts(), "race", {"white": "White"}, lambda n: "White borrowers")
    text = claims[0].text()
    assert "46.3%" in text and "above their 39.5% share of the population" in text


def test_a_small_change_gets_no_claim():
    claims = share_claims(share_facts(), "race", {"white": "White"}, lambda n: "White borrowers")
    assert [c.id for c in claims] == ["race.white.share"]        # 47.3 to 46.3 is under 2 points


def test_no_tract_change_across_the_2022_boundary():
    """20.1% (2021, old tracts) to 22.6% (2025) is not a like-for-like change
    (Codex, 2026-12-06); the change is measured from 2022 (23.6%) instead."""
    fs = share_facts()
    claims = share_claims(fs, "tract", {"lmi": "LMI"}, lambda n: "low- and moderate-income census tracts",
                          tract=True, min_change=0.5)
    changes = [c for c in claims if c.id.endswith(".change")]
    assert changes and all("2021" not in v and "20.1%" not in v for c in changes for v in c.variants)
    assert "fell from 23.6% in 2022 to 22.6% in 2025" in changes[0].text()


def test_hhi_claims_take_the_band_from_the_value():
    fs = FactSet("bizsight", "Yuma County", [2021, 2025])
    fs.add(Fact("hhi.2021", "HHI, 2021", 1625, "1,625", "hhi", (2021,)))
    fs.add(Fact("hhi.2025", "HHI, 2025", 901, "901", "hhi", (2025,)))
    fs.add(Fact("hhi.state.2025", "Statewide HHI for Arizona, 2025", 619, "619", "hhi", (2025,)))
    by_id = {c.id: c for c in hhi_claims(fs, "small business lending")}
    assert "901 in 2025, which falls in the low concentration band" in by_id["hhi.level"].text()
    assert "fell from 1,625 in 2021 to 901 in 2025" in by_id["hhi.change"].text()
    assert "from moderate concentration in 2021 to low concentration in 2025" in by_id["hhi.band_change"].text()
    assert "higher than the Arizona statewide HHI of 619" in by_id["hhi.state"].text()


def test_tied_leaders_are_named_together_and_no_ordinals_are_stated():
    ranked = [Fact(f"bank.branches.{i}", "b", v, str(v), "count", (2026,), rank=i, entity=name)
              for i, (name, v) in enumerate((("SouthState Bank", 3), ("TowneBank", 3), ("Chesapeake Bank", 1)), 1)]
    claims = rank_claims("bank", ranked, 2026, "branch", "branches", "had", "had the most branches")
    assert claims[0].text().startswith("SouthState Bank and TowneBank tied for the most in 2026")
    assert all(w not in v for c in claims for v in c.variants for w in ("second", "third", "fourth"))


def section():
    return ClaimSection("race", "Table 1", [
        Claim("a", ("In 2025, A had 1%.", "A had 1% in 2025.", "A had 1%.")),
        Claim("b", ("In 2025, B had 2%.", "B had 2% in 2025.", "B had 2%.")),
        Claim("c", ("Statewide, C had 3% in 2025.",)),
    ], max_claims=2)


def pick(cid, v=0, join="", new_paragraph=False):
    return {"id": cid, "v": v, "join": join, "new_paragraph": new_paragraph}


def test_a_good_selection_passes_and_renders_code_sentences_only():
    picks = [pick("b", 1), pick("a", 2, "At the same time,")]
    assert check(section(), picks) == []
    assert render(section(), picks) == "B had 2% in 2025. At the same time, A had 1%."


def test_selection_rules():
    s = section()
    assert check(s, [])
    assert any("unknown claim id" in p for p in check(s, [pick("zzz")]))
    assert any("used twice" in p for p in check(s, [pick("a"), pick("a", 1)]))
    assert any("limit 2" in p for p in check(s, [pick("a"), pick("b", 1), pick("c")]))
    assert any("no wording v7" in p for p in check(s, [pick("a", 7)]))
    assert any("not in the list" in p for p in check(s, [pick("a", 0, "Because of this,")]))
    assert any("cannot open a paragraph" in p for p in check(s, [pick("a", 2)]))
    assert any("already has an opening phrase" in p for p in check(s, [pick("b", 1), pick("a", 0, "Also,")]))
    # Same opening: another wording of the same claim is used before check, not rejected.
    varied = vary_openings(s, [pick("a"), pick("b")])
    assert check(s, varied) == [] and render(s, varied) == "In 2025, A had 1%. B had 2% in 2025."


def test_connectors_assert_nothing():
    assert all(c in ("", "In the same year,", "At the same time,", "Also,", "Among lenders,", "Among banks,")
               for c in CONNECTORS)


def test_a_bad_reply_is_retried_then_replaced_by_code_selection():
    s = section()
    replies = iter(["not json", json.dumps({"race": [{"id": "nope"}]})])
    out = compose([s], lambda prompt: next(replies), "report", "Place", retries=1)
    assert out["race"].source == "template"
    assert out["race"].text == render(s, default_picks(s))


def test_a_good_reply_is_used():
    s = section()
    reply = json.dumps({"race": [pick("b", 1), pick("a", 2, "Also,")]})
    out = compose([s], lambda prompt: reply, "report", "Place")
    assert out["race"].source == "ai" and out["race"].text == "B had 2% in 2025. Also, A had 1%."


def test_no_model_uses_code_selection():
    out = compose([section()], None, "report", "Place")
    assert out["race"].source == "template" and out["race"].text


def test_code_selection_breaks_the_paragraph_before_the_seventh_percentage():
    s = ClaimSection("x", "T", [Claim(c, (f"In 2025, {c} had 1% and 2% and 3%.",), priority=1)
                                for c in "pqr"], max_claims=3, default=3)
    picks = default_picks(s)
    assert check(s, picks) == [] and render(s, picks).count(chr(10) * 2) == 1


# ---- fixes from the second Codex review (2026-12-06) ---------------------------

from justdata.shared.analysis.narrative.claims import ap, area_word, total_claim  # noqa: E402


def timed_section():
    return ClaimSection("x", "T", [
        Claim("span", ("Between 2021 and 2025, loans fell from 10 to 8.",)),
        Claim("one", ("In 2025, A had 1%.", "A had 1%.")),
        Claim("bank", ("In 2025, Bank A had the most branches.",), kind="bank"),
    ], max_claims=3)


def test_same_time_connectors_need_matching_years():
    s = timed_section()
    assert any("same years" in p for p in check(s, [pick("span"), pick("one", 1, "In the same year,")]))
    assert check(s, [pick("one"), pick("bank", 0, "")]) == []


def test_yearless_wording_must_follow_a_one_year_sentence():
    s = timed_section()
    assert any("must follow a sentence about one year" in p for p in check(s, [pick("span"), pick("one", 1)]))


def test_among_connectors_fit_only_their_kind():
    s = timed_section()
    assert any("does not fit" in p for p in check(s, [pick("span"), pick("one", 0, "Among lenders,")]))


def test_the_same_connector_is_not_used_twice_in_a_row():
    s = ClaimSection("x", "T", [Claim(c, (f"{c} had 1% in 2025.",)) for c in "pqr"], max_claims=3)
    twice = check(s, [pick("p"), pick("q", 0, "Also,"), pick("r", 0, "Also,")])
    assert any("repeats the one on the sentence before" in p for p in twice)
    assert check(s, [pick("p"), pick("q", 0, "Also,"), pick("r", 0, "At the same time,")]) == []


def test_percentage_limit_is_checked_on_the_paragraph_as_shown():
    s = ClaimSection("x", "T", [Claim(c, (f"In 2025, {c} had 1% and 2% and 3%.",)) for c in "pqr"], max_claims=3)
    assert any("more than 6 percentages" in p for p in check(s, [pick("p"), pick("q"), pick("r")]))
    assert check(s, [pick("p"), pick("q"), pick("r", new_paragraph=True)]) == []


def rank_fact(i, name, value, small=False):
    f = Fact(f"lender.count.{i}", f"Loans ({name})", value, str(value), "count", (2025,), rank=i, entity=name,
             n=10 if small else 1000)
    return f


def test_no_leader_when_the_first_lender_has_no_name():
    ranked = [rank_fact(2, "Named Bank", 90), rank_fact(3, "Other Bank", 80)]     # rank 1 was nameless
    assert rank_claims("lender", ranked, 2025, "loan", "loans", "made", "made the most loans") == []
    assert rank_claims("lender", [rank_fact(1, "nan", 100)], 2025, "loan", "loans", "made", "made") == []


def test_no_leader_when_every_listed_lender_ties_or_the_sample_is_small():
    tied = [rank_fact(i, f"Bank {i}", 10) for i in range(1, 6)]
    assert rank_claims("lender", tied, 2025, "loan", "loans", "made", "made the most loans") == []
    small = [rank_fact(1, "A", 5, small=True), rank_fact(2, "B", 3, small=True)]
    assert rank_claims("lender", small, 2025, "loan", "loans", "made", "made the most loans") == []


def test_small_group_trends_are_suppressed():
    fs = FactSet("lendsight", "Place County, State", [2022, 2025])
    fs.add(Fact("race.x.2022", "X, 2022", 1.0, "1.0%", "pct", (2022,), n=100))
    fs.add(Fact("race.x.2025", "X, 2025", 3.0, "3.0%", "pct", (2025,), n=100))
    claims = share_claims(fs, "race", {"x": "X"}, lambda n: "X borrowers")
    assert not [c for c in claims if c.id.endswith(".change")]          # one loan to three


def test_comparison_is_recomputed_from_the_values():
    fs = share_facts()
    fs.get("race.white.2025").compare = "below"                         # wrong upstream verdict
    text = share_claims(fs, "race", {"white": "White"}, lambda n: "White borrowers")[0].text()
    assert "above their 39.5%" in text


def test_a_percent_change_that_does_not_match_the_endpoints_is_left_out():
    a = Fact("t.2021", "Total, 2021", 100, "100", "count", (2021,))
    b = Fact("t.2025", "Total, 2025", 80, "80", "count", (2025,))
    wrong = Fact("t.change", "Change", -50.0, "-50.0%", "pct_change", (2021, 2025))
    right = Fact("t.change", "Change", -20.0, "-20.0%", "pct_change", (2021, 2025))
    assert "50.0%" not in total_claim("t", "loans", "X", a, b, wrong).text()
    assert "a decrease of 20.0%" in total_claim("t", "loans", "X", a, b, right).text()


def test_zero_hhi_gets_no_band():
    fs = FactSet("branchsight", "X", [2025])
    fs.add(Fact("hhi.2025", "HHI, 2025", 0, "0", "hhi", (2025,)))
    assert hhi_claims(fs, "bank deposits") == []


def test_negative_count_is_not_hidden_and_several_counties_are_an_area():
    assert ap(-1) == "-1" and ap(3) == "three" and ap(12) == "12"
    assert area_word("Montgomery County, Maryland") == "county's"
    assert area_word("A County, B County and C County") == "area's"


def test_paragraph_limit_matches_what_render_draws():
    """The model asked for a third paragraph; render capped it at two and a
    percentage split then opened a paragraph with a yearless sentence (live
    LendSight overview, 2026-12-06). check now holds the same limit."""
    s = ClaimSection("x", "T", [Claim(c, (f"In 2025, {c} had 1%.",)) for c in "pqr"], max_claims=3, paragraphs=2)
    picks = [pick("p"), pick("q", new_paragraph=True), pick("r", new_paragraph=True)]
    assert any("more than 2 paragraphs" in p for p in check(s, picks))



def test_code_selection_includes_the_required_claim_and_passes_check():
    s = ClaimSection("x", "T", [Claim("low", ("In 2025, L had 1%.",), priority=1),
                                Claim("must", ("In 2025, M had 2%.",), priority=0)],
                     max_claims=2, default=1, must="must")
    picks = default_picks(s)
    assert [p["id"] for p in picks] == ["must"] and check(s, picks) == []


def test_invalid_statewide_hhi_gets_no_comparison():
    fs = FactSet("bizsight", "X", [2025])
    fs.add(Fact("hhi.2025", "HHI, 2025", 100, "100", "hhi", (2025,)))
    fs.add(Fact("hhi.state.2025", "Statewide HHI for Y, 2025", -1, "-1", "hhi", (2025,)))
    assert not [c for c in hhi_claims(fs, "lending") if c.id == "hhi.state"]


def test_the_fallback_meets_the_minimum():
    """Code's own selection reaches min_claims (Codex, 2026-12-07: the minimum
    blocked every first claim, so a model outage left one sentence)."""
    from justdata.shared.analysis.narrative.claims import Claim, ClaimSection, default_picks, lowest
    claims = [Claim(f"c{i}", (f"In 2025, fact number {i} held.",), priority=10 - i, lead=i == 0) for i in range(8)]
    section = ClaimSection("overview", "overview", claims, default=8, max_claims=8, min_claims=7, paragraphs=3)
    assert len(default_picks(section)) >= lowest(section)
