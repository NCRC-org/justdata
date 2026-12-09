"""NCUA call report lookups for the credit union version of the Lender Background.

All tables live in justdata-ncrc (loaded from NCUA's quarterly call report files):
  lenderprofile.cu_financials    one row per credit union per cycle
  lenderprofile.cu_branches_geo  one row per office per cycle, with census tract
  shared.census / census_legacy  FFIEC tract income level and minority share, by year

Every figure is a public NCUA or FFIEC record. Nothing is inferred. Dollar amounts
are WHOLE DOLLARS here (the FDIC figures in the bank version are thousands).
Cycles are year-end (Dec. 31) for 2018 onward, plus the latest quarter loaded.
"""
import logging
from typing import Any, Dict, List, Optional

from google.cloud import bigquery

from justdata.apps.dataexplorer.lender_background.records import (
    market_label,
    CBSA_XWALK, DE_HMDA, MIN_BRANCHES_FOR_PCT, MIN_ORIGINATIONS_FOR_MARKET_SHARE, _run,
)

logger = logging.getLogger(__name__)


def _title(v):
    """NCUA stores names and cities in capitals; the page and the Excel file show them in title case."""
    from justdata.shared.utils.lender_names import proper_case
    return proper_case(v) if isinstance(v, str) and v.isupper() else v


CU_FINANCIALS = 'justdata-ncrc.lenderprofile.cu_financials'
CU_BRANCHES = 'justdata-ncrc.lenderprofile.cu_branches_geo'
CENSUS_CURRENT = 'justdata-ncrc.shared.census'
CENSUS_LEGACY = 'justdata-ncrc.shared.census_legacy'

# Tract definitions, the same ones the SOD flags use (br_lmi, br_minority):
# FFIEC income level 1 (low) or 2 (moderate); minority share of 50% or more.
# Income level 0 or missing means the tract has no income class, so it is not counted either way.
LMI_LEVELS = (1, 2)
MINORITY_TRACT_MIN_PCT = 50

CHARTER_LABELS = {
    '1': 'Federal credit union',
    '2': 'State-chartered credit union, federally insured',
    '3': 'State-chartered credit union, not federally insured',
}

# Plain wording for who charters and who insures, by NCUA charter type.
REGULATION_TEXT = {
    '1': 'Federal charter. Chartered and supervised by the National Credit Union Administration (NCUA). '
         'Member shares are insured by NCUA through the National Credit Union Share Insurance Fund.',
    '2': 'State charter. Member shares are federally insured by NCUA through the National Credit Union Share Insurance Fund.',
    '3': 'State charter. Not federally insured: member shares are not insured by NCUA.',
}

NOT_AVAILABLE = [
    {'topic': 'CRA exam ratings',
     'text': 'Credit unions are not covered by the Community Reinvestment Act, so there are no federal CRA exam ratings for this lender.'},
    {'topic': 'Structural history and mergers',
     'text': 'FDIC structural history is not available for credit unions. NCUA call report files do not record mergers, '
             'so this report cannot show whether this credit union absorbed another one.'},
]


def _clean_rssd(rssd: Any) -> Optional[int]:
    if rssd is None:
        return None
    text = str(rssd).strip().lstrip('0')
    return int(text) if text.isdigit() else None


def _iso(value: Any) -> Optional[str]:
    return value.isoformat() if hasattr(value, 'isoformat') else (str(value) if value else None)


def find_credit_union(client, rssd: Any) -> Optional[Dict[str, Any]]:
    """The credit union's most recent NCUA record, matched on RSSD ID. None if there is no match."""
    rssd_i = _clean_rssd(rssd)
    if not rssd_i:
        return None
    sql = f"""
    SELECT cu_number, rssd, cycle_date, cu_name, cu_type, cu_type_label, year_opened,
           low_income_designation, minority_depository_institution, city, state,
           members, total_assets,
           (SELECT MAX(cycle_date) FROM `{CU_FINANCIALS}`) AS latest_cycle_all
    FROM `{CU_FINANCIALS}`
    WHERE rssd = @rssd
    ORDER BY cycle_date DESC
    LIMIT 1
    """
    rows = _run(client, sql, [bigquery.ScalarQueryParameter('rssd', 'INT64', rssd_i)])
    if not rows:
        return None
    r = rows[0]
    cu_type = str(r.get('cu_type')) if r.get('cu_type') is not None else None
    latest_all = _iso(r.get('latest_cycle_all'))
    as_of = _iso(r.get('cycle_date'))
    return {
        'name': _title(r.get('cu_name')),
        'cu_number': r.get('cu_number'),
        'rssd': r.get('rssd'),
        'cu_type': cu_type,
        'charter_label': r.get('cu_type_label') or CHARTER_LABELS.get(cu_type),
        'regulation_text': REGULATION_TEXT.get(cu_type),
        'year_opened': r.get('year_opened'),
        'city': _title(r.get('city')),
        'state': r.get('state'),
        'low_income_designation': r.get('low_income_designation'),
        # NCUA reports this from 2022 on; None means the record does not say.
        'minority_depository_institution': r.get('minority_depository_institution'),
        'members': r.get('members'),
        'total_assets_dollars': r.get('total_assets'),
        'as_of': as_of,
        'latest_cycle_all': latest_all,
        'not_latest_cycle': bool(as_of and latest_all and as_of < latest_all),
    }


def year_end_financials(client, rssd: int, years: List[int]) -> List[Dict[str, Any]]:
    """Year-end (Dec. 31) call report figures for each analysis year, plus the credit union's latest cycle.

    Matched on RSSD, because a credit union's charter number can change over time (never two in one
    cycle; the query keeps one per cycle anyway). Dollar amounts are whole dollars, as NCUA reports them.
    """
    sql = f"""
    SELECT cu_number, cycle_date, year, quarter, total_assets, total_shares_deposits, total_loans_leases,
           first_lien_1_4_family, junior_lien_1_4_family, loans_to_shares_pct, net_worth_ratio_pct
    FROM `{CU_FINANCIALS}`
    WHERE rssd = @rssd
      AND ((quarter = 4 AND year IN UNNEST(@years))
           OR cycle_date = (SELECT MAX(cycle_date) FROM `{CU_FINANCIALS}` WHERE rssd = @rssd))
    QUALIFY ROW_NUMBER() OVER (PARTITION BY cycle_date ORDER BY cu_number DESC) = 1
    ORDER BY cycle_date
    """
    rows = _run(client, sql, [
        bigquery.ScalarQueryParameter('rssd', 'INT64', int(rssd)),
        bigquery.ArrayQueryParameter('years', 'INT64', [int(y) for y in years]),
    ])
    out = []
    for r in rows:
        loans = r.get('total_loans_leases')
        first_lien = r.get('first_lien_1_4_family')
        out.append({
            'cu_number': r.get('cu_number'),
            'report_date': _iso(r.get('cycle_date')),
            'total_assets_dollars': r.get('total_assets'),
            'total_shares_deposits_dollars': r.get('total_shares_deposits'),
            'total_loans_dollars': loans,
            'first_lien_1_4_family_dollars': first_lien,
            'junior_lien_1_4_family_dollars': r.get('junior_lien_1_4_family'),
            'loans_to_shares_pct': r.get('loans_to_shares_pct'),
            # First-lien 1-4 family loans only; junior liens (second mortgages, home equity) are not in this share.
            'residential_share_of_loans_pct': (round(first_lien / loans * 100, 1)
                                               if loans and first_lien is not None else None),
            'net_worth_ratio_pct': r.get('net_worth_ratio_pct'),
        })
    return out


def census_years(client) -> List[int]:
    """Years that have FFIEC tract income and minority data in justdata-ncrc."""
    sql = f"""
    SELECT DISTINCT CAST(year AS INT64) AS year FROM `{CENSUS_LEGACY}`
    UNION DISTINCT
    SELECT DISTINCT CAST(year AS INT64) AS year FROM `{CENSUS_CURRENT}`
    """
    return sorted(r['year'] for r in _run(client, sql, []) if r.get('year') is not None)


def charter_change_note(rows: List[Dict[str, Any]]) -> Optional[str]:
    """A short note when the charter number changed during the period. Rows are financial rows, oldest first."""
    seq = []   # (charter number, last report year under it)
    for r in rows:
        n, y = r.get('cu_number'), str(r.get('report_date') or '')[:4]
        if n is None:
            continue
        if seq and seq[-1][0] == n:
            seq[-1] = (n, y)
        else:
            seq.append((n, y))
    if len(seq) < 2:
        return None
    parts = [f'Reported under charter number {seq[0][0]} through {seq[0][1]}']
    parts += [f'{n} through {y}' for n, y in seq[1:-1]]
    return ', '.join(parts) + f' and {seq[-1][0]} after.'


def office_trend(client, rssd: int, years: List[int], latest_cycle: str,
                 tract_years: Optional[List[int]] = None) -> List[Dict[str, Any]]:
    """US office counts by cycle, with the share in LMI and majority-minority tracts.

    Counts cover every US office NCUA lists for the credit union (main office, branch
    offices and other corporate offices). Offices outside the US are counted
    separately and left out of every share. Tract shares are among offices whose
    census tract is known and classified; offices with no tract are shown, not guessed.
    Cycles are the year-ends of the analysis years plus the credit union's latest cycle.
    A cycle's tracts are classified with the FFIEC file for the same year; a year with
    no such file shows counts only. Matched on RSSD (one charter number per cycle). Pass
    tract_years=[] when the census lookup failed: counts still show, with no tract shares.
    """
    with_tracts = tract_years is None or bool(tract_years)
    if tract_years is None:
        tract_years = census_years(client)
    if with_tracts:
        census_cte = f"""SELECT CAST(year AS INT64) AS year, LPAD(CAST(geoid AS STRING), 11, '0') AS geoid11,
             income_level, minority_population
      FROM `{CENSUS_LEGACY}`
      UNION ALL
      SELECT CAST(year AS INT64), LPAD(CAST(geoid AS STRING), 11, '0'), income_level, minority_population
      FROM `{CENSUS_CURRENT}`
      WHERE CAST(year AS INT64) NOT IN (SELECT DISTINCT CAST(year AS INT64) FROM `{CENSUS_LEGACY}`)"""
    else:
        census_cte = ("SELECT CAST(NULL AS INT64) AS year, CAST(NULL AS STRING) AS geoid11, "
                      "CAST(NULL AS INT64) AS income_level, CAST(NULL AS FLOAT64) AS minority_population")
    sql = f"""
    WITH census AS (
      {census_cte}
    ),
    o AS (
      SELECT cycle_date, year, COALESCE(country = 'United States', FALSE) AS is_us, geoid11
      FROM `{CU_BRANCHES}`
      WHERE rssd = @rssd
        AND ((quarter = 4 AND year IN UNNEST(@years)) OR cycle_date = @latest_cycle)
      QUALIFY DENSE_RANK() OVER (PARTITION BY cycle_date ORDER BY cu_number DESC) = 1
    )
    SELECT o.cycle_date, o.year,
           COUNTIF(o.is_us) AS offices,
           COUNTIF(NOT o.is_us) AS offices_outside_us,
           COUNTIF(o.is_us AND o.geoid11 IS NULL) AS offices_no_tract,
           COUNTIF(o.is_us AND c.income_level BETWEEN 1 AND 4) AS lmi_known,
           COUNTIF(o.is_us AND c.income_level IN UNNEST(@lmi_levels)) AS lmi_offices,
           COUNTIF(o.is_us AND c.minority_population IS NOT NULL) AS minority_known,
           COUNTIF(o.is_us AND c.minority_population >= @minority_min) AS minority_offices
    FROM o LEFT JOIN census c ON c.year = o.year AND c.geoid11 = o.geoid11
    GROUP BY o.cycle_date, o.year
    ORDER BY o.cycle_date
    """
    rows = _run(client, sql, [
        bigquery.ScalarQueryParameter('rssd', 'INT64', int(rssd)),
        bigquery.ArrayQueryParameter('years', 'INT64', [int(y) for y in years]),
        bigquery.ScalarQueryParameter('latest_cycle', 'DATE', latest_cycle),
        bigquery.ArrayQueryParameter('lmi_levels', 'INT64', list(LMI_LEVELS)),
        bigquery.ScalarQueryParameter('minority_min', 'FLOAT64', MINORITY_TRACT_MIN_PCT),
    ])
    return finish_office_rows(rows, tract_years)


def finish_office_rows(rows: List[Dict[str, Any]], tract_years: List[int]) -> List[Dict[str, Any]]:
    """Apply the small-number rule and the no-tract-data rule. Pure function, no I/O."""
    out = []
    for r in rows:
        row = dict(r)
        row['cycle_date'] = _iso(row.get('cycle_date'))
        row['year'] = int(row['year'])
        row['tract_data_available'] = row['year'] in tract_years
        if row['tract_data_available']:
            for kind in ('lmi', 'minority'):
                base = row.get(f'{kind}_known') or 0
                row[f'{kind}_pct'] = (round(row[f'{kind}_offices'] / base * 100, 1)
                                      if base >= MIN_BRANCHES_FOR_PCT else None)
        else:
            for kind in ('lmi', 'minority'):
                row[f'{kind}_known'] = row[f'{kind}_offices'] = row[f'{kind}_pct'] = None
        out.append(row)
    return out


def offices_vs_lending(client, rssd: int, lei: Optional[str], cycle_date: str, hmda_year: int,
                       limit: int = 15) -> List[Dict[str, Any]]:
    """Each metro's share of the credit union's US offices next to its share of its HMDA originations.

    Offices come from NCUA for cycle_date. NCUA does not report deposits by office, so
    this is a count of offices, not deposits. Originations are all HMDA originations
    (every loan purpose, no other filters) by the same institution in hmda_year.
    Same market grouping as the bank table: metros, with non-metro counties grouped by state.
    """
    sql = f"""
    WITH xw AS (
      SELECT geoid5, ANY_VALUE(cbsa_code) AS cbsa_code, ANY_VALUE(cbsa) AS cbsa
      FROM `{CBSA_XWALK}` GROUP BY geoid5
    ),
    office_markets AS (
      SELECT COALESCE(NULLIF(xw.cbsa_code, '99999'), CONCAT('NM-', SUBSTR(o.county_fips, 1, 2))) AS market_id,
             COALESCE(IF(xw.cbsa_code = '99999', NULL, xw.cbsa), CONCAT(o.state, ' non-metro')) AS market
      FROM `{CU_BRANCHES}` o LEFT JOIN xw ON xw.geoid5 = o.county_fips
      WHERE o.rssd = @rssd AND o.cycle_date = @cycle_date
        AND o.cu_number = (SELECT MAX(cu_number) FROM `{CU_BRANCHES}` WHERE rssd = @rssd AND cycle_date = @cycle_date)
        AND o.country = 'United States' AND o.county_fips IS NOT NULL
    ),
    off AS (
      SELECT market_id, ANY_VALUE(market) AS market, COUNT(*) AS offices
      FROM office_markets GROUP BY market_id
    ),
    lend AS (
      SELECT COALESCE(NULLIF(xw.cbsa_code, '99999'), CONCAT('NM-', SUBSTR(h.geoid5, 1, 2))) AS market_id,
             COUNT(*) AS originations
      FROM `{DE_HMDA}` h LEFT JOIN xw ON xw.geoid5 = h.geoid5
      WHERE h.lei = @lei AND h.activity_year = @hmda_year AND h.action_taken = '1'
        AND h.loan_purpose IN ('1', '31', '32', '2', '4')  -- loan purpose 5 is never counted, as in records.py
      GROUP BY 1
    ),
    tot AS (
      SELECT (SELECT SUM(offices) FROM off) AS office_total,
             (SELECT SUM(originations) FROM lend) AS orig_total
    )
    SELECT off.market, off.offices,
           ROUND(off.offices / NULLIF(tot.office_total, 0) * 100, 1) AS office_share_pct,
           COALESCE(lend.originations, 0) AS originations,
           ROUND(COALESCE(lend.originations, 0) / NULLIF(tot.orig_total, 0) * 100, 1) AS origination_share_pct,
           COALESCE(tot.orig_total, 0) AS total_originations,
           tot.office_total AS total_offices
    FROM off CROSS JOIN tot LEFT JOIN lend USING (market_id)
    ORDER BY off.offices DESC, off.market
    LIMIT {int(limit)}
    """
    rows = _run(client, sql, [
        bigquery.ScalarQueryParameter('rssd', 'INT64', int(rssd)),
        bigquery.ScalarQueryParameter('cycle_date', 'DATE', cycle_date),
        bigquery.ScalarQueryParameter('lei', 'STRING', lei or ''),
        bigquery.ScalarQueryParameter('hmda_year', 'INT64', int(hmda_year)),
    ])
    return apply_market_rules(rows)


def apply_market_rules(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Small-number rules for the market table. Pure function, no I/O."""
    for r in rows:
        r['market'] = market_label(r.get('market'))
        if (r.get('total_originations') or 0) < MIN_ORIGINATIONS_FOR_MARKET_SHARE:
            r['origination_share_pct'] = None
        if (r.get('total_offices') or 0) < MIN_BRANCHES_FOR_PCT:
            r['office_share_pct'] = None
    return rows
