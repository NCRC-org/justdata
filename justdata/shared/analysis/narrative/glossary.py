"""Approved terms for report narratives (Jay, 2026-12-04).

Nothing the model writes may rely on outside knowledge, so every acronym and
named program in a generated paragraph must be one defined here, and an
acronym spelled out in the text must be spelled out the way this list does
("PPP" is the Paycheck Protection Program, never "Pandemic Protection
Program"). Add a term here before a template or prompt uses it.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class Term:
    term: str
    definition: str
    expansion: str = ""                 # what the acronym stands for
    aliases: Tuple[str, ...] = field(default_factory=tuple)


# HHI bands, DOJ/FTC: under 1,500 low concentration, 1,500 to 2,500 moderate
# concentration, over 2,500 high concentration. hhi_band() keeps the older
# DOJ/FTC words as its return values (callers use them as keys); hhi_band_name()
# gives the words the report and the narrative use.
HHI_MODERATE = 1500
HHI_HIGH = 2500

TERMS: Dict[str, Term] = {t.term: t for t in (
    Term("HMDA", "Mortgage data lenders report under the Home Mortgage Disclosure Act.",
         "Home Mortgage Disclosure Act"),
    Term("CRA", "The Community Reinvestment Act; CRA small business data are the loans large banks report under it.",
         "Community Reinvestment Act"),
    Term("LMI", "Low- or moderate-income: income below 80% of the area median family income.",
         "low- or moderate-income", ("low-to-moderate income", "low- and moderate-income", "low to moderate income")),
    Term("LMI borrower", "A borrower whose income is below 80% of the area median family income."),
    Term("LMI tract", "A census tract whose median family income is below 80% of the area median family income."),
    Term("LMIB", "Loans to LMI borrowers.", "low- or moderate-income borrowers"),
    Term("LMICT", "LMI census tracts.", "low- or moderate-income census tracts"),
    Term("MMCT", "Majority-minority census tract: a tract whose population is 50% or more minority.",
         "majority-minority census tract", ("majority-minority census tracts",)),
    Term("HHI", "Herfindahl-Hirschman Index of market concentration, 0 to 10,000. Under the DOJ/FTC bands, "
                "under 1,500 is low concentration, 1,500 to 2,500 is moderate concentration and over 2,500 is "
                "high concentration. Use these names, not unconcentrated or highly concentrated.", "Herfindahl-Hirschman Index"),
    Term("DOJ", "U.S. Department of Justice.", "Department of Justice"),
    Term("FTC", "Federal Trade Commission.", "Federal Trade Commission"),
    Term("PPP", "The Paycheck Protection Program, federal small business loans made in 2020 and 2021.",
         "Paycheck Protection Program"),
    Term("SOD", "The FDIC Summary of Deposits, the annual branch and deposit survey.", "Summary of Deposits"),
    Term("FDIC", "Federal Deposit Insurance Corporation.", "Federal Deposit Insurance Corporation"),
    Term("FFIEC", "Federal Financial Institutions Examination Council, which publishes CRA data and tract "
                  "income levels.", "Federal Financial Institutions Examination Council"),
    Term("ACS", "The Census Bureau's American Community Survey.", "American Community Survey"),
    Term("AMFI", "Area median family income.", "area median family income"),
    Term("MSA", "Metropolitan Statistical Area.", "Metropolitan Statistical Area"),
    Term("MD", "Metropolitan Division.", "Metropolitan Division"),
    Term("CBSA", "Core Based Statistical Area.", "Core Based Statistical Area"),
    Term("LEI", "Legal Entity Identifier, the lender ID in HMDA.", "Legal Entity Identifier"),
    Term("RSSD", "The Federal Reserve's ID for a bank.", ""),
    Term("NCRC", "National Community Reinvestment Coalition.", "National Community Reinvestment Coalition"),
    Term("US", "United States (AP style, no periods).", "United States"),
    Term("Bank or Affiliate", "HMDA lender type: a bank or a bank's mortgage affiliate."),
    Term("Mortgage Company", "HMDA lender type: an independent mortgage company."),
    Term("Credit Union", "HMDA lender type: a credit union."),
)}

# Acronyms a paragraph may use. "K", "M" and "B" are dollar scales, not acronyms.
ACRONYMS = frozenset(t.term for t in TERMS.values() if re.fullmatch(r"[A-Z]{2,6}", t.term))

# Named programs and laws a paragraph may name.
PROGRAMS = frozenset({
    "Paycheck Protection Program", "Community Reinvestment Act", "Home Mortgage Disclosure Act",
    "Summary of Deposits", "American Community Survey", "Dodd-Frank Act",
})

_ACRONYM = re.compile(r"\b[A-Z][A-Z0-9]{1,7}s?\b")
_PROGRAM = re.compile(r"\b((?:[A-Z][\w-]+\s+){1,5}(?:Program|Act|Initiative|Fund|Facility|Survey))\b")
_SPELLED_OUT = re.compile(r"((?:[A-Za-z][\w-]*\s+){1,6}[A-Za-z][\w-]*)\s+\(([A-Z]{2,6})\)")
_ACRONYM_FIRST = re.compile(r"\b([A-Z]{2,6})\s+\(((?:[A-Za-z][\w-]*\s*){1,7})\)")


# Definitions that differ for one app, keyed by app name. LendSight classes an
# income at exactly 80% of the area median as LMI ("at or below 80%"); BizSight
# and BranchSight keep the shared "below 80%".
APP_DEFINITIONS: Dict[str, Dict[str, str]] = {
    "lendsight": {
        "LMI": "Low- or moderate-income: income at or below 80% of the area median family income.",
        "LMI borrower": "A borrower whose income is at or below 80% of the area median family income.",
        "LMI tract": "A census tract whose median family income is at or below 80% of the area median family income.",
    },
}


def definition(term: str, app: Optional[str] = None) -> str:
    override = APP_DEFINITIONS.get(app or "", {}).get(term)
    if override:
        return override
    t = TERMS.get(term)
    return t.definition if t else ""


def expansion(term: str) -> str:
    t = TERMS.get(term)
    return t.expansion if t else ""


def _strip(text: str, names: Iterable[str]) -> str:
    """The text with the given names (lenders, places) removed, so their
    capitals are not read as acronyms or programs."""
    for name in sorted({n for n in names if n}, key=len, reverse=True):
        text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    return text


def unknown_terms(text: str, allowed_names: Iterable[str] = ()) -> List[str]:
    """Acronyms and program names in text that are not in the glossary, and
    acronyms spelled out differently from the glossary. allowed_names are
    proper names from the fact list (lenders, places), checked elsewhere."""
    text = _strip(text or "", allowed_names)
    found: List[str] = []
    for m in _ACRONYM.finditer(text):
        word = m.group(0)
        base = word[:-1] if word.endswith("s") and word[:-1] in ACRONYMS else word
        if base not in ACRONYMS and not base.isdigit():
            found.append(word)
    for m in _PROGRAM.finditer(text):
        name = re.sub(r"^(?:The|the|A|An)\s+", "", m.group(1).strip())
        if not any(name.lower().endswith(p.lower()) for p in PROGRAMS):
            found.append(name)
    for m in _SPELLED_OUT.finditer(text):
        words, acro = m.group(1), m.group(2)
        exp = expansion(acro)
        if exp and not words.lower().rstrip().endswith(exp.lower()):
            found.append(f"{words.strip()} ({acro})")
    for m in _ACRONYM_FIRST.finditer(text):
        acro, words = m.group(1), m.group(2).strip()
        exp = expansion(acro)
        if exp and words.lower() != exp.lower():
            found.append(f"{acro} ({words})")
    seen, out = set(), []
    for f in found:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def hhi_band(value) -> str:
    """The DOJ/FTC band for an HHI value, in the words the report uses."""
    if value is None:
        return ""
    v = float(value)
    if v < HHI_MODERATE:
        return "unconcentrated"
    if v <= HHI_HIGH:
        return "moderately concentrated"
    return "highly concentrated"


# The words the report and the narrative use for each band.
HHI_BAND_NAMES = {"unconcentrated": "low concentration", "moderately concentrated": "moderate concentration",
                  "highly concentrated": "high concentration"}


def hhi_band_name(value) -> str:
    """The band for an HHI value as "low concentration", "moderate
    concentration" or "high concentration". Same boundaries as hhi_band."""
    band = hhi_band(value)
    return HHI_BAND_NAMES.get(band, band)


def glossary_lines(terms: Iterable[str], app: Optional[str] = None) -> str:
    """Definitions for a prompt, one per line (the app's own wording where it has one)."""
    return "\n".join(f"- {t}: {definition(t, app)}" for t in terms if t in TERMS)
