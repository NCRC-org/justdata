"""The report overview: the one place the model writes (Jay, 2026-12-04).

Flow: build the facts -> ask the model for at most two short paragraphs that
restate them -> validate -> on violations ask once more with the list ->
if it still fails (or the model is off or errors) use the template overview.
One call per report, two at most, so the AI cost stays low.

Each validation is logged as one structured line with the app, the attempt,
the outcome and the violation codes with counts. No report text, names or
figures go into the log.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Iterable, List, Optional

from justdata.shared.analysis.narrative.banned import prompt_summary
from justdata.shared.analysis.narrative.facts import FactSet
from justdata.shared.analysis.narrative.glossary import glossary_lines
from justdata.shared.analysis.narrative.validator import MAX_PERCENTAGES, MAX_WORDS, Violation, validate

MAX_PARAGRAPHS = 2
OVERVIEW_MAX_TOKENS = 500


@dataclass
class OverviewResult:
    text: str
    source: str                      # "ai" or "template"
    attempts: int = 0
    violations: List[Violation] = field(default_factory=list)

    @property
    def is_ai(self) -> bool:
        return self.source == "ai"


def build_prompt(facts: FactSet, report: str, terms: Iterable[str] = (), layout: str = "") -> str:
    """The overview prompt: the fact list and the rules, nothing else. layout,
    when given, says what goes in each paragraph: a live-model run showed the
    model ignores a percentage count but follows a stated split (2026-12-04)."""
    span = (f"{facts.first_year} to {facts.last_year}" if facts.first_year != facts.last_year
            else str(facts.last_year))
    names = ", ".join(sorted(facts.names)) or "none"
    shape = f"- {layout}" if layout else "- One or two short paragraphs, three to six sentences in all."
    return f"""Write the overview paragraph for a {report} for {facts.place}, {span}.
Use ONLY the facts below. Restate them. Do not explain, interpret or judge them.

FACTS (quote each figure exactly as written here):
{facts.prompt_lines()}

TERMS YOU MAY USE (and no other acronyms or program names):
{glossary_lines(terms, getattr(facts, 'app', None))}

RULES
{shape}
- Every number must be a figure from the facts, written as shown. Do not compute new numbers: no differences, gaps, sums, ratios or averages.
- Years must be between {facts.first_year} and {facts.last_year}.
- Name only these lenders or banks, spelled as shown: {names}. Call one the largest or the top only on the measure its fact gives (count of loans, dollar amount or branches).
- Say "every year" or "each year" only for a fact marked "rose every year" or "fell every year".
- Say above or below the population share only as the fact says.
- Write group and tract names in lowercase plain words, as in "low- and moderate-income census tracts" or "majority-minority census tracts". Capitalize race and ethnicity names (Black, White, Hispanic, Asian, Indigenous, Multiracial) and keep lender names as shown. Census tracts do not receive loans: write "loans in" a tract group.
- Write a negative change as a decrease, for example "a decrease of 38.5%", never "a change of -38.5%". Write a count that went down as a loss ("a net loss of 6 branches"), never "a net change of 6".
- At most {MAX_PERCENTAGES} percentages in a paragraph, counting every figure with a % sign.
- At most {MAX_WORDS} words in a sentence.
- No causes, reasons, effects, predictions, judgments, recommendations or adjectives that editorialize.
- Do not use these words or phrases:
{prompt_summary()}
- No outside knowledge: no national figures, other places, history, events, laws, programs, occupations or other research.
- AP style. No em dashes. No Oxford comma. No first person. No headings, bullets, bold or links.
- These rules override any allowance in the style guide for words such as "suggest" or "appear".
Return only the paragraphs."""


def retry_prompt(prompt: str, draft: str, violations: List[Violation]) -> str:
    listed = "\n".join(f"- {v}" for v in violations)
    return (f"{prompt}\n\nYOUR PREVIOUS DRAFT:\n{draft}\n\nIT BROKE THESE RULES:\n{listed}\n\n"
            "Rewrite it so it breaks none of them. Drop any sentence you cannot fix. Return only the paragraphs.")


def _log(app: str, attempt: int, outcome: str, violations: List[Violation]) -> None:
    """One line per validation: codes and counts only, never the text."""
    try:
        from justdata.shared.utils.query_context import current_job
        job = current_job()
    except Exception:
        job = None
    entry = {"app": app, "job": job, "attempt": attempt, "outcome": outcome,
             "violations": dict(Counter(v.code for v in violations))}
    print("[narrative-validate] " + json.dumps(entry, sort_keys=True), flush=True)


def generate_overview(facts: FactSet, fallback: Callable[[], str], ask: Optional[Callable[[str], str]],
                      report: str, terms: Iterable[str] = (), retries: int = 1,
                      layout: str = "") -> OverviewResult:
    """At most two paragraphs written by the model from the facts, or the
    template overview (fallback()) when the model is off, fails or breaks a
    rule twice. ask(prompt) returns the model's text."""
    if ask is None or not facts.usable():
        return OverviewResult(fallback(), "template")
    prompt = build_prompt(facts, report, terms, layout)
    attempt, violations, text = 0, [], ""
    while attempt <= retries:
        attempt += 1
        try:
            text = (ask(prompt if attempt == 1 else retry_prompt(prompt, text, violations)) or "").strip()
        except Exception as e:  # the model is down: the template stands in
            _log(facts.app, attempt, f"error:{type(e).__name__}", [])
            return OverviewResult(fallback(), "template", attempt)
        violations = validate(text, facts, max_paragraphs=MAX_PARAGRAPHS)
        if not violations:
            _log(facts.app, attempt, "pass", [])
            return OverviewResult(text, "ai", attempt)
        _log(facts.app, attempt, "fail", violations)
    _log(facts.app, attempt, "template", violations)
    return OverviewResult(fallback(), "template", attempt, violations)


def overview_or_template(analyzer, facts: FactSet, fallback: Callable[[], str]) -> OverviewResult:
    """The analyzer's overview, or the template one when there is no
    analyzer or it raises; a failed model call never costs a section."""
    if analyzer is None:
        return OverviewResult(fallback(), "template")
    try:
        return analyzer.generate_overview(facts, fallback)
    except Exception as e:
        _log(facts.app, 0, f"error:{type(e).__name__}", [])
        return OverviewResult(fallback(), "template")
