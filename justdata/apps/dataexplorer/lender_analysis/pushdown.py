"""Aggregate the Lender Report's HMDA rows inside BigQuery.

The shared LendSight query (mortgage_report.sql) returns one row per lender,
county, tract, year and loan purpose. For a nationwide lender that is millions
of rows once peers are included, and moving them into Python took about 19
minutes and more than 4 GiB on Cloud Run (2026-12-07).

The Lender Report reads those rows only by year, loan purpose and tract minority
band (subject and peers), or by county, year and loan purpose (all metros). This
module wraps the SAME template query as a CTE and adds up the rows in BigQuery,
so a few dozen rows come back instead of millions. Nothing about which loans are
counted changes: the template's filters, the county filter, the monthly income
correction and the zero-income columns all stay inside the CTE.

The sums and loan weighted averages match PeerRowFolder (peer_rows.py), which
stays in the repo as the reference the tests compare against:

  * every ``*_originations`` column, total_loan_amount and
    loans_with_demographic_data is summed;
  * every ``avg_*`` column is SUM(IFNULL(avg, 0) * w) divided by SUM(w), where w is
    the matching ``*_count`` column (loans that report the value) when the template
    has one, else total_originations.
"""
import logging
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from justdata.apps.dataexplorer.lender_analysis.filters import apply_filters_to_sql_template
from justdata.apps.dataexplorer.lender_analysis.peer_rows import column_kind, weight_column_for

logger = logging.getLogger(__name__)

# The county filter, loan year filter and loan purpose parameter the template carries.
COUNTY_WHERE = "WHERE h.county_state = @county"
YEAR_FILTER = "AND h.activity_year = @year"

# Mirrors peer_rows.minority_band_value: 0 to under 20, 20 to under 50, 50 to
# under 80 and 80 to 100 become the stand-in values 10, 35, 65 and 90. A share
# outside 0 to 100 is kept as it is and a missing share stays missing.
MINORITY_BAND_SQL = """CASE
      WHEN tract_minority_population_percent IS NULL OR IS_NAN(tract_minority_population_percent) THEN NULL
      WHEN tract_minority_population_percent >= 0 AND tract_minority_population_percent < 20 THEN 10.0
      WHEN tract_minority_population_percent >= 20 AND tract_minority_population_percent < 50 THEN 35.0
      WHEN tract_minority_population_percent >= 50 AND tract_minority_population_percent < 80 THEN 65.0
      WHEN tract_minority_population_percent >= 80 AND tract_minority_population_percent <= 100 THEN 90.0
      ELSE tract_minority_population_percent
    END"""

# Columns the wrapper groups by; the template must provide them.
_REQUIRED_DIMS = ('year', 'loan_purpose', 'tract_minority_population_percent', 'geoid5', 'total_originations')


class PushdownTemplateError(ValueError):
    """The SQL template is not in a shape the wrapper can aggregate safely."""


class QueryFailed(Exception):
    """A pushdown query failed or timed out. ``label`` names the query; ``cause`` is the original error."""

    def __init__(self, label: str, cause: BaseException):
        super().__init__(f"BigQuery query error ({label}): {cause}")
        self.label = label
        self.cause = cause


def _mask(sql: str) -> str:
    """sql with comment and string literal contents blanked (same length), so keyword
    and bracket scans do not see text inside them."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith('--', i):
            j = sql.find('\n', i)
            j = n if j == -1 else j
            out.append(' ' * (j - i))
            i = j
        elif c in ('"', "'"):
            j = i + 1
            while j < n and sql[j] != c:
                j += 2 if sql[j] == '\\' else 1
            j = min(j + 1, n)
            out.append(c + ' ' * (j - i - 2) + c if j - i >= 2 else ' ' * (j - i))
            i = j
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def _depths(masked: str) -> List[int]:
    depth, out = 0, []
    for c in masked:
        if c == ')':
            depth -= 1
        out.append(depth)
        if c == '(':
            depth += 1
    return out


def _top_level(masked: str, keyword: str, start: int = 0) -> List[int]:
    """Start offsets of the keyword at bracket depth 0."""
    depths = _depths(masked)
    return [m.start() for m in re.finditer(r'\b' + keyword + r'\b', masked, re.IGNORECASE)
            if m.start() >= start and depths[m.start()] == 0]


def strip_trailing_order_by(sql: str) -> str:
    """Remove the template's final top level ORDER BY. It sorts millions of rows that the
    wrapper then regroups. Refuses a query that ends in LIMIT: that would cut the rows
    the wrapper adds up."""
    sql = sql.rstrip()
    masked = _mask(sql)
    if _top_level(masked, 'LIMIT'):
        raise PushdownTemplateError('The SQL template has a LIMIT, which would drop rows before they are added up')
    order = _top_level(masked, 'ORDER')
    if order and re.match(r'ORDER\s+BY\b', masked[order[-1]:], re.IGNORECASE):
        return sql[:order[-1]].rstrip()
    return sql


def _split_top_level_commas(masked: str, text: str) -> List[str]:
    depths = _depths(masked)
    parts, last = [], 0
    for i, c in enumerate(masked):
        if c == ',' and depths[i] == 0:
            parts.append(text[last:i])
            last = i + 1
    parts.append(text[last:])
    return parts


def _select_list(sql: str) -> Tuple[str, str]:
    """(text, masked text) of the top level SELECT list: after the first SELECT and before
    the first FROM that is not inside brackets (a nested subquery's FROM is skipped)."""
    masked = _mask(sql)
    select = _top_level(masked, 'SELECT')
    if not select:
        raise PushdownTemplateError('Could not find the SELECT list in the SQL template')
    start = select[0] + len('SELECT')
    from_at = _top_level(masked, 'FROM', start)
    if not from_at:
        raise PushdownTemplateError('Could not find the FROM clause in the SQL template')
    return sql[start:from_at[0]], masked[start:from_at[0]]


def select_list_columns(sql: str) -> List[str]:
    """Output column names of the template's top level SELECT list, in order.

    The list is split on commas outside brackets; each item's name is its trailing
    ``AS name``, or its last identifier when it has no alias. Several aliases on one
    line, a CAST(... AS type) over several lines and a subquery in the list are handled.
    """
    text, masked = _select_list(sql)
    names = []
    for raw, mraw in zip(_split_top_level_commas(masked, text), _split_top_level_commas(masked, masked)):
        item = mraw.strip()
        if not item:
            continue
        m = re.search(r'\bAS\s+(\w+)\s*$', item, re.IGNORECASE) or re.search(r'(\w+)\s*$', item)
        if not m:
            raise PushdownTemplateError(f'Could not name a SELECT list item: {raw.strip()[:60]!r}')
        names.append(m.group(1))
    return names


def _kinds(names: Sequence[str]) -> Tuple[List[str], List[str]]:
    summed = [n for n in names if column_kind(n) == 'sum']
    averaged = [n for n in names if column_kind(n) == 'avg']
    return summed, averaged


def aggregate_columns(sql: str) -> Tuple[List[str], List[str]]:
    """(summed columns, loan weighted average columns) in the template, in order.

    The rule is peer_rows.column_kind, the one PeerRowFolder uses. The parsed list is
    cross-checked against a plain scan of every ``AS name`` in the SELECT list; if the
    two disagree about any column (in either direction) or a column the wrapper groups
    by is missing, this raises rather than quietly dropping a column from the report.
    """
    names = select_list_columns(sql)
    text, masked = _select_list(sql)
    scanned = re.findall(r'\bAS\s+(\w+)', masked, re.IGNORECASE)
    summed, averaged = _kinds(names)
    scan_summed, scan_averaged = _kinds(scanned)
    problems = []
    if set(summed) != set(scan_summed):
        problems.append(f'summed columns differ: {sorted(set(summed) ^ set(scan_summed))}')
    if set(averaged) != set(scan_averaged):
        problems.append(f'averaged columns differ: {sorted(set(averaged) ^ set(scan_averaged))}')
    missing = [d for d in _REQUIRED_DIMS if d not in names]
    if missing:
        problems.append(f'columns the wrapper needs are missing: {missing}')
    if len(set(names)) != len(names):
        problems.append('a column name appears twice')
    unknown = [n for n in names if column_kind(n) is None and n not in _REQUIRED_DIMS
               and n not in ('county_state', 'lender_name', 'lender_type', 'tract_code',
                             'tract_to_msa_income_percentage')]
    if unknown:
        problems.append(f'columns the report does not know how to add up: {unknown}')
    if problems:
        raise PushdownTemplateError('SQL template cannot be aggregated safely: ' + '; '.join(problems))
    return summed, averaged


def _wrap(inner_sql: str, dims: Sequence[str], sums: Sequence[str], averages: Sequence[str],
          band: bool) -> str:
    """The CTE wrapper. dims are plain tract_rows columns; band adds the minority band as a dimension."""
    inner = strip_trailing_order_by(inner_sql)
    select = list(dims)
    if band:
        select.append(f"{MINORITY_BAND_SQL} AS tract_minority_population_percent")
    select.append("SUM(total_originations) AS total_originations")
    select += [f"SUM({c}) AS {c}" for c in sums]
    for c in averages:
        # Weight by the loans that report the value (X_count) when the template has it;
        # a row with no average counts on neither side.
        w = weight_column_for(c, sums)
        select.append(f"SAFE_DIVIDE(SUM(IFNULL({c}, 0) * {w}), SUM(IF({c} IS NULL, 0, {w}))) AS {c}")
    group_by = ', '.join(str(i) for i in range(1, len(dims) + (1 if band else 0) + 1))
    return ("WITH tract_rows AS (\n" + inner + "\n)\nSELECT\n  "
            + ",\n  ".join(select)
            + f"\nFROM tract_rows\nGROUP BY {group_by}\nORDER BY {group_by}")


def lender_aggregate_sql(inner_sql: str, extra_dims: Sequence[str] = ()) -> str:
    """Wrap a template query so it returns the report's rows: one per year, loan
    purpose and tract minority band (plus extra_dims, such as geoid5)."""
    sums, averages = aggregate_columns(inner_sql)
    return _wrap(inner_sql, ['year', 'loan_purpose', *extra_dims], sums, averages, band=True)


def metro_totals_sql(inner_sql: str) -> str:
    """Wrap a template query so it returns total_originations by county (geoid5),
    year and loan purpose, which is all the top metros table and the Excel All
    Metros sheet read; the CBSA is looked up from the county in Python."""
    return _wrap(inner_sql, ['geoid5', 'year', 'loan_purpose'], [], [], band=False)


def _prepare_template(sql_template: str, where: str, query_filters: Dict[str, Any]) -> str:
    """The template with the county filter replaced by ``where`` and the year and
    loan purpose filters turned into query parameters (@years, @loan_purpose).

    Raises if the template no longer has the text this replaces: a query that
    kept 'county_state = @county' would silently return no rows.
    """
    sql = apply_filters_to_sql_template(sql_template, query_filters)
    if COUNTY_WHERE not in sql:
        raise ValueError('County filter in the SQL template was not found')
    if YEAR_FILTER not in sql:
        raise ValueError('Year filter in the SQL template was not found')
    sql = sql.replace(COUNTY_WHERE, where).replace(YEAR_FILTER, "AND h.activity_year IN UNNEST(@years)")
    if re.search(r'@(county|year)\b', sql):
        raise ValueError('The SQL template has county or year parameters this builder does not fill')
    return sql


def peer_query(sql_template: str, query_filters: Dict[str, Any]) -> str:
    """Peer rows by year, purpose and minority band, for @geoids and @leis in one query."""
    inner = _prepare_template(
        sql_template,
        "WHERE h.geoid5 IN UNNEST(@geoids)\n                        AND h.lei IN UNNEST(@leis)",
        query_filters)
    return lender_aggregate_sql(inner)


def subject_query(sql_template: str, query_filters: Dict[str, Any], by_county: bool = False) -> str:
    """The subject lender's rows by year, purpose and minority band, for @geoids and @subject_lei.

    by_county adds geoid5 as a dimension. The county view of a single-metro
    ("custom") report and the top metros fallback need it; other reports do not,
    which keeps a nationwide lender's frame to a few dozen rows.
    """
    inner = _prepare_template(
        sql_template,
        "WHERE h.geoid5 IN UNNEST(@geoids)\n                    AND h.lei = @subject_lei",
        query_filters)
    return lender_aggregate_sql(inner, extra_dims=['geoid5'] if by_county else ())


def all_metros_query(sql_template: str, query_filters: Dict[str, Any]) -> str:
    """The subject lender's loans everywhere (no county filter), by county, year and purpose."""
    inner = _prepare_template(sql_template, "WHERE h.lei = @subject_lei", query_filters)
    return metro_totals_sql(inner)


def query_params(*, years: Iterable[int], loan_purpose: str, geoids: Optional[Iterable[str]] = None,
                 leis: Optional[Iterable[str]] = None, subject_lei: Optional[str] = None) -> list:
    """BigQuery query parameters for the builders above. Values are passed as
    parameters, so they need no escaping."""
    from google.cloud import bigquery as bq
    params = [
        bq.ArrayQueryParameter('years', 'INT64', [int(y) for y in years]),
        bq.ScalarQueryParameter('loan_purpose', 'STRING', loan_purpose),
    ]
    if geoids is not None:
        params.append(bq.ArrayQueryParameter('geoids', 'STRING', [str(g) for g in geoids]))
    if leis is not None:
        params.append(bq.ArrayQueryParameter('leis', 'STRING', [str(x) for x in leis]))
    if subject_lei is not None:
        params.append(bq.ScalarQueryParameter('subject_lei', 'STRING', str(subject_lei)))
    return params


# Query timeout in seconds. Measured on 2026-12-08, the nationwide Navy FCU pushdown queries
# (2,769 counties, 23 peers) each finished in under a second of query time and the whole
# run in 35 seconds; the old per-batch helper allowed 120. 120 is kept: more than 100 times
# the slowest measured query, so a slow or contended day passes, while a stuck query is
# cancelled well inside a Cloud Run request instead of billing for ten minutes.
QUERY_TIMEOUT_SECONDS = 120


def run_query(client, sql: str, params: list, label: str = 'query',
              timeout: int = QUERY_TIMEOUT_SECONDS) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Run a parameterised query. Returns (rows, stats): wall seconds, bytes billed, row count.

    On any error or timeout the BigQuery job is cancelled (so it stops billing) and
    QueryFailed is raised with the query's label.
    """
    from google.cloud import bigquery as bq
    started = time.time()
    job = None
    try:
        job = client.query(sql, job_config=bq.QueryJobConfig(query_parameters=params, use_query_cache=True))
        rows = [dict(r.items()) for r in job.result(timeout=timeout)]
    except Exception as e:
        if job is not None:
            try:
                job.cancel()
            except Exception:
                logger.warning(f"[pushdown] could not cancel the {label} job", exc_info=True)
        raise QueryFailed(label, e) from e
    stats = {'label': label, 'seconds': round(time.time() - started, 2),
             'bytes_billed': job.total_bytes_billed, 'rows': len(rows)}
    logger.info(f"[pushdown] {label}: {stats['rows']} rows, {stats['seconds']}s, "
                f"{(stats['bytes_billed'] or 0) / 1e9:.2f} GB billed")
    return rows, stats
