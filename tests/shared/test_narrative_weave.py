"""The woven narrative: the model's prose, code's figures (2026-12-07)."""
import pathlib

from justdata.shared.analysis.narrative.weave import Group, WeaveSection, check, fill, weave

SECTION = WeaveSection(
    "race", "Table 1: loans by race and ethnicity", "The table sets loans beside population.",
    [Group("black", "Black borrowers", {"share": ("41.4%", 41.4), "pop": ("58.5%", 58.5),
                                        "per10": ("about 7 loans for every 10 they would have received", 7.0)}),
     Group("hispanic", "Hispanic borrowers", {"share": ("11.7%", 11.7), "pop": ("8.2%", 8.2), "first": ("7.3%", 7.3)})],
    {"year": "2025", "first_year": "2021", "place": "Baltimore City, Maryland"},
    {"def_tract": "a census tract is a neighborhood-sized area drawn by the Census Bureau"})

GOOD = ("{black} received {black.share} of the home loans made in {year}, below their {black.pop} share of the "
        "population. The share of loans going to {hispanic} rose from {hispanic.first} in {first_year} to "
        "{hispanic.share} in {year}. To read each row, set a group's share of loans beside its share of residents. "
        "A home loan is how many families come to own a home.")


def one(sentence):
    """Problems for one sentence, apart from the paragraph's length."""
    return [p for p in check(sentence, SECTION) if "sentences; write" not in p]


def test_slots_are_filled_with_codes_words():
    assert fill("{black} received {black.share} of loans in {year}.", SECTION) == \
        "Black borrowers received 41.4% of loans in 2025."


def test_a_good_narrative_passes():
    assert check(GOOD, SECTION) == []


def test_a_comparison_word_is_held_to_the_values():
    assert one("{black} received {black.share} of loans, above their {black.pop} share of the population.")
    assert one("{hispanic} received {hispanic.share} of loans, above their {hispanic.pop} share of the population.") == []


def test_a_trend_word_is_held_to_the_values():
    assert one("The share of loans to {hispanic} fell from {hispanic.first} to {hispanic.share}.")
    assert one("The share of loans to {black} rose to {black.share} over the period.")       # no first-year slot


def test_figures_names_and_definitions_are_slots_only():
    assert one("{black} received 41.4% of loans in the city this year.")                      # a typed figure
    assert one("Lending to {black} in 2025 was {black.share} of loans.")                      # a typed year
    assert one("Black borrowers received {black.share} of loans made here.")                  # a figure without its name slot
    assert one("A census tract is a small area where the median income is measured.")         # its own definition
    assert one("{def_tract}.") == []


def test_a_general_sentence_may_not_speak_for_this_place():
    assert one("Lending here has moved toward neighborhoods on the west side of the city.")
    assert one("A group whose share of loans matches its share of residents gets loans in step with its size.") == []


def test_no_verdict_on_access_from_a_share():
    assert one("When a group's share of loans trails its share of residents, its members have less access to buying a home.")


def test_a_count_of_what_is_on_the_page_is_not_a_figure():
    assert one("The table also shows these two together as one row for the reader.") == []
    assert one("Two lenders made loans in the neighborhoods the table lists.")


def test_a_failed_section_is_left_out_so_code_text_stands():
    assert weave([SECTION], lambda prompt: "{black} received 41.4% of loans.", retries=1) == {}
    assert weave([SECTION], lambda prompt: GOOD)["race"].startswith("Black borrowers received 41.4%")


def test_no_source_file_holds_a_stray_control_character():
    """A lost backslash turns a regex word boundary into a backspace, and the
    pattern then matches nothing (it happened four times on 2026-12-07)."""
    root = pathlib.Path(__file__).resolve().parents[2] / "justdata"
    for folder in ("shared/analysis/narrative", "shared/pdf", "apps/lendsight", "apps/bizsight", "apps/branchsight"):
        for path in (root / folder).glob("*.py"):
            text = path.read_text(encoding="utf-8")
            assert not any(ch in text for ch in "\x07\x08\x0b\x0c"), path
