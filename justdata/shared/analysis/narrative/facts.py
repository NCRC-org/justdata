"""Facts a report narrative may state (Jay, 2026-12-04).

A fact is one figure the page shows: its display string is the cell as the
reader sees it, so a narrative that quotes it matches the table. Facts are
built from the same rows the page and the PDF draw (the report's computed
tables), never from separate queries or category counts the page does not
show.

Small samples (Jay's standing rule): no trend, rank or share claim rests on
fewer than 30 loans. A fact with n under SMALL_SAMPLE is kept, flagged small,
left out of the model's fact list, and the templates say there are too few
loans instead of describing it.
"""

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SMALL_SAMPLE = 30
MIN_EXPECTED = 5   # expected count below which a share gets no above/below claim
NO_DATA = "\u2014"

_STOP = {"the", "and", "of", "to", "in", "loans", "loan", "share", "percent", "income",
         "census", "tracts", "tract", "borrowers", "with", "from", "for", "by", "or", "a", "an"}


@dataclass
class Fact:
    """One figure the report shows.

    unit: count, pct (a share in percent), pp (percentage-point change),
    pct_change (percent change), dollars, hhi, name or text.
    direction (series facts): up (rose every year), down (fell every year),
    flat (no change), mixed.
    compare: above, below or same, for a share set beside a population share.
    rank and measure: a lender's or bank's position, for example rank 1 on
    measure "count" or "amount".
    """
    id: str
    label: str
    value: Any
    display: str
    unit: str
    years: Tuple[int, ...] = ()
    n: Optional[int] = None
    direction: Optional[str] = None
    rank: Optional[int] = None
    measure: Optional[str] = None
    entity: Optional[str] = None
    compare: Optional[str] = None
    keywords: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def small(self) -> bool:
        return self.n is not None and self.n < SMALL_SAMPLE

    def line(self) -> str:
        """The fact as one prompt line."""
        parts = [f"{self.label}: {self.display}"]
        if self.years:
            parts.append("year " + "-".join(str(y) for y in self.years) if len(self.years) <= 2
                         else "years " + ", ".join(str(y) for y in self.years))
        if self.direction == "up":
            parts.append("rose every year")
        elif self.direction == "down":
            parts.append("fell every year")
        elif self.direction == "flat":
            parts.append("unchanged")
        elif self.direction == "mixed":
            parts.append("did not move in one direction every year")
        if self.compare:
            parts.append({"above": "above the population share", "below": "below the population share",
                          "same": "about equal to the population share"}[self.compare])
        if self.rank is not None:
            parts.append(f"rank {self.rank} by {self.measure or 'count'}")
        return f"- [{self.id}] " + "; ".join(parts)


class FactSet:
    """The facts for one report, with the report's years, place and the
    proper names (lenders, banks, places) a narrative may use."""

    def __init__(self, app: str, place: str, years: Iterable[int], flags: Iterable[str] = ()):
        self.app = app
        self.place = place or ""
        self.years = sorted({int(y) for y in years or []})
        self.flags = set(flags or ())
        self.facts: List[Fact] = []
        self.names: set = set()
        # Fixed reference numbers the glossary uses (LMI under 80%, MMCT 50%
        # or more minority, the HHI bands and scale).
        self.reference = {"pct": [50.0, 80.0], "count": [1500, 2500, 10000, 30], "dollars": []}

    # ---- building ---------------------------------------------------------

    def add(self, fact: Fact) -> Fact:
        if not fact.keywords:
            fact.keywords = keywords(fact.label)
        self.facts.append(fact)
        if fact.entity:
            self.names.add(fact.entity)
        return fact

    def add_name(self, name: str) -> None:
        if name:
            self.names.add(str(name))

    # ---- reading ----------------------------------------------------------

    def get(self, fact_id: str) -> Optional[Fact]:
        return next((f for f in self.facts if f.id == fact_id), None)

    def usable(self) -> List[Fact]:
        """Facts the model may state: no small samples, no empty values."""
        return [f for f in self.facts if not f.small and f.display and f.display != NO_DATA]

    @property
    def first_year(self) -> Optional[int]:
        return self.years[0] if self.years else None

    @property
    def last_year(self) -> Optional[int]:
        return self.years[-1] if self.years else None

    def subset(self, keep) -> "FactSet":
        """A FactSet with the facts keep(fact) accepts, the same years, place
        and flags, and the names those facts carry. The overview prompt and
        its validation use one subset, so the model is checked against
        exactly the list it was given."""
        out = FactSet(self.app, self.place, self.years, self.flags)
        out.reference = self.reference
        for f in self.facts:
            if keep(f):
                out.add(f)
        return out

    def prompt_lines(self) -> str:
        return "\n".join(f.line() for f in self.usable())

    def __len__(self) -> int:
        return len(self.facts)


# ---- parsing and formatting ------------------------------------------------

_SCALE = {"K": 1e3, "M": 1e6, "B": 1e9}


def parse_number(value: Any) -> Optional[float]:
    """A displayed figure as a number: "1,234", "12.3%", "+1.2pp", "-38.5%",
    "$1.2M", "$25K". No data ("\u2014", "", None, text) is None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return None if (isinstance(value, float) and (math.isnan(value) or math.isinf(value))) else float(value)
    s = str(value).strip().replace(",", "").replace("\u2212", "-")
    m = re.fullmatch(r"([+-]?)\$?([+-]?)(\d+(?:\.\d+)?)\s*([KMB])?\s*(?:%|pp|percentage points?)?\*?", s)
    if not m:
        return None
    sign = -1.0 if "-" in (m.group(1) + m.group(2)) else 1.0
    return sign * float(m.group(3)) * _SCALE.get(m.group(4) or "", 1.0)


def round_half_up(value: float) -> int:
    """Whole-number rounding as the page does it (Math.round): 420.5 is 421."""
    return int(math.floor(float(value) + 0.5))


def fmt_int(value: Any) -> str:
    n = parse_number(value)
    return NO_DATA if n is None else f"{round_half_up(n):,}"


def fmt_pct(value: Any, places: int = 1) -> str:
    n = parse_number(value)
    return NO_DATA if n is None else f"{n:.{places}f}%"


def fmt_pp(value: Any) -> str:
    n = parse_number(value)
    return NO_DATA if n is None else f"{abs(n):.1f} percentage points"


def series_direction(values: Sequence[Optional[float]]) -> Optional[str]:
    """up when every year is higher than the last, down when every year is
    lower, flat when all are equal, mixed otherwise. None with fewer than two
    values or any gap."""
    vals = list(values)
    if len(vals) < 2 or any(v is None for v in vals):
        return None
    steps = [b - a for a, b in zip(vals, vals[1:])]
    if all(s > 0 for s in steps):
        return "up"
    if all(s < 0 for s in steps):
        return "down"
    if all(s == 0 for s in steps):
        return "flat"
    return "mixed"


def compare_to_population(share: Optional[float], population: Optional[float], tolerance: float = 0.05) -> Optional[str]:
    """above, below or same for a lending share set beside a population
    share. Both are shown to one decimal, so "same" means the same figure."""
    if share is None or population is None:
        return None
    if abs(share - population) <= tolerance:
        return "same"
    return "above" if share > population else "below"


def keywords(label: str) -> Tuple[str, ...]:
    words = re.findall(r"[a-z]+", (label or "").lower())
    out = [w for w in words if len(w) > 2 and w not in _STOP]
    # The same group under its short and long names
    if "low" in words and "moderate" in words:
        out.append("lmi")
    if "lmi" in words:
        out += ["low", "moderate"]
    if "majority" in words and "minority" in words:
        out.append("mmct")
    if "mmct" in words:
        out += ["majority", "minority"]
    return tuple(dict.fromkeys(out))


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


# ---- builders for the share tables (LendSight Sections 1 and 2) ------------

def share_table_facts(fs: FactSet, prefix: str, rows: List[Dict[str, Any]], years: Iterable[int],
                      subject: str = "loans", label_col: str = "Metric",
                      total_label: str = "Total Loans") -> None:
    """Facts from a year-by-year share table whose cells are display
    strings: a total row (counts) and share rows (percent), with an optional
    "Population Share (%)" column and a change column.

    Each share row gives a share per year (n = that year's total), the
    population share, and a change fact whose direction says whether the
    share rose or fell every year; its n is the smaller of the group's
    approximate loan counts in the first and last year, so a trend resting on
    a handful of loans is flagged small.
    """
    years = sorted(int(y) for y in years)
    if not rows or not years:
        return
    first, last = years[0], years[-1]
    change_col = next((k for k in rows[0] if str(k).startswith("Change")), None)
    total_row = next((r for r in rows if str(r.get(label_col, "")).strip() == total_label), None)
    totals: Dict[int, Optional[float]] = {}
    if total_row:
        for y in years:
            totals[y] = parse_number(total_row.get(str(y), total_row.get(y)))
            if totals[y] is not None:
                fs.add(Fact(f"{prefix}.total.{y}", f"Total {subject}, {y}", int(totals[y]),
                            str(total_row.get(str(y), total_row.get(y))), "count", (y,)))
        series = [totals.get(y) for y in years]
        if change_col and len(years) > 1:
            cv = parse_number(total_row.get(change_col))
            if cv is not None:
                fs.add(Fact(f"{prefix}.total.change", f"Change in total {subject}, {first} to {last}", cv,
                            str(total_row.get(change_col)), "pct_change", (first, last),
                            n=int(min(v for v in (totals.get(first), totals.get(last)) if v is not None))
                            if totals.get(first) is not None and totals.get(last) is not None else None,
                            direction=series_direction(series)))
    for row in rows:
        label = str(row.get(label_col, "")).strip()
        if not label or row is total_row:
            continue
        clean = label.rstrip("*").strip()
        key = f"{prefix}.{slug(clean)}"
        shares = {}
        for y in years:
            cell = row.get(str(y), row.get(y))
            v = parse_number(cell)
            shares[y] = v
            if v is None:
                continue
            n = int(totals[y]) if totals.get(y) is not None else None
            fs.add(Fact(f"{key}.{y}", f"{clean}, share of {subject}, {y}", v, fmt_pct(v), "pct", (y,), n=n))
        pop = parse_number(row.get("Population Share (%)"))
        if pop is not None:
            fs.add(Fact(f"{key}.population", f"{clean}, population share", pop, fmt_pct(pop), "pct",
                        compare=None))
            last_fact = fs.get(f"{key}.{last}")
            # No above or below when the group's expected count (loans times its
            # population share) is under five: Jay's small-sample rule
            # (2026-12-02). Lowndes County, AL: 66 loans, Hispanic 3.3% (2 loans).
            expected = (last_fact.n or 0) * pop / 100 if last_fact is not None else 0
            if last_fact is not None and expected >= MIN_EXPECTED:
                last_fact.compare = compare_to_population(shares.get(last), pop)
        if change_col and len(years) > 1:
            cv = parse_number(row.get(change_col))
            if cv is not None:
                counts = [shares.get(y) * totals[y] / 100 for y in (first, last)
                          if shares.get(y) is not None and totals.get(y)]
                fs.add(Fact(f"{key}.change", f"{clean}, change in share, {first} to {last}", cv, fmt_pp(cv),
                            "pp", (first, last), n=int(min(counts)) if len(counts) == 2 else 0,
                            direction=series_direction([shares.get(y) for y in years])))


# ---- builders shared by the three apps --------------------------------------

def hhi_facts(fs: FactSet, prefix: str, by_year: Dict[int, Optional[float]], market: str,
              show_value: bool = True) -> None:
    """HHI per year (shown as a whole number, as the page shows it), the band
    for the last year with a value, and the direction across years.
    show_value False (BranchSight) keeps the bands and leaves the values out,
    so a narrative cannot state an HHI figure."""
    from justdata.shared.analysis.narrative.glossary import hhi_band, hhi_band_name
    years = sorted(y for y, v in by_year.items() if v is not None)
    if not years:
        return
    if show_value:
        for y in years:
            v = round_half_up(by_year[y])
            fs.add(Fact(f"{prefix}.{y}", f"HHI for {market}, {y}", v, f"{v:,}", "hhi", (y,)))
    last = years[-1]
    fs.add(Fact(f"{prefix}.band.{last}", f"Concentration band (DOJ/FTC) for {market}, {last}",
                hhi_band(by_year[last]), hhi_band_name(by_year[last]), "text", (last,)))
    if len(years) > 1:
        first = years[0]
        fs.add(Fact(f"{prefix}.band.{first}", f"Concentration band (DOJ/FTC) for {market}, {first}",
                    hhi_band(by_year[first]), hhi_band_name(by_year[first]), "text", (first,)))
        # Every year in the span, gaps included: a table with only the first and
        # last years cannot support "every year" (live-model check, 2026-12-04).
        d = series_direction([by_year.get(y) for y in range(first, last + 1)])
        if d is None:
            a, b = by_year[first], by_year[last]
            text = (f"higher in {last} than in {first}" if b > a else f"lower in {last} than in {first}"
                    if b < a else f"the same in {first} and {last}")
        else:
            text = {"up": "rose every year", "down": "fell every year", "flat": "unchanged",
                    "mixed": "rose in some years and fell in others"}[d]
        fs.add(Fact(f"{prefix}.direction", f"HHI for {market}, {first} to {last}",
                    d, text, "text", (first, last), direction=d))


def rank_facts(fs: FactSet, prefix: str, ranked: List[Tuple[str, Any, str]], measure: str, year: int,
               label: str, n: Optional[int] = None, top: int = 5,
               counts: Optional[List[Optional[int]]] = None) -> None:
    """Ranked entities (lenders or banks): (name, value, display) in rank
    order. Each fact carries its rank and measure, so "largest" is checked
    against the right ranking (count of loans and dollar amount are separate).

    counts is optional: one loan count per ranked entity, in the same order.
    When given, each fact carries its own entity's count as n, so the
    small-sample rule tests that entity and not the area's total. Without it,
    every fact carries n, as before."""
    for i, (name, value, display) in enumerate(ranked[:top], 1):
        if not name:
            continue
        own_n = n if counts is None else (counts[i - 1] if i - 1 < len(counts) else None)
        fs.add(Fact(f"{prefix}.{measure}.{i}", f"{label} ({name}), {year}", value, display,
                    "dollars" if measure == "amount" else "count", (year,), n=own_n,
                    rank=i, measure=measure, entity=str(name)))
