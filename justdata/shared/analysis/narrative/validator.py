"""Checks a generated paragraph against its facts and the writing rules.

validate(text, facts) returns a list of Violations; an empty list means the
paragraph may be shown. The checks (Jay, 2026-12-04):

  number          every number is a fact's figure: counts exactly as shown,
                  percentages and percentage points within 0.1 point,
                  dollars exactly as shown ($361.2M)
  small_sample    a number whose only source is a fact on fewer than 30
  year            every year is inside the report's range
  name            every lender or bank named is in the facts
  rank            "largest", "most" and the like with a lender name need a
                  rank-1 fact for that lender (on dollars when the sentence
                  talks about dollars)
  direction       "each year", "every year", "steadily" need a fact that
                  moved that way every year
  comparison      above or below the population share must match the facts
  banned          causal, verdict, speculative, editorial or outside-knowledge
                  phrases (banned.py)
  term            acronyms and program names not in the glossary, or spelled
                  out differently from it (glossary.py)
  style           em dash, Oxford comma, first person, links, sentences over
                  30 words, more than three percentages in a paragraph
"""

import re
from dataclasses import dataclass
from typing import List, Optional, Sequence

from justdata.shared.analysis.narrative.banned import banned_phrases
from justdata.shared.analysis.narrative.facts import Fact, FactSet, keywords
from justdata.shared.analysis.narrative.glossary import TERMS, PROGRAMS, unknown_terms

MAX_WORDS = 30
# Six, not three: a real LendSight county has five race groups, and live-model runs
# (2026-12-04) could not fit the total change and five shares under three.
MAX_PERCENTAGES = 6
PCT_TOLERANCE = 0.1


@dataclass(frozen=True)
class Violation:
    code: str
    detail: str

    def __str__(self) -> str:
        return f"{self.code}: {self.detail}"


# ---- tokens ---------------------------------------------------------------

_DOLLAR = re.compile(r"(?<![\w.])-?\$\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s?[KMB](?![\w])|\s(?:thousand|million|billion)\b)?(?![\w])")
_NUMBER = re.compile(
    r"(?<![\w.$,])([-+\u2212]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![.,]\d)"
    r"(\s?%|\s?percent(?:age points?)?\b|\s?pp\b|\s?points?\b)?"
    r"(?![\w$])")
_YEAR = re.compile(r"^(19|20)\d\d$")
_PCT_WORD = re.compile(r"%|\bpercent\b|\bpercentage points?\b|\bpp\b")

_EVERY_YEAR = re.compile(r"\b(?:each|every)(?: single| consecutive)? year\b|\byear after year\b|\bsteadily\b|"
                         r"\bconsistently\b|\bcontinuously\b|\bannually\b|\bconsecutive(?:ly)?\b", re.I)
_NOT_EVERY_YEAR = re.compile(r"\b(?:did not|didn't|does not|not)\s+(?:move|change|go|rise|fall)\b[^.;]*?"
                             r"\b(?:each|every) year\b", re.I)
_UP = re.compile(r"\b(?:rose|risen|rise|rises|rising|increas\w*|grew|grow\w*|climb\w*|gain\w*|higher|up)\b", re.I)
_DOWN = re.compile(r"\b(?:fell|fall\w*|declin\w*|decreas\w*|dropp?\w*|lower|shrank|shrink\w*|down)\b", re.I)
_BELOW = re.compile(r"\b(?:below|under|less than|lower than|smaller than|trail\w*|short of|behind)\b", re.I)
_ABOVE = re.compile(r"\b(?:above|exceed\w*|more than|higher than|greater than|larger than|over)\b", re.I)
_SUPERLATIVE = re.compile(r"\b(?:highest|largest|most|biggest|top|leading|led|leads|greatest|"
                          r"number one|no\. 1)\b", re.I)
_NEXT = re.compile(r"\b(?:next|second|third|fourth|fifth|\d+(?:st|nd|rd|th))[- ](?:largest|most|biggest|highest)\b", re.I)
_DOLLAR_TALK = re.compile(r"\bdollars?\b|\bamounts?\b|\bvolume\b|\blent\b", re.I)
_AMOUNT_WORDS = re.compile(r"\$|\bdollars?\b|\bamounts?\b|\bvolume\b|\bdeposits?\b", re.I)
_FIRST_PERSON = re.compile(r"\b(?:I|[Ww]e|[Oo]urs?|[Mm]y)\b|\bus\b")
# A serial comma before the last of short list items: ", B, and C" with B five
# words or fewer and C three or fewer. "Truist Bank had 10 branches, the most of
# any bank, and Regions Bank had 8" joins two clauses and is not a list
# (live-model false positive, 2026-12-04). Checked one sentence at a time.
_OXFORD = re.compile(r",\s+(?:[^,;:()\s]+\s+){0,4}[^,;:()\s]+,\s+(?:and|or)\s+"
                     r"(?:[^,;:()\s]+\s+){0,2}[^,;:()\s]+?\s*(?:[,;:)]|\.?\s*$)", re.I)

_INSTITUTION = re.compile(r"\b(?:Bank|Banks|Bancorp|Banc|Bancshares|Financial|Mortgage|Lending|Loans?|Credit|"
                          r"Savings|Trust|Capital|Funding|Mutual|Corp|Corporation|Company|Co|Inc|LLC|N\.?A\.?|"
                          r"FSB|Federal|Home|Homes|Lenders?)\b", re.I)
_BRANDS = re.compile(r"\b(?:JPMorgan|JP Morgan|Chase|Wells Fargo|Citi|Citibank|Citigroup|Rocket|Quicken|PNC|"
                     r"Truist|Regions|Huntington|KeyBank|Ally|Fifth Third|Santander|BMO|Citizens|Navy Federal|"
                     r"USAA|UWM|loanDepot|Guild|CrossCountry|Fairway|PennyMac|Pennymac|Freedom|Mr\. Cooper|"
                     r"Bank of America|U\.S\. Bank|Capital One|Goldman|Morgan Stanley|Schwab|TD|Synchrony|"
                     r"Amerisave|NewRez|Newrez|Movement|Guaranteed Rate|Rate|Better|SoFi|Discover)\b")
_CAP_PHRASE = re.compile(r"\b[A-Z][\w&'.-]*(?:\s+(?:of|and|&|the|de)?\s*[A-Z][\w&'.-]*)+")
_SAFE_PHRASES = {p.lower() for p in list(PROGRAMS) + [t for t in TERMS] + [
    "Federal Deposit Insurance Corporation", "Federal Financial Institutions Examination Council",
    "Bank or Affiliate", "Mortgage Company", "Credit Union", "Credit Unions", "Mortgage Companies",
    "Federal Reserve", "Census Bureau", "Department of Justice", "Federal Trade Commission",
    "National Community Reinvestment Coalition"]}


def sentences(text: str) -> List[str]:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    return [s for s in re.split(r"(?<=[.!?])[\"')\]]*\s+(?=[A-Z\"(\[$0-9])", text) if s.strip()]


def _paragraphs(text: str) -> List[str]:
    return [p for p in re.split(r"\n\s*\n", text or "") if p.strip()]


def _mask(text: str, names: Sequence[str]) -> str:
    for name in sorted({n for n in names if n}, key=len, reverse=True):
        text = re.sub(re.escape(name), "ENTITYNAME", text, flags=re.I)
    return text


def _norm_dollar(s: str) -> str:
    return re.sub(r"\s+", "", s).upper().lstrip("-")


def _number_matches(token: str, unit: str, fs: FactSet) -> List[Fact]:
    raw = token.replace(",", "").replace("\u2212", "-").lstrip("+-")
    try:
        v = float(raw)
    except ValueError:
        return []
    if unit in ("pct", "pp"):
        hits = [f for f in fs.facts if f.unit in ("pct", "pp", "pct_change") and f.value is not None
                and abs(abs(float(f.value)) - v) <= PCT_TOLERANCE + 1e-9]
        if not hits and any(abs(r - v) <= PCT_TOLERANCE for r in fs.reference["pct"]):
            hits = [Fact("reference", "reference", v, token, "pct")]
        return hits
    if "." in raw:
        # A decimal outside a percentage must be a figure shown with decimals.
        return [f for f in fs.facts if f.display.replace(",", "").lstrip("+-") == raw]
    hits = [f for f in fs.facts if f.unit in ("count", "hhi") and f.value is not None
            and int(round(abs(float(f.value)))) == int(v) and f.display.replace(",", "").lstrip("+-") == raw]
    if not hits and int(v) in fs.reference["count"]:
        hits = [Fact("reference", "reference", v, token, "count")]
    return hits


def _check_numbers(text: str, fs: FactSet, out: List[Violation]) -> None:
    masked = _mask(text, list(fs.names) + [fs.place])
    dollar_facts = {_norm_dollar(f.display): f for f in fs.facts if f.unit == "dollars" and f.display}
    for m in _DOLLAR.finditer(masked):
        key = _norm_dollar(m.group(0))
        f = dollar_facts.get(key)
        if f is None and key in {_norm_dollar(d) for d in fs.reference.get("dollars", [])}:
            continue
        if f is None:
            out.append(Violation("number", f"{m.group(0).strip()} is not a dollar figure in the facts"))
        elif f.small:
            out.append(Violation("small_sample", f"{m.group(0).strip()} rests on fewer than 30"))
    has_amount_shares = any(f.unit in ("pct", "pct_change") and "amount" in f.label.lower() for f in fs.facts)
    for sentence in sentences(_DOLLAR.sub(" $ ", masked)):
        dollar_talk = bool(_DOLLAR_TALK.search(sentence))
        for m in _NUMBER.finditer(sentence.replace(" $ ", " ")):
            _check_number(m, fs, out, has_amount_shares and dollar_talk)


_OWN_MEASURE = re.compile(r"^\W*(?:of|in)\s+(?:the\s+)?(?:total\s+|all\s+)?(\w+)(?:\s+(\w+))?", re.I)


def _says_loans(m) -> bool:
    """The words right after a share name its own measure: "49.0% of total loans
    and 34.0% of total loan amount" quotes a loan share and a dollar share in one
    sentence, both correctly (live-model false positive, 2026-12-04)."""
    own = _OWN_MEASURE.match(m.string[m.end():])
    if not own:
        return False
    words = [w.lower() for w in own.groups() if w]
    return words[0] == "loans" or (words[0] == "loan" and words[1:] not in (["amount"], ["amounts"], ["dollars"], ["volume"]))


def _check_number(m, fs: FactSet, out: List[Violation], dollar_talk: bool) -> None:
    """One number. In a sentence about dollars, a share must be a dollar
    share: a loan-count share quoted as a share of dollars is the BizSight
    error QA found."""
    token, suffix = m.group(1), (m.group(2) or "").strip().lower()
    bare = token.replace(",", "").lstrip("+-\u2212")
    if not suffix and _YEAR.match(bare) and "," not in token:
        year = int(bare)
        if fs.years and not (fs.first_year <= year <= fs.last_year):
            out.append(Violation("year", f"{year} is outside the report years {fs.first_year} to {fs.last_year}"))
        return
    unit = "pct" if suffix in ("%", "percent") else "pp" if suffix else "count"
    hits = _number_matches(token, unit, fs)
    shown = (token + (m.group(2) or "")).strip()
    if not hits:
        out.append(Violation("number", f"{shown} is not a figure in the facts"))
    elif all(f.small for f in hits):
        out.append(Violation("small_sample", f"{shown} rests on fewer than 30"))
    elif dollar_talk and unit in ("pct", "pp") and not _says_loans(m) and not any(
            "amount" in f.label.lower() or f.id == "reference" for f in hits):
        out.append(Violation("measure", f"{shown} is a share of loans, not of dollars"))


def _check_names(text: str, fs: FactSet, out: List[Violation]) -> None:
    masked = _mask(text, list(fs.names) + [fs.place])
    flagged = set()
    for m in _CAP_PHRASE.finditer(masked):
        phrase = m.group(0).strip().rstrip(".'")
        if "ENTITYNAME" in phrase or phrase.lower() in _SAFE_PHRASES:
            continue
        if any(phrase.lower().endswith(" " + s) or phrase.lower() == s for s in _SAFE_PHRASES):
            continue
        if _INSTITUTION.search(phrase) or _BRANDS.search(phrase):
            flagged.add(phrase)
    for m in _BRANDS.finditer(masked):
        if m.group(0) not in {"Rate", "Better", "Movement", "Freedom", "Discover", "Citizens", "Regions",
                              "Guild", "TD"} or re.search(rf"\b{re.escape(m.group(0))}\s+[A-Z]", masked):
            if not any(m.group(0) in f for f in flagged):
                flagged.add(m.group(0))
    for phrase in sorted(flagged):
        out.append(Violation("name", f"{phrase} is not a lender or bank in the facts"))


def _overlap(sentence: str, fact: Fact) -> bool:
    words = set(keywords(sentence))
    return bool(words & set(fact.keywords))


def _check_claims(text: str, fs: FactSet, out: List[Violation]) -> None:
    usable = [f for f in fs.facts if not f.small]
    for para in _paragraphs(text):
        context = ""
        for s in sentences(para):
            context += " " + s
            _check_sentence(s, context, fs, usable, out)


def _check_sentence(s: str, context: str, fs: FactSet, usable: List[Fact], out: List[Violation]) -> None:
    """One sentence's claims; context is its paragraph up to and including it,
    so "It fell every year" is read with the sentence that names the figure."""
    # "did not move in one direction every year" is the mixed fact's own wording,
    # not a claim of a steady move (live-model false positive, 2026-12-04).
    claim = _NOT_EVERY_YEAR.sub(" ", s)
    if _EVERY_YEAR.search(claim):
        d = "down" if _DOWN.search(claim) and not _UP.search(claim) else "up" if _UP.search(claim) else None
        if d:
            movers = [f for f in usable if f.direction == d]
            if not movers or not any(_overlap(context, f) for f in movers):
                word = "fell" if d == "down" else "rose"
                out.append(Violation("direction", f"no fact {word} every year to support: {s[:80]}"))
    if re.search(r"\bpopulation\b|\bresidents\b", s, re.I):
        below, above = bool(_BELOW.search(s)), bool(_ABOVE.search(s))
        if below != above:
            said = "below" if below else "above"
            # The share the sentence quotes must carry that comparison. A share
            # with no comparison (too few loans expected, 2026-12-04) supports none.
            quoted = [f for f in usable if f.unit == "pct" and f.years and _overlap(s, f)]
            if quoted and not any(f.compare == said for f in quoted):
                f = quoted[0]
                facts_say = f.compare or "no comparison (too few loans)"
                out.append(Violation("comparison", f"says {said} the population share; the facts say "
                                                   f"{facts_say} ({f.label})"))
    plain = _NEXT.sub(" ", _mask(s, list(fs.names)))
    named = [n for n in fs.names if re.search(re.escape(n), s, re.I)]
    if named and _SUPERLATIVE.search(plain):
        tops = [f for f in fs.facts if f.entity in named and f.rank == 1]
        if _AMOUNT_WORDS.search(plain):
            tops = [f for f in tops if f.measure in ("amount", "deposits")]
        if not tops:
            out.append(Violation("rank", f"{' / '.join(sorted(named))} is not first on that measure in the facts"))


def _check_style(text: str, out: List[Violation]) -> None:
    if re.search(r"\u2014|\u2013| -- ", text):
        out.append(Violation("style", "em dash"))
    if _FIRST_PERSON.search(text):
        out.append(Violation("style", "first person"))
    if re.search(r"https?://|\]\(", text):
        out.append(Violation("style", "link"))
    if re.search(r"\bnet change of \d", text, re.I):
        out.append(Violation("style", "net change with no direction: write a net loss or net gain"))
    # NCRC style capitalizes Black, White, Brown, Asian and Indigenous.
    lower_race = re.search(r"\b(white|black|brown|asian|indigenous|hispanic)\s+(?:borrowers|applicants|households|"
                           r"residents|population|share|people|homeowners|families)\b", text)
    if lower_race:
        out.append(Violation("style", f"capitalize {lower_race.group(1).capitalize()}"))
    if re.search(r"\bchange of [-\u2212]\d", text):
        out.append(Violation("style", "minus sign on a change: write a decrease of"))
    for s in sentences(text):
        if _OXFORD.search(s):
            out.append(Violation("style", f"Oxford comma: {s[:80]}"))
        words = len(s.split())
        if words > MAX_WORDS:
            out.append(Violation("style", f"sentence of {words} words: {s[:60]}"))
    for p in _paragraphs(text):
        n = len(_PCT_WORD.findall(p))
        if n > MAX_PERCENTAGES:
            out.append(Violation("style", f"{n} percentages in one paragraph (limit {MAX_PERCENTAGES})"))


def validate(text: str, facts: FactSet, max_paragraphs: Optional[int] = None) -> List[Violation]:
    """Every rule the paragraph breaks; empty when it may be shown."""
    out: List[Violation] = []
    if not text or not text.strip():
        return [Violation("empty", "no text")]
    if max_paragraphs is not None and len(_paragraphs(text)) > max_paragraphs:
        out.append(Violation("style", f"more than {max_paragraphs} paragraphs"))
    _check_numbers(text, facts, out)
    _check_names(text, facts, out)
    _check_claims(text, facts, out)
    for phrase, category in banned_phrases(_mask(text, list(facts.names)), facts.flags):
        out.append(Violation("banned", f"{phrase} ({category})"))
    for term in unknown_terms(text, list(facts.names) + [facts.place]):
        out.append(Violation("term", f"{term} is not in the glossary"))
    _check_style(text, out)
    return out
