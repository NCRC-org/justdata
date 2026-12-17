"""Shared dataexplorer utilities used by both area_report_builder and lender_analysis_core."""
import logging
from typing import Any, Dict, List

import pandas as pd

logger = logging.getLogger(__name__)

# HMDA loan purpose codes by report purpose name. Code 5 ("not applicable") is in no
# group: every DataExplorer count leaves it out (Jay, 2026-12-08).
PURPOSE_CODES_BY_NAME = {
    'purchase': ('1',),
    'refinance': ('31', '32'),
    'equity': ('2', '4'),
}
ALL_PURPOSE_NAMES = ('purchase', 'refinance', 'equity')
INCLUDED_PURPOSE_CODES = ('1', '31', '32', '2', '4')


def purpose_codes_sql(alias: str = 'h', purposes=None) -> str:
    """SQL clause limiting loan_purpose to the chosen purposes' codes.

    No purposes (or none recognised) means all three, so code 5 is always left out.
    alias is the table alias, or '' for an unaliased table.
    """
    names = [p for p in (purposes or []) if p in PURPOSE_CODES_BY_NAME] or list(ALL_PURPOSE_NAMES)
    codes = [c for n in ALL_PURPOSE_NAMES if n in names for c in PURPOSE_CODES_BY_NAME[n]]
    col = f"{alias}.loan_purpose" if alias else "loan_purpose"
    return f"{col} IN ({', '.join(repr(c) for c in codes)})"


def loan_purpose_param(purposes=None) -> str:
    """The @loan_purpose value for the LendSight mortgage template, DataExplorer style.

    The template treats 'all' as "no purpose filter", which lets code 5 through, so
    DataExplorer names the chosen purposes (all three when none or all are chosen).
    """
    names = [p for p in (purposes or []) if p in PURPOSE_CODES_BY_NAME] or list(ALL_PURPOSE_NAMES)
    return ','.join(sorted(set(names)))


def purpose_views(purposes=None) -> list:
    """The loan purposes a report builds and shows, in order purchase, refinance, equity.

    Only the chosen purposes (all three when none are given). There is no combined
    'all' view: each purpose is compared on its own. Page, Excel and stored report
    all follow this list.
    """
    return [n for n in ALL_PURPOSE_NAMES if n in (purposes or [])] or list(ALL_PURPOSE_NAMES)


def purpose_name_sql(alias: str = 'h') -> str:
    """SQL expression that turns loan_purpose codes into purpose names (purchase, refinance, equity)."""
    col = f"{alias}.loan_purpose" if alias else "loan_purpose"
    whens = ' '.join(
        f"WHEN {col} IN ({', '.join(repr(c) for c in PURPOSE_CODES_BY_NAME[n])}) THEN '{n}'"
        for n in ALL_PURPOSE_NAMES)
    return f"CASE {whens} END"


# First lien status. First lien is the default for DataExplorer. The clause never
# touches home equity (loan purposes 2 and 4): many home equity loans are second liens.
LIEN_STATUS_VALUES = ('first', 'all')
# The line in LendSight's mortgage_report.sql that DataExplorer swaps when all liens are chosen.
LIEN_TEMPLATE_LINE = ("(h.loan_purpose IN ('2','4') OR h.lien_status = '1')  "
                      "-- First lien for purchase and refinance; home equity keeps all liens")


def lien_status_clause(lien_status='first', alias: str = 'h') -> str:
    """SQL clause for the lien status filter: first lien for purchase and refinance, home equity untouched.

    Takes the choice ('first' or 'all') or a query_filters dict holding 'lien_status'.
    Anything but 'all' means first lien, the default. alias is the table alias, or '' for none.
    """
    if isinstance(lien_status, dict):
        lien_status = lien_status.get('lien_status', 'first')
    if lien_status == 'all':
        return '1=1'
    p = f"{alias}." if alias else ''
    return f"({p}loan_purpose IN ('2','4') OR {p}lien_status = '1')"


def apply_lien_to_template(sql: str, lien_status='first') -> str:
    """Swap the lien line of the LendSight mortgage template for the chosen lien status."""
    if lien_status != 'all':
        return sql
    if LIEN_TEMPLATE_LINE not in sql:
        raise ValueError('mortgage_report.sql lien line not found')
    return sql.replace(LIEN_TEMPLATE_LINE, '1=1  -- All liens')


def loan_type_clause(loan_type, alias: str = 'h') -> str:
    """SQL clause for HMDA loan type codes (['1','2','3','4']); '' when none are given."""
    values = [str(v) for v in (loan_type or [])]
    if not values:
        return ''
    if any(v not in ('1', '2', '3', '4') for v in values):
        raise ValueError("Loan type codes must be 1, 2, 3 or 4")
    col = f"{alias}.loan_type"
    if len(values) == 1:
        return f"{col} = '{values[0]}'"
    return f"{col} IN ('" + "', '".join(values) + "')"


def filter_df_by_loan_purpose(df: pd.DataFrame, purpose: str) -> pd.DataFrame:
    """
    Filter DataFrame by loan purpose.
    
    Args:
        df: DataFrame with 'loan_purpose' column
        purpose: One of 'all', 'purchase', 'refinance', 'equity'
    
    Returns:
        Filtered DataFrame
    """
    if purpose == 'all':
        # All purposes means the purposes the report offers: loan purpose 5 stays out.
        return df[df['loan_purpose'].astype(str).isin(INCLUDED_PURPOSE_CODES)].copy()
    
    # HMDA loan purpose codes
    purpose_codes = {
        'purchase': ['1'],
        'refinance': ['31', '32'],
        'equity': ['2', '4']
    }
    
    if purpose not in purpose_codes:
        logger.warning(f"Unknown loan purpose: {purpose}, returning all data")
        return df.copy()

    codes = purpose_codes[purpose]
    # Convert loan_purpose to string for comparison
    filtered = df[df['loan_purpose'].astype(str).isin(codes)].copy()
    logger.info(f"[DEBUG] Filtered DataFrame for {purpose}: {len(filtered)} rows from {len(df)} rows")
    return filtered


