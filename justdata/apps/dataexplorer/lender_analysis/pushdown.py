"""Aggregate the Lender Report's HMDA rows inside BigQuery.

The shared LendSight query (mortgage_report.sql) returns one row per lender,
county, tract, year and loan purpose. For a nationwide lender that is millions
of rows once peers are included, and moving them into Python took about 19
minutes and more than 4 GiB on Cloud Run (2026-12-07).

The Lender Report reads those rows only by year, loan purpose and the tract's minority
quartile within its own area (subject and peers), or by county, year and loan purpose (all metros). This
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

# Minority quartile of each loan's tract within its own area (Jay, 2026-12-17; method checked by Codex).
# The area is the tract's FFIEC MSA/MD for that year, or its state's nonmetropolitan area (msamd 99999).
# Cutoffs are the 25th, 50th and 75th percentiles (PERCENTILE_CONT, numpy's default) of the minority share
# across every populated tract in the area that year, loans or not, as LendSight does for an area. A tract
# at or below a cutoff takes the lower group. The tract's own share comes from the same census row as the
# cutoffs. A loan whose tract has no census row, no share or no area keeps a NULL group and stays in every
# total. Each HMDA year uses that year's FFIEC file; a year with no file leaves its loans unclassified.
CENSUS_YEAR_TABLES = ('justdata-ncrc.shared.census_legacy', 'justdata-ncrc.shared.census')
QUARTILE_CTES = """census_rows AS (
  SELECT y, geoid, ANY_VALUE(msamd) AS msamd, ANY_VALUE(share) AS share, ANY_VALUE(persons) AS persons
  FROM (
    {union}
  )
  WHERE y IN UNNEST(@years)
  GROUP BY y, geoid
),
tract_areas AS (
  SELECT y, geoid, share,
    CASE WHEN msamd IS NULL OR TRIM(msamd) = '' THEN NULL
         WHEN TRIM(msamd) = '99999' THEN CONCAT(SUBSTR(geoid, 1, 2), '-99999')
         ELSE TRIM(msamd) END AS area
  FROM census_rows
  WHERE persons > 0 AND NOT ENDS_WITH(geoid, '999999')  -- FFIEC county summary rows are not tracts
    AND share IS NOT NULL AND NOT IS_NAN(share) AND share BETWEEN 0 AND 100
),
area_cutoffs AS (
  SELECT DISTINCT y, area,
    PERCENTILE_CONT(share, 0.25) OVER (PARTITION BY y, area) AS q25,
    PERCENTILE_CONT(share, 0.5) OVER (PARTITION BY y, area) AS q50,
    PERCENTILE_CONT(share, 0.75) OVER (PARTITION BY y, area) AS q75,
    COUNT(*) OVER (PARTITION BY y, area) AS tracts
  FROM tract_areas
  WHERE area IS NOT NULL
)"""
_CENSUS_SELECT = ("SELECT CAST(year AS INT64) AS y, LPAD(CAST(geoid AS STRING), 11, '0') AS geoid, msamd, "
                  "minority_population AS share, total_persons AS persons FROM `{table}`")
MINORITY_QUARTILE_SQL = """CASE
      WHEN a.share IS NULL OR q.area IS NULL THEN NULL
      WHEN a.share <= q.q25 THEN 'low'
      WHEN a.share <= q.q50 THEN 'moderate'
      WHEN a.share <= q.q75 THEN 'middle'
      ELSE 'high'
    END"""
MINORITY_QUARTILES = ('low', 'moderate', 'middle', 'high')


def minority_cutoffs_sql(project_id: str) -> str:
    """The cutoffs themselves, for the Excel download (Jay, 2026-12-17: "this area is really white, so high
    minority might mean 30%" is worth seeing). One row per area and year for every area with a populated tract
    in the report's counties (@geoids, @years): the area code, populated tracts, the three cutoffs, and the
    metro name, metro code and state from shared.cbsa_to_county to label it. Same CTEs as the grouping."""
    return (f"WITH {quartile_ctes()},\n"
            "report_areas AS (\n"
            "  SELECT DISTINCT y, area FROM tract_areas\n"
            "  WHERE (SUBSTR(geoid, 1, 5) IN UNNEST(@geoids) OR geoid IN UNNEST(@connecticut_tracts)) AND area IS NOT NULL\n"
            "),\n"
            # The label's metro is today's metro (shared.cbsa_to_county) that holds most of the area's tracts,
            # ties by code, so the same report always gets the same label.
            "area_metros AS (\n"
            "  SELECT a.y, a.area, c.cbsa AS cbsa_name, c.cbsa_code, c.state, COUNT(*) AS n\n"
            "  FROM tract_areas a JOIN report_areas r ON r.y = a.y AND r.area = a.area\n"
            f"  LEFT JOIN `{project_id}.shared.cbsa_to_county` c ON c.geoid5 = SUBSTR(a.geoid, 1, 5)\n"
            "  GROUP BY 1, 2, 3, 4, 5\n"
            "),\n"
            "area_counties AS (\n"
            "  SELECT a.y, a.area, ARRAY_AGG(DISTINCT SUBSTR(a.geoid, 1, 5)) AS counties\n"
            "  FROM tract_areas a JOIN report_areas r ON r.y = a.y AND r.area = a.area\n"
            "  GROUP BY 1, 2\n"
            "),\n"
            "area_names AS (\n"
            "  SELECT y, area, ARRAY_AGG(STRUCT(cbsa_name, cbsa_code, state) ORDER BY n DESC, cbsa_code LIMIT 1)[OFFSET(0)].*\n"
            "  FROM area_metros GROUP BY 1, 2\n"
            ")\n"
            "SELECT q.area, q.y AS year, q.tracts, q.q25, q.q50, q.q75, n.cbsa_name, n.cbsa_code, n.state, k.counties\n"
            "FROM area_cutoffs q\n"
            "JOIN report_areas r ON r.y = q.y AND r.area = q.area\n"
            "LEFT JOIN area_names n ON n.y = q.y AND n.area = q.area\n"
            "LEFT JOIN area_counties k ON k.y = q.y AND k.area = q.area\n"
            "ORDER BY q.area, q.y")


def area_label(row: Dict[str, Any]) -> str:
    """A readable name for an area. The area codes are that year's FFIEC codes; the only names on file are
    today's metros (shared.cbsa_to_county). Where the codes match, the area is today's metro. Where they do
    not, the area is a metropolitan division or a metro as it was drawn that year, so the label says only
    which of today's metros its tracts lie in, not which kind of area it is."""
    area = str(row.get('area') or '')
    if area.endswith('-99999'):
        return f"{row.get('state') or 'State ' + area[:2]} nonmetropolitan area"
    name, code = row.get('cbsa_name'), str(row.get('cbsa_code') or '')
    if not name:
        return f'FFIEC area {area}'
    return name if code == area else f'FFIEC area {area}, in today\'s {name} metro'


def minority_cutoff_rows(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The Excel sheet's rows, in the order of the query (area, then year)."""
    out = []
    for r in rows:
        out.append({'Area': area_label(r), 'Area code': str(r.get('area') or ''), 'Year': int(r['year']),
                    'Populated tracts': int(r.get('tracts') or 0),
                    # Whole percents (Jay, 2026-12-17): the sheet shows what high minority looks like in an area.
                    # The groups compare each tract with the exact cutoff, as the sheet says.
                    '25th percentile minority share (%)': int(round(float(r['q25']))),
                    '50th percentile minority share (%)': int(round(float(r['q50']))),
                    '75th percentile minority share (%)': int(round(float(r['q75'])))})
    return out


PAGE_CUTOFF_AREAS = 3


def loans_by_area(cutoff_rows: Iterable[Dict[str, Any]], county_rows: Iterable[Dict[str, Any]], year: int) -> Dict[str, int]:
    """{area code: the lender's loans there in year}, from the query's counties of each area and the lender's
    loans by county (the all metros rows: geoid5, year, total_originations)."""
    by_county: Dict[str, int] = {}
    for r in county_rows or []:
        if r.get('year') is not None and int(r['year']) == int(year):
            g = str(r.get('geoid5') or '').zfill(5)
            by_county[g] = by_county.get(g, 0) + int(r.get('total_originations') or 0)
    out = {}
    for r in cutoff_rows or []:
        if int(r['year']) == int(year):
            out[str(r['area'])] = sum(by_county.get(str(g), 0) for g in (r.get('counties') or []))
    return out


def minority_cutoff_note(rows: List[Dict[str, Any]], year: int, loans: Optional[Dict[str, int]] = None) -> str:
    """The sentence under the page's neighborhood demographics table: what the cutoffs are in the report's
    areas in the latest year shown (Jay, 2026-12-17: "this area is really white, so high minority might mean
    30%"). The areas where the lender made the most loans come first (loans, from loans_by_area), then the
    largest by populated tracts; past PAGE_CUTOFF_AREAS the rest are in the Excel download. rows are
    minority_cutoff_rows output. '' when there are none for that year."""
    loans = loans or {}
    def pct(r, k):
        return f"{r[k + ' percentile minority share (%)']}%"
    rows = sorted((r for r in rows if r.get('Year') == year),
                  key=lambda r: (-loans.get(r['Area code'], 0), -r['Populated tracts'], r['Area']))
    if not rows:
        return ''
    # "about": the percents are rounded to whole numbers (Jay); the groups use the exact cutoffs.
    parts = [f"{r['Area']}: low up to about {pct(r, '25th')}, moderate up to about {pct(r, '50th')}, "
             f"middle up to about {pct(r, '75th')}, high above about {pct(r, '75th')}" for r in rows[:PAGE_CUTOFF_AREAS]]
    more = len(rows) - PAGE_CUTOFF_AREAS
    tail = (f" The {more} other area{'s' if more != 1 else ''} and the other years are in the Excel download."
            if more > 0 else ' The other years are in the Excel download.')
    return f"In {year}, by minority share of a tract's population: " + '; '.join(parts) + '.' + tail


def minority_cutoff_params(years: Iterable[int], geoids: Iterable[str]) -> list:
    """@years, @geoids and @connecticut_tracts for minority_cutoffs_sql (it reads no loan purpose)."""
    from google.cloud import bigquery as bq
    counties, tracts = report_geoids_for_cutoffs(geoids)
    return [bq.ArrayQueryParameter('years', 'INT64', [int(y) for y in years]),
            bq.ArrayQueryParameter('geoids', 'STRING', counties),
            bq.ArrayQueryParameter('connecticut_tracts', 'STRING', tracts)]


def report_geoids_for_cutoffs(geoids: Iterable[str]) -> Tuple[List[str], List[str]]:
    """(counties, Connecticut tracts). Outside Connecticut the report's counties are matched whole. A
    Connecticut county is matched tract by tract instead: the census file codes its tracts by old county
    before 2022 and by planning region after, and ct_geography.tracts_in gives the county's own tracts in
    both codings, so no tract outside it is matched in either coding."""
    from justdata.shared.utils import ct_geography
    counties, tracts = set(), set()
    for g in (str(g).zfill(5) for g in geoids):
        if ct_geography.is_ct(g):
            tracts |= {t for t in ct_geography.tracts_in(g) if t.isdigit() and len(t) == 11}
        else:
            counties.add(g)
    return sorted(counties), sorted(tracts)


def quartile_ctes() -> str:
    union = "\n    UNION ALL\n    ".join(_CENSUS_SELECT.format(table=t) for t in CENSUS_YEAR_TABLES)
    return QUARTILE_CTES.format(union=union)


# Columns the wrapper groups by; the template must provide them.
_REQUIRED_DIMS = ('year', 'loan_purpose', 'tract_code', 'geoid5', 'total_originations')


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
                             'tract_to_msa_income_percentage', 'tract_minority_population_percent')]
    if unknown:
        problems.append(f'columns the report does not know how to add up: {unknown}')
    if problems:
        raise PushdownTemplateError('SQL template cannot be aggregated safely: ' + '; '.join(problems))
    return summed, averaged


def _wrap(inner_sql: str, dims: Sequence[str], sums: Sequence[str], averages: Sequence[str],
          band: bool) -> str:
    """The CTE wrapper. dims are plain tract_rows columns; band adds the tract's minority quartile within its
    own area (minority_quartile) as a dimension, joined from the FFIEC census file for the loan's year."""
    inner = strip_trailing_order_by(inner_sql)
    # tract_rows' own column names never collide with the joined tables' (y, geoid, share, area, q25, q50, q75),
    # so the columns stay unqualified and every tract_rows column reads the same with or without the join.
    select = list(dims)
    if band:
        select.append(f"{MINORITY_QUARTILE_SQL} AS minority_quartile")
    select.append("SUM(total_originations) AS total_originations")
    select += [f"SUM({c}) AS {c}" for c in sums]
    for c in averages:
        # Weight by the loans that report the value (X_count) when the template has it;
        # a row with no average counts on neither side.
        w = weight_column_for(c, sums)
        select.append(f"SAFE_DIVIDE(SUM(IFNULL({c}, 0) * {w}), SUM(IF({c} IS NULL, 0, {w}))) AS {c}")
    group_by = ', '.join(str(i) for i in range(1, len(dims) + (1 if band else 0) + 1))
    ctes = "WITH tract_rows AS (\n" + inner + "\n)"
    source = "FROM tract_rows"
    if band:
        # LEFT JOINs: a loan whose tract is not in the census file stays in every total, with no group.
        # census_rows has one row per year and tract, so the join never multiplies a loan.
        ctes += ",\n" + quartile_ctes()
        source = ("FROM tract_rows\n"
                  "LEFT JOIN tract_areas a ON a.y = CAST(tract_rows.year AS INT64)"
                  " AND a.geoid = LPAD(CAST(tract_rows.tract_code AS STRING), 11, '0')\n"
                  "LEFT JOIN area_cutoffs q ON q.y = a.y AND q.area = a.area")
    return (ctes + "\nSELECT\n  " + ",\n  ".join(select)
            + f"\n{source}\nGROUP BY {group_by}\nORDER BY {group_by}")


def lender_aggregate_sql(inner_sql: str, extra_dims: Sequence[str] = ()) -> str:
    """Wrap a template query so it returns the report's rows: one per year, loan
    purpose and tract minority quartile within its area (plus extra_dims, such as geoid5)."""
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
    """Peer rows by year, purpose and minority quartile, for @geoids and @leis in one query."""
    inner = _prepare_template(
        sql_template,
        "WHERE h.geoid5 IN UNNEST(@geoids)\n                        AND h.lei IN UNNEST(@leis)",
        query_filters)
    return lender_aggregate_sql(inner)


def subject_query(sql_template: str, query_filters: Dict[str, Any], by_county: bool = False) -> str:
    """The subject lender's rows by year, purpose and minority quartile, for @geoids and @subject_lei.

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
