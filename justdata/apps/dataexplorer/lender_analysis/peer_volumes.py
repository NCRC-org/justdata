"""Lender loan counts that the Lender Report's peers are chosen from.

One query, grouped by lender, loan purpose and year, over the report's counties
(@geoids) and years (@years). The filters are the report's own (action taken,
occupancy, units, construction, loan type, reverse mortgages, lien, loan purpose),
so a lender's count here is the count the report shows for it.
scripts/dataexplorer/peer_selection_check.py checks that against the report's
own query on real data.

comparison_group 'banks', 'credit_unions' or 'mortgage' keeps only lenders of that
type (lendsight.lenders18 type_name). The subject lender is always kept.
"""
from typing import Any, Dict, Iterable, List, Tuple

from justdata.apps.dataexplorer.shared.filters import lien_status_clause, purpose_codes_sql, purpose_name_sql

TYPE_CONDITIONS = {
    'banks': "(LOWER(l.type_name) LIKE '%bank%' OR LOWER(l.type_name) LIKE '%affiliate%')",
    'credit_unions': "LOWER(l.type_name) LIKE '%credit union%'",
    'mortgage': "LOWER(l.type_name) LIKE '%mortgage%'",
}


def _in_clause(column: str, values: List[str]) -> str:
    if len(values) == 1:
        return f"{column} = '{values[0]}'"
    return f"{column} IN ('" + "', '".join(values) + "')"


def filter_clauses(query_filters: Dict[str, Any]) -> List[str]:
    """The report's loan filters as WHERE conditions on de_hmda (alias h). Values come from the
    validated wizard filters (filters.validate_lender_filters), never from free text."""
    total_units = query_filters.get('total_units', ['1', '2', '3', '4'])
    units = ("(h.total_units IN ('5-24','25-49','50-99','100-149','>149'))" if total_units == ['5+']
             else _in_clause('h.total_units', total_units))
    reverse = ("(h.reverse_mortgage IS NULL OR h.reverse_mortgage != '1')"
               if query_filters.get('exclude_reverse_mortgages', True) else "1=1")
    return [
        _in_clause('h.action_taken', query_filters.get('action_taken', ['1'])),
        _in_clause('h.occupancy_type', query_filters.get('occupancy', ['1'])),
        units,
        _in_clause('h.construction_method', query_filters.get('construction', ['1'])),
        _in_clause('h.loan_type', query_filters.get('loan_type', ['1', '2', '3', '4'])),
        reverse,
        lien_status_clause(query_filters),
    ]


def peer_volume_sql(project_id: str, query_filters: Dict[str, Any], comparison_group: str,
                    purposes: Iterable[str]) -> str:
    """Loans and dollars by lender, type, purpose and year. Parameters: @geoids, @years, @subject_lei."""
    type_condition = TYPE_CONDITIONS.get(comparison_group)
    # The type condition applies to peers only: the subject lender is matched by LEI and always kept.
    type_filter = f"AND (UPPER(h.lei) = UPPER(@subject_lei) OR {type_condition})" if type_condition else ""
    where = "\n          AND ".join(filter_clauses(query_filters))
    purpose_clause = purpose_codes_sql('h', list(purposes))
    volume_query = f"""
        SELECT
            h.lei,
            l.type_name,
            {purpose_name_sql('h')} AS purpose_name,
            h.activity_year AS year,
            SUM(h.loan_amount) as total_volume,
            COUNT(*) as loans
        FROM `{project_id}.shared.de_hmda` h
        LEFT JOIN `{project_id}.lendsight.lenders18` l
            ON h.lei = l.lei
        WHERE h.geoid5 IN UNNEST(@geoids)
          AND h.activity_year IN UNNEST(@years)
          AND {where}
          AND {purpose_clause}
          {type_filter}
        GROUP BY 1, 2, 3, 4
        """
    return volume_query


def fold_volume_rows(rows: Iterable[Dict[str, Any]], purposes: Iterable[str]) -> Tuple[Dict, Dict]:
    """(volumes, volumes_by_year): {purpose: {lei: {...}}} over all years, and {purpose: {year: {lei: {...}}}}.
    Each value is {'total_volume', 'loans', 'type_name'}. Rows of other purposes are skipped."""
    volumes = {p: {} for p in purposes}
    volumes_by_year = {p: {} for p in purposes}
    for row in rows:
        lei, purpose = row.get('lei'), row.get('purpose_name')
        if not lei or purpose not in volumes:
            continue
        v = volumes[purpose].setdefault(lei, {'total_volume': 0, 'loans': 0, 'type_name': row.get('type_name', '')})
        v['total_volume'] += float(row.get('total_volume') or 0)
        v['loans'] += int(row.get('loans') or 0)
        if row.get('year') is not None:
            vy = volumes_by_year[purpose].setdefault(int(row['year']), {}).setdefault(
                lei, {'total_volume': 0, 'loans': 0, 'type_name': row.get('type_name', '')})
            vy['total_volume'] += float(row.get('total_volume') or 0)
            vy['loans'] += int(row.get('loans') or 0)
    return volumes, volumes_by_year
