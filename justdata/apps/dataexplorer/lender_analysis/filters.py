"""SQL filter / parameter parsing for lender analysis."""
import logging
from typing import Any, Dict, List, Optional, Tuple

from justdata.apps.dataexplorer.shared.filters import (
    LIEN_STATUS_VALUES, apply_lien_to_template, loan_type_clause, purpose_codes_sql)
from justdata.shared.utils.bigquery_client import escape_sql_string

logger = logging.getLogger(__name__)

_PURPOSE_CODES = {'purchase': "h.loan_purpose = '1'",
                  'refinance': "h.loan_purpose IN ('31','32')",
                  'equity': "h.loan_purpose IN ('2','4')"}


class FilterValueError(ValueError):
    """A request filter value is not one the report knows. The message is safe to show.

    Filter values end up inside SQL text, so every value must come from a fixed set
    of known names or HMDA codes. Anything else is rejected before a query is built
    (a 400-style error).
    """


# What the report panel sends (static/js/de_panel_payload.js and the former wizard).
# Names and the HMDA codes they map to are both accepted.
_ALLOWED_WIZARD = {
    'actionTaken': {'origination', 'application'},
    'occupancy': {'owner-occupied', 'second-home', 'investor', '1', '2', '3'},
    'loanPurpose': {'home-purchase', 'refinance', 'home-equity'},
    'totalUnits': {'1-4', '5+'},
    'construction': {'site-built', 'manufactured', '1', '2'},
    'loanType': {'conventional', 'fha', 'va', 'rhs', '1', '2', '3', '4'},
}
# What apply_filters_to_sql_template and the other queries write into SQL.
_ALLOWED_QUERY = {
    'action_taken': {'1', '2', '3', '4', '5', '6', '7', '8'},
    'occupancy': {'1', '2', '3'},
    'total_units': {'1', '2', '3', '4', '5+'},
    'construction': {'1', '2'},
    'loan_type': {'1', '2', '3', '4'},
    'loan_purpose': {'purchase', 'refinance', 'equity'},
}


def _as_list(value: Any) -> list:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _check_values(field: str, values: list, allowed: set) -> None:
    for v in values:
        if not isinstance(v, str) or v not in allowed:
            raise FilterValueError(f"The {field} filter has a value this report does not accept.")


def validate_wizard_filters(filters: Dict[str, Any]) -> None:
    """Reject any wizard/panel filter value outside the known sets (FilterValueError)."""
    filters = filters or {}
    if not isinstance(filters, dict):
        raise FilterValueError("The filters are not in a form this report accepts.")
    for field, allowed in _ALLOWED_WIZARD.items():
        if field in ('actionTaken', 'totalUnits'):
            value = filters.get(field)
            if value is not None and value != '':
                _check_values(field, [value], allowed)
        else:
            _check_values(field, _as_list(filters.get(field)), allowed)
    if not isinstance(filters.get('reverseMortgage', True), bool):
        raise FilterValueError("The reverseMortgage filter has a value this report does not accept.")
    if filters.get('lienStatus', 'first') not in LIEN_STATUS_VALUES:
        raise FilterValueError("The lien status filter has a value this report does not accept.")


def validate_query_filters(query_filters: Dict[str, Any]) -> None:
    """Reject any query-format filter value outside the known codes (FilterValueError)."""
    for field, allowed in _ALLOWED_QUERY.items():
        _check_values(field, _as_list((query_filters or {}).get(field)), allowed)
    if not isinstance((query_filters or {}).get('exclude_reverse_mortgages', True), bool):
        raise FilterValueError("The reverse mortgage filter has a value this report does not accept.")
    if (query_filters or {}).get('lien_status', 'first') not in LIEN_STATUS_VALUES:
        raise FilterValueError("The lien status filter has a value this report does not accept.")


def loan_purpose_clause(purposes: Optional[List[str]]) -> str:
    """SQL for the wizard's loan purposes ('purchase', 'refinance', 'equity').

    Always a code list: none or all three give codes 1, 31, 32, 2 and 4, so HMDA
    loan purpose 5 (not applicable) is never counted.
    """
    return purpose_codes_sql('h', purposes)


_WIZARD_PURPOSES = {'home-purchase': 'purchase', 'refinance': 'refinance', 'home-equity': 'equity'}


def selected_loan_purposes(wizard_filters: Optional[Dict[str, Any]]) -> List[str]:
    """Loan purposes the report was run for, in the query's keys ('purchase', 'refinance', 'equity').

    Same rule as parse_lender_wizard_parameters: no recognised purpose means all three.
    """
    picked = [_WIZARD_PURPOSES[p] for p in (wizard_filters or {}).get('loanPurpose', []) if p in _WIZARD_PURPOSES]
    return picked or list(_WIZARD_PURPOSES.values())


def add_loan_purpose_to_metadata(result: Optional[Dict[str, Any]], wizard_filters: Optional[Dict[str, Any]]) -> None:
    """Record the selected loan purposes in result['metadata']['hmda_filters'] so the report page and
    Excel Notes can state them. Leaves a value already set by the analysis alone."""
    hmda_filters = ((result or {}).get('metadata') or {}).get('hmda_filters')
    if isinstance(hmda_filters, dict):
        hmda_filters.setdefault('loan_purpose', selected_loan_purposes(wizard_filters))


def apply_filters_to_sql_template(sql_template: str, query_filters: Dict[str, Any]) -> str:
    """
    Apply query filters to SQL template by replacing hardcoded filter values.
    
    Args:
        sql_template: SQL query template with hardcoded filters
        query_filters: Dictionary of filters from wizard (action_taken, occupancy, total_units, etc.)
        
    Returns:
        Modified SQL template with filters applied
    """
    validate_query_filters(query_filters)
    sql = sql_template
    
    # Apply action_taken filter
    action_taken = query_filters.get('action_taken', ['1'])
    if len(action_taken) == 1:
        action_taken_clause = f"h.action_taken = '{action_taken[0]}'"
    else:
        action_taken_values = "', '".join(action_taken)
        action_taken_clause = f"h.action_taken IN ('{action_taken_values}')"
    sql = sql.replace("h.action_taken = '1'  -- Originated loans only", f"{action_taken_clause}  -- Action taken filter")
    
    # Apply occupancy filter
    occupancy = query_filters.get('occupancy', ['1'])
    if len(occupancy) == 1:
        occupancy_clause = f"h.occupancy_type = '{occupancy[0]}'"
    else:
        occupancy_values = "', '".join(occupancy)
        occupancy_clause = f"h.occupancy_type IN ('{occupancy_values}')"
    sql = sql.replace("h.occupancy_type = '1'  -- Owner-occupied", f"{occupancy_clause}  -- Occupancy filter")
    
    # Apply total_units filter
    total_units = query_filters.get('total_units', ['1', '2', '3', '4'])
    if total_units == ['5+']:
        total_units_clause = "(h.total_units IN ('5-24','25-49','50-99','100-149','>149'))  -- 5+ units"
    elif len(total_units) == 1:
        total_units_clause = f"h.total_units = '{total_units[0]}'"
    else:
        total_units_values = "', '".join(total_units)
        total_units_clause = f"h.total_units IN ('{total_units_values}')"
    sql = sql.replace("h.total_units IN ('1','2','3','4')  -- 1-4 units", f"{total_units_clause}  -- Total units filter")
    
    # Apply construction filter
    construction = query_filters.get('construction', ['1'])
    if len(construction) == 1:
        construction_clause = f"h.construction_method = '{construction[0]}'"
    else:
        construction_values = "', '".join(construction)
        construction_clause = f"h.construction_method IN ('{construction_values}')"
    sql = sql.replace("h.construction_method = '1'  -- Site-built", f"{construction_clause}  -- Construction filter")
    
    # Apply loan_type filter (if specified)
    loan_type = query_filters.get('loan_type')
    if loan_type:
        loan_type_sql = loan_type_clause(loan_type)
        # Add loan_type filter after construction_method filter
        if "h.loan_type IN ('1','2','3','4')" not in sql:
            sql = sql.replace(
                f"{construction_clause}  -- Construction filter",
                f"{construction_clause}  -- Construction filter\n    AND {loan_type_sql}  -- Loan type filter"
            )
        else:
            sql = sql.replace("h.loan_type IN ('1','2','3','4')", loan_type_sql)

    # Apply reverse mortgage filter (exclude by default unless explicitly included)
    exclude_reverse = query_filters.get('exclude_reverse_mortgages', True)
    if exclude_reverse:
        reverse_clause = "(h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')  -- Not reverse mortgages"
    else:
        reverse_clause = "1=1  -- Include reverse mortgages"
    sql = sql.replace("(h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')  -- Not reverse mortgages", reverse_clause)

    # Lien status: the template carries first lien (purchase and refinance only); all liens swaps it out.
    sql = apply_lien_to_template(sql, query_filters.get('lien_status', 'first'))

    return sql


def parse_lender_wizard_parameters(wizard_data: Dict[str, Any]) -> tuple:
    """
    Parse parameters from lender wizard data structure.
    
    Args:
        wizard_data: Dictionary from wizard with lender, geography, and filters
        
    Returns:
        Tuple of (lender_info, geography_scope, comparison_group, years_list, filters_dict, counties_list)
    """
    lender = wizard_data.get('lender', {})
    
    # Get years - default to last 3 years for lender analysis
    if 'years' in wizard_data and wizard_data['years']:
        years = wizard_data['years']
        if isinstance(years, str):
            years = [int(y.strip()) for y in years.split(',') if y.strip()]
        elif not isinstance(years, list):
            years = [int(years)]
    else:
        # Most recent 3 HMDA years from the platform's single source of truth
        # (justdata/shared/core/hmda_years.py), so the Lender Report rolls
        # forward with every annual HMDA load, the same as the Area Report.
        from justdata.shared.core.hmda_years import default_hmda_years
        years = default_hmda_years()
    
    # Geography scope
    geography_scope = wizard_data.get('geography_scope', 'loan_cbsas')  # 'loan_cbsas', 'branch_cbsas', 'custom', 'all_cbsas'
    
    # For custom scope, get counties from lenderAnalysis or direct fields
    if geography_scope == 'custom':
        lender_analysis = wizard_data.get('lenderAnalysis', {})
        counties = lender_analysis.get('customCounties', []) or wizard_data.get('custom_counties', [])
    else:
        counties = []
    
    # Comparison group
    comparison_group = wizard_data.get('comparison_group', 'peers')  # 'peers', 'all', 'banks', 'mortgage', 'credit_unions'
    
    # Parse filters from wizard data (same format as area analysis)
    filters = wizard_data.get('filters', {})
    validate_wizard_filters(filters)
    
    # Convert wizard filter format to query format
    query_filters = {}
    
    # Action taken: 'origination' -> ['1']
    if filters.get('actionTaken') == 'origination':
        query_filters['action_taken'] = ['1']
    elif filters.get('actionTaken') == 'application':
        query_filters['action_taken'] = ['1', '2', '3', '4', '5']
    
    # Occupancy
    occupancy_map = {
        'owner-occupied': '1',
        'second-home': '2',
        'investor': '3'
    }
    if filters.get('occupancy'):
        query_filters['occupancy'] = [occupancy_map.get(o, o) for o in filters.get('occupancy', [])]
    
    # Loan purpose - Convert wizard format to LendSight format
    if filters.get('loanPurpose'):
        purpose_list = []
        for p in filters.get('loanPurpose', []):
            if p == 'home-purchase':
                purpose_list.append('purchase')
            elif p == 'refinance':
                purpose_list.append('refinance')
            elif p == 'home-equity':
                purpose_list.append('equity')
        if purpose_list:
            query_filters['loan_purpose'] = purpose_list
    
    # Total units
    if filters.get('totalUnits') == '1-4':
        query_filters['total_units'] = ['1', '2', '3', '4']
    elif filters.get('totalUnits') == '5+':
        query_filters['total_units'] = ['5+']
    
    # Construction type
    construction_map = {
        'site-built': '1',
        'manufactured': '2'
    }
    if filters.get('construction'):
        query_filters['construction'] = [construction_map.get(c, c) for c in filters.get('construction', [])]
    
    # Loan type
    loan_type_map = {
        'conventional': '1',
        'fha': '2',
        'va': '3',
        'rhs': '4'
    }
    if filters.get('loanType'):
        query_filters['loan_type'] = [loan_type_map.get(lt, lt) for lt in filters.get('loanType', [])]
    
    # Reverse mortgage
    query_filters['exclude_reverse_mortgages'] = filters.get('reverseMortgage', True)

    # Lien status: first lien unless the user chose all liens
    query_filters['lien_status'] = 'all' if filters.get('lienStatus') == 'all' else 'first'
    
    # Counties are already extracted above for custom scope
    # For other scopes, counties will be determined in run_lender_analysis
    
    validate_query_filters(query_filters)
    return lender, geography_scope, comparison_group, years, query_filters, counties


