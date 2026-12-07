"""Comparison claims: every figure and every direction from the table's own
values (2026-12-06)."""
from justdata.shared.analysis.narrative.compare import (
    LenderRow, Measure, lender_market_claims, lender_type_share_claims, ratio_claims, top_share_claim)
from justdata.shared.analysis.narrative.claims import share_claims
from justdata.shared.analysis.narrative.facts import Fact, FactSet


def share_facts(rows, years=(2021, 2025), n=5000):
    """rows: {slug: (first share, last share, population share)}."""
    fs = FactSet("lendsight", "Test County, Maryland", list(years))
    first, last = years[0], years[-1]
    for slug, (a, b, pop) in rows.items():
        for y, v in ((first, a), (last, b)):
            fs.add(Fact(f"race.{slug}.{y}", f"{slug}, {y}", v, f"{v:.1f}%", "pct", (y,), n=n, compare="x"))
        fs.add(Fact(f"race.{slug}.population", f"{slug}, population", pop, f"{pop:.1f}%", "pct", ()))
    return fs


def test_ratio_is_loans_for_every_10_rounded():
    fs = share_facts({"black": (41.4, 41.4, 58.5)})
    [c] = ratio_claims(fs, "race", {"black": "Black"}, lambda n: "Black borrowers")
    assert "about 7 loans for every 10" in c.variants[0]


def test_no_ratio_when_lending_matches_the_population():
    fs = share_facts({"white": (40.0, 40.4, 40.0)})
    assert ratio_claims(fs, "race", {"white": "White"}, lambda n: "White borrowers") == []


def test_no_ratio_on_a_tiny_population_share():
    fs = share_facts({"pacific": (0.5, 0.9, 0.4)})
    assert ratio_claims(fs, "race", {"pacific": "Pacific"}, lambda n: "x") == []


def test_no_gap_trend_from_one_population_figure():
    """The table has one population share, the latest; it cannot say whether a
    gap narrowed (Codex, 2026-12-07)."""
    for rows in ({"black": (30.0, 40.0, 58.5)}, {"white": (45.0, 50.0, 40.0)}, {"black": (50.0, 62.0, 58.5)}):
        slug_ = next(iter(rows))
        fs = share_facts(rows)
        change = next(c for c in share_claims(fs, "race", {slug_: slug_.title()}, lambda n: "borrowers")
                      if c.id.endswith(".change"))
        assert all("gap" not in v for v in change.variants)


def test_no_ratio_on_too_few_loans():
    """10% of 100 loans against a 5% population share is 10 loans against 5
    expected; 3% of 100 against 2% is 3 against 2: too few (Codex, 2026-12-07)."""
    assert ratio_claims(share_facts({"g": (3.0, 3.0, 2.0)}, n=100), "race", {"g": "G"}, lambda n: "x") == []
    assert ratio_claims(share_facts({"g": (10.0, 10.0, 5.0)}, n=100), "race", {"g": "G"}, lambda n: "x")


MMCT = Measure("mmct", "MMCT (%)", 60.0, "60.0%", "loans in majority-minority census tracts",
               "loans in majority-minority census tracts")


def lenders(*rows):
    return [LenderRow(name, kind, total, {"mmct": share}) for name, kind, total, share in rows]


def test_range_names_the_extremes_and_the_market():
    ls = lenders(("A Bank", "Bank or Affiliate", 100, 80.0), ("B Mortgage", "Mortgage Company", 90, 40.0),
                 ("C Bank", "Bank or Affiliate", 50, 60.0))
    rng = next(c for c in lender_market_claims(ls, [MMCT], "the 3 lenders", 2025) if c.id.endswith(".range"))
    assert "A Bank had the largest share" in rng.variants[0] and "B Mortgage the smallest, 40.0%" in rng.variants[0]
    assert "60.0%" in rng.variants[0]


def test_lenders_under_30_loans_are_left_out_and_the_set_says_so():
    """Codex, 2026-12-07: "Among the four lenders" while leaving out the one
    with the largest share."""
    ls = lenders(("Tiny", "Mortgage Company", 12, 99.0), ("A", "Bank or Affiliate", 100, 70.0),
                 ("B", "Mortgage Company", 90, 40.0), ("C", "Bank or Affiliate", 50, 55.0))
    claims = lender_market_claims(ls, [MMCT], "the 4 lenders with the most loans", 2025)
    text = " ".join(c.variants[0] for c in claims)
    assert "Tiny" not in text
    assert "Among the three of the 4 lenders with the most loans with 30 or more loans" in text


def test_a_tie_at_the_top_drops_the_range():
    ls = lenders(("A", "Bank or Affiliate", 100, 80.0), ("B", "Mortgage Company", 90, 80.0),
                 ("C", "Bank or Affiliate", 50, 40.0))
    assert not [c for c in lender_market_claims(ls, [MMCT], "x", 2025) if c.id.endswith(".range")]


def test_counts_below_and_above_the_market():
    ls = lenders(("A", "Bank or Affiliate", 100, 80.0), ("B", "Mortgage Company", 90, 40.0),
                 ("C", "Bank or Affiliate", 50, 50.0), ("D", "Mortgage Company", 40, 60.0))
    below = next(c for c in lender_market_claims(ls, [MMCT], "the 4 lenders", 2025) if c.id.endswith(".below"))
    assert "two made a smaller share" in below.variants[0] and "one made a larger share" in below.variants[0]


def test_type_shares_come_from_summed_counts():
    ls = lenders(("A", "Bank or Affiliate", 100, 80.0), ("B", "Bank or Affiliate", 100, 60.0),
                 ("C", "Mortgage Company", 200, 50.0), ("D", "Mortgage Company", 100, 20.0))
    [c] = lender_type_share_claims(ls, [MMCT], "x", 2025)
    # banks (80 + 60) / 200 = 70.0%; mortgage companies (100 + 20) / 300 = 40.0%
    assert "banks and their affiliates made 70.0%" in c.variants[0] and "40.0% for mortgage companies" in c.variants[0]


def test_no_type_shares_for_race_columns_whose_base_the_table_does_not_show():
    race = Measure("black", "Black (%)", 40.0, "40.0%", "x", "loans to Black borrowers", exact=False)
    ls = [LenderRow(n, k, t, {"black": v}) for n, k, t, v in (("A", "Bank or Affiliate", 100, 50.0),
          ("B", "Bank or Affiliate", 100, 30.0), ("C", "Mortgage Company", 100, 20.0), ("D", "Mortgage Company", 90, 10.0))]
    assert lender_type_share_claims(ls, [race], "x", 2025) == []


def test_top_five_share_and_a_tie_at_the_cut():
    ls = lenders(*[(f"L{i}", "Mortgage Company", t, 50.0) for i, t in enumerate((500, 400, 300, 200, 100, 50))])
    [c] = top_share_claim(ls, 5000, 2025)
    assert "1,500 of the 5,000 loans" in c.variants[0] and "30.0%" in c.variants[0]
    tied = lenders(*[(f"L{i}", "Mortgage Company", t, 50.0) for i, t in enumerate((500, 400, 300, 200, 100, 100))])
    assert top_share_claim(tied, 5000, 2025) == []


def test_type_shares_count_every_lender_of_the_type():
    """A bank under 30 loans still belongs to "banks among the 20"."""
    ls = lenders(("A", "Bank or Affiliate", 100, 80.0), ("B", "Bank or Affiliate", 100, 60.0),
                 ("Tiny", "Bank or Affiliate", 10, 0.0),
                 ("C", "Mortgage Company", 200, 50.0), ("D", "Mortgage Company", 100, 20.0))
    [c] = lender_type_share_claims(ls, [MMCT], "x", 2025)
    # banks (80 + 60 + 0) / 210 = 66.7%
    assert "banks and their affiliates made 66.7%" in c.variants[0]
