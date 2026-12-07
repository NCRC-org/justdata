"""The woven narrative: the model's prose, code's figures (2026-12-07)."""
import pathlib

from justdata.shared.analysis.narrative.weave import (
    WEAVE_EFFORTS, Group, WeaveSection, check, fill, parse_verdict, sources, verify_prompt, weave, weave_one)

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


def test_a_refused_draft_is_rerun_with_its_problems_and_rising_effort():
    seen = []

    def ask(prompt, effort):
        seen.append((prompt, effort))
        return GOOD if len(seen) == 3 else "{black} received 41.4% of loans."
    text, problems, attempts = weave_one(SECTION, ask)
    assert text.startswith("Black borrowers received 41.4%") and problems == [] and attempts == 3
    assert [e for _, e in seen] == list(WEAVE_EFFORTS[:3])
    assert seen[1][0] != seen[0][0]                     # the rerun is told what went wrong


def test_a_section_that_never_passes_is_exhausted_not_shown():
    calls = []

    def ask(prompt, effort):
        calls.append(effort)
        return "{black} received 41.4% of loans."
    text, problems, attempts = weave_one(SECTION, ask)
    assert text == "" and problems and attempts == len(WEAVE_EFFORTS) == len(calls)
    assert calls[-1] == "high"


def test_the_second_model_can_refuse_a_draft_that_passed_codes_checks():
    verdicts = iter(['{"ok": false, "problems": ["the second sentence says lending rose for the wrong group"]}',
                     '{"ok": true}'])
    asked = []

    def verify(prompt):
        asked.append(prompt)
        return next(verdicts)
    drafts = []

    def ask(prompt, effort):
        drafts.append(prompt)
        return GOOD
    text, problems, attempts = weave_one(SECTION, ask, verify=verify)
    assert text and attempts == 2 and len(asked) == 2
    assert "the wrong group" in drafts[1]               # the refusal goes back to the writer
    assert "Black borrowers received 41.4%" in asked[0]  # the checker reads the filled text


def test_a_checker_that_cannot_be_read_or_reached_refuses():
    assert parse_verdict("looks fine to me") == (False, ["the checker's reply could not be read"])
    assert parse_verdict('```json ' + '{"ok": true}' + ' ```') == (True, [])
    assert parse_verdict('{"ok": true, "problems": ["x"]}') == (False, ["x"])

    def down(prompt):
        raise RuntimeError("timeout")
    text, problems, _ = weave_one(SECTION, lambda p, e: GOOD, verify=down)
    assert text == "" and "could not be reached" in problems[0]


def test_the_checker_sees_every_figure_and_definition():
    src = sources(SECTION)
    for figure in ("41.4%", "58.5%", "11.7%", "8.2%", "7.3%", "Baltimore City, Maryland", "census tract"):
        assert figure in src
    assert "JSON" in verify_prompt("text", SECTION)


def test_a_rerun_is_told_every_earlier_refusal():
    prompts = []

    def ask(prompt, effort):
        prompts.append(prompt)
        return ["{black} received 41.4% of loans.", "{black} received {black.share} of loans here.", GOOD][len(prompts) - 1]
    text, _, attempts = weave_one(SECTION, ask)
    assert text and attempts == 3
    assert "41.4%" in prompts[2] and "here" in prompts[2]     # both earlier refusals, not only the last


def test_saying_what_the_report_counts_is_not_about_applications():
    import dataclasses
    loans = dataclasses.replace(SECTION, no_applications=True)
    assert not [p for p in check("The table counts loans made, not applications.", loans) if "applications" in p]
    assert [p for p in check("Fewer people applied for loans.", loans) if "applications" in p]


def test_no_source_file_holds_a_stray_control_character():
    """A lost backslash turns a regex word boundary into a backspace, and the
    pattern then matches nothing (it happened four times on 2026-12-07)."""
    root = pathlib.Path(__file__).resolve().parents[2] / "justdata"
    for folder in ("shared/analysis/narrative", "shared/pdf", "apps/lendsight", "apps/bizsight", "apps/branchsight"):
        for path in (root / folder).glob("*.py"):
            text = path.read_text(encoding="utf-8")
            assert not any(ch in text for ch in "\x07\x08\x0b\x0c"), path
