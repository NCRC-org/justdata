"""The woven narrative (Jay, 2026-12-07).

One narrative per section, written by the model as prose, in which every
figure, year, group name and definition is a slot that code fills in:

    as written:  {black} received {black.share} of the home loans made in
                 {year}, below their {black.pop} share of the population.
    as printed:  Black borrowers received 41.4% of the home loans made in
                 2025, below their 58.5% share of the population.

Because code knows the value behind every slot, it checks each sentence
against the values: "below" stands only when that group's loan share is below
its population share, "rose" only when the first-year share is lower than the
last, a figure must sit in a sentence that names its own group, and a
sentence with no slot may explain how to read the table or why lending
matters but may say nothing about this place's own figures. Definitions are
slots too: the model places them, it does not write them.

A narrative that fails is retried with the problems listed; after that the
section keeps code's own sentences (claims.py), so nothing unchecked is shown.

Model: Claude Opus 5.5 at low effort (decision recorded in L5, 2026-12-07:
it passed where both Sonnets wrote a rise as a fall, at about a third of
Fable's cost).
"""
import re
import threading
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from justdata.shared.analysis.narrative import explain as E
from justdata.shared.analysis.narrative.banned import banned_phrases
from justdata.shared.analysis.narrative.runner import OK, Task, run_parallel

WEAVE_MODEL = "claude-opus-5-5"
WEAVE_EFFORT = "low"
WEAVE_MAX_TOKENS = 6000
MIN_SENTENCES, MAX_SENTENCES = 4, 10
# The last attempt runs at this effort: a draft refused twice gets more thought.
WEAVE_LAST_EFFORT = "medium"
# A section is rerun until it passes, not shown as code's sentences (Jay,
# 2026-12-07). Each attempt is told what the last one got wrong; effort rises
# as attempts go on. The ceiling only bounds cost and time: reaching it is an
# error to fix, logged as such, and the section then shows code's sentences.
WEAVE_EFFORTS = ("low", "low", "medium", "medium", "high", "high")
# A second model reads each narrative that passed code's checks, beside the
# figures and statements it was written from, and refuses anything they do
# not support (2026-12-07). It only judges, so a small model will do.
VERIFY_MODEL = "claude-haiku-5-5"
VERIFY_EFFORT = "low"
VERIFY_MAX_TOKENS = 3000
# Sections written at once for one report (lendsight up to 7, bizsight 8,
# branchsight 4; Jay, 2026-12-08), and model calls at once for every report on
# this instance, so several reports together stay under the API's rate limits.
# A call beyond MAX_CONCURRENT_CALLS waits its turn; it never fails for it.
# There is no time limit on a section: the model calls keep the client's own
# timeout and retries, and a section gets every attempt in WEAVE_EFFORTS.
WEAVE_WORKERS = 6
MAX_CONCURRENT_CALLS = 12
_CALL_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_CALLS)
# How many earlier refusals a rerun is shown, newest kept.
REMEMBERED = 15
# The prompt asks for max_sentences; a draft this many over still stands.
SENTENCE_SLACK = 3

SLOT = re.compile(r"\{([a-z0-9_]+)(?:\.([a-z0-9]+))?\}")
_DEF = re.compile(r"\{def_[a-z_]+\}")
# A shift over time said without a rise or fall word ("lending has moved toward").
_MOVED = re.compile(r"\b(?:moved|moving|shift\w*|drift\w*|swung|trend\w*|since)\b", re.I)
# The model defining a term itself: definitions come from the definition slots.
_OWN_DEFINITION = re.compile(
    r"\b(?:tracts?|borrowers?|quartiles?|neighborhoods?)\s+(?:is|are|means?|refers?|earns?|describes?)\b"
    r"|\bmedian\b|\bpeople of color\b|\bwhite residents\b", re.I)
_APPLICATION = re.compile(r"\b(?:appl(?:y|ies|ied|ying|ications?|icants?)|denied|denials?|approv\w*)\b", re.I)
# "loans made, not applications" says what the report counts; it is not a
# claim about applications.
_NOT_APPLICATIONS = re.compile(r"\bnot\s+(?:loan\s+)?applications\b", re.I)
_LOANS = re.compile(r"\b(?:loans?|lending|mortgages?)\b", re.I)
_PEOPLE = re.compile(r"\b(?:population|residents|people|households|live|lives|home to)\b", re.I)
_PAGE_COUNT = re.compile(r"\b(?:the|these|those|both)\s+two\b|\btwo\s+(?:figures|shares|numbers|columns|"
                         r"rows|groups|together|side by side)\b", re.I)
# A verdict on access drawn from a share ("its members have less access to
# buying a home", live run 2026-12-07): the report shows shares of loans made,
# not who could or could not get one.
_VERDICT = re.compile(r"\b(?:less|more|limited|unequal|reduced|easier|harder)\s+access\b|\bshut out\b|"
                      r"\bleft (?:out|behind)\b|\blocked out\b|\bexcluded\b|\bcannot get\b|\bcan't get\b", re.I)
# How lending or deposits are spread, said of this place without a slot ("lending
# here is spread across many lenders"): the statement slots say it.
_SPREAD = re.compile(r"\b(?:many|few|spread|held by|dominat\w*|concentrat\w*|competitive)\b", re.I)
# "Here", "this county": the sentence speaks for the place. "The county" alone
# does not: "a share above or below the state's describes the county's own mix"
# is how to read the table, and the prompt asks for it (live test, 2026-12-07:
# BizSight's comparison section failed every report on this).
_THIS_PLACE = re.compile(r"\b(?:here|this (?:city|county|area|market))\b", re.I)


@dataclass
class Group:
    """One row of a section's table. slots: {"share": (shown, value), "pop":
    ..., "per10": ..., "first": ...}; the name is the bare {token} slot."""
    token: str
    name: str
    slots: Dict[str, Tuple[str, Optional[float]]] = field(default_factory=dict)


@dataclass
class WeaveSection:
    key: str
    title: str                       # "Table 1: loans by race and ethnicity"
    about: str                       # one sentence on what the table sets side by side
    groups: List[Group]
    common: Dict[str, str]           # {year}, {first_year}, {place}
    definitions: Dict[str, str] = field(default_factory=dict)   # {def_...} clauses
    note: str = ""                   # fixed text shown after the narrative (census boundary note)
    names: Sequence[str] = ()        # lender names that may not appear
    angle: str = ""                  # what this section's "why it matters" should be about
    # Whole statements written by code ({f1}, {f2}, ...): a ranking, a range, a
    # total and its change. The model places a statement at the start of a
    # sentence and may carry the sentence on in its own words (2026-12-07, for
    # the sections that are not share tables: lenders, concentration, overviews).
    facts: Dict[str, str] = field(default_factory=dict)
    must: str = ""                   # a fact slot the narrative must use
    max_sentences: int = 10
    no_applications: bool = False    # a loan report: "applied", "denied", "approved" are not what it counts

    def group(self, token: str) -> Optional[Group]:
        return next((g for g in self.groups if g.token == token), None)

    def fills(self) -> Dict[str, str]:
        out = dict(self.common)
        out.update(self.definitions)
        out.update({k: v.strip().rstrip(".") for k, v in self.facts.items()})
        for g in self.groups:
            out[g.token] = g.name
            for k, (shown, _) in g.slots.items():
                out[f"{g.token}.{k}"] = shown
        return out


def _slot_key(m) -> str:
    return m.group(1) + ("." + m.group(2) if m.group(2) else "")


def fill(raw: str, section: WeaveSection) -> str:
    """The narrative with code's words in place of the slots."""
    fills = section.fills()
    text = SLOT.sub(lambda m: fills.get(_slot_key(m), m.group(0)), (raw or "").strip())
    return re.sub(r"(^|[.!?]\s+|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)


def check(raw: str, section: WeaveSection) -> List[str]:
    """What is wrong with a narrative as the model wrote it (slots and all);
    empty when it may be shown."""
    raw = (raw or "").strip()
    if not raw:
        return ["empty"]
    problems: List[str] = []
    fills = section.fills()
    all_sentences = E.sentences(raw.replace("\n", " "))
    if not MIN_SENTENCES <= len(all_sentences) <= section.max_sentences + SENTENCE_SLACK:
        problems.append(f"{len(all_sentences)} sentences; write {MIN_SENTENCES} to {section.max_sentences}")
    if "—" in raw or "–" in raw:
        problems.append("no dashes")
    place_words = re.escape(section.common.get("place", "").split(",")[0]) or "$^"
    fact_uses = [_slot_key(m) for m in SLOT.finditer(raw) if _slot_key(m) in section.facts]
    for key in sorted(set(fact_uses)):
        if fact_uses.count(key) > 1:
            problems.append(f"{{{key}}} is used more than once")
    if section.must and section.must not in fact_uses:
        problems.append(f"the narrative must use {{{section.must}}}")
    if section.facts and not section.groups and len(set(fact_uses)) < min(2, len(section.facts)):
        problems.append("use at least two of the statement slots")
    for sent in all_sentences:
        tag = sent[:60]
        used = [_slot_key(m) for m in SLOT.finditer(sent)]
        facts_here = [k for k in used if k in section.facts]
        if used and any(rx.search(SLOT.sub(" ", sent)) for rx in E._BAND_OLD_ONLY.values()):
            problems.append(f"name a concentration band only through a statement or definition slot: {tag!r}")
        if facts_here:
            # A statement opens its sentence; the model's words after it add
            # no figure, comparison or trend of their own.
            if len(facts_here) > 1 or not sent.lstrip().startswith("{" + facts_here[0] + "}"):
                problems.append(f"a statement slot starts its sentence, one per sentence: {tag!r}")
            rest = SLOT.sub(" ", sent)
            if E._MORE.search(rest) or E._FEWER.search(rest) or E._UP.search(rest) or E._DOWN.search(rest) \
                    or _MOVED.search(rest):
                problems.append(f"no comparison or trend words of your own after a statement slot: {tag!r}")
        for key in used:
            if key not in fills:
                problems.append(f"unknown slot {{{key}}}: {tag!r}")
        if re.search(r"\{[^}]*\}", SLOT.sub("", sent)):
            problems.append(f"a slot is misspelled: {tag!r}")
        own = SLOT.sub(" ", sent)                     # the model's own words
        printed = fill(sent, section)
        # "these two together", "the two figures": a count of what is on the page, not a figure.
        for m in E._NUMBER.finditer(_PAGE_COUNT.sub(" ", E._FIXED.sub(" ", own))):
            problems.append(f"a figure outside a slot ({m.group(0)!r}): {tag!r}")
        for m in E._YEAR.finditer(own):
            problems.append(f"a year outside a slot ({m.group(0)!r}): {tag!r}")
        # A sentence with a slot, or one that speaks of this place, states
        # something about the data: no size, ranking or over-time words of the
        # model's own. A general sentence ("a business may need a bigger loan
        # to buy property") may use them (2026-12-07: they are how a reader
        # is told why loan size or concentration matters).
        stated = bool(used) or bool(_THIS_PLACE.search(own)) or bool(re.search(rf"\b{place_words}\b", own))
        always = ((E._PEOPLE_COUNT, "counts people, not loans"), (E._HOLDING, "who holds a loan"),
                  (E._GAP_TREND, "gap trend"), (E._CONCENTRATED, "concentration claim"),
                  (E._FIRST_PERSON, "first person"),
                  (_VERDICT, "a verdict on access; the report shows shares of loans made"))
        about_data_only = ((E._SUPERLATIVE, "ranking word"), (E._MAGNITUDE, "size word"),
                           (E._TIME_CLAIM, "claim over time"))
        for rx, why in always + (about_data_only if stated else ()):
            for m in rx.finditer(own):
                problems.append(f"{why} ({m.group(0)!r}): {tag!r}")
        if section.no_applications and _APPLICATION.search(_NOT_APPLICATIONS.sub("", own)):
            problems.append(f"the report counts loans made, not applications: {tag!r}")
        if _OWN_DEFINITION.search(own):
            problems.append(f"define terms only with the {{def_...}} slots: {tag!r}")
        for phrase, category in banned_phrases(own):          # the model's words; code's statements stand
            if phrase.lower() in E.EXPLAIN_ALLOWED or phrase.lower() in E._CAUSAL_WORDS:
                continue
            # A word the section's own statements or definitions use ("national"
            # in a county, state and nation comparison) is the section's subject.
            if phrase.lower() in " ".join(list(section.definitions.values())
                                           + list(section.facts.values())).lower():
                continue
            if category == "editorial" and not stated:
                continue
            problems.append(f"banned ({category}) {phrase!r}: {tag!r}")
        for n in section.names:
            for w in E.name_words(n or ""):
                if re.search(rf"\b(?:{re.escape(w.capitalize())}|{re.escape(w.upper())})\b", own):
                    problems.append(f"no lender names ({w.capitalize()!r}): {tag!r}")

        valued: Dict[str, set] = {}
        named = set()
        for key in used:
            tok, _, slot = key.partition(".")
            if section.group(tok) is None:
                continue
            if slot:
                valued.setdefault(tok, set()).add(slot)
            else:
                named.add(tok)
        for tok, slots in valued.items():
            if tok not in named:
                problems.append(f"a figure for {{{tok}}} needs its name slot in the same sentence: {tag!r}")
            if "share" in slots and not _LOANS.search(own):
                problems.append(f"{{{tok}.share}} is a share of loans; the sentence must say loans: {tag!r}")
            if "pop" in slots and not _PEOPLE.search(own):
                problems.append(f"{{{tok}.pop}} is a share of the population; the sentence must say so: {tag!r}")

        if facts_here:
            continue                                  # checked above; the statement is code's
        about_data = bool(valued) or bool(named)
        more, fewer = bool(E._MORE.search(own)), bool(E._FEWER.search(own))
        up, down = bool(E._UP.search(own)), bool(E._DOWN.search(own))
        moved = bool(_MOVED.search(own))
        if not about_data:
            # A general sentence: how to read the table, why lending matters.
            # It may not speak for this place's figures.
            if (more or fewer or up or down or moved or _SPREAD.search(own)) and (
                    _THIS_PLACE.search(own) or re.search(rf"\b{place_words}\b", printed)):
                problems.append(f"a statement about this place's figures needs their slots: {tag!r}")
            continue
        if more or fewer:
            both = [t for t, s in valued.items() if {"share", "pop"} <= s]
            if len(both) != 1 or len(named) != 1:
                problems.append("a comparison word needs one group in the sentence, with its {x.share} and "
                                f"{{x.pop}}: {tag!r}")
            else:
                g = section.group(both[0])
                s, p = g.slots["share"][1], g.slots["pop"][1]
                if (more and fewer) or (more and not s > p) or (fewer and not s < p):
                    problems.append(f"the comparison word does not match {g.slots['share'][0]} of loans against "
                                    f"{g.slots['pop'][0]} of the population: {tag!r}")
        if up or down or moved:
            both = [t for t, s in valued.items() if {"share", "first"} <= s]
            if len(both) != 1 or len(named) != 1:
                problems.append("a rise, fall or shift needs one group in the sentence, with its {x.first} and "
                                f"{{x.share}}: {tag!r}")
            else:
                g = section.group(both[0])
                s, a = g.slots["share"][1], g.slots["first"][1]
                if (up and down) or (up and not s > a) or (down and not s < a):
                    problems.append(f"the trend word does not match {g.slots['first'][0]} then "
                                    f"{g.slots['share'][0]}: {tag!r}")
    return problems


SLOT_LABELS = (("share", "its share of loans in {year}"),
               ("pop", "its share of the population"),
               ("per10", "the loans-for-every-10 comparison, a whole phrase that follows the group's name"),
               ("first", "its share of loans in {first_year}; use only to say the share rose or fell"))


def build_prompt(section: WeaveSection, problems: Sequence[str] = ()) -> str:
    place = section.common.get("place", "the area")
    slots, rules = [], []
    commons = "    ".join(f"{{{k}}} -> {v}" for k, v in section.common.items())
    if section.groups:
        menu = []
        for g in section.groups:
            menu.append(f"  {{{g.token}}} -> {g.name}")
            for k, label in SLOT_LABELS:
                if k in g.slots:
                    menu.append(f"    {{{g.token}.{k}}} -> {g.slots[k][0]}   [{label}]")
        slots.append("Figures, by group:\n" + "\n".join(menu))
        rules.append("""- A group's figure goes in a sentence that names the group with its name slot: write "{x} received
  {x.per10}", never "That works out to {x.per10}". Write a group's name only with its name slot, never in
  your own words ("tracts in the lowest quartile").
- {x.share} must be described as a share of loans; {x.pop} as a share of the population or of residents.
- Say a group's share is above or below, more or fewer, only in a sentence that holds both that group's
  {x.share} and {x.pop}, one group per such sentence. Say a share rose, fell or shifted only in a sentence
  that holds that group's {x.first} and {x.share}.""")
    if section.facts:
        slots.append("Statements (each is a whole statement written by code, with its figures):\n" + "\n".join(
            f"  {{{k}}} -> {v.strip().rstrip('.')}" for k, v in section.facts.items()))
        rules.append("""- A statement slot must open its sentence, one statement per sentence. End the sentence there
  ("{f1}.") or carry it on in your own words after a comma ("{f1}, which a reader can check against the
  table."). What you add may explain; it may not add a figure, a comparison or a rise or fall of its own.
- Use each statement at most once. You need not use them all: choose the ones that matter most."""
                     + (f"\n- The narrative must use {{{section.must}}}." if section.must else ""))
    if section.definitions:
        slots.append("Definitions (use one as it stands, as its own sentence: \"{def_x}.\"):\n" + "\n".join(
            f"  {{{k}}} -> {v}" for k, v in section.definitions.items()))
    retry = ("\nEarlier drafts were refused for these reasons. Fix every one, and do not bring back any "
             "sentence refused here:\n" + "\n".join(f"- {p}" for p in list(problems)[-REMEMBERED:]) + "\n"
             ) if problems else ""
    lo, hi = MIN_SENTENCES, section.max_sentences
    return f"""You are writing one section of a report about {place} for a community member, journalist or local
leader who does not work with this kind of data. Write the section's narrative the way a good magazine
article would: two or three short paragraphs, {lo} to {hi} sentences in all, in plain words.

Section: {section.title}. {section.about}

Do not walk through every row or use every slot; the table is right above your text. Choose what matters
most here and build the narrative around it.
- Open with the most important thing this section shows about {place}, with its figures.
- Give the other figures you chose, each in a sentence a reader can follow on first reading.
- Where a general reader would not know a term, define it with a definition slot.
- Spend at least two sentences on what this means: how to read it, and why it matters to people and
  neighborhoods. The point to bring out, in your own words: {section.angle}

You never write a figure, a year, a name or a definition yourself. Use these slots, exactly as written;
code fills them in and checks every sentence against the values behind them:
  {commons}
{(chr(10)).join(slots)}

Rules (code checks each one; a draft that breaks one is not shown):
- Any figure or year must be a slot. No digits, no number words, no "half", "twice", "double", "most".
{(chr(10)).join(rules)}
- A sentence with no slots is general: it may explain how to read the section or why it matters, but it
  may say nothing about {place}'s own figures ("lending here has moved toward ...").
- A general sentence must be true anywhere. It may say what a measure means or why such lending matters
  ("a home loan is how many families come to own a home"). It may not say what follows for people or
  neighborhoods from a gap or a change: no savings, wealth, equity or money gained or lost, no one "keeping
  pace" or "getting less", no lenders "shaping" who receives credit, and nothing about home buying or
  homeownership going up or down. A second reader refuses any such sentence.
- Never define a term in your own words; never write "median" or "people of color" yourself.
- Never say why the figures are what they are: no causes, no guesses ("suggests", "likely", "may"), no
  verdicts ("discrimination", "barriers", "underserved", "less access", "left out"), no size words ("wide",
  "far", "large", "small", "well below"), no ranking words ("largest", "biggest"), no "still" or
  "consistently", and no "fewer families" or "more people" (the report counts loans and branches, not
  people).
- No lender or bank names of your own. No first person. No dashes. AP style. Short sentences.
{retry}
Reply with the narrative only, paragraphs separated by a blank line."""


def sources(section: WeaveSection) -> str:
    """What the narrative may state: every figure, statement and definition
    behind its slots, as the reader will see them."""
    lines = [f"Place: {section.common.get('place', '')}. Year: {section.common.get('year', '')}."
             + (f" First year: {section.common.get('first_year')}." if section.common.get('first_year') else "")]
    for g in section.groups:
        bits = [f"{label.split(';')[0].format(**section.common)}: {g.slots[k][0]}"
                for k, label in SLOT_LABELS if k in g.slots and k != "per10"]
        if "per10" in g.slots:
            bits.append(f"loans-for-every-10: {g.slots['per10'][0]}")
        lines.append(f"- {g.name}: " + "; ".join(bits))
    for v in section.facts.values():
        lines.append(f"- {v.strip()}")
    for v in section.definitions.values():
        lines.append(f"- Definition: {v}")
    return "\n".join(lines)


def verify_prompt(text: str, section: WeaveSection) -> str:
    return f"""You check one section of a public report before it is published. The report's code computed every
figure; an AI wrote the prose around them. Your job is to catch any sentence that says something the
facts below do not support. You do not edit; you judge.

Section: {section.title}. {section.about}

Facts (the only things the section may state about this place; all are correct):
{sources(section)}

The section as written:
<<<
{text}
>>>

Refuse a sentence when it:
- states a figure, year, count, ranking or comparison that the facts do not give, or gives one wrongly
  (above for below, rose for fell, the wrong group or lender for a figure);
- says why a figure is what it is (a cause, a guess, a motive), or gives a verdict (discrimination,
  barriers, underserved, unfair, less access, left out, shut out);
- says what happened to people (more families bought homes, fewer businesses got credit) when the facts
  count loans or branches;
- describes this place's lending, branches or market in a way the facts do not support, such as calling a
  market concentrated when the facts say it is not.
Do not refuse a sentence that explains, in general terms that are true anywhere, what a measure means or
why it matters to people ("a home loan is how many families come to own a home"). The section sits beside its
own table or chart, and the report goes on to other tables on lenders, neighborhoods and borrowers: do not
refuse a sentence that points the reader to them in general terms ("the table shows each group", "the rest of
the report"), unless it says what they show about this place that the facts do not give. Do not refuse a
sentence for style. When in doubt about a general sentence, let it stand; when in doubt about a claim about this
place, refuse it.

Reply with JSON only: {{"ok": true}} or {{"ok": false, "problems": ["the sentence, and what is wrong with it", ...]}}."""


def parse_verdict(reply: str) -> Tuple[bool, List[str]]:
    """(ok, problems) from the checker's reply. A reply that cannot be read
    counts as a refusal, so nothing unchecked is shown."""
    import json
    m = re.search(r"\{.*\}", (reply or "").replace("```json", "").replace("```", ""), re.S)
    try:
        data = json.loads(m.group(0)) if m else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or "ok" not in data:
        return False, ["the checker's reply could not be read"]
    problems = [str(p) for p in (data.get("problems") or []) if str(p).strip()]
    return (bool(data["ok"]) and not problems), problems


def weave_one(section: WeaveSection, ask: Callable[..., str], retries: int = len(WEAVE_EFFORTS) - 1,
              ask_last: Optional[Callable[[str], str]] = None,
              verify: Optional[Callable[[str], str]] = None) -> Tuple[str, List[str], int]:
    """(printed narrative or '', the last problems, attempts). ask(prompt,
    effort) writes; each attempt uses the next effort in WEAVE_EFFORTS and is
    told what the last one got wrong. verify(prompt), when given, is the
    second model's check of a narrative that passed code's checks. ask_last
    is kept for callers that pass a one-argument ask."""
    problems: List[str] = []
    # Every refusal so far, oldest first: a rerun told only the last one
    # brings back sentences refused before (Cook County, 2026-12-07).
    history: List[str] = []
    for attempt in range(1, retries + 2):
        effort = WEAVE_EFFORTS[min(attempt - 1, len(WEAVE_EFFORTS) - 1)]
        history.extend(p for p in problems if p not in history)
        try:
            try:
                raw = ask(build_prompt(section, history), effort)
            except TypeError:
                last = attempt == retries + 1 and attempt > 1
                raw = (ask_last if last and ask_last else ask)(build_prompt(section, history))
        except Exception as exc:
            problems = [f"model call failed: {exc!r}"]
            continue
        raw = re.sub(r"^```\w*|```$", "", (raw or "").strip()).strip()
        problems = check(raw, section)
        if problems:
            continue
        text = fill(raw, section)
        if verify is not None:
            try:
                ok, found = parse_verdict(verify(verify_prompt(text, section)))
            except Exception as exc:
                ok, found = False, [f"the checker could not be reached: {exc!r}"]
            if not ok:
                problems = ["a second reader refused: " + p for p in (found or ["no reason given"])]
                continue
        return (text + ("\n\n" + section.note if section.note else "")), [], attempt
    return "", problems, attempt


def _queued(fn: Optional[Callable[..., str]]) -> Optional[Callable[..., str]]:
    """fn, run when one of this instance's model-call slots is free. A call
    waits for a slot as long as it takes; waiting never fails it."""
    if fn is None:
        return None

    def call(*args, **kwargs):
        with _CALL_SLOTS:
            return fn(*args, **kwargs)
    return call


def weave(sections: Sequence[WeaveSection], ask: Optional[Callable[..., str]], app: str = "",
          retries: int = len(WEAVE_EFFORTS) - 1, ask_last: Optional[Callable[[str], str]] = None,
          verify: Optional[Callable[[str], str]] = None, workers: int = WEAVE_WORKERS) -> Dict[str, str]:
    """{section key: narrative} for the sections whose narrative passed every
    check. Sections are written side by side (runner.run_parallel), at most
    `workers` at once, each until it passes or has used every attempt."""
    if ask is None or not sections:
        return {}
    ask_q, last_q, verify_q = (_queued(f) for f in (ask, ask_last, verify))
    # No section reads another's narrative (the overview is woven from code's
    # claims), so no task waits on another.
    tasks = [Task(str(i), (lambda s: lambda _inputs: weave_one(s, ask_q, retries, last_q, verify_q))(s))
             for i, s in enumerate(sections)]
    outcomes = run_parallel(tasks, workers=workers)
    out: Dict[str, str] = {}
    for i, section in enumerate(sections):
        o = outcomes[str(i)]
        text, problems, attempts = o.value if o.status == OK else ("", [o.error], 0)
        # Reaching the ceiling is an error to fix, not a normal outcome.
        outcome = "pass" if text else ("EXHAUSTED" if o.status == OK else o.status.upper())
        print(f'[narrative-weave] {{"app": "{app}", "section": "{section.key}", "attempts": {attempts}, '
              f'"outcome": "{outcome}", "problems": {len(problems)}, "ms": {o.ms}}}', flush=True)
        for p in problems[:4]:
            print(f"[narrative-weave]   {section.key}: {p}", flush=True)
        if text:
            out[section.key] = text
    return out


def hhi_definitions(holders: str, what: str, verb: str = "is") -> Dict[str, str]:
    """Definition slots for a concentration section. holders: "lender" or
    "bank"; what: "lending" or "deposits"."""
    from justdata.shared.analysis.narrative import templates as T
    return {
        "def_hhi": (f"the Herfindahl-Hirschman Index, or HHI, adds up the squared market share of every {holders}, "
                    f"so a higher number means {what} {verb} held by fewer {holders}s"),
        "def_bands": T.hhi_bands().rstrip(".")[0].lower() + T.hhi_bands().rstrip(".")[1:],
    }


OVERVIEW_ANGLE = ("what the report as a whole shows a reader about this place, said plainly, so a reader who "
                  "stops here knows what the report found and one who goes on knows what to look for.")


def weave_into(texts: Dict[str, object], woven: Dict[str, str], composed_cls) -> None:
    """Put each woven narrative in place of code's own selection for its section."""
    for key, text in woven.items():
        if key in texts:
            texts[key] = composed_cls(text, "woven")


def overview_fields(intro: str, overview) -> Dict[str, str]:
    """The overview's keys: the fixed intro (code), then the findings, woven
    by the model when its narrative passed and code's own selection otherwise."""
    woven = overview.source == "woven"
    return {"overview": intro + "\n\n" + overview.text, "overview_source": overview.source,
            "overview_intro": intro, "overview_woven": overview.text if woven else ""}


def statements_section(claims_section, common: Dict[str, str], about: str, angle: str,
                       definitions: Optional[Dict[str, str]] = None, names: Sequence[str] = (),
                       must: str = "", max_sentences: int = 10,
                       no_applications: bool = False) -> Optional[WeaveSection]:
    """A woven-narrative request built from a section's code-written claims:
    each claim's first wording becomes a statement slot ({f1}, {f2}, ...).
    must: a claim id the narrative has to use. None when there are no claims."""
    claims = list(getattr(claims_section, "claims", []) or [])
    if not claims:
        return None
    facts = {f"f{i + 1}": c.variants[0] for i, c in enumerate(claims)}
    need = next((f"f{i + 1}" for i, c in enumerate(claims) if must and c.id == must), "")
    return WeaveSection(claims_section.key, claims_section.heading, about, [], dict(common),
                        dict(definitions or {}), note=getattr(claims_section, "note", "") or "",
                        names=names, angle=angle, facts=facts, must=need, max_sentences=max_sentences,
                        no_applications=no_applications)
