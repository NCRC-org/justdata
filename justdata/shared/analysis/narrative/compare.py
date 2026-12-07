"""Claims that compare, not just restate (Jay, 2026-12-06).

The first claims said what a table holds: a group's share beside its share of
the population, who made the most loans. A reader new to lending needs what
those figures mean when set against each other: how far a group is from where
lending would be if it matched the population, which lenders lend more or less
than the market to a group, how banks compare with mortgage companies, how
much of the market the largest lenders hold. Code computes every comparison
here from the table's own values and writes the sentence; the model only
chooses among them, as with the other claims.

No claim is made from fewer than 30 loans (Jay, 2026-12-02): a lender with
fewer than 30 loans is left out of every comparison, and a lender type is
compared only when two or more of its lenders hold 30 or more loans together.
"""

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

from justdata.shared.analysis.narrative.claims import (
    Claim, ap, join)
from justdata.shared.analysis.narrative.facts import SMALL_SAMPLE, FactSet, parse_number

# A ratio needs a population share this large to mean anything: 2 loans
# against a 0.4% population share is "five times" on almost no people.
MIN_POPULATION_SHARE = 2.0
# Loans a ratio rests on, observed and expected: the chi-square floor the
# report's small-sample rule uses (feedback, 2026-12-02).
MIN_EXPECTED = 5


def _pct(v: float) -> str:
    return f"{v:.1f}%"


# ---- share tables: how far lending is from the population ------------------------

def ratio_claims(fs: FactSet, prefix: str, groups: Dict[str, str], noun_of: Callable[[str], str],
                 tract: bool = False) -> List[Claim]:
    """For each group, the loans it received for every 10 it would have
    received if lending matched the population: "Black borrowers received
    about 7 loans for every 10 ...". Rounded to the nearest whole loan; a group
    at 10 (within 5% of its population share) gets no ratio claim, since the
    share claim already says "about the same as"."""
    last = fs.last_year
    out: List[Claim] = []
    for slug_, name in groups.items():
        key = f"{prefix}.{slug_}"
        share, pop = fs.get(f"{key}.{last}"), fs.get(f"{key}.population")
        if share is None or pop is None or share.small or not share.compare:
            continue
        s, p = parse_number(share.value), parse_number(pop.value)
        if s is None or p is None or p < MIN_POPULATION_SHARE:
            continue
        per10 = round(s / p * 10)
        if per10 == 10:
            continue
        # Enough loans behind the ratio (Codex, 2026-12-07): the group's
        # loans and the loans it would have had if lending matched, both at
        # least MIN_EXPECTED, from that year's total (an upper bound on the
        # race base, which counts only loans with race data).
        n = share.n or 0
        if n * s / 100 < MIN_EXPECTED or n * p / 100 < MIN_EXPECTED:
            continue
        noun = noun_of(name)
        if tract:
            v = (f"In {last}, {noun} held about {per10} loans for every 10 they would have held if lending "
                 f"matched where people live.",
                 f"For every 10 loans {noun} would have held if lending matched where people live, they held "
                 f"about {per10} in {last}.")
        else:
            v = (f"In {last}, {noun} received about {per10} loans for every 10 they would have received if "
                 f"lending matched the population.",
                 f"For every 10 loans {noun} would have received if lending matched the population, they "
                 f"received about {per10} in {last}.")
        out.append(Claim(f"{key}.ratio", v, priority=abs(s - p) * 0.8, lead=abs(per10 - 10) >= 3))
    return out


# ---- lender tables -------------------------------------------------------------

@dataclass
class Measure:
    """One column of a lender table that can be set against the market.
    column: the table's column ("Black (%)"); market: the market's share as a
    number and as shown; phrase: what the share is a share of, written to
    follow "share of its" ("loans with race or ethnicity data going to Black
    borrowers"); short: the same for a plural subject ("loans to Black
    borrowers"); exact: True when the column's base is the lender's total
    loans, so lenders' counts can be summed (income and tract columns), False
    when it is a subset the table does not show (race columns)."""
    key: str
    column: str
    market: float
    market_display: str
    phrase: str
    short: str
    exact: bool = True


@dataclass
class LenderRow:
    name: str
    kind: str
    total: int
    shares: Dict[str, float]


def lender_rows(rows: Sequence[dict], measures: Sequence[Measure], name_col: str = 'Lender Name',
                type_col: str = 'Lender Type', total_col: str = 'Total Loans') -> List[LenderRow]:
    out = []
    for r in rows:
        total = parse_number(r.get(total_col))
        name = str(r.get(name_col) or '').strip()
        if total is None or not name or name.lower() in ('nan', 'none'):
            continue
        shares = {}
        for m in measures:
            v = parse_number(r.get(m.column))
            if v is not None:
                shares[m.key] = float(v)
        out.append(LenderRow(name, str(r.get(type_col) or '').strip(), int(total), shares))
    return out


def _among(have: Sequence[LenderRow], lenders: Sequence[LenderRow], among: str) -> str:
    """The set a claim covers, in words: the table's lenders when every one
    is in it, else the ones it is about (Codex, 2026-12-07: "Among the four
    lenders" while leaving out a 12-loan lender with the largest share)."""
    if len(have) == len(lenders):
        return among
    return f"the {ap(len(have))} of {among} with {SMALL_SAMPLE} or more loans"


def lender_market_claims(lenders: Sequence[LenderRow], measures: Sequence[Measure], among: str,
                         year: int) -> List[Claim]:
    """For each measure: the lender with the largest and the smallest share
    beside the market's share, and how many lenders were below the market.
    among names the set ("the 20 lenders in the table"). Lenders with fewer
    than 30 loans are left out; a tie at either end drops that claim."""
    usable = [l for l in lenders if l.total >= SMALL_SAMPLE]
    out: List[Claim] = []
    for m in measures:
        have = [l for l in usable if m.key in l.shares]
        if len(have) < 3:
            continue
        who = _among(have, [l for l in lenders if m.key in l.shares], among)
        hi = max(l.shares[m.key] for l in have)
        lo = min(l.shares[m.key] for l in have)
        top = [l for l in have if l.shares[m.key] == hi]
        bottom = [l for l in have if l.shares[m.key] == lo]
        if len(top) == 1 and len(bottom) == 1 and hi != lo:
            t, b = top[0], bottom[0]
            out.append(Claim(f"lender.{m.key}.range", (
                f"Among {who}, {t.name} had the largest share of its {m.phrase}, {_pct(hi)}, and {b.name} "
                f"the smallest, {_pct(lo)}. For all lenders in {year}, the share was {m.market_display}.",
                f"Among {who}, the share of {m.phrase} ran from {_pct(lo)} at {b.name} to {_pct(hi)} at "
                f"{t.name}, against {m.market_display} for all lenders in {year}.",
            ), priority=9 + (2 if m.key in ('black', 'hispanic', 'lmict', 'mmct') else 0), kind='lender'))
        # Equal to the market within 0.05 point counts as neither above nor below.
        below = [l for l in have if l.shares[m.key] < m.market - 0.05]
        above = [l for l in have if l.shares[m.key] > m.market + 0.05]
        n = len(have)
        if below and above:
            out.append(Claim(f"lender.{m.key}.below", (
                f"Of {who}, {ap(len(below))} made a smaller share of their {m.short} than all lenders did "
                f"in {year} ({m.market_display}), and {ap(len(above))} made a larger share.",
                f"In {year}, {ap(len(below))} of {who} fell below the {m.market_display} share of "
                f"{m.short} for all lenders, and {ap(len(above))} were above it.",
            ), priority=7, kind='lender'))
        elif len(below) == n or len(above) == n:
            word = 'smaller' if below else 'larger'
            out.append(Claim(f"lender.{m.key}.below", (
                f"Every one of {who} made a {word} share of their {m.short} than all lenders did in {year} "
                f"({m.market_display}).",
            ), priority=8, kind='lender'))
    return out


TYPE_PLURAL = {
    'Bank or Affiliate': 'banks and their affiliates',
    'Mortgage Company': 'mortgage companies',
    'Credit Union': 'credit unions',
}


def lender_type_share_claims(lenders: Sequence[LenderRow], measures: Sequence[Measure], among: str,
                             year: int) -> List[Claim]:
    """Each lender type's combined share for a measure, from the lenders'
    counts (share times total loans, summed), when the measure's base is the
    lender's total loans. Every lender of a type counts toward its sum; a
    type needs two or more lenders and 30 or more loans in all, and the claim
    needs two such types."""
    usable = [l for l in lenders if l.kind in TYPE_PLURAL]
    out: List[Claim] = []
    for m in measures:
        if not m.exact:
            continue
        # Every lender of a named type must have the column, or the sum is not
        # "banks among the 20" (Codex, 2026-12-07).
        if any(m.key not in l.shares for l in usable):
            continue
        by_type: Dict[str, List[LenderRow]] = {}
        for l in usable:
            if m.key in l.shares:
                by_type.setdefault(l.kind, []).append(l)
        shares = {}
        for kind, ls in by_type.items():
            total = sum(l.total for l in ls)
            if len(ls) < 2 or total < SMALL_SAMPLE:
                continue
            count = sum(round(l.shares[m.key] * l.total / 100) for l in ls)
            shares[kind] = (count / total * 100, len(ls))
        if len(shares) < 2:
            continue
        ranked = sorted(shares.items(), key=lambda kv: -kv[1][0])
        if round(ranked[0][1][0], 1) == round(ranked[-1][1][0], 1):
            continue
        lead_kind, (lead_v, _) = ranked[0]
        others = join([f"{_pct(v)} for {TYPE_PLURAL[k]}" for k, (v, _) in ranked[1:]])
        where = m.short.split(' ', 1)[1]          # "to low- and moderate-income borrowers"
        out.append(Claim(f"lender.{m.key}.by_type", (
            f"Among {among}, {TYPE_PLURAL[lead_kind]} made {_pct(lead_v)} of their loans {where} in {year}, "
            f"against {others}.",
            f"In {year}, {_pct(lead_v)} of the loans {TYPE_PLURAL[lead_kind]} made were {where}, against "
            f"{others}, among {among}.",
        ), priority=8, kind='lender'))
    return out


def top_share_claim(lenders: Sequence[LenderRow], market_total: Optional[float], year: int,
                    k: int = 5) -> List[Claim]:
    """How much of the market the k largest lenders hold together."""
    if not market_total or len(lenders) < k + 1:
        return []
    ranked = sorted(lenders, key=lambda l: -l.total)
    if ranked[k - 1].total == ranked[k].total:
        return []                  # a tie at the cut: which five is ambiguous
    made = sum(l.total for l in ranked[:k])
    share = made / float(market_total) * 100
    return [Claim('lender.top_share', (
        f"The {ap(k)} lenders with the most loans made {made:,} of the {int(market_total):,} loans in {year}, "
        f"or {_pct(share)}.",
        f"Together, the {ap(k)} largest lenders made {_pct(share)} of all loans in {year} ({made:,} of "
        f"{int(market_total):,}).",
    ), priority=10, lead=True, kind='lender')]
