"""Report text from structured claims (Jay, 2026-12-06).

Code writes every factual sentence. Each section gets a pool of claims built
from the facts the page shows: the direction word comes from the sign of the
change, above or below from the comparison, the band from the HHI value, the
rank from the ranking, and numbers come from the table cells. Each claim has
two or three wordings.

The model only edits: for each section it picks which claims to use, in what
order, which wording, where a paragraph breaks, and a connecting phrase from a
fixed list. It cannot write a factual word of its own, so it cannot bind a
figure to the wrong lender, year, base or direction (the free-prose design let
"ROCKET MORTGAGE made 363 loans" through; Codex review, 2026-12-06).

Its reply is checked for shape only (known ids, one use each, a listed
connector). A section with a bad reply is retried (twice at most, only the
sections that failed), then takes code's own default selection.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from justdata.shared.analysis.narrative.facts import SMALL_SAMPLE, Fact, FactSet, parse_number
from justdata.shared.analysis.narrative.glossary import hhi_band, hhi_band_name

CLAIMS_MAX_TOKENS = 2500
MAX_PERCENTAGES = 6

# The only words the model adds. Each is neutral: none asserts a contrast,
# a cause or a trend the claims do not carry.
CONNECTORS = ("", "In the same year,", "At the same time,", "Also,", "Among lenders,", "Among banks,")
# "In the same year," and "At the same time," need the sentence before to state
# exactly the years this one does (one year, or the same span); "Among ...," fits
# only that kind of claim (Codex, 2026-12-06: "Among lenders, White borrowers ...").
_SAME_TIME = ("In the same year,", "At the same time,")
_KIND_CONNECTOR = {"Among lenders,": "lender", "Among banks,": "bank"}

# First words a claim may start with that read correctly in lowercase after a
# connector. Proper nouns (lender names, race and ethnicity names) are not here.
_LOWERABLE = {"in", "the", "loans", "lenders", "branches", "of", "small", "originated", "dollars", "deposits",
              "low-", "moderate-", "middle-", "upper-", "majority-minority", "bank", "total", "mortgage",
              "statewide", "market", "next", "lending", "there", "tracts"}

_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


# ---- the claim types -----------------------------------------------------------

@dataclass
class Claim:
    """One factual statement in two or three wordings, all saying the same.
    kind says which connectors fit it: "lender" and "bank" claims may take
    "Among lenders," and "Among banks,"; nothing else may."""
    id: str
    variants: Tuple[str, ...]
    priority: float = 0.0          # higher is more important; code's default order
    lead: bool = False             # code's pick for what a reader most needs
    kind: str = "other"

    def text(self, v: int = 0) -> str:
        return self.variants[v if 0 <= v < len(self.variants) else 0]


@dataclass
class ClaimSection:
    key: str
    heading: str
    claims: List[Claim]
    default: int = 3               # how many claims code's own selection uses
    max_claims: int = 4
    note: str = ""                 # fixed text always shown after the claims (census boundary note)
    paragraphs: int = 2
    must: str = ""                 # id of the claim a selection must include; default: top lead
    min_claims: int = 1            # the overview must cover the broad findings (Jay, 2026-12-07)

    def get(self, cid: str) -> Optional[Claim]:
        return next((c for c in self.claims if c.id == cid), None)


@dataclass
class Composed:
    text: str
    source: str                    # "ai" (model's selection) or "template" (code's default)
    attempts: int = 0
    problems: List[str] = field(default_factory=list)


# ---- small wording helpers -----------------------------------------------------

def ap(n) -> str:
    """AP style: one through nine in words, 10 and up in figures."""
    v = parse_number(n)
    if v is None:
        return str(n)
    v = int(round(v))
    if v < 0:
        return f"{v:,}"            # an invalid negative count is shown, not hidden
    return _WORDS[v] if v < 10 else f"{v:,}"


def plural(n, one: str, many: str) -> str:
    return f"{ap(n)} {one if abs(int(round(float(n)))) == 1 else many}"


def join(items: Sequence[str]) -> str:
    items = [i for i in items if i]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def compare_word(value, other, tol: float = 0.05) -> str:
    """above, below or about the same as, from the two values themselves."""
    a, b = parse_number(value), parse_number(other)
    if a is None or b is None:
        return ""
    if abs(a - b) <= tol:
        return "about the same as"
    return "above" if a > b else "below"


def higher_lower(value, other, tol: float = 0.0) -> str:
    a, b = parse_number(value), parse_number(other)
    if a is None or b is None:
        return ""
    if abs(a - b) <= tol:
        return "the same as"
    return "higher than" if a > b else "lower than"


def strip_sign(display: str) -> str:
    return (display or "").lstrip("+-−")


TRACT_BOUNDARY_YEAR = 2022    # first year on 2020 census tracts


def crosses_tract_boundary(start: int, end: int) -> bool:
    """2021 and earlier use 2010 census tracts, 2022 on 2020 tracts: a tract
    share compared across 2022 is not a like-for-like change (Codex, 2026-12-06)."""
    return start < TRACT_BOUNDARY_YEAR <= end


# ---- shared claim builders -------------------------------------------------------

def area_word(place: str) -> str:
    """ "county's" for one county, "area's" for several (Codex, 2026-12-06)."""
    p = place or ""
    return "area's" if (" and " in p or "selected counties" in p or "," in p and p.count(",") > 1) else "county's"


def share_claims(fs: FactSet, prefix: str, groups: Dict[str, str], noun_of: Callable[[str], str],
                 tract: bool = False, base: str = "loans", headline: Sequence[str] = (),
                 min_change: float = 2.0) -> List[Claim]:
    """For a share table: each group's last-year share beside its population
    share, and its change in share when that change is 2 points or more.
    groups maps the fact slug to the group's plain name; noun_of gives the
    noun phrase used in a sentence."""
    first, last = fs.first_year, fs.last_year
    out: List[Claim] = []
    for slug_, name in groups.items():
        key = f"{prefix}.{slug_}"
        share, pop = fs.get(f"{key}.{last}"), fs.get(f"{key}.population")
        if share is None or share.small or share.display in ("", "—"):
            continue
        noun = noun_of(name)
        area = area_word(fs.place)
        # The comparison is recomputed from the two values; share.compare only
        # says whether one may be made at all (None: too few loans expected).
        cmp = compare_word(share.value, pop.value) if pop is not None and share.compare else ""
        gap = abs(float(share.value) - float(pop.value)) if cmp else 0.0
        if tract:
            if cmp:
                v = (f"In {last}, {share.display} of {base} were in {noun}, {cmp} the {pop.display} share of the "
                     f"{area} people who live in those tracts.",
                     f"{cap(noun)} held {share.display} of {base} in {last}, {cmp} the {pop.display} share of the "
                     f"{area} people who live there.",
                     f"{cap(noun)} held {share.display} of {base}, {cmp} the {pop.display} share of the {area} people "
                     f"who live there.")
            else:
                v = (f"In {last}, {share.display} of {base} were in {noun}.",)
        else:
            if cmp:
                v = (f"{cap(noun)} received {share.display} of {base} in {last}, {cmp} their {pop.display} share "
                     f"of the population.",
                     f"In {last}, {share.display} of {base} went to {noun}, {cmp} their {pop.display} share of "
                     f"the population.",
                     f"{cap(noun)} received {share.display} of {base}, {cmp} their {pop.display} share of the population.")
            else:
                v = (f"In {last}, {share.display} of {base} went to {noun}.",)
        is_head = slug_ in headline
        out.append(Claim(f"{key}.share", v, priority=gap + (10 if is_head else 0), lead=is_head or gap >= 3))

        start = TRACT_BOUNDARY_YEAR if tract and crosses_tract_boundary(first, last) else first
        a = fs.get(f"{key}.{start}")
        if a is None or a.small or start == last:
            continue
        av, bv = parse_number(a.value), parse_number(share.value)
        if av is None or bv is None or abs(bv - av) < min_change:
            continue
        # A trend needs 30 or more loans in the group at both ends (approximate
        # count: share times that year's total), not 30 loans in the county.
        if min(av * (a.n or 0), bv * (share.n or 0)) / 100 < SMALL_SAMPLE:
            continue
        word = "rose" if bv > av else "fell"
        what = f"The share of {base} in {noun}" if tract else f"The share of {base} to {noun}"
        # No "narrowing the gap": the table has one population share, the
        # latest, so it cannot say what the gap was in the first year
        # (Codex, 2026-12-07).
        out.append(Claim(f"{key}.change", (
            f"{what} {word} from {a.display} in {start} to {share.display} in {last}.",
            f"Between {start} and {last}, {what[0].lower() + what[1:]} {word} from {a.display} to "
            f"{share.display}.",
        ), priority=abs(bv - av) / 2))
    return out


def total_claim(cid: str, subject: str, place: str, first: Fact, last: Fact, change: Optional[Fact]) -> Claim:
    """A total from the first year to the last, with its percent change."""
    a, b = parse_number(first.value), parse_number(last.value)
    word = "fell" if b < a else "rose" if b > a else "was unchanged"
    if word == "was unchanged":
        return Claim(cid, (f"{cap(subject)} in {place} numbered {last.display} in both {first.years[0]} and "
                           f"{last.years[0]}.",), priority=20, lead=True)
    pct = ""
    if change is not None and a:
        computed, shown = (b - a) / a * 100, parse_number(change.display)
        # Quote the table's figure only when it matches the endpoints.
        if shown is not None and abs(abs(shown) - abs(computed)) <= 0.1:
            pct = f", a {'decrease' if b < a else 'increase'} of {strip_sign(change.display)}"
    return Claim(cid, (
        f"{cap(subject)} in {place} {word} from {first.display} in {first.years[0]} to {last.display} in "
        f"{last.years[0]}{pct}.",
        f"Between {first.years[0]} and {last.years[0]}, {subject} in {place} {word} from {first.display} to "
        f"{last.display}{pct}.",
    ), priority=20, lead=True)


def rank_claims(prefix: str, ranked: List[Fact], year: int, unit_one: str, unit_many: str,
                verb: str, most: str, amount: bool = False) -> List[Claim]:
    """The leader (ties named together) and the next few, from rank facts in
    rank order. No ordinal past first is stated, so a tie cannot be ranked
    wrong."""
    ranked = [f for f in ranked if f is not None]
    # A nameless or small-sample ranking states nothing: dropping an unnamed
    # first lender would make the second "the most" (Codex, 2026-12-06).
    if (not ranked or ranked[0].rank not in (None, 1)
            or any(not f.entity or str(f.entity).strip().lower() in ("nan", "none", "") for f in ranked)
            or any(f.small for f in ranked)):
        return []

    def qty(f):
        return f.display if amount else plural(f.value, unit_one, unit_many)

    top_value = parse_number(ranked[0].value)
    leaders = [f for f in ranked if parse_number(f.value) == top_value]
    if len(leaders) == len(ranked) and len(ranked) > 1:
        return []                  # every listed entry ties; more may tie beyond the list
    rest = [f for f in ranked if f not in leaders][:4]
    kind = "lender" if "lender" in prefix else "bank"
    out = []
    if len(leaders) == 1:
        L = leaders[0]
        n = L.display if amount else f"{ap(L.value)} in all"
        out.append(Claim(f"{prefix}.leader", (
            f"{L.entity} {most} in {year}, {n}.",
            f"In {year}, {L.entity} {most}, {n}.",
        ), priority=15, lead=True, kind=kind))
    else:
        names = join([f.entity for f in leaders])
        out.append(Claim(f"{prefix}.leader", (
            f"{names} tied for the {'largest amount' if amount else 'most'} in {year}, {qty(leaders[0])} each.",
        ), priority=15, lead=True, kind=kind))
    if rest:
        items = [f"{f.entity} ({qty(f)})" for f in rest]
        out.append(Claim(f"{prefix}.next", (
            f"Next were {join(items)}.",
            f"The next {'lenders' if 'lender' in prefix else 'banks'} were {join(items)}.",
        ), priority=8, kind=kind))
    return out


def hhi_claims(fs: FactSet, market: str, prefix: str = "hhi") -> List[Claim]:
    """The HHI and its band in the last year, its change since the first year,
    whether the band changed, and the statewide HHI beside it. Bands come from
    the values with the DOJ/FTC thresholds the report states."""
    years = [y for y in fs.years if fs.get(f"{prefix}.{y}") is not None]
    if not years:
        return []
    first, last = years[0], years[-1]
    lf = fs.get(f"{prefix}.{last}")
    if not isinstance(lf.value, (int, float)) or not 0 < float(lf.value) <= 10000:
        return []                  # zero means no lending, not a competitive market
    def band_of(year, fact):
        # The band fact is made from the unrounded HHI; the fact's value is rounded.
        b = fs.get(f"{prefix}.band.{year}")
        return hhi_band_name(fact.value) if b is None else b.display
    band = band_of(last, lf)
    area = area_word(fs.place)
    out = [Claim(f"{prefix}.level", (
        f"The HHI for {market} was {lf.display} in {last}, which falls in the {band} band of the DOJ/FTC bands.",
        f"In {last}, the market for {market} in {fs.place} fell in the {band} band of the DOJ/FTC bands, with an HHI of "
        f"{lf.display}.",
    ), priority=12, lead=True)]
    if first != last:
        ff = fs.get(f"{prefix}.{first}")
        if not isinstance(ff.value, (int, float)) or not 0 < float(ff.value) <= 10000:
            return out
        a, b = float(ff.value), float(lf.value)
        if a != b:
            word = "fell" if b < a else "rose"
            out.append(Claim(f"{prefix}.change", (
                f"The HHI {word} from {ff.display} in {first} to {lf.display} in {last}.",
                f"Between {first} and {last}, the HHI {word} from {ff.display} to {lf.display}.",
            ), priority=6))
        b0 = band_of(first, ff)
        out.append(Claim(f"{prefix}.band_change", (
            (f"The market had {band} in both {first} and {last}." if b0 == band else
             f"The market went from {b0} in {first} to {band} in {last}."),
        ), priority=5 if b0 == band else 9))
    states = [f for f in fs.facts if f.id.startswith(f"{prefix}.state.") and f.years and f.years[0] == last
              and isinstance(f.value, (int, float)) and 0 < float(f.value) <= 10000]
    if len(states) == 1:           # several states: no single comparison holds
        f = states[0]
        state = f.label.replace("Statewide HHI for ", "").rsplit(",", 1)[0]
        hl = higher_lower(lf.value, f.value)
        where = "county" if area == "county's" else "area"
        out.append(Claim(f"{prefix}.state", (
            f"The {area} HHI of {lf.display} in {last} was {hl} the {state} statewide HHI of {f.display}.",
            f"Statewide, the HHI for {state} was {f.display} in {last}, against {lf.display} in the {where}.",
        ), priority=4))
    return out


# ---- the model's selection -----------------------------------------------------

def required(section: ClaimSection) -> Optional[Claim]:
    """The section's most important claim, which a selection must include."""
    if section.must and section.get(section.must) is not None:
        return section.get(section.must)
    top = max(section.claims, key=lambda c: c.priority, default=None)
    return top if top is not None and top.lead else None


def _claim_block(section: ClaimSection) -> str:
    lines = [f"### {section.key}  (sits under: {section.heading}; choose {lowest(section)} to {section.max_claims} claims, "
             f"at most {section.paragraphs} paragraphs)"]
    must = required(section)
    for c in section.claims:
        star = " * (required)" if c is must else " *" if c.lead else ""
        for i, v in enumerate(c.variants):
            tags = [t for t, on in (("no connector", _has_opener(v)), ("not first in a paragraph",
                                                                         not _YEAR.search(v))) if on]
            if v.count("%"):
                tags.append(f"{v.count('%')} percentages")
            lines.append(f"- {c.id}{star} | v{i}: {v}" + (f"  [{'; '.join(tags)}]" if tags else ""))
    return "\n".join(lines)


def build_prompt(sections: List[ClaimSection], report: str, place: str) -> str:
    keys = ", ".join(f'"{s.key}"' for s in sections)
    connectors = ", ".join(f'"{c}"' for c in CONNECTORS)
    blocks = "\n\n".join(_claim_block(s) for s in sections)
    return f"""You are editing the short text that sits under each table of a {report} for {place}.
Readers are community groups, journalists and researchers. Every sentence below is already written and
checked; you do not write facts. For each section, choose the claims that tell a reader what matters most
in that table, put them in the order that reads best, pick one wording for each, and decide where a
second paragraph starts.

Rules:
- Use only the claim ids listed for that section, each at most once. Claims marked * are what the data
  team thinks matters most; include them unless another order reads clearly better.
- Choose only the claims that matter; a reader can see the rest in the table. Do not use every claim.
- Pick the wording (v0, v1, v2) that avoids starting two sentences in a row the same way. A wording with
  no year may not open a paragraph; use it after a sentence that names the year.
- A connector is optional and must be one of: {connectors}. Use one only where it reads naturally, and
  never on a sentence that already opens with a phrase such as "In 2025," "Between ..." or "Statewide,".
  "In the same year," and "At the same time," only when the sentence before names exactly the same year or
  years. "Among lenders," and "Among banks," only on a sentence about lenders or banks. Never use the same
  connector on two sentences in a row.
- The claim marked (required) in a section must be included.
- No more than six percentages in one paragraph (each wording shows its count): start a new paragraph
  before that, within the section's paragraph limit.
- Do not repeat the same fact twice in a section.
- Start a new paragraph only when the subject changes.

{blocks}

Return only a JSON object whose keys are {keys}. Each value is a list of objects like
{{"id": "<claim id>", "v": 0, "join": "", "new_paragraph": false}}."""


def parse_reply(reply: str) -> Dict[str, list]:
    if not reply:
        return {}
    m = re.search(r"\{.*\}", reply.strip(), re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except (ValueError, TypeError):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}


_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")


def _has_opener(sentence: str) -> bool:
    """The sentence already opens with an introductory phrase: a connector
    before it reads "In the same year, in 2025, ..." (live run, 2026-12-06)."""
    first = sentence.split(" ", 1)[0]
    return first.endswith(",") or first in ("In", "Between", "Of", "Among", "Next", "Statewide", "For")


def lowest(section: ClaimSection) -> int:
    """The fewest claims a selection may hold: min_claims, or every claim
    when the pool is smaller."""
    return max(1, min(section.min_claims, len(section.claims)))


def _years(text: str) -> Tuple[str, ...]:
    return tuple(sorted(set(_YEAR.findall(text))))


def check(section: ClaimSection, picks: list) -> List[str]:
    """What is wrong with the model's selection for one section; empty when it
    may be used. Checked on the paragraphs exactly as they will be shown: the
    sentences are code's, so this checks the choices around them."""
    problems = []
    if not picks:
        return ["no claims chosen"]
    if len(picks) > section.max_claims:
        problems.append(f"{len(picks)} claims, limit {section.max_claims}")
    if len(picks) < lowest(section):
        problems.append(f"{len(picks)} claims; choose at least {lowest(section)}")
    seen = set()
    prev_join = ""                 # connector on the sentence before
    prev_years: Tuple[str, ...] = ()
    pct = 0                        # percentages so far in this paragraph
    first_in_para = True
    paragraphs = 1
    for p in picks:
        if not isinstance(p, dict):
            problems.append("an entry is not an object")
            continue
        cid = p.get("id")
        claim = section.get(cid) if isinstance(cid, str) else None
        if claim is None:
            problems.append(f"unknown claim id {cid!r}")
            continue
        if cid in seen:
            problems.append(f"claim {cid} used twice")
        seen.add(cid)
        v, join_ = p.get("v", 0), p.get("join", "")
        if not isinstance(p.get("new_paragraph", False), bool):
            problems.append(f"claim {cid}: new_paragraph must be true or false")
        if join_ not in CONNECTORS:
            problems.append(f"connector {join_!r} is not in the list")
            continue
        if not isinstance(v, int) or not 0 <= v < len(claim.variants):
            problems.append(f"claim {cid} has no wording v{v}")
            continue
        text = claim.variants[v]
        if p.get("new_paragraph") is True and not first_in_para:
            paragraphs += 1
            if paragraphs > section.paragraphs:
                problems.append(f"more than {section.paragraphs} paragraphs at {cid}")
            first_in_para, pct, prev_years = True, 0, ()
        years = _years(text)
        if first_in_para and not years:
            problems.append(f"claim {cid} v{v} has no year and cannot open a paragraph")
        if not first_in_para and not years and len(prev_years) != 1:
            problems.append(f"claim {cid} v{v} has no year and must follow a sentence about one year")
        if join_ and _has_opener(text):
            problems.append(f"claim {cid} v{v} already has an opening phrase; no connector")
        same_time = (not first_in_para and bool(prev_years)
                     and (years == prev_years if years else len(prev_years) == 1))
        if join_ in _SAME_TIME and not same_time:
            problems.append(f"connector {join_!r} on {cid} needs a sentence before it about the same years")
        if join_ in _KIND_CONNECTOR and claim.kind != _KIND_CONNECTOR[join_]:
            problems.append(f"connector {join_!r} does not fit claim {cid}")
        # "Also, ... Also, ..." reads as a list (Jay, 2026-12-06).
        if join_ and join_ == prev_join:
            problems.append(f"connector {join_!r} on {cid} repeats the one on the sentence before")
        prev_join = join_
        pct += text.count("%")
        if pct > MAX_PERCENTAGES:
            problems.append(f"more than {MAX_PERCENTAGES} percentages in a paragraph at {cid}; start a new paragraph")
        prev_years = years or prev_years
        first_in_para = False
    must = required(section)
    if must is not None and must.id not in seen:
        problems.append(f"the required claim {must.id} is missing")
    return problems


def _joined(connector: str, sentence: str) -> str:
    if not connector:
        return sentence
    first = sentence.split(" ", 1)[0].lower()
    lowerable = first in _LOWERABLE or any(first.startswith(w) for w in _LOWERABLE if w.endswith("-"))
    body = sentence[:1].lower() + sentence[1:] if lowerable else sentence
    return f"{connector} {body}"


def _opening(sentence: str) -> str:
    return " ".join(sentence.split()[:2])


def vary_openings(section: ClaimSection, picks: list) -> list:
    """Where two sentences in a row would open alike, use another wording of
    the same claim that names its year and opens differently. Done before
    check(), so the result is checked and render() shows it unchanged (Codex,
    2026-12-06). Wordings of one claim state the same facts."""
    out, previous = [], ""
    for p in picks:
        p = dict(p) if isinstance(p, dict) else p
        claim = section.get(p.get("id")) if isinstance(p, dict) and isinstance(p.get("id"), str) else None
        v = p.get("v", 0) if isinstance(p, dict) else None
        if claim is None or not isinstance(v, int) or not 0 <= v < len(claim.variants):
            out.append(p)
            previous = ""
            continue
        join_ = p.get("join", "") if isinstance(p.get("join", ""), str) else ""
        if p.get("new_paragraph") is True:
            previous = ""
        if previous and _opening(_joined(join_, claim.variants[v])) == previous:
            for k, alt in enumerate(claim.variants):
                if k != v and _YEAR.search(alt) and not (join_ and _has_opener(alt)) \
                        and _opening(_joined(join_, alt)) != previous:
                    p["v"] = k
                    break
        previous = _opening(_joined(join_, claim.variants[p["v"]]))
        out.append(p)
    return out


def render(section: ClaimSection, picks: list, split: bool = False) -> str:
    """The section text for a selection that passed check(), exactly as
    checked. split is kept for callers that pass it; selections are built to
    respect the paragraph and percentage limits, so nothing is moved."""
    paragraphs: List[List[str]] = [[]]
    for p in picks:
        claim = section.get(p["id"])
        if p.get("new_paragraph") and paragraphs[-1]:
            paragraphs.append([])
        paragraphs[-1].append(_joined(p.get("join", ""), claim.text(p.get("v", 0))))
    out = [" ".join(para) for para in paragraphs if para]
    if section.note:
        out.append(section.note)
    return "\n\n".join(out)


def default_picks(section: ClaimSection) -> list:
    """Code's own selection: the required claim, then the highest-priority
    claims in table order, each added only if the selection still passes
    check(), with a new paragraph where the percentage limit needs one."""
    must = required(section)
    ranked = sorted(section.claims, key=lambda c: -c.priority)
    order = {c.id: i for i, c in enumerate(section.claims)}
    chosen = ([must] if must else []) + [c for c in ranked if c is not must]
    chosen = chosen[:max(section.default, 1)] if section.default else chosen[:1]
    chosen.sort(key=lambda c: order[c.id])

    picks: list = []
    for c in chosen:
        added = False
        for v in range(len(c.variants)):
            for new_para in (False, True):
                if new_para and not picks:
                    continue
                trial = vary_openings(section, picks + [{"id": c.id, "v": v, "join": "", "new_paragraph": new_para}])
                # The minimum is checked on the whole selection, not while it grows
                # (Codex, 2026-12-07: it blocked every first claim).
                problems = [p for p in check(section, trial)
                            if "required claim" not in p and "choose at least" not in p]
                if not problems:
                    picks, added = trial, True
                    break
            if added:
                break
    if not picks and section.claims:
        picks = [{"id": (must or ranked[0]).id, "v": 0, "join": "", "new_paragraph": False}]
    return picks


def compose(sections: List[ClaimSection], ask: Optional[Callable[[str], str]], report: str, place: str,
            app: str = "", retries: int = 2) -> Dict[str, Composed]:
    """Text for every section: the model's selection where its reply is
    well formed, code's default selection otherwise."""
    out: Dict[str, Composed] = {}
    live = [s for s in sections if s.claims]
    for s in sections:
        if not s.claims:
            out[s.key] = Composed(s.note, "template")
    if ask is None or not live:
        for s in live:
            out[s.key] = Composed(render(s, default_picks(s)), "template")
        return out
    prompt = build_prompt(live, report, place)
    pending = {s.key: s for s in live}
    problems: Dict[str, List[str]] = {}
    attempt = 0
    while pending and attempt <= retries:
        attempt += 1
        try:
            ask_prompt = prompt if attempt == 1 else (
                prompt + "\n\nYour last reply had these problems; return only the listed sections, fixed:\n" +
                "\n".join(f"- {k}: {'; '.join(v)}" for k, v in problems.items() if k in pending) +
                f"\nKeys: {', '.join(repr(k) for k in pending)}")
            reply = parse_reply(ask(ask_prompt))
        except Exception as e:  # the model is down: code's selection stands in
            _log(app, attempt, f"claims:error:{type(e).__name__}", {})
            break
        for key in list(pending):
            picks = vary_openings(pending[key], reply.get(key, []))
            found = check(pending[key], picks)
            problems[key] = found
            _log(app, attempt, f"claims:{key}:{'pass' if not found else 'fail'}", found)
            if not found:
                out[key] = Composed(render(pending[key], picks), "ai", attempt)
                del pending[key]
    for key, s in pending.items():
        out[key] = Composed(render(s, default_picks(s)), "template", attempt, problems.get(key, []))
    return out


def sources(results: Dict[str, Composed]) -> Dict[str, str]:
    return {k: r.source for k, r in results.items()}


def _log(app: str, attempt: int, outcome: str, problems) -> None:
    """One line per check: outcome and problem count, never report text."""
    try:
        from justdata.shared.utils.query_context import current_job
        job = current_job()
    except Exception:
        job = None
    n = len(problems) if isinstance(problems, list) else 0
    print("[narrative-claims] " + json.dumps({"app": app, "job": job, "attempt": attempt, "outcome": outcome,
                                              "problems": n}, sort_keys=True), flush=True)
