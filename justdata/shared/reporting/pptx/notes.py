"""Speaker notes, written by code only (Jay, 2026-12-10: no AI text anywhere
in the file, notes included).

Each data slide's notes are fixed blocks: "What this shows" (the app's own
claims for that section, rendered with code's default selection, the path
the reports take with no model), "The numbers" (every plotted value and any
left off the slide), "Definitions" (glossary.py; LMI with the dollar sentence
the stored report holds), "Caveats" and "Source". The same stored report
always gives the same notes.
"""

from typing import Dict, Iterable, List, Optional

from justdata.shared.analysis.narrative import claims as C
from justdata.shared.analysis.narrative.glossary import HHI_HIGH, HHI_MODERATE, definition
from justdata.shared.reporting.pptx.spec import Notes

WHAT = 'What this shows'
NUMBERS = 'The numbers'
DEFINITIONS = 'Definitions'
CAVEATS = 'Caveats'
SOURCE = 'Source'

TRACT_BOUNDARIES = ("Census tract boundaries changed with the 2020 census, and the data began using the new "
                    "tracts in 2022. Tract-based shares before 2022 and from 2022 on use different tract maps.")
CONNECTICUT = ("Connecticut replaced its eight counties with nine planning regions in 2022. Figures for a "
               "planning region or an old county cover only the years the data use that geography.")


def hhi_definition(firm: str = 'lender') -> str:
    """firm: 'lender' or 'bank', whoever holds the market's shares."""
    return (f"The Herfindahl-Hirschman Index (HHI) adds up the squared market shares of every {firm} in the "
            f"market. It runs from near 0 (many small {firm}s) to 10,000 (one {firm}).")


HHI_DEFINITION = hhi_definition()
HHI_BANDS = (f"Thresholds used here: below {HHI_MODERATE:,} is low concentration, {HHI_MODERATE:,} to "
             f"{HHI_HIGH:,} is moderate concentration and above {HHI_HIGH:,} is high concentration. "
             "These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.")
SMALL_CATEGORY = "A group with fewer than 30 loans keeps its bar. These notes draw no comparison from it."


def claims_text(sections: Iterable, key: str) -> str:
    """The section's text from its claims, by code's own selection, or ''."""
    for s in sections or []:
        if s.key == key:
            if not s.claims:
                return s.note or ''
            return C.render(s, C.default_picks(s))
    return ''


def claims_about(sections: Iterable, key: str, words: Iterable[str], note: bool = False) -> List[str]:
    """One section's text from only the claims whose id names one of words
    (a slide that shows part of a table gets only that part's sentences), by
    code's default selection. note keeps the section's fixed note."""
    from dataclasses import replace
    words = tuple(words)
    for s in sections or []:
        if s.key != key:
            continue
        keep = [c for c in s.claims if any(w in c.id.lower() for w in words)]
        if not keep:
            return []
        part = replace(s, claims=keep, must='', note=s.note if note else '', default=min(s.default, len(keep)))
        return paragraphs(C.render(part, C.default_picks(part)))
    return []


def paragraphs(text: str) -> List[str]:
    return [p.strip() for p in (text or '').split('\n\n') if p.strip()]


def glossary(*terms: str) -> List[str]:
    out = []
    for t in terms:
        d = definition(t)
        if d:
            out.append(f'{t}: {d}')
    return out


def lmi_lines(stored: Optional[Dict], borrower: bool = True, tract: bool = True,
              app: Optional[str] = None) -> List[str]:
    """The LMI definition: the stored dollar sentences when the report has
    them, else the glossary's (the app's own wording where it has one)."""
    stored = stored if isinstance(stored, dict) else {}
    out = []
    if borrower:
        out.append(stored.get('borrower') or f"LMI borrower: {definition('LMI borrower', app)}")
    if tract:
        out.append(stored.get('tract') or f"LMI tract: {definition('LMI tract', app)}")
    return [x for x in out if x]


def render(sections: Notes) -> str:
    """Notes text: each heading, its lines, a blank line between blocks."""
    parts: List[str] = []
    for head, lines in sections:
        lines = [ln for ln in lines if ln]
        if not lines:
            continue
        parts.append(head)
        parts.extend(lines)
        parts.append('')
    return '\n'.join(parts).strip()


def block(head: str, lines: Iterable[str]):
    return (head, [ln for ln in lines if ln])
