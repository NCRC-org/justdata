"""Formatting helpers shared across mortgage report sections.

Includes Excel-safe sheet name handling, lender-name abbreviation /
capitalization, lender-type normalization, and the data cleanup pass
that's run once at the start of build_mortgage_report.
"""
import re

import pandas as pd

from justdata.shared.utils.name_utils import strip_trailing_punctuation


def sanitize_sheet_name(name: str, max_length: int = 31) -> str:
    """
    Sanitize Excel sheet name by removing invalid characters.

    Excel sheet names cannot contain: : \\ / ? * [ ]
    Also truncate to max_length (Excel limit is 31 characters).

    Args:
        name: Original sheet name
        max_length: Maximum length (default 31, Excel's limit)

    Returns:
        Sanitized sheet name
    """
    if not name:
        return 'Sheet'

    # Replace invalid characters with dash
    invalid_chars = [':', '\\', '/', '?', '*', '[', ']']
    sanitized = name
    for char in invalid_chars:
        sanitized = sanitized.replace(char, '-')

    # Truncate to max length
    if len(sanitized) > max_length:
        sanitized = sanitized[:max_length]

    return sanitized


def abbreviate_long_lender_name(name: str, max_length: int = 30) -> str:
    """
    Shorten lender names that exceed max_length characters with standard
    word abbreviations (COMPANY -> CO, MORTGAGE -> MTG). Never drops or cuts
    words: dropping the middle of a name changes its meaning (QA 2026-12-04,
    "MANUFACTURERS AND TRADERS TRUST CO" came out as "MANUFACTURERS CO"), so a
    name can stay longer than max_length. Only for tight layouts such as chart
    labels; report tables show the full name and let it wrap.

    Args:
        name: Lender name to abbreviate
        max_length: Maximum allowed length (default 30)

    Returns:
        Name with word abbreviations if it was too long, otherwise the name
    """
    if not name or pd.isna(name):
        return name

    name = str(name).strip()

    # If already short enough, return as-is
    if len(name) <= max_length:
        return name

    # Common word abbreviations (case-insensitive)
    # Format: (full_word, abbreviation)
    abbreviations = [
        ('MORTGAGE', 'MTG'),
        ('GROUP', 'GRP'),
        ('CORPORATION', 'CORP'),
        ('COMPANY', 'CO'),
        ('INCORPORATED', 'INC'),
        ('ASSOCIATES', 'ASSOC'),
        ('ASSOCIATION', 'ASSOC'),
        ('FINANCIAL', 'FINL'),
        ('SERVICES', 'SVCS'),
        ('SERVICE', 'SVC'),
        ('BANKING', 'BKG'),
        ('CREDIT', 'CR'),
        ('FEDERAL', 'FED'),
        ('NATIONAL', 'NATL'),
        ('INTERNATIONAL', 'INTL'),
        ('AMERICA', 'AMER'),
        ('AMERICAN', 'AMER'),
        ('MANAGEMENT', 'MGMT'),
        ('INVESTMENT', 'INV'),
        ('INVESTMENTS', 'INV'),
        ('HOLDINGS', 'HLDGS'),
        ('HOLDING', 'HLDG'),
        ('ENTERPRISES', 'ENT'),
        ('ENTERPRISE', 'ENT'),
    ]

    # Apply abbreviations (case-insensitive)
    abbreviated = name
    for full_word, abbrev in abbreviations:
        # Use word boundaries to avoid partial matches
        pattern = re.compile(r'\b' + re.escape(full_word) + r'\b', re.IGNORECASE)
        abbreviated = pattern.sub(abbrev, abbreviated)

    return abbreviated


def correct_lender_name_capitalization(name: str) -> str:
    """
    Correct capitalization for common lender names to match their official branding.

    This function preserves the exact capitalization from the database but can apply
    corrections for well-known lenders whose names may be incorrectly capitalized in the source data.
    """
    if not name or pd.isna(name):
        return name

    name = str(name).strip()

    # Dictionary of common lender name corrections
    # Key is case-insensitive, value is the correct capitalization
    lender_corrections = {
        'jpmorgan chase': 'JPMorgan Chase',
        'jp morgan chase': 'JPMorgan Chase',
        'j.p. morgan chase': 'JPMorgan Chase',
        'j.p.morgan chase': 'JPMorgan Chase',
        'bank of america': 'Bank of America',
        'wells fargo': 'Wells Fargo',
        'citibank': 'Citibank',
        'us bank': 'U.S. Bank',
        'usbank': 'U.S. Bank',
        'pnc bank': 'PNC Bank',
        'truist': 'Truist',
        'capital one': 'Capital One',
        'first national bank': 'First National Bank',
        'huntington bank': 'Huntington Bank',
        'keybank': 'KeyBank',
        'regions bank': 'Regions Bank',
        'td bank': 'TD Bank',
        'suntrust': 'SunTrust',
        'bb&t': 'BB&T',
        'bbt': 'BB&T',
    }

    # Check for exact match (case-insensitive)
    name_lower = name.lower()
    if name_lower in lender_corrections:
        return lender_corrections[name_lower]

    # Check for partial matches (e.g., "JPMorgan Chase Bank" should match "JPMorgan Chase")
    for incorrect, correct in lender_corrections.items():
        if name_lower.startswith(incorrect) or incorrect in name_lower:
            # Replace the incorrect portion with the correct capitalization
            # Use case-insensitive replacement
            pattern = re.compile(re.escape(incorrect), re.IGNORECASE)
            corrected = pattern.sub(correct, name)
            # If the replacement changed something, return it
            if corrected != name:
                return corrected

    # If no correction found, return original name (preserving database capitalization)
    return name


def clean_mortgage_data(df: pd.DataFrame) -> pd.DataFrame:
    """
    Clean and prepare mortgage data for analysis.

    Similar to branch data cleaning but for mortgage-specific fields.
    """
    # Make a copy to avoid modifying original
    df = df.copy()

    # Ensure numeric columns are properly typed
    numeric_columns = ['total_originations', 'lmib_originations', 'lmict_originations',
                      'mmct_originations', 'total_loan_amount', 'avg_loan_amount', 'avg_income']
    for col in numeric_columns:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)

    # Ensure year is integer
    if 'year' in df.columns:
        df['year'] = pd.to_numeric(df['year'], errors='coerce').astype('Int64')

    # Fill missing lender names and show them in proper case (HMDA names arrive
    # in capitals, 2026-12-06). Names are not shortened: tables wrap them.
    if 'lender_name' in df.columns:
        df['lender_name'] = df['lender_name'].fillna('Unknown Lender')
        from justdata.shared.utils.lender_names import proper_case
        df['lender_name'] = df['lender_name'].apply(lambda x: proper_case(str(x), force=True) if x else x)
        # Strip trailing commas/periods from FFIEC source data
        df['lender_name'] = df['lender_name'].apply(strip_trailing_punctuation)

    return df


def lender_key(df: pd.DataFrame) -> str:
    """The column lenders are aggregated on: the LEI, never the name
    (Workflow ticket, lender identity). Frames without an LEI column, such
    as old cached rows, fall back to the name."""
    return 'lei' if 'lei' in df.columns else 'lender_name'


def apply_lender_names(df: pd.DataFrame, headquarters=None) -> pd.DataFrame:
    """Give every row its lender's display name, keyed by LEI: the name from
    the latest year, with the headquarters (or the LEI) added where two LEIs
    in the report share a name."""
    if 'lei' not in df.columns or 'lender_name' not in df.columns or df.empty:
        return df
    from justdata.shared.reporting.lender_identity import display_names
    if headquarters is None:
        from justdata.apps.lendsight.data_utils import lender_headquarters as headquarters
    df = df.copy()
    df['lei'] = df['lei'].astype(str)
    names = display_names(df, 'lei', headquarters=headquarters, id_label='LEI')
    df['lender_name'] = df['lei'].map(names).fillna(df['lender_name'])
    return df


def map_lender_type(lender_type: str) -> str:
    """
    Map lender type from lenders18 table to simplified display name.

    Args:
        lender_type: Original lender type from lenders18.type_name

    Returns:
        Simplified lender type: 'Bank', 'Mortgage', or 'Credit Union'
    """
    if not lender_type:
        return ''

    lender_type_lower = str(lender_type).lower()

    if 'bank' in lender_type_lower or 'affiliate' in lender_type_lower:
        return 'Bank'
    elif 'mortgage' in lender_type_lower:
        return 'Mortgage'
    elif 'credit union' in lender_type_lower or 'credit' in lender_type_lower:
        return 'Credit Union'
    else:
        return lender_type  # Return original if no match


# Display labels for the lender types, per the 2026-11-09 lender-type rule.
# map_lender_type() returns the short internal keys ('Bank', 'Mortgage',
# 'Credit Union') that DataExplorer still groups on; report tables, filter
# buttons, Excel and PDF show these labels.
LENDER_TYPE_LABELS = {
    'Bank': 'Bank or Affiliate',
    'Mortgage': 'Mortgage Company',
    'Credit Union': 'Credit Union',
}


def lender_type_label(lender_type: str) -> str:
    """Display label for a lenders18 type_name: 'Bank or Affiliate',
    'Mortgage Company' or 'Credit Union' (other values pass through)."""
    key = map_lender_type(lender_type)
    return LENDER_TYPE_LABELS.get(key, key)
