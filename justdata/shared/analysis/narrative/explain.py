"""What the figures mean, in plain words (Jay, 2026-12-06).

Below each section's code-written sentences the model writes one short
paragraph for a reader who knows nothing about mortgages or lending: what the
figures above mean and how to read the table. It works only from those
sentences and from the directions code gives it (which groups are above or
below their population share, which shares rose or fell), and code checks
every paragraph before it is shown:

- no figures at all: no digits, no number words, no "half" or "twice". Every
  number in the report is code's.
- no lender or bank names: the code sentences name lenders; the paragraph
  explains, it does not rank.
- no superlatives ("largest", "most"), which would rank without a figure.
- a group said to get more or fewer loans, or to have gained or lost ground,
  must match code's direction for that group; a sentence that sets two groups
  against each other with such a word is refused, since code cannot tell
  which way it points.
- none of the banned phrases (causes, guesses, verdicts, outside events,
  editorial words): the report describes, it never says why.

A paragraph that fails is retried twice with the problems listed; after that
the section shows code's sentences alone.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

from justdata.shared.analysis.narrative.banned import banned_phrases

EXPLAIN_MAX_TOKENS = 4000
MIN_SENTENCES = 3
MAX_GROUPS = 2                     # groups a paragraph may point at by placeholder
MAX_SENTENCES = 6
MAX_WORDS = 170
_TOKEN = re.compile(r"\{([a-z0-9_]+(?:\.(?:level|trend))?)\}")
# Banned phrases a plain explanation may use: saying who a measure is about
# ("families") is not a claim about why the figures are what they are.
EXPLAIN_ALLOWED = {"families"}
MAX_SENTENCE_WORDS = 45


@dataclass
class Direction:
    """How one group stands, as code computed it. words: the ways a sentence
    names the group ("Black borrowers", "Black"); level: "below", "above" or
    "same" against its population share; trend: "up", "down" or "" (no change
    claim, so no trend may be stated)."""
    words: Sequence[str]
    level: str
    trend: str = ""
    token: str = ""                # placeholder name: {token}, {token.level}, {token.trend}
    tract: bool = False            # a neighborhood group, set against where people live
    span: str = ""                 # the trend's years as code's sentence states them ("2021 and 2025")
    # An app's own words for the level and the trend (BizSight sets a county
    # share against the state's; BranchSight counts branches), 2026-12-07.
    # level may be "" when the app has no benchmark: then no level is stated.
    level_text: Optional[Dict[str, str]] = None
    trend_text: Optional[Dict[str, str]] = None

    def fills(self) -> Dict[str, str]:
        """What each placeholder becomes. Every word that says which way the
        data point is comes from here, not from the model (2026-12-06)."""
        if not self.token:
            return {}
        out = {self.token: self.words[0]}
        if self.level:
            if self.level_text:
                out[f"{self.token}.level"] = self.level_text[self.level]
            else:
                than = "the number of people living there would bring" if self.tract else "their numbers would bring"
                out[f"{self.token}.level"] = {
                    "below": f"got fewer home loans than {than}",
                    "above": f"got more home loans than {than}",
                    "same": f"got about as many home loans as {than}"}[self.level]
        if self.trend and self.trend_text:
            out[f"{self.token}.trend"] = self.trend_text[self.trend]
        elif self.trend and self.span:
            out[f"{self.token}.trend"] = (f"saw its share of loans {'rise' if self.trend == 'up' else 'fall'} "
                                          f"between {self.span}")
        return out


@dataclass
class ExplainItem:
    key: str
    heading: str
    code_text: str
    directions: List[Direction] = field(default_factory=list)
    terms: str = ""                # plain definitions of the section's terms
    focus: str = ""                # what this section's paragraph should help the reader see
    # Lender section: True when code found lenders on both sides of the market
    # for every measure, so "some lenders made more ..., others fewer" is true.
    lenders_mixed: bool = False
    # Market concentration: the HHI's change is code's; the paragraph may not
    # say it rose or fell, but may speak of more or fewer lenders.
    concentration: bool = False
    # The area's DOJ/FTC band in the last year (hhi_band's words, "unconcentrated",
    # "moderately concentrated" or "highly concentrated"; the new names also
    # work), when code knows it (2026-12-07).
    band: str = ""


_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
# Fixed phrases that are a definition or the table's own description, true in
# every report: allowed although they hold a number or a ranking word.
# "50% or more" only as the definition of a majority-minority tract: "Black
# residents are more than half of the city" is a figure code has not checked.
_FIXED = re.compile(r"(?:people|residents) of color (?:make up|are|form) 50% or more(?: of)?(?: the| its)? "
                    r"(?:residents|people|population)|50% or more(?: of)?(?: the| its)? (?:residents|people|"
                    r"population) (?:are|is) (?:people|residents) of color|for every (?:10|ten)\b|"
                    r"(?:made|making|with|make) the most (?:home )?loans", re.I)
# Claims about every year or over time, which the paragraph cannot check
# ("stays below year after year"): code's change sentences say what moved.
_TIME_CLAIM = re.compile(r"\b(?:year after year|every year|each year|year over year|consistently|always|"
                         r"still|continu\w*|remain\w*|ongoing|long[- ]running|for years|persistent\w*)\b", re.I)
# Setting a group against another in the model's own words ("a different
# pattern from their lower-income neighbors"): code cannot check the other side.
_CONTRAST = re.compile(r"\b(?:different (?:pattern|story|picture|position) from|unlike|in contrast|contrast\w* with|"
                       r"whereas|the opposite|opposite of|on the other side|counterparts?|neighbors)\b", re.I)
_PLACE_ON_PAGE = re.compile(r"\b(?:the\s+)?(?:tables?|charts?|sentences?|figures?|comparisons?|numbers?|rows?|"
                            r"columns?|sections?|paragraphs?|text)\s+above\b|\babove\s+(?:this|the)\s+(?:paragraph|text)\b",
                            re.I)
_STATE = re.compile(r"\b(?:state|statewide)\b", re.I)
_NUMBER = re.compile(
    r"\d|\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|thousand|million|billion|half|halves|twice|double[sd]?|triple[sd]?|quarter|third|fourths?|fifths?|"
    r"percent|percentage|dozen|several times|times as)\b", re.I)
# "most" ranks only next to what the report counts ("most loans", "most of the
# market"); "how most families save" ranks nothing.
_MOST_RANKS = re.compile(r"\bmost\b(?:\W+\w+){0,3}?\W+(?:loans?|lending|lent|market|share|mortgages?|lenders?|banks?)\b"
                         r"|\b(?:loans?|lending|market|share|lenders?|banks?)\b(?:\W+\w+){0,3}?\W+most\b", re.I)
_SUPERLATIVE = re.compile(r"\b(?:largest|smallest|least|highest|lowest|biggest|top|leading|leader|"
                          r"fewest|best|worst)\b", re.I)
_INSTITUTION = re.compile(r"\b[A-Z][\w&'.-]*(?:\s+(?:of|and|&)?\s*[A-Z][\w&'.-]*)*\s+(?:Bank|Mortgage|Credit Union|"
                          r"Financial|Lending|Loans|Home Loans|Bancorp|Savings|Trust|Federal|N\.A\.)\b")
_MORE = re.compile(r"\b(?:more|larger|greater|above|over-?represented|exceed\w*|outpac\w*|ahead)\b", re.I)
_FEWER = re.compile(r"\b(?:fewer|less|smaller|below|under-?represented|short of|behind|lag\w*|trail\w*)\b", re.I)
_UP = re.compile(r"\b(?:rose|risen|rising|grew|grown|growing|increas\w*|gain\w*|climb\w*|expand\w*|"
                 r"jump\w*|surg\w*|soar\w*|rebound\w*|recover\w*)\b", re.I)
_DOWN = re.compile(r"\b(?:fell|fallen|falling|declin\w*|decreas\w*|dropp\w*|shrank|shrunk|lost|los(?:e|ing) "
                   r"ground|contract\w*|slump\w*|plung\w*|slid|slipp\w*|dipp\w*|sank|sunk|tumbl\w*)\b", re.I)
# Whether a gap narrowed depends on which side of its population share a group
# is; code's sentences say it, the paragraph may not.
_GAP_TREND = re.compile(r"\b(?:narrow\w*|widen\w*|improv\w*|worsen\w*|clos(?:e|ed|ing) the gap|catch\w* up)\b",
                        re.I)
# A claim that lending or deposits are concentrated ("lending is concentrated
# among a set of lenders"), as against the verb ("where lending concentrates").
_CONCENTRATED = re.compile(r"\b(?:is|are|was|were|remains?|stays?|becomes?|grew|being)\s+(?:\w+\s+)?concentrated\b"
                           r"|\bconcentrated\s+(?:among|in the hands of|with|in a few|in few)\b", re.I)
# The DOJ/FTC bands as the paragraph might name them.
# The check accepts both the report's words (low, moderate, high concentration)
# and the older DOJ/FTC words, so a narrative that still uses an older phrase is
# not flagged for the wording. The keys are the older words, as hhi_band() returns.
_NOT_OF = r"(?!\s+(?:of|among|in|with)\b)"      # "a high concentration of lending" is not a band
_BANDS = {
    "unconcentrated": re.compile(r"\bunconcentrated\b|\blow concentration\b" + _NOT_OF, re.I),
    "moderately concentrated": re.compile(r"\bmoderately concentrated\b|\bmoderate concentration\b" + _NOT_OF, re.I),
    "highly concentrated": re.compile(r"\bhighly concentrated\b|\bhigh concentration\b" + _NOT_OF, re.I),
}
_BAND_OLD_ONLY = {k: re.compile(v.pattern.split("|")[0], re.I) for k, v in _BANDS.items()}
from justdata.shared.analysis.narrative.glossary import HHI_BAND_NAMES as _HHI_BAND_NAMES
_FIRST_PERSON = re.compile(r"\b(?:I|we|our|us)\b")
# Loans made in a year are not loans people hold, and the report cannot say
# who is left out (live run, 2026-12-07: "who holds a home loan here", "who is
# building that kind of wealth ... and who is not").
_HOLDING = re.compile(r"\b(?:holds?|held|has|have|carr(?:y|ies))\s+(?:a\s+|their\s+)?(?:home\s+)?(?:loans?|mortgages?)\b"
                      r"|\bwho\s+(?:is|are|does|do)\s+not\b", re.I)
# A count in words that _NUMBER leaves out ("one lender", "a single bank").
_ONE = re.compile(r"\b(?:one|single|sole|lone)\s+(?:\w+\s+)?(?:lenders?|banks?|compan(?:y|ies)|credit unions?|"
                  r"borrowers?|loans?|tracts?|neighborhoods?|groups?|famil(?:y|ies)|households?)\b", re.I)
# What follows from the comparison is a claim about people code never counts
# (Codex, 2026-12-07: "{black} {black.level}, so fewer Black families are
# buying homes"): a share below the population is not fewer buyers.
_CONSEQUENCE = re.compile(r"\b(?:so|therefore|thus|hence|as a result|which means|meaning|leaving|resulting in|"
                          r"leads? to|led to)\b", re.I)
_PEOPLE_COUNT = re.compile(r"\b(?:fewer|more|less)\s+(?:\w+\s+){0,2}?(?:families|people|households|residents|"
                           r"homeowners|buyers|owners|renters|businesses|firms|companies|customers)\b", re.I)
# Words in lender names too common to point at one lender.
_NAME_GENERIC = {
    "first", "bank", "the", "home", "homes", "united", "american", "america", "national", "federal", "community",
    "citizens", "union", "mortgage", "credit", "financial", "savings", "lending", "loan", "loans", "state", "city",
    "county", "capital", "peoples", "people", "security", "new", "premier", "primary", "direct", "residential",
    "independent", "guaranteed", "movement", "freedom", "liberty", "village", "town", "trust", "company", "group",
    "corporation", "service", "services", "funding", "partners", "north", "south", "east", "west", "central",
    "black", "white", "hispanic", "asian", "native", "pacific", "low", "moderate", "middle", "upper", "majority",
}


def name_words(name: str):
    """The words of a lender's name that point at that lender: "Rocket" in
    ROCKET MORTGAGE, LLC (Codex, 2026-12-07: a part of a name is still a name)."""
    out = []
    for w in re.findall(r"[A-Za-z][A-Za-z'&]+", name or ""):
        if len(w) >= 4 and w.lower() not in _NAME_GENERIC and w.lower() not in ("llc", "inc", "corp", "dba"):
            out.append(w)
    return out[:1]
# Words that name a group of people or places; with a direction word and no
# group code knows, the sentence is refused: code cannot tell who it is about.
_GROUPISH = re.compile(r"\b(?:income|Black|White|Hispanic|Latino|Asian|minority|borrowers|tracts|neighborhoods|"
                       r"residents|people of color|homebuyers|households|communities|businesses|firms)\b", re.I)
# A direction word counts only in a sentence about loans: "earning less than
# the area's median income" defines a group, it does not rank its lending.
_LOANISH = re.compile(r"\b(?:loans?|lending|lent|mortgages?|branch(?:es)?|deposits?|credit)\b", re.I)
_TREND_WORD = re.compile(r"\b(?:lower|higher|rose|risen|fell|fallen|grew|increas\w*|decreas\w*|declin\w*|"
                         r"climb\w*|dropp\w*)\b", re.I)
# A sentence about groups in general ("when a neighborhood gets fewer loans")
# is about no particular group, so it states nothing code must check.
_GENERIC = re.compile(r"\b(?:when|where|if) (?:a|an|the|any)\b|\ba (?:neighborhood|group|borrower|county|"
                      r"community|household|family)\b", re.I)
_TYPES = re.compile(r"\b(?:mortgage compan\w+|banks?|credit unions?|affiliates?)\b", re.I)
_CAUSAL_WORDS = {"because", "since"}
# How big a gap or a difference is: the paragraph has no figures, so code
# cannot check a size word ("the gap is wide", "far fewer", "a thin share").
_MAGNITUDE = re.compile(r"\b(?:wide|wider|widest|widely|thin|thinner|big|bigger|tiny|huge|heav(?:y|ily)|far|"
                        r"well (?:above|below|ahead|behind|short|over|under)|modest|slight(?:ly)?|vast|outsized|"
                        r"sizable|sizeable|marginal(?:ly)?|considerabl\w+|much (?:more|fewer|less|larger|smaller)|"
                        r"greatly|sharp\w*|steep\w*|lopsided|uneven(?:ly)?|mostly|majority of|most of|"
                        r"predominant\w*|primarily|largely|nearly all|almost all|few of|handful|so much|so many|much of|"
                        r"bulk of)\b", re.I)
# "how many families" counts nothing; "many loans" sizes a figure.
_MAGNITUDE_SIZE = re.compile(r"\b(?:large|small|larger|smaller|(?<!how )many|few|fewer of|lots of|plenty)\b", re.I)
_REFERENTIAL = re.compile(r"\b(?:this|that|the same|same|such|similar|likewise|too|also|as well|opposite|"
                          r"reverse|other way)\b(?:\s+(?:pattern|trend|gap|way|picture|result|shortfall|story))?",
                          re.I)
_BACK_REFERENCE = re.compile(r"(?:Within (?:that|this|those|these)|That|These|Those|It|They|Also|Meanwhile|"
                             r"At the other end|Still|However|But|Yet|By that|In that|Overall|Together|"
                             r"Both|Each of (?:them|these)|Here)\b")
# A sentence must be a sentence: at least this many words once filled in.
MIN_SENTENCE_WORDS = 7
_LENDERISH = re.compile(r"\b(?:lenders?|banks?|credit unions?|mortgage compan\w+)\b", re.I)


def sentences(text: str) -> List[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s]


def _named(sentence: str, directions: Sequence[Direction]) -> List[Direction]:
    """The groups a sentence names. Longer names are matched first and masked,
    so "low- and moderate-income borrowers" is one group, not also
    "moderate-income borrowers"."""
    low = sentence.lower()
    pairs = sorted(((w.lower(), d) for d in directions for w in d.words), key=lambda p: -len(p[0]))
    found: List[Direction] = []
    for w, d in pairs:
        rx = re.compile(rf"(?<![\w-]){re.escape(w)}(?![\w-])")
        if rx.search(low):
            if d not in found:
                found.append(d)
            low = rx.sub(lambda m: " " * len(m.group(0)), low)
    return found


def _fills(item: ExplainItem) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for d in item.directions:
        out.update(d.fills())
    return out


def render_explanation(raw: str, item: ExplainItem) -> str:
    """The paragraph with code's words in place of the placeholders."""
    fills = _fills(item)
    text = _TOKEN.sub(lambda m: fills.get(m.group(1), m.group(0)), (raw or "").strip())
    return re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)


def check_explanation(raw: str, item: ExplainItem, names: Sequence[str] = (),
                      sentence_only: bool = False) -> List[str]:
    """What is wrong with a paragraph (as the model wrote it, placeholders and
    all); empty when it may be shown."""
    problems: List[str] = []
    raw = (raw or "").strip()
    if not raw:
        return ["empty"]
    fills = _fills(item)
    for m in _TOKEN.finditer(raw):
        if m.group(1) not in fills:
            problems.append(f"unknown placeholder {{{m.group(1)}}}")
    if re.search(r"\{[^}]*\}", _TOKEN.sub("", raw)):
        problems.append("a placeholder is misspelled")
    # A direction placeholder follows its group's name directly ("{lmi}
    # {lmi.level}"); anything between breaks the sentence (live run,
    # 2026-12-07: "loans under $100,000 and made up a larger share").
    for m in re.finditer(r"\{([a-z0-9_]+)\.(?:level|trend)\}", raw):
        if not re.search(r"\{" + m.group(1) + r"\}\s*$", raw[:m.start()]):
            problems.append(f"write {{{m.group(1)}}} right before {m.group(0)}")
    text = render_explanation(raw, item)
    if "\n" in text:
        problems.append("one paragraph only")
    ss = sentences(text)
    if not sentence_only and not 2 <= len(ss) <= MAX_SENTENCES:
        problems.append(f"{len(ss)} sentences; write 3 to {MAX_SENTENCES}")
    if not sentence_only and len(text.split()) > MAX_WORDS:
        problems.append(f"{len(text.split())} words; at most {MAX_WORDS}")
    # Figures, years, counts and ranking words are checked in the model's own
    # words: code's placeholder text may hold them ("rise between 2021 and
    # 2025", "loans under $100,000", "the third minority-share quartile").
    own = _TOKEN.sub(" ", raw)
    for m in _YEAR.finditer(own):
        problems.append(f"no years (the sentences above give them): {m.group(0)!r}")
    for m in _HOLDING.finditer(own):
        problems.append(f"the report counts loans made, not who holds a loan or who is left out: {m.group(0)!r}")
    for m in _ONE.finditer(own):
        if not item.concentration:
            problems.append(f"no counts: {m.group(0)!r}")
    for m in _PEOPLE_COUNT.finditer(_FIXED.sub(" ", own)):   # the tract definition names residents
        problems.append(f"code counts loans, not people: {m.group(0)!r}")
    if _TOKEN.search(raw) and _CONSEQUENCE.search(own):
        problems.append("do not draw a consequence from a group's direction; say what it means in general")
    plain = _FIXED.sub(" ", _YEAR.sub("", own))
    if "for every 10" in item.code_text:
        plain = re.sub(r"\bten\b", " ", plain, flags=re.I)     # the "for every 10" framing above
    for m in _NUMBER.finditer(plain):
        problems.append(f"no figures or number words: {m.group(0)!r}")
    for m in _SUPERLATIVE.finditer(plain):
        problems.append(f"no ranking words: {m.group(0)!r}")
    for m in _MOST_RANKS.finditer(plain):
        problems.append(f"no ranking words: {m.group(0)!r}")
    for n in names:
        n = (n or "").strip()
        if not n:
            continue
        # A one-word name ("LOWER") must match exactly; longer names in any case.
        rx = re.compile(rf"(?<![\w-]){re.escape(n)}(?![\w-])", 0 if len(n.split()) == 1 else re.I)
        if rx.search(text):
            problems.append(f"no lender names: {n!r}")
            continue
        for w in name_words(n):
            # The word as a name is written: capitalized, or in capitals.
            if re.search(rf"\b(?:{re.escape(w.capitalize())}|{re.escape(w.upper())})\b", text):
                problems.append(f"no lender names: {w.capitalize()!r} (from {n!r})")
    for m in _INSTITUTION.finditer(text):
        problems.append(f"no lender names: {m.group(0)!r}")
    for m in _MAGNITUDE.finditer(text):
        problems.append(f"no size words (code cannot check how big): {m.group(0)!r}")
    if not item.concentration:
        # "held by a small number of lenders" defines concentration; elsewhere
        # "a large share" sizes a gap.
        for m in _MAGNITUDE_SIZE.finditer(_TOKEN.sub(" ", raw)):
            problems.append(f"no size words (code cannot check how big): {m.group(0)!r}")
    if sentence_only:
        rendered = render_explanation(raw, item)
        if len(rendered.split()) < MIN_SENTENCE_WORDS:
            problems.append(f"not a full sentence: {rendered!r}")
        if re.search(r"\{[a-z0-9_]+\}\s*[.!?]?\s*$", raw):
            problems.append(f"ends on a bare group name: {rendered!r}")
    if re.search(r"\b(?:table|chart|figures?|rows?)\s+below\b|\bbelow(?:,| this| the paragraph)?\s+(?:is|are|shows?|lists?)\b",
                 text, re.I):
        problems.append("the table is above this paragraph, not below")
    for m in _TIME_CLAIM.finditer(_TOKEN.sub(" ", raw)):
        problems.append(f"no claims about every year or over time (code's sentences say what changed): "
                        f"{m.group(0)!r}")
    # The report counts loans made, never applications (live run, 2026-12-07:
    # "Black borrowers are people who ... applied for a home loan").
    if re.search(r"\b(?:appl(?:y|ies|ied|ying|ications?|icants?)|denied|denials?|approv\w*)\b", text, re.I):
        problems.append("the report counts loans made, not applications, approvals or denials")
    if _TOKEN.search(raw) and _CONTRAST.search(_TOKEN.sub(" ", raw)):
        problems.append("do not set a group against another in your own words; use each group's placeholder")
    for m in _GAP_TREND.finditer(text):
        problems.append(f"no gap-trend words (the sentences above say it): {m.group(0)!r}")
    if _FIRST_PERSON.search(text):
        problems.append("no first person")
    for sent in sentences(text):
        quiet = not (_MORE.search(sent) or _FEWER.search(sent) or _UP.search(sent) or _DOWN.search(sent)
                     or _named(sent, item.directions))
        for phrase, category in banned_phrases(sent):
            if phrase.lower() in EXPLAIN_ALLOWED:
                continue
            # "This matters because homeownership is how families save" says
            # why a measure matters, not why the figures are what they are.
            if phrase.lower() in _CAUSAL_WORDS and quiet:
                continue
            problems.append(f"banned ({category}): {phrase!r}")
    if "—" in text or "–" in text:
        problems.append("no dashes")
    by_token = {d.token: d for d in item.directions if d.token}
    for s_raw in sentences(raw):
        # Groups named by placeholder; the model's own words are what is left
        # once the direction placeholders are taken out (a name placeholder
        # becomes the group's name, so the word checks still see it).
        tokened = [by_token[m.group(1).split(".")[0]] for m in _TOKEN.finditer(s_raw)
                   if m.group(1).split(".")[0] in by_token]
        s = _TOKEN.sub(lambda m: fills.get(m.group(1), "") if "." not in m.group(1) else " ", s_raw)
        # How concentrated lending is belongs to the HHI and its band (live
        # run, 2026-12-07, Wayne County: "Because lending is concentrated among
        # a set of lenders" under the lender table of an unconcentrated market).
        own_s = _TOKEN.sub(" ", s_raw)
        if not item.concentration and _CONCENTRATED.search(own_s):
            problems.append(f"say how concentrated lending is only in the concentration section: {s_raw[:60]!r}")
            continue
        named_bands = {b for b, rx in _BANDS.items() if rx.search(own_s)}
        item_band = {v: k for k, v in _HHI_BAND_NAMES.items()}.get(item.band, item.band)   # old or new name
        if item.concentration and item.band and len(named_bands) == 1 and item_band not in named_bands:
            problems.append(f"the market here has {_HHI_BAND_NAMES.get(item.band, item.band)}, not "
                            f"{_HHI_BAND_NAMES.get(next(iter(named_bands)), next(iter(named_bands)))}: {s_raw[:60]!r}")
            continue
        if item.concentration and _TREND_WORD.search(s) and re.search(r"\b(?:HHI|score|index)\b", s, re.I):
            problems.append(f"do not say the HHI rose or fell (the sentences above say it): {s[:60]!r}")
        if len(render_explanation(s_raw, item).split()) > MAX_SENTENCE_WORDS:
            problems.append(f"sentence over {MAX_SENTENCE_WORDS} words: {s_raw[:50]!r}")
        named = []
        for d in tokened + _named(s, item.directions):
            if all(d is not x for x in named):
                named.append(d)
        # A group named in the model's own words may not take a direction from
        # another sentence ("White borrowers saw this pattern"): a group's
        # direction comes only through its placeholder (2026-12-06).
        own_words = _named(_TOKEN.sub(" ", s_raw), item.directions)
        if own_words and _REFERENTIAL.search(_TOKEN.sub(" ", s_raw)):
            problems.append(f"a group's direction must come from its placeholder: {s_raw[:60]!r}")
            continue
        where = _PLACE_ON_PAGE.sub(" ", s)          # "the table above" points at the page, not the data
        more, fewer = bool(_MORE.search(where)), bool(_FEWER.search(where))
        up, down = bool(_UP.search(s)), bool(_DOWN.search(s))
        if (more or fewer or up or down) and _STATE.search(s):
            problems.append(f"no comparison with the state (the sentences above give it): {s[:60]!r}")
            continue
        if not (more or fewer or up or down) or not _LOANISH.search(s):
            continue
        if _LENDERISH.search(s):
            # A sentence about lenders compares lenders with the market, not a
            # group with its population share.
            if item.concentration:
                continue
            if _TYPES.search(s):
                problems.append(f"no comparing lender types (the sentences above do): {s[:60]!r}")
                continue
            if not item.lenders_mixed or up or down:
                problems.append(f"no direction words about lenders here: {s[:60]!r}")
            continue
        if len(named) > 1:
            problems.append(f"compares two groups with a direction word; code cannot check it: {s[:60]!r}")
            continue
        if not named and (up or down):
            problems.append(f"no claims that lending rose or fell (the sentences above say it): {s[:60]!r}")
            continue
        if not named and _GENERIC.search(s):
            continue
        if not named and _GROUPISH.search(s):
            problems.append(f"direction word about a group code cannot identify: {s[:60]!r}")
            continue
        for d in named:
            if more and d.level != "above" or fewer and d.level != "below":
                problems.append(f"direction does not match the data for {d.words[0]}: {s[:60]!r}")
            if up and d.trend != "up" or down and d.trend != "down":
                problems.append(f"trend does not match the data for {d.words[0]}: {s[:60]!r}")
    return problems


@dataclass
class Domain:
    """The words an app's prompt uses (2026-12-07). The mortgage report's are
    the defaults, so LendSight's prompt is unchanged."""
    reader: str = "mortgages or lending"
    pattern: str = ("who is getting home loans\n  here and who is not, and why a reader would care that home "
                    "lending reaches some neighborhoods or groups\n  more than others")
    exceptions: str = ('"50% or more" (defining a majority-minority tract),\n  "for every ten" (the '
                       'comparison above) and "the lenders that made the most loans" (the table\'s title)')
    state_rule: str = "- Do not compare the county with the state; the sentences above do.\n"
    no_people: str = ("the report counts loans,\n  not people, and a share below the population is not fewer "
                      "buyers")
    whole: str = "lending as a whole"
    example_level: str = "got fewer home loans than their numbers would\n  bring"
    example_extra: str = "compared with their share of the population"
    terms_example: str = "who counts as a low-income borrower, what a\n  majority-minority tract is"
    lenders: str = "- for lenders, why it matters which lenders a community depends on."


MORTGAGE = Domain()


def build_prompt(items: Sequence[ExplainItem], report: str, place: str, domain: Domain = MORTGAGE) -> str:
    blocks = []
    for it in items:
        blocks.append(f"### {it.key}\nSection: {it.heading}\nWhat this paragraph should help the reader see: "
                      f"{it.focus}\nThe sentences above the paragraph (written by code; do not repeat them):\n"
                      f"{it.code_text}\n" + (f"Terms:\n{it.terms}\n" if it.terms else "")
                      + ("Placeholders (write exactly; code fills them in):\n" + "\n".join(
                          f"  {{{k}}} -> {v}" for k, v in _fills(it).items()) + "\n" if _fills(it) else ""))
    keys = ", ".join(f'"{it.key}"' for it in items)
    return f"""You write for a {report} about {place}. The reader is a community member, journalist or local
leader who does not know much about {domain.reader}. Under each section's figures, write one short
paragraph that tells that reader, in plain words, what the figures mean. Explain; do not restate.

A good paragraph does some of these:
- says in everyday words what the table's terms mean ({domain.terms_example});
- tells the reader how to read the table: which two columns or rows to set side by side, and what it means
  when one is above or below the other;
- says what the pattern above means for the people and neighborhoods in the area: {domain.pattern}. Say
  something different in each section: do not repeat the same reason from one section to the next;
{domain.lenders}
Pick at most two groups, the ones that matter for a reader, and say what they mean for the people and
neighborhoods here. To say which way the data point for a group, use that group's placeholders, written
exactly as listed; code fills them in. Never write "more", "fewer", "rose" or "fell" about a group yourself.
Do not repeat the notes about census tract boundaries or quartiles.

Rules (code checks every one; a paragraph that breaks one is not shown):
- Four to six sentences, at most {MAX_WORDS} words once filled in, one paragraph. Plain words; short sentences.
- No figures at all: no digits and no number words ("twenty", "two", "twice", "percent"). The numbers
  are already above the paragraph. Exceptions: {domain.exceptions}.
{domain.state_rule}- No years and no counts ("one lender", "a single bank"); the sentences above give them.
- Never draw a consequence from a group's placeholder ("so fewer families buy homes"): {domain.no_people}.
  Say what such a gap means in general.
- Never say that {domain.whole} rose, fell, grew or contracted; the sentences above say it.
- Say whether lending is concentrated only in the market concentration section, and only with the band the
  sentences above give; never in another section. Name a band as "low concentration", "moderate concentration"
  or "high concentration", never "unconcentrated", "moderately concentrated" or "highly concentrated".
- Do not name any lender, bank or credit union. Say "some lenders" or "the lenders in the table".
- No ranking words: largest, smallest, most, least, highest, lowest, top, leading.
- Never say in your own words that a group or kind of neighborhood got more or fewer loans, or gained or
  lost ground: use its placeholders. Each sentence may be about one group.
- Never say why something happened. No causes, no guesses: not "due to", "reflects", "tied to", "explain",
  "likely", "suggests", and no "because" about the figures. The one hedge allowed is "may", and only to say what a kind of loan, lender or measure is generally for ("smaller loans may help a shop cover payroll"); never about what the figures show or with a group's placeholder. "Because" is fine only for why a measure
  matters to people ("This matters because a home is how many families hold their savings"). No verdicts: not "discrimination", "redlining", "bias", "disparity", "underserved",
  "barriers", "unfair". No outside events (interest rates, the pandemic, mergers) or national comparisons.
- No editorial words: not "significant", "sharp", "dramatic", "only", "just", "strong", "dominate".
- No size words: not "wide", "far", "large", "small", "thin", "modest", "well below", "much more". The
  paragraph has no figures, so how big a gap is must be left to the sentences above.
- Every sentence a full sentence with its own verb; never end a sentence on a placeholder.
- The table and the sentences are above this paragraph: say "the table" or "the table above", never "below".
- Write a group's name placeholder right before its direction placeholder, with nothing between:
  "{{group}} {{group.level}}", never "{{group}} and {{group.level}}" or the group's name in your own words.
- A {{group.level}} placeholder is already a full comparison ("{domain.example_level}"): do not add
  another comparison after it ("{domain.example_extra}").
- The group names the placeholders fill in are plural ("tracts in the second minority-share quartile"): use a
  plural verb with them.
- No first person. No dashes. AP style.

{chr(10).join(blocks)}
Reply with a JSON object only, one key per section ({keys}), each value the paragraph as a string."""


_PAIR = re.compile(r'"([a-z_]+)"\s*:\s*"((?:[^"\\]|\\.)*)"', re.S)


def parse_reply(reply: str) -> Dict[str, str]:
    """{section key: paragraph}. A reply that is not clean JSON (a stray
    character, a code fence) still yields every section it holds."""
    text = re.sub(r"```(?:json)?", "", reply or "")
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            data = json.loads(m.group(0))
            if isinstance(data, dict):
                return {k: v.strip() for k, v in data.items() if isinstance(v, str)}
        except ValueError:
            pass
    out = {}
    for key, val in _PAIR.findall(text):
        try:
            out[key] = json.loads(f'"{val}"').strip()
        except ValueError:
            out[key] = val.strip()
    return out


def _paragraph_checks(raw: str, item: ExplainItem) -> List[str]:
    """Checks on the paragraph as a whole, after bad sentences are dropped."""
    problems = []
    ss = sentences(raw)
    if len(ss) < MIN_SENTENCES:
        problems.append(f"{len(ss)} sentences passed; need {MIN_SENTENCES}")
    groups = {m.group(1).split(".")[0] for m in _TOKEN.finditer(raw)}
    if len(groups) > MAX_GROUPS:
        problems.append(f"points at {len(groups)} groups; at most {MAX_GROUPS} (the sentences above list them)")
    return problems


def keep_passing(raw: str, item: ExplainItem, names: Sequence[str] = ()):
    """(paragraph of the sentences that pass every check, problems of the
    sentences dropped). Each sentence is checked on its own; the paragraph
    stands only if enough remain."""
    kept, dropped = [], []
    previous_dropped = False
    for sent in sentences((raw or "").replace("\n", " ")):
        p = check_explanation(sent, item, names, sentence_only=True)
        # A sentence that points back ("Within that group", "Also") cannot
        # follow a dropped one, or open the paragraph.
        if not p and (previous_dropped or not kept) and _BACK_REFERENCE.match(sent):
            p = [f"points back at a sentence that was dropped: {sent[:50]!r}"]
        (dropped.extend(p) if p else kept.append(sent))
        previous_dropped = bool(p)
    para = " ".join(kept)
    over = len(render_explanation(para, item).split()) > MAX_WORDS
    while kept and (over or len(kept) > MAX_SENTENCES):
        kept.pop()
        para = " ".join(kept)
        over = len(render_explanation(para, item).split()) > MAX_WORDS
    return para, dropped + _paragraph_checks(para, item)


def explain(items: Sequence[ExplainItem], ask: Optional[Callable[[str], str]], report: str, place: str,
            names: Sequence[str] = (), retries: int = 3, domain: Domain = MORTGAGE) -> Dict[str, str]:
    """{section key: paragraph} for the sections whose paragraph passed every
    check. Sections that fail after the retries are left out."""
    if ask is None or not items:
        return {}
    out: Dict[str, str] = {}
    todo = list(items)
    notes: Dict[str, List[str]] = {}
    for _ in range(retries + 1):
        prompt = build_prompt(todo, report, place, domain)
        if notes:
            prompt += "\n\nYour last paragraphs for these sections were refused:\n" + "\n".join(
                f"- {k}: " + "; ".join(v[:6]) for k, v in notes.items())
        try:
            reply = ask(prompt)
            got = parse_reply(reply)
            if not got:
                print(f"[narrative-explain] unreadable reply ({len(reply or '')} characters)", flush=True)
        except Exception as exc:
            print(f"[narrative-explain] model call failed: {exc!r}", flush=True)
            got = {}
        notes = {}
        left = []
        for it in todo:
            para, problems = keep_passing(got.get(it.key, ""), it, names)
            whole = _paragraph_checks(para, it)
            if whole or not para:
                notes[it.key] = problems or whole or ["empty"]
                left.append(it)
            else:
                out[it.key] = render_explanation(para, it)
        todo = left
        if not todo:
            break
    return out


def directions_from(fs, prefix: str, groups: Dict[str, str], words_of: Callable[[str], Sequence[str]],
                    claims: Sequence, tract: bool = False,
                    token_of: Optional[Callable[[str], str]] = None) -> List[Direction]:
    """Each group's level against its population share in the last year, and
    its trend when the section has a change claim for it (a change of 2 points
    or more on enough loans; otherwise no trend may be stated). The trend is
    taken from that claim's own text, so it uses the same start year."""
    from justdata.shared.analysis.narrative.claims import compare_word
    out = []
    last = fs.last_year
    changes = {c.id: c for c in claims}
    for slug_, name in groups.items():
        key = f"{prefix}.{slug_}"
        share, pop = fs.get(f"{key}.{last}"), fs.get(f"{key}.population")
        if share is None or pop is None or share.small or not share.compare:
            continue
        level = {"above": "above", "below": "below", "about the same as": "same"}.get(
            compare_word(share.value, pop.value), "")
        claim = changes.get(f"{key}.change")
        trend, span = "", ""
        if claim is not None:
            trend = "up" if " rose from " in claim.variants[0] else "down" if " fell from " in claim.variants[0] else ""
            yrs = re.findall(r"\b(?:19|20)\d\d\b", claim.variants[0])
            span = f"{yrs[0]} and {yrs[-1]}" if len(yrs) >= 2 else ""
        if level:
            token = (token_of(name) if token_of else "") or slug_[:24]
            out.append(Direction(tuple(words_of(name)), level, trend, token=token, tract=tract, span=span))
    return out
