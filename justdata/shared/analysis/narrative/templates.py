"""Fixed sentences built from facts (Jay, 2026-12-04).

Every section narrative is written here by code, not by the model. Each
builder states figures as the table shows them and says nothing about why.
Wording rules (NCRC style): AP style, no em dashes, no Oxford comma, at most
30 words a sentence, at most three percentages a paragraph (a builder that
could pass three returns its sentences for the caller to split).
"""

from typing import Iterable, List, Optional, Sequence

from justdata.shared.analysis.narrative.facts import SMALL_SAMPLE, NO_DATA, parse_number, round_half_up
from justdata.shared.analysis.narrative.glossary import hhi_band, HHI_MODERATE, HHI_HIGH


_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def ap(value) -> str:
    """A count in AP style: one through nine spelled out, 10 and up in
    figures with commas. A display string that is not a whole number is
    returned as given."""
    n = parse_number(value)
    if n is None or n != int(n) or (isinstance(value, str) and not value.replace(",", "").strip().lstrip("+-").isdigit()):
        return value if isinstance(value, str) else ("" if n is None else f"{n:,}")
    n = int(n)
    return _WORDS[abs(n)] if 0 <= abs(n) < 10 else f"{abs(n):,}"


def join(items: Sequence[str]) -> str:
    """A list with no Oxford comma: "a, b and c"."""
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def paragraph(sentences: Iterable[str]) -> str:
    return " ".join(s.strip() for s in sentences if s and s.strip())


def paragraphs(blocks: Iterable[str]) -> str:
    return "\n\n".join(b for b in blocks if b and b.strip())


def _ok(*displays) -> bool:
    return all(d and d != NO_DATA for d in displays)


def _abs(display: str) -> str:
    return display.lstrip("+-\u2212") if display else display


def small_sample(subject: str, unit: str = "loans") -> str:
    """The sentence a template uses instead of a claim on fewer than 30."""
    return f"There are too few {unit} (fewer than {SMALL_SAMPLE}) to describe a trend for {subject}."


def census_note(years: Iterable[int]) -> str:
    """The tract boundary note, only when the report's years include both
    2021 and 2022: a range that starts in 2022 or later, or ends in 2021 or
    earlier, cannot show the change."""
    ys = sorted(int(y) for y in years or [])
    if not ys or not (ys[0] <= 2021 and ys[-1] >= 2022):
        return ""
    return ("New census tract boundaries took effect in 2022. Tract figures for 2021 and earlier use the old "
            "boundaries, so they are not directly comparable with figures for 2022 and later.")


def total_change(subject: str, place: str, first_year, first: str, last_year, last: str,
                 change: str = "", direction: Optional[str] = None, n: Optional[int] = None,
                 unit: str = "loans") -> str:
    """Totals in the first and last year and the change between them."""
    if not _ok(first, last):
        return ""
    if n is not None and n < SMALL_SAMPLE:
        return small_sample(subject, unit)
    lead = f"{subject[0].upper()}{subject[1:]}"
    if first_year == last_year:
        return f"{lead} in {place} numbered {last} in {last_year}."
    s = f"{lead} in {place} went from {first} in {first_year} to {last} in {last_year}"
    v = parse_number(change)
    if v is not None and change != NO_DATA:
        if v > 0:
            s += f", an increase of {_abs(change)}"
        elif v < 0:
            s += f", a decrease of {_abs(change)}"
        else:
            s += ", no change"
    s += "."
    return s + _direction_tail(direction, "The total")


def _direction_tail(direction: Optional[str], what: str) -> str:
    if direction == "up":
        return f" {what} rose every year."
    if direction == "down":
        return f" {what} fell every year."
    if direction == "flat":
        return f" {what} did not change from year to year."
    return ""


def share_vs_population(year, share: str, base: str, holder: str, verb: str = "went to",
                        population: str = "", population_noun: str = "", compare: Optional[str] = None,
                        n: Optional[int] = None, subject: str = "") -> str:
    """"In 2024, 4.1% of loans went to Black borrowers, below the 9.0% Black
    share of the population." The comparison word comes from the facts."""
    if not _ok(share):
        return ""
    if n is not None and n < SMALL_SAMPLE:
        return small_sample(subject or holder)
    s = f"In {year}, {share} of {base} {verb} {holder}"
    if population and population != NO_DATA and compare and population_noun:
        word = {"above": "above", "below": "below", "same": "about the same as"}[compare]
        s += f", {word} the {population} {population_noun}"
    return s + "."


def share_trend(holder: str, base: str, first_year, first: str, last_year, last: str,
                direction: Optional[str] = None, n: Optional[int] = None, verb: str = "going to") -> str:
    """The share's first and last year values and whether it moved one way every year."""
    if not _ok(first, last) or first_year == last_year:
        return ""
    if n is not None and n < SMALL_SAMPLE:
        return small_sample(holder)
    a, b = parse_number(first), parse_number(last)
    if a is None or b is None:
        return ""
    lead = f"The share of {base} {verb} {holder}"
    if a == b:
        s = f"{lead} was {last} in both {first_year} and {last_year}."
    else:
        s = f"{lead} {'rose' if b > a else 'fell'} from {first} in {first_year} to {last} in {last_year}."
    return s + _direction_tail(direction, "It") if a != b and direction in ("up", "down") else s


def top_by(measure: str, name: str, value: str, year, noun: str = "loans", place: str = "",
           n: Optional[int] = None) -> str:
    """The first lender or bank on one measure. Count and amount rankings are
    separate sentences: the lender with the most loans is not assumed to lend
    the most dollars."""
    if not name or not _ok(value):
        return ""
    if n is not None and n < SMALL_SAMPLE:
        return small_sample(f"lender rankings in {year}", noun)
    where = f" in {place}" if place else ""
    if measure == "amount":
        return f"{name} lent the largest dollar amount{where} in {year}, {value}."
    if measure == "branches":
        return f"{name} had the most branches{where} in {year}, {value}."
    return f"{name} made the most {noun}{where} in {year}, {value}."


def ranked_list(names_values: Sequence[tuple], measure: str, year, noun: str = "loans") -> str:
    """The next lenders after the first, by the same measure."""
    items = [f"{n} ({v})" for n, v in names_values if n and _ok(v)]
    if not items:
        return ""
    what = "dollar amount" if measure == "amount" else f"number of {noun}"
    return f"Next by {what} in {year} {'was' if len(items) == 1 else 'were'} {join(items)}."


# The static text names the HHI bands as the Methods do.
_BAND_NAMES = {"unconcentrated": "low concentration", "moderately concentrated": "moderate concentration",
               "highly concentrated": "high concentration"}


def hhi(year, value: Optional[float], place: str, market: str, show_value: bool = True) -> str:
    """The HHI band for one year. BranchSight states the band, not the value."""
    if value is None:
        return ""
    band = _BAND_NAMES.get(hhi_band(value), hhi_band(value))
    if show_value:
        return (f"In {year}, the HHI for {market} in {place} was {_whole(value)}, "
                f"which falls in the {band} band.")
    return f"In {year}, {market} in {place} had {band}, by the HHI bands."


def _whole(value) -> str:
    return f"{round_half_up(value):,}"


def hhi_bands() -> str:
    return (f"Under those bands, an HHI under {HHI_MODERATE:,} is low concentration, {HHI_MODERATE:,} to "
            f"{HHI_HIGH:,} is moderate concentration and over {HHI_HIGH:,} is high concentration.")


def hhi_change(first_year, first: Optional[float], last_year, last: Optional[float],
               direction: Optional[str] = None, show_value: bool = True) -> str:
    """How the HHI moved from the first to the last year."""
    if first is None or last is None or first_year == last_year:
        return ""
    b1, b2 = _BAND_NAMES.get(hhi_band(first), hhi_band(first)), _BAND_NAMES.get(hhi_band(last), hhi_band(last))
    if show_value:
        verb = "rose" if last > first else "fell" if last < first else "was unchanged"
        s = (f"The HHI {verb} from {_whole(first)} in {first_year} to {_whole(last)} in {last_year}."
             if verb != "was unchanged" else f"The HHI was {_whole(last)} in both {first_year} and {last_year}.")
    else:
        verb = "higher" if last > first else "lower" if last < first else "the same"
        s = f"The HHI was {verb} in {last_year} than in {first_year}." if verb != "the same" else \
            f"The HHI was the same in {first_year} and {last_year}."
    if b1 != b2:
        s += f" The market moved from {b1} to {b2}."
    else:
        s += f" The market had {b2} in both years."
    return s + (_direction_tail(direction, "The HHI") if direction in ("up", "down") else "")


def county_vs_state(year, county: Optional[float], state: Optional[float], state_name: str) -> str:
    """County HHI beside the statewide figure, compared, never explained."""
    if county is None or state is None or not state_name:
        return ""
    word = "higher than" if county > state else "lower than" if county < state else "the same as"
    return (f"In {year}, the county HHI of {_whole(county)} was {word} the {state_name} statewide HHI "
            f"of {_whole(state)}.")


def branch_counts(year, place: str, total: str, lmi_only: str, mmct_only: str, both: str) -> str:
    """Branches in the final year, by tract type (the page's categories)."""
    if not _ok(total):
        return ""
    s = f"In {year}, {place} had {ap(total)} bank branches."
    parts = []
    if _ok(lmi_only):
        parts.append(f"{ap(lmi_only)} {'was' if lmi_only == '1' else 'were'} in LMI tracts that are not majority-minority")
    if _ok(mmct_only):
        parts.append(f"{ap(mmct_only)} {'was' if mmct_only == '1' else 'were'} in majority-minority tracts that are not LMI")
    if _ok(both):
        parts.append(f"{ap(both)} {'was' if both == '1' else 'were'} in tracts that are both")
    if parts:
        s += " Of those, " + join(parts) + "."
    return s


def bank_change(name: str, first_year, last_year, branches: str, net, acquired, transferred_out) -> str:
    """One bank's branch count and change. Acquired and transferred-out
    branches are stated as moves between institutions, never as openings or
    closings."""
    if not name or not _ok(branches):
        return ""
    s = f"{name} had {ap(branches)} {'branch' if branches == '1' else 'branches'} in {last_year}"
    netv = parse_number(net) if not isinstance(net, str) or net.strip() else None
    if isinstance(net, str) and net.strip().lower().startswith("new to"):
        s += f" and none in {first_year}."
    elif netv is not None:
        if netv > 0:
            s += f", {ap(int(netv))} more than in {first_year}."
        elif netv < 0:
            s += f", {ap(int(-netv))} fewer than in {first_year}."
        else:
            s += f", the same number as in {first_year}."
    else:
        s += "."
    acq, out = parse_number(acquired), parse_number(transferred_out)
    moves = []
    if acq:
        moves.append(f"{ap(int(acq))} of its {last_year} branches belonged to another institution in {first_year}")
    if out:
        moves.append(f"{ap(int(out))} of its {first_year} branches belonged to another institution in {last_year}")
    if moves:
        s += " " + " and ".join(m[0].upper() + m[1:] if i == 0 else m for i, m in enumerate(moves)) + "."
    return s
