#!/usr/bin/env python3
"""
Shared geographic data utilities for all applications.
Provides fallback data for states and counties when BigQuery is unavailable.
All 3,247 counties from shared.cbsa_to_county are included.
"""

import re
from typing import List, Dict


def get_us_states() -> List[Dict[str, str]]:
    """
    Get list of US states with codes.
    All 52 states/territories from BigQuery.
    
    Returns:
        List of dictionaries with 'code' and 'name' keys
    """
    return [
        {"code": "AL", "name": "Alabama"},
        {"code": "AK", "name": "Alaska"},
        {"code": "AZ", "name": "Arizona"},
        {"code": "AR", "name": "Arkansas"},
        {"code": "CA", "name": "California"},
        {"code": "CO", "name": "Colorado"},
        {"code": "CT", "name": "Connecticut"},
        {"code": "DE", "name": "Delaware"},
        {"code": "DC", "name": "District of Columbia"},
        {"code": "FL", "name": "Florida"},
        {"code": "GA", "name": "Georgia"},
        {"code": "HI", "name": "Hawaii"},
        {"code": "ID", "name": "Idaho"},
        {"code": "IL", "name": "Illinois"},
        {"code": "IN", "name": "Indiana"},
        {"code": "IA", "name": "Iowa"},
        {"code": "KS", "name": "Kansas"},
        {"code": "KY", "name": "Kentucky"},
        {"code": "LA", "name": "Louisiana"},
        {"code": "ME", "name": "Maine"},
        {"code": "MD", "name": "Maryland"},
        {"code": "MA", "name": "Massachusetts"},
        {"code": "MI", "name": "Michigan"},
        {"code": "MN", "name": "Minnesota"},
        {"code": "MS", "name": "Mississippi"},
        {"code": "MO", "name": "Missouri"},
        {"code": "MT", "name": "Montana"},
        {"code": "NE", "name": "Nebraska"},
        {"code": "NV", "name": "Nevada"},
        {"code": "NH", "name": "New Hampshire"},
        {"code": "NJ", "name": "New Jersey"},
        {"code": "NM", "name": "New Mexico"},
        {"code": "NY", "name": "New York"},
        {"code": "NC", "name": "North Carolina"},
        {"code": "ND", "name": "North Dakota"},
        {"code": "OH", "name": "Ohio"},
        {"code": "OK", "name": "Oklahoma"},
        {"code": "OR", "name": "Oregon"},
        {"code": "PA", "name": "Pennsylvania"},
        {"code": "PR", "name": "Puerto Rico"},
        {"code": "RI", "name": "Rhode Island"},
        {"code": "SC", "name": "South Carolina"},
        {"code": "SD", "name": "South Dakota"},
        {"code": "TN", "name": "Tennessee"},
        {"code": "TX", "name": "Texas"},
        {"code": "UT", "name": "Utah"},
        {"code": "VT", "name": "Vermont"},
        {"code": "VA", "name": "Virginia"},
        {"code": "WA", "name": "Washington"},
        {"code": "WV", "name": "West Virginia"},
        {"code": "WI", "name": "Wisconsin"},
        {"code": "WY", "name": "Wyoming"}
    ]


def state_abbr(name) -> str:
    """US postal abbreviation for a state name ("Mississippi" -> "MS", "District of
    Columbia" or "Washington, DC" -> "DC"). A value that is already an abbreviation is
    returned in capitals; anything unknown is returned unchanged."""
    text = str(name or "").strip()
    if not text:
        return ""
    key = re.sub(r"[.\s]+", " ", text).strip().lower()
    if key in ("washington dc", "washington, dc", "washington d c", "washington, d c", "d c"):
        return "DC"
    for s in get_us_states():
        if key == s["name"].lower() or key == s["code"].lower():
            return s["code"]
    return text


def place_with_state_abbr(place) -> str:
    """"Hinds County, Mississippi" -> "Hinds County, MS". Only a full state name after the
    last comma is changed; "Ocala, FL" and "Philadelphia-Camden-Wilmington, PA-NJ-DE-MD"
    stay as they are."""
    text = place_label(place)
    head, sep, tail = text.rpartition(",")
    if not sep:
        return text
    abbr = state_abbr(tail)
    return f"{head.strip()}, {abbr}" if abbr != tail.strip() else text


def is_dc(place) -> bool:
    """True for the District of Columbia in any stored or display form:
    "District of Columbia, District of Columbia", "District of Columbia",
    "Washington, DC", "Washington, D.C."."""
    text = re.sub(r"[.\s]+", " ", str(place or "")).strip().lower()
    head, sep, tail = text.rpartition(",")
    if sep:
        head, tail = head.strip(), tail.strip()
        return (state_abbr(tail) == "DC" and (state_abbr(head) == "DC" or head == "washington"))
    return text in ("district of columbia", "washington dc", "d c", "dc")


def place_label(place) -> str:
    """A stored place name as people should read it in titles, tables and on first mention.

    Undoes the Mac Roman mojibake in shared.cbsa_to_county ("Bayam—n" -> "Bayamón").
    The District of Columbia, stored as "District of Columbia, District of Columbia",
    reads "Washington, DC" (NCRC style: no periods; the state is kept because
    Washington alone would be read as the state or a Washington County). Display
    only: the stored county_state is the query key and must be sent back unchanged."""
    from justdata.shared.utils.mojibake import repair_place_name
    text = repair_place_name(str(place or "").strip()) or ""
    if text and is_dc(text):
        return "Washington, DC"
    return text


def place_in_text(place) -> str:
    """The name for a sentence after the first mention: "DC" for the District of
    Columbia, place_label for anywhere else (Jay, 2026-12-09)."""
    return "DC" if is_dc(place) else place_label(place)


def county_label(county, state=None) -> str:
    """County and state joined for display, with place_label's repairs:
    ("Cook County", "Illinois") -> "Cook County, Illinois";
    ("District of Columbia", "District of Columbia") -> "Washington, DC"."""
    county = str(county or "").strip()
    state = str(state or "").strip()
    return place_label(f"{county}, {state}" if county and state else county or state)


def get_fallback_counties() -> List[str]:
    """
    Minimal fallback list of counties for error cases only.
    Applications should use BigQuery directly via get_available_counties().
    
    Returns:
        List of county names in "County Name, State" format (minimal set)
    """
    # Minimal fallback - only for critical error cases
    # Applications should query BigQuery directly
    return [
        "Los Angeles County, California",
        "Cook County, Illinois",
        "Harris County, Texas",
        "Maricopa County, Arizona",
        "San Diego County, California",
        "Orange County, California",
        "Miami-Dade County, Florida",
        "Kings County, New York",
        "Dallas County, Texas",
        "King County, Washington"
    ]
