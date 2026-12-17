"""Report narrative built from facts (Jay, 2026-12-04).

Code computes the facts from the tables the page shows and writes the
section text from fixed templates. The model writes at most two overview
paragraphs per report, from the fact list only, and every paragraph it
writes is checked before it is used:

    facts.py      Fact and FactSet; fact lists built from the report tables
    templates.py  deterministic sentence builders (no model)
    glossary.py   approved terms; finds acronyms and program names not in it
    banned.py     causal, verdict, speculative and outside-knowledge phrases
    validator.py  checks a paragraph against the facts and the rules
    generate.py   overview flow: facts -> model -> validate -> retry once ->
                  template fallback
"""

from justdata.shared.analysis.narrative.facts import Fact, FactSet  # noqa: F401
from justdata.shared.analysis.narrative.validator import validate, Violation  # noqa: F401
from justdata.shared.analysis.narrative.generate import generate_overview, OverviewResult  # noqa: F401
