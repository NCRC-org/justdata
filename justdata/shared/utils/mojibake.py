"""Repair place names stored with the wrong text encoding.

shared.cbsa_to_county holds some names whose bytes were Mac Roman but were
read as Windows-1252: "Bayam—n" for Bayamón, "MayagŸez" for
Mayagüez, "A–asco" for Añasco, "Ca–on City" for Cañon City (QA
round 2, 2026-12-04). Every lowercase accented letter in Mac Roman sits in
bytes 0x87-0x9F, which Windows-1252 shows as punctuation (— – ’ ‡ Ÿ) that
never occurs in a place name. A name is repaired only when every non-ASCII
character in it is one of those; correct names such as "Doña Ana" are left
alone.

The source table belongs to the data team; this fixes what the pickers show.
Picker values that are sent back to the server (county_state strings) stay as
stored so they still match the table.
"""
from typing import Optional


def _is_mojibake_char(ch: str) -> bool:
    try:
        b = ch.encode('cp1252')
    except UnicodeEncodeError:
        return False
    return len(b) == 1 and 0x80 <= b[0] <= 0x9F


def repair_place_name(name: Optional[str]) -> Optional[str]:
    """The name with Mac Roman mojibake undone; any other name unchanged."""
    if not name or not isinstance(name, str):
        return name
    non_ascii = [ch for ch in name if ord(ch) > 127]
    if not non_ascii or not all(_is_mojibake_char(ch) for ch in non_ascii):
        return name
    try:
        return name.encode('cp1252').decode('mac_roman')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name
