"""Phrases a report narrative may never use (Jay, 2026-12-04).

Narratives restate the data. They never explain it (causal), judge it
(verdict), guess at it (speculative), editorialize, or bring in knowledge
from outside the report. This list is data: add a row to extend it.

Each entry is (pattern, category). Patterns are regular expressions matched
case-insensitively on word boundaries; a plain phrase works as written.
Some entries are allowed when the fact list carries a matching flag
(CONDITIONAL below), for example "merger" when the facts include a merger.
"""

import re
from typing import Iterable, List, Tuple

BANNED: List[Tuple[str, str]] = [
    # Causal
    (r"due to", "causal"), (r"because", "causal"), (r"owing to", "causal"),
    (r"as a result", "causal"), (r"result(?:s|ed)? (?:of|from|in)", "causal"),
    (r"driven by", "causal"), (r"drives?", "causal"), (r"tied to", "causal"),
    (r"attribut\w*", "causal"), (r"caus(?:e|es|ed|ing)", "causal"),
    (r"led to", "causal"), (r"stems? from", "causal"), (r"thanks to", "causal"),
    (r"explain(?:s|ed)?", "causal"), (r"contribut\w*", "causal"),
    (r"reflect(?:s|ed|ing)?", "causal"), (r"traces? back", "causal"),
    (r"roots? in", "causal"),
    # Speculative
    (r"likely", "speculative"), (r"unlikely", "speculative"), (r"probabl\w*", "speculative"),
    (r"suggest\w*", "speculative"), (r"indicat\w*", "speculative"), (r"points? to", "speculative"),
    (r"may (?:have|be|reflect|indicate|suggest)", "speculative"), (r"might", "speculative"),
    (r"could (?:be|have|reflect|indicate)", "speculative"), (r"perhaps", "speculative"),
    (r"appear(?:s|ed)? to", "speculative"), (r"seem(?:s|ed)?", "speculative"),
    (r"implies|implying|implication\w*", "speculative"), (r"presumably", "speculative"),
    # Verdict and structural explanations
    (r"persist\w*", "verdict"), (r"structural", "verdict"), (r"barriers?", "verdict"),
    (r"discriminat\w*", "verdict"), (r"redlin\w*", "verdict"), (r"disinvest\w*", "verdict"),
    (r"algorithm\w*", "verdict"), (r"underserved", "verdict"), (r"underbanked", "verdict"),
    (r"inequit\w*", "verdict"), (r"disparit\w*", "verdict"), (r"unfair\w*", "verdict"),
    (r"bias\w*", "verdict"), (r"fewer (?:choices|options|alternatives)", "verdict"),
    (r"(?:fewer|limited) banking alternatives", "verdict"), (r"competitive pressure", "verdict"),
    (r"consolidat\w*", "verdict"), (r"banking deserts?", "verdict"), (r"credit deserts?", "verdict"),
    (r"wealth[- ]building", "verdict"), (r"concerning", "verdict"), (r"troubling", "verdict"),
    (r"(?:lending|access|credit|mortgage) gap", "verdict"), (r"left behind", "verdict"),
    (r"fail(?:s|ed|ing)? to", "verdict"), (r"shortfall", "verdict"),
    # Events the report does not show
    (r"mergers?", "outside_knowledge"), (r"acquisitions?", "outside_knowledge"),
    (r"pandemic", "outside_knowledge"), (r"covid\w*", "outside_knowledge"),
    (r"recession", "outside_knowledge"), (r"interest rates?", "outside_knowledge"),
    (r"rate (?:hikes?|increases?|environment)", "outside_knowledge"),
    (r"boundary changes?", "outside_knowledge"), (r"redistricting", "outside_knowledge"),
    # Outside knowledge and comparisons the report does not make
    (r"national(?:ly)?(?: trends?| average| patterns?)?", "outside_knowledge"),
    (r"in the (?:country|nation|US|United States)", "outside_knowledge"),
    (r"across the (?:country|nation|US|United States)", "outside_knowledge"),
    (r"(?:most|least) populat\w*", "outside_knowledge"), (r"research (?:shows|finds|has found)", "outside_knowledge"),
    (r"studies (?:show|find)", "outside_knowledge"), (r"according to", "outside_knowledge"),
    (r"NCRC(?:'s)? (?:research|report|reports|analysis|study)", "outside_knowledge"),
    (r"historically", "outside_knowledge"), (r"in recent years", "outside_knowledge"),
    # Occupations and people the data do not describe
    (r"teachers?", "outside_knowledge"), (r"nurses?", "outside_knowledge"),
    (r"(?:service|essential|hourly|gig) workers?", "outside_knowledge"),
    (r"firefighters?", "outside_knowledge"), (r"police officers?", "outside_knowledge"),
    (r"families", "outside_knowledge"), (r"first[- ]time (?:home)?buyers?", "outside_knowledge"),
    (r"retirees?", "outside_knowledge"), (r"immigrants?", "outside_knowledge"),
    # Editorial adjectives and intensifiers
    (r"dramatic(?:ally)?", "editorial"), (r"sharp(?:ly)?", "editorial"), (r"striking(?:ly)?", "editorial"),
    (r"alarming(?:ly)?", "editorial"), (r"significant(?:ly)?", "editorial"), (r"notabl[ey]", "editorial"),
    (r"substantial(?:ly)?", "editorial"), (r"considerabl[ey]", "editorial"), (r"remarkabl[ey]", "editorial"),
    (r"stark(?:ly)?", "editorial"), (r"severe(?:ly)?", "editorial"), (r"egregious(?:ly)?", "editorial"),
    (r"impressive(?:ly)?", "editorial"), (r"worrying", "editorial"), (r"only", "editorial"),
    (r"just", "editorial"), (r"merely", "editorial"), (r"surg(?:e|ed|ing)", "editorial"),
    (r"plummet\w*", "editorial"), (r"soar\w*", "editorial"), (r"skyrocket\w*", "editorial"),
    (r"collaps\w*", "editorial"), (r"robust", "editorial"), (r"healthy", "editorial"),
    (r"dominat\w*", "editorial"), (r"strong(?:ly)?", "editorial"), (r"weak(?:ly|ness)?", "editorial"),
    (r"(?:vast|overwhelming) majority", "editorial"),
]

# Allowed when the fact list carries the flag named here.
CONDITIONAL = {
    r"mergers?": "merger",
    r"acquisitions?": "merger",
    r"significant(?:ly)?": "significance_test",
    # BizSight's Section 3 shows national figures, so its facts may name them.
    r"national(?:ly)?(?: trends?| average| patterns?)?": "national_benchmark",
}

_COMPILED = [(re.compile(rf"(?<![\w-]){p}(?![\w-])", re.IGNORECASE), p, c) for p, c in BANNED]


def banned_phrases(text: str, allow: Iterable[str] = ()) -> List[Tuple[str, str]]:
    """(phrase found, category) for each banned phrase in text. allow holds
    fact-list flags such as "merger" that lift a conditional entry."""
    allow = set(allow or ())
    hits = []
    for rx, pattern, category in _COMPILED:
        flag = CONDITIONAL.get(pattern)
        if flag and flag in allow:
            continue
        for m in rx.finditer(text or ""):
            hits.append((m.group(0), category))
    return hits


# The banned list as the prompt states it: plain words, grouped. The model is
# told this; the validator checks the full patterns above.
PROMPT_WORDS = {
    "causes": "due to, because, as a result, driven by, tied to, reflects, explains, contributes, caused, led to",
    "guesses": "likely, suggests, indicates, points to, may, might, could, appears, seems, implies, perhaps",
    "verdicts": "persistent, structural, barriers, discrimination, redlining, disinvestment, algorithmic, "
                "bias, underserved, disparity, gap, inequity, fewer choices, competitive pressure, consolidation, "
                "banking desert, wealth building, fails to, shortfall, concerning",
    "outside knowledge": "mergers, acquisitions, pandemic, COVID, recession, interest rates, boundary changes, "
                         "national trends, in the country, least or most populated, research shows, according to, "
                         "NCRC research, historically, in recent years, occupations such as teachers or nurses, "
                         "families, first-time buyers",
    "editorial words": "dramatic, sharp, striking, alarming, significant, notable, substantial, considerable, "
                       "remarkable, stark, severe, only, just, merely, surged, plummeted, soared, robust, "
                       "healthy, dominant, strong, weak, vast majority",
}


def prompt_summary() -> str:
    """The banned words for a prompt, grouped."""
    return "\n".join(f"  - {group}: {words}" for group, words in PROMPT_WORDS.items())
