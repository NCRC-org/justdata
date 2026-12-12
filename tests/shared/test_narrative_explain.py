""""What this means": the model's own words, held to code's data (2026-12-06)."""
import pytest

from justdata.shared.analysis.narrative.explain import (
    Direction, ExplainItem, check_explanation, explain, keep_passing, render_explanation)

DIRS = [Direction(("White borrowers", "White"), "above", token="white"),
        Direction(("Black borrowers", "Black"), "below", "up", token="black", span="2021 and 2025"),
        Direction(("low-income census tracts", "low-income tracts"), "below", token="low", tract=True)]
ITEM = ExplainItem("race", "Table 1", "In 2025, Black borrowers received about 7 loans for every 10 ...", DIRS)


def sentence(text, item=ITEM, names=()):
    return check_explanation(text, item, names, sentence_only=True)


def test_placeholders_carry_code_direction():
    out = render_explanation("{black} {black.level}, and {black} {black.trend}.", ITEM)
    assert out == ("Black borrowers got fewer home loans than their numbers would bring, and Black borrowers "
                   "saw its share of loans rise between 2021 and 2025.")


def test_a_tract_placeholder_compares_with_where_people_live():
    assert "the number of people living there" in render_explanation("{low} {low.level}.", ITEM)


@pytest.mark.parametrize("text", [
    "Black borrowers got more home loans than their numbers would bring in the county.",   # wrong way
    "White borrowers saw this pattern in the figures above.",                               # borrowed direction
    "Twenty lenders made loans to borrowers in the county this year, the report shows.",    # number word
    "Rocket Mortgage made many loans to borrowers who live in the county this year.",       # a lender name
    "The gap for Black borrowers is wide when you set the loan share beside the population.",  # size word
    "Lending to Black borrowers fell short because of redlining in the county's history.",  # cause and verdict
    "{nobody} {nobody.level} when you compare their loans with the population.",            # unknown placeholder
    "Black borrowers make up more than half of the people who live in the city today.",      # unchecked figure
    "A majority-minority census tract is a neighborhood where more than half the residents are people of color.",  # old wording
    "Black residents are 50% or more of the people who live in the city today.",             # new wording, not the definition
    "When a group's share of loans stays below its share year after year, fewer families buy homes.",
    "{black} {black.level}, a different pattern from their lower-income neighbors in the county.",
    "This matters for the county.",                                                         # not a full sentence
    "{black} {black.level}, receiving about thirteen loans for every ten in the county.",   # a teen number word
    "Black borrowers are people who identify as Black and applied for a home loan in the county.",  # applications
    "{black} {black.level}, so fewer Black families are buying homes in the county.",   # a consequence about people
    "When a neighborhood gets fewer loans than its population would bring, fewer people there buy homes.",   # counts people
    "One lender served borrowers throughout the county in the year this report covers.",  # a count
    "Because a handful of lenders make so much of the lending here, their choices carry weight.",  # size
    "Set the income rows beside the population column to see who holds a home loan here.",  # holding
    "The table says something about who in the county is building wealth and who is not.",  # left out
    "Mortgage lending contracted across the county over the period this report covers.",  # a trend
    "Lending in the county looked very different in 2025 than in earlier periods.",  # a year
])
def test_refused(text):
    assert sentence(text)


@pytest.mark.parametrize("text", [
    "{black} {black.level} when lending is set beside who lives in the county.",
    "Reading each row against the population column shows whether lending matches who lives here.",
    "This matters because a home is how many families hold their savings over the years.",
    "When a neighborhood gets fewer loans than its population would bring, its residents have less mortgage credit.",
    "The comparison above counts how many loans a group got for every ten it would get if lending matched.",
    "A majority-minority census tract is a neighborhood where 50% or more of the residents are people of color.",
    "In a majority-minority census tract, people of color are 50% or more of residents.",
])
def test_passes(text):
    assert sentence(text) == []


def test_because_is_refused_where_it_could_explain_the_data():
    assert sentence("{black} {black.level} because lenders here favor other borrowers in the county.")


def test_ten_is_a_number_word_when_the_section_has_no_for_every_10():
    item = ExplainItem("hhi", "HHI", "The HHI was 189.", [])
    assert sentence("The comparison counts how many loans a group got for every ten it would get here.", item) == []
    assert sentence("There were ten lenders active in the county in the year this report covers.", item)


def test_a_one_word_lender_name_matches_only_its_own_case():
    assert sentence("Borrowers with lower incomes can compare many lenders in the county this year.",
                    ExplainItem("hhi", "HHI", "x", [], concentration=True), names=["LOWER"]) == []
    assert sentence("LOWER made loans to many borrowers who live in the county this year.",
                    ExplainItem("hhi", "HHI", "x", [], concentration=True), names=["LOWER"])


def test_a_sentence_pointing_back_at_a_dropped_one_goes_too():
    raw = ("Black borrowers got more home loans than their numbers would bring in the county. "
           "Within that group, each row of the table can be read against the population column. "
           "Reading each row against the population column shows whether lending matches who lives here. "
           "This matters because a home is how many families hold their savings over the years. "
           "When a neighborhood gets fewer loans than its population would bring, its residents have less mortgage credit.")
    para, problems = keep_passing(raw, ITEM)
    assert para.startswith("Reading each row") and "Within that group" not in para
    assert any("points back" in p for p in problems)


def test_too_few_passing_sentences_means_no_paragraph():
    calls = []

    def ask(prompt):
        calls.append(prompt)
        return '{"race": "Black borrowers got more home loans than their numbers would bring here. Short."}'
    assert explain([ITEM], ask, "report", "Test County") == {}
    assert len(calls) == 4                         # first try and three retries


def test_a_passing_paragraph_is_returned_filled_in():
    good = ("{black} {black.level} when lending is set beside who lives in the county. "
            "Reading each row against the population column shows whether lending matches who lives here. "
            "This matters because a home is how many families hold their savings over the years.")
    out = explain([ITEM], lambda p: '{"race": "%s"}' % good, "report", "Test County")
    assert out["race"].startswith("Black borrowers got fewer home loans than their numbers would bring")


def test_model_down_means_no_paragraph():
    def down(prompt):
        raise RuntimeError("model error")
    assert explain([ITEM], down, "report", "Test County") == {}


def test_part_of_a_lender_name_is_still_a_name():
    assert sentence("Rocket served many borrowers who live in the county in the period covered.",
                    names=["ROCKET MORTGAGE, LLC"])
    assert sentence("Reading each row against the population column shows whether lending matches who lives here.",
                    names=["ROCKET MORTGAGE, LLC", "FIRST HOME MORTGAGE"]) == []


def test_code_filled_words_are_not_the_models_figures():
    """A trend placeholder carries code's years, and a group name may carry a
    figure or an ordinal; neither is the model's (2026-12-07)."""
    assert sentence("{black} {black.trend}, which a reader can follow across the table.") == []
    item = ExplainItem("bz", "Table", "x", [Direction(("loans under $100,000", "small loans"), "", "up",
                       token="small", trend_text={"up": "made up a larger share of loans at the end of the period"})])
    assert sentence("{small} {small.trend}, and the table shows how loan sizes shifted here.", item) == []
    assert sentence("Loans under $100,000 are the kind most local shops take out for equipment.", item)


def test_a_direction_placeholder_follows_its_name():
    """Live run, 2026-12-07: "loans under $100,000 and made up a larger share"."""
    assert sentence("{black} and {black.level} when lending is set beside who lives in the county.")
    assert sentence("Black borrowers {black.level} when lending is set beside who lives in the county.")
    assert sentence("{black} {black.level} when lending is set beside who lives in the county.") == []


def test_only_the_concentration_section_says_lending_is_concentrated():
    """Live run, 2026-12-07 (Wayne County): "Because lending is concentrated
    among a set of lenders" under the lender table of an unconcentrated market."""
    lenders = ExplainItem("top_lenders_detailed_discussion", "Table", "x", [])
    assert sentence("Because lending is concentrated among a set of lenders, their choices carry weight here.", lenders)
    assert sentence("Where mortgage lending concentrates shapes which neighborhoods see new homeowners.", lenders) == []


def test_the_concentration_section_names_the_areas_own_band():
    hhi = ExplainItem("market_concentration_discussion", "HHI", "x", [], concentration=True, band="unconcentrated")
    assert sentence("The market for home loans in the county is highly concentrated by this measure.", hhi)
    assert sentence("The market for home loans in the county is unconcentrated by this measure.", hhi) == []
    assert sentence("Regulators call a market unconcentrated, moderately concentrated or highly concentrated.",
                    hhi) == []
