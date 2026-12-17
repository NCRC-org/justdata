"""BigQuery lookups for the Lender Report background sections.

All tables live in justdata-ncrc, the project the deployed app reads:
  branchsight.sod / branchsight.sod_legacy   FDIC Summary of Deposits branches
  shared.cbsa_to_county                      county to metro crosswalk
  shared.de_hmda                             HMDA originations by county
  cra.exam_ratings                           CRA exam ratings (2020 onward)
  shared.lenders18                           lender type roster
  dataexplorer.lender_loan_features          HMDA loan features (built by Jad,
                                             see scripts/dataexplorer/build_lender_loan_features.sql)
"""
from justdata.shared.utils.geo_data import place_label
import logging
from typing import Any, Dict, List, Optional

from google.cloud import bigquery

from justdata.apps.dataexplorer.ct_branch_geo import sod_region_geoid5_sql
from justdata.shared.core.sod_years import SOD_LATEST_YEAR

logger = logging.getLogger(__name__)

SOD_CURRENT = 'justdata-ncrc.branchsight.sod'
SOD_LEGACY = 'justdata-ncrc.branchsight.sod_legacy'
CBSA_XWALK = 'justdata-ncrc.shared.cbsa_to_county'
DE_HMDA = 'justdata-ncrc.shared.de_hmda'
CRA_RATINGS = 'justdata-ncrc.cra.exam_ratings'
LENDERS18 = 'justdata-ncrc.shared.lenders18'
LOAN_FEATURES = 'justdata-ncrc.dataexplorer.lender_loan_features'

# Small-number safeguards (Jay, 2026-12-02: near-zero figures make reports look silly).
# A lender needs at least this many originations (non-exempt, for exemptable
# fields) to count toward the peer median and percentile, and the subject
# lender needs the same base before its own percentile is shown.
FEATURE_PEER_MIN_ORIGINATIONS = 100
# Below this base, show counts only (no percentages at all).
MIN_BASE_FOR_SHARE = 30
# A feature needs at least this many of the subject lender's loans before a
# percentile is shown; rankings built on a few loans are artifacts.
MIN_COUNT_FOR_PERCENTILE = 10
# Markets table: hide origination shares when total originations are below this.
MIN_ORIGINATIONS_FOR_MARKET_SHARE = 30
# Branch table: below this many branches, show "x of n" instead of a percentage.
MIN_BRANCHES_FOR_PCT = 10


def sod_table_for_year(year: int) -> str:
    """branchsight.sod holds only the latest SOD year, sod_legacy every earlier one
    (justdata/shared/core/sod_years.py). Reading the year from the wrong table returns no rows."""
    return SOD_CURRENT if int(year) >= SOD_LATEST_YEAR else SOD_LEGACY


def _run(client, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [dict(row) for row in job.result()]


def branch_trend(client, rssd: str, years: List[int]) -> List[Dict[str, Any]]:
    """Branch counts, deposits and share in LMI and majority-minority tracts by SOD year.

    SOD reflects branches as of June 30 of each year. Includes the analysis
    years and the latest SOD year available.
    """
    sql = f"""
    WITH b AS (
      SELECT CAST(year AS INT64) AS year, rssd, deposits_000s, br_lmi, br_minority FROM `{SOD_CURRENT}`
      UNION ALL
      SELECT CAST(year AS INT64) AS year, rssd, deposits_000s, br_lmi, br_minority FROM `{SOD_LEGACY}`
    )
    SELECT year,
           COUNT(*) AS branches,
           SUM(deposits_000s) AS deposits_000s,
           COUNTIF(br_lmi = 1) AS lmi_tract_branches,
           COUNTIF(br_minority = 1) AS minority_tract_branches
    FROM b
    WHERE rssd = @rssd
      AND (year IN UNNEST(@years) OR year = (SELECT MAX(CAST(year AS INT64)) FROM `{SOD_CURRENT}`))
    GROUP BY year
    ORDER BY year
    """
    rows = _run(client, sql, [
        bigquery.ScalarQueryParameter('rssd', 'STRING', rssd),
        bigquery.ArrayQueryParameter('years', 'INT64', years),
    ])
    for r in rows:
        n = r['branches'] or 0
        show = n >= MIN_BRANCHES_FOR_PCT
        r['lmi_tract_pct'] = round(r['lmi_tract_branches'] / n * 100, 1) if show else None
        r['minority_tract_pct'] = round(r['minority_tract_branches'] / n * 100, 1) if show else None
    return rows


# Postal codes to names for the non-metro rows of the market tables ("WI non-metro" reads as a code).
STATE_NAMES = {
    'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas', 'CA': 'California', 'CO': 'Colorado',
    'CT': 'Connecticut', 'DE': 'Delaware', 'DC': 'District of Columbia', 'FL': 'Florida', 'GA': 'Georgia',
    'HI': 'Hawaii', 'ID': 'Idaho', 'IL': 'Illinois', 'IN': 'Indiana', 'IA': 'Iowa', 'KS': 'Kansas', 'KY': 'Kentucky',
    'LA': 'Louisiana', 'ME': 'Maine', 'MD': 'Maryland', 'MA': 'Massachusetts', 'MI': 'Michigan', 'MN': 'Minnesota',
    'MS': 'Mississippi', 'MO': 'Missouri', 'MT': 'Montana', 'NE': 'Nebraska', 'NV': 'Nevada', 'NH': 'New Hampshire',
    'NJ': 'New Jersey', 'NM': 'New Mexico', 'NY': 'New York', 'NC': 'North Carolina', 'ND': 'North Dakota', 'OH': 'Ohio',
    'OK': 'Oklahoma', 'OR': 'Oregon', 'PA': 'Pennsylvania', 'RI': 'Rhode Island', 'SC': 'South Carolina',
    'SD': 'South Dakota', 'TN': 'Tennessee', 'TX': 'Texas', 'UT': 'Utah', 'VT': 'Vermont', 'VA': 'Virginia',
    'WA': 'Washington', 'WV': 'West Virginia', 'WI': 'Wisconsin', 'WY': 'Wyoming', 'PR': 'Puerto Rico', 'GU': 'Guam',
    'VI': 'U.S. Virgin Islands', 'AS': 'American Samoa', 'MP': 'Northern Mariana Islands', 'PW': 'Palau',
    'FM': 'Micronesia', 'MH': 'Marshall Islands',
}


def market_label(market):
    """'WI non-metro' -> 'Wisconsin non-metro'. Metro names pass through unchanged."""
    m = str(market or '')
    code = m[:-len(' non-metro')] if m.endswith(' non-metro') else None
    return f'{STATE_NAMES[code]} non-metro' if code in STATE_NAMES else place_label(market) if market else market


def deposits_vs_lending(client, rssd: str, lei: str, sod_year: int, hmda_year: int,
                        limit: int = 15) -> List[Dict[str, Any]]:
    """Each metro's share of the bank's deposits next to its share of the bank's HMDA originations.

    Deposits come from SOD for sod_year. Originations are all HMDA originations
    (every loan purpose, no other filters) by the same institution in hmda_year.
    Non-metro counties are grouped by state.
    """
    sod_table = sod_table_for_year(sod_year)
    sql = f"""
    WITH xw AS (
      SELECT geoid5, ANY_VALUE(cbsa_code) AS cbsa_code, ANY_VALUE(cbsa) AS cbsa, ANY_VALUE(state) AS state
      FROM `{CBSA_XWALK}` GROUP BY geoid5
    ),
    -- Connecticut branches are placed in a planning region by tract (ct_branch_geo);
    -- a Connecticut branch with no usable tract has no region or metro: it is left
    -- out of every market row and kept in the deposit total.
    br AS (
      SELECT s.*, {sod_region_geoid5_sql('s')} AS place_geoid5
      FROM `{sod_table}` s
      WHERE s.rssd = @rssd AND CAST(s.year AS INT64) = @sod_year
    ),
    dep AS (
      SELECT COALESCE(NULLIF(xw.cbsa_code, '99999'), CONCAT('NM-', COALESCE(xw.state, s.state))) AS market_id,
             COALESCE(IF(xw.cbsa_code = '99999', NULL, xw.cbsa), CONCAT(s.state_abbrv, ' non-metro')) AS market,
             COUNT(*) AS branches, SUM(s.deposits_000s) AS deposits_000s
      FROM br s LEFT JOIN xw ON xw.geoid5 = s.place_geoid5
      WHERE NOT (s.place_geoid5 IS NULL AND STARTS_WITH(CAST(s.geoid5 AS STRING), '09'))
      GROUP BY 1, 2
    ),
    lend AS (
      SELECT COALESCE(NULLIF(xw.cbsa_code, '99999'), CONCAT('NM-', xw.state)) AS market_id,
             COUNT(*) AS originations
      FROM `{DE_HMDA}` h LEFT JOIN xw ON xw.geoid5 = h.geoid5
      WHERE h.lei = @lei AND h.activity_year = @hmda_year AND h.action_taken = '1'
        AND h.loan_purpose IN ('1', '31', '32', '2', '4')  -- loan purpose 5 is never counted
      GROUP BY 1
    ),
    tot AS (
      SELECT (SELECT SUM(deposits_000s) FROM br) AS dep_total,
             (SELECT SUM(originations) FROM lend) AS orig_total
    )
    SELECT dep.market, dep.branches, dep.deposits_000s,
           ROUND(dep.deposits_000s / NULLIF(tot.dep_total, 0) * 100, 1) AS deposit_share_pct,
           COALESCE(lend.originations, 0) AS originations,
           ROUND(COALESCE(lend.originations, 0) / NULLIF(tot.orig_total, 0) * 100, 1) AS origination_share_pct,
           COALESCE(tot.orig_total, 0) AS total_originations
    FROM dep CROSS JOIN tot LEFT JOIN lend USING (market_id)
    ORDER BY dep.deposits_000s DESC
    LIMIT {int(limit)}
    """
    rows = _run(client, sql, [
        bigquery.ScalarQueryParameter('rssd', 'STRING', rssd),
        bigquery.ScalarQueryParameter('lei', 'STRING', lei),
        bigquery.ScalarQueryParameter('sod_year', 'INT64', sod_year),
        bigquery.ScalarQueryParameter('hmda_year', 'INT64', hmda_year),
    ])
    for r in rows:
        r['market'] = market_label(r.get('market'))
        if (r.get('total_originations') or 0) < MIN_ORIGINATIONS_FOR_MARKET_SHARE:
            r['origination_share_pct'] = None
    return rows


def cra_ratings(client, rssd: Optional[str], cert: Optional[Any],
                occ_charter: Optional[Any]) -> List[Dict[str, Any]]:
    """CRA exam ratings. The table's id is the RSSD for Federal Reserve exams,
    the FDIC certificate for FDIC exams, and the OCC charter number (sometimes
    the RSSD) for OCC exams."""
    def as_int(v):
        try:
            return int(str(v).lstrip('0') or 0) or None
        except (TypeError, ValueError):
            return None
    rssd_i, cert_i, occ_i = as_int(rssd), as_int(cert), as_int(occ_charter)
    if not any([rssd_i, cert_i, occ_i]):
        return []
    sql = f"""
    SELECT exam_date, agency_name, rating_name, exam_method_name, institution_name, pdf_url
    FROM `{CRA_RATINGS}`
    WHERE (agency_name = 'FRS' AND id = @rssd)
       OR (agency_name = 'FDIC' AND id = @cert)
       OR (agency_name = 'OCC' AND id IN (@occ, @rssd))
    ORDER BY exam_date DESC
    """
    rows = _run(client, sql, [
        bigquery.ScalarQueryParameter('rssd', 'INT64', rssd_i or -1),
        bigquery.ScalarQueryParameter('cert', 'INT64', cert_i or -1),
        bigquery.ScalarQueryParameter('occ', 'INT64', occ_i or -1),
    ])
    for r in rows:
        if r.get('exam_date') is not None:
            r['exam_date'] = r['exam_date'].isoformat()
    return rows


# (column in lender_loan_features, label, group, exemptable)
# Exemptable fields are reported as 1111 by lenders using a HMDA partial
# exemption, so their shares use non-exempt originations as the denominator.
FEATURE_ROWS = [
    ('orig_open_end', 'Open-end line of credit', 'Loan features', True),
    ('orig_interest_only', 'Interest-only payments', 'Loan features', True),
    ('orig_balloon', 'Balloon payment', 'Loan features', True),
    ('orig_adjustable_rate', 'Adjustable rate (introductory rate period reported)', 'Loan features', True),
    ('orig_prepayment_penalty', 'Prepayment penalty', 'Loan features', True),
    ('orig_negative_amortization', 'Negative amortization', 'Loan features', True),
    ('orig_high_rate_spread', 'High rate spread (over 1.5 pts first lien, 3.5 pts subordinate)', 'Pricing', True),
    ('orig_high_cost_hoepa', 'High-cost (HOEPA) loan', 'Pricing', False),
    ('orig_subordinate_lien', 'Subordinate lien', 'Lien and term', False),
    ('orig_term_10yr_or_less', 'Term of 10 years or less', 'Lien and term', True),
    ('orig_term_21_30yr', 'Term of 21 to 30 years', 'Lien and term', True),
    ('orig_conventional', 'Conventional', 'Loan type', False),
    ('orig_fha', 'FHA', 'Loan type', False),
    ('orig_va', 'VA', 'Loan type', False),
    ('orig_usda', 'USDA (FSA/RHS)', 'Loan type', False),
    ('orig_investment_property', 'Investment property', 'Property', False),
    ('orig_manufactured', 'Manufactured home', 'Property', False),
    ('orig_5plus_units', 'Multifamily (5 or more units)', 'Property', False),
    ('orig_business_purpose', 'Business or commercial purpose', 'Property', True),
]

PURPOSE_LABELS = {
    '1': 'Home purchase', '2': 'Home improvement', '31': 'Refinance',
    '32': 'Cash-out refinance', '4': 'Other purpose', '5': 'Not applicable',
}


def loan_features(client, lei: str, year: int) -> Dict[str, Any]:
    """Loan feature shares for one lender and year, with percentile and median
    among lenders of the same HMDA type that made at least
    FEATURE_PEER_MIN_ORIGINATIONS originations that year."""
    cols = [c for c, _, _, _ in FEATURE_ROWS]
    sum_cols = ', '.join(f'SUM({c}) AS {c}' for c in cols)
    sql = f"""
    WITH agg AS (
      SELECT lei, SUM(originations) AS originations, SUM(applications) AS applications,
             SUM(denied) AS denied, SUM(withdrawn) AS withdrawn, SUM(incomplete) AS incomplete,
             SUM(approved_not_accepted) AS approved_not_accepted, SUM(orig_exempt) AS orig_exempt,
             {sum_cols}
      FROM `{LOAN_FEATURES}`
      WHERE activity_year = @year
        AND loan_purpose IN ('1', '31', '32', '2', '4')  -- loan purpose 5 is never counted
      GROUP BY lei
    ),
    types AS (
      SELECT lei, ARRAY_AGG(type_name ORDER BY activity_year DESC LIMIT 1)[OFFSET(0)] AS type_name
      FROM `{LENDERS18}` GROUP BY lei
    )
    SELECT agg.*, types.type_name
    FROM agg LEFT JOIN types USING (lei)
    WHERE agg.lei = @lei
       OR (agg.originations >= {FEATURE_PEER_MIN_ORIGINATIONS}
           AND types.type_name = (SELECT type_name FROM types WHERE lei = @lei))
    """
    rows = _run(client, sql, [
        bigquery.ScalarQueryParameter('year', 'INT64', year),
        bigquery.ScalarQueryParameter('lei', 'STRING', lei),
    ])
    return feature_profile(rows, lei, year)


def feature_profile(rows: List[Dict[str, Any]], lei: str, year: int) -> Dict[str, Any]:
    """Turn per-lender sums (subject plus same-type peers) into shares,
    medians and percentiles. Pure function, no I/O."""
    subject = next((r for r in rows if r['lei'] == lei), None)
    if not subject or not subject.get('originations'):
        return {'available': True, 'year': year, 'has_data': False}
    peers = [r for r in rows if r['lei'] != lei and r.get('originations')]

    def base(r, exemptable):
        n = r.get('originations') or 0
        return n - (r.get('orig_exempt') or 0) if exemptable else n

    def share(r, col, exemptable):
        den = base(r, exemptable)
        return (r.get(col) or 0) / den * 100 if den else None

    def percentile(value, values):
        if not values:
            return None
        below = sum(1 for v in values if v < value)
        equal = sum(1 for v in values if v == value)
        return round((below + 0.5 * equal) / len(values) * 100)

    def median(values):
        if not values:
            return None
        s = sorted(values)
        mid = len(s) // 2
        return round(s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2, 1)

    feature_rows = []
    for col, label, group, exemptable in FEATURE_ROWS:
        peer_vals = [v for v in (share(p, col, exemptable) for p in peers
                                 if base(p, exemptable) >= FEATURE_PEER_MIN_ORIGINATIONS) if v is not None]
        subject_base = base(subject, exemptable)
        count = int(subject.get(col) or 0)
        value = share(subject, col, exemptable) if subject_base >= MIN_BASE_FOR_SHARE else None
        compare = subject_base >= FEATURE_PEER_MIN_ORIGINATIONS
        feature_rows.append({
            'group': group, 'label': label,
            'count': count,
            'base': subject_base,
            'pct': round(value, 1) if value is not None else None,
            'peer_median_pct': median(peer_vals) if compare else None,
            'percentile': (percentile(value, peer_vals)
                           if compare and value is not None and count >= MIN_COUNT_FOR_PERCENTILE else None),
            'non_exempt_basis': exemptable,
        })

    apps = subject.get('applications') or 0
    decided = (subject.get('originations') or 0) + (subject.get('approved_not_accepted') or 0) + (subject.get('denied') or 0)

    def peer_rate(num, den_fn):
        vals = []
        for p in peers:
            den = den_fn(p)
            if den and den >= FEATURE_PEER_MIN_ORIGINATIONS:
                vals.append((p.get(num) or 0) / den * 100)
        return vals

    def decided_of(r):
        return (r.get('originations') or 0) + (r.get('approved_not_accepted') or 0) + (r.get('denied') or 0)

    outcomes = []
    for label, num, den_fn, den_value in [
        ('Denial rate (denied / approved or denied)', 'denied', decided_of, decided),
        ('Withdrawn (share of applications)', 'withdrawn', lambda r: r.get('applications'), apps),
        ('Closed for incompleteness (share of applications)', 'incomplete', lambda r: r.get('applications'), apps),
    ]:
        count = int(subject.get(num) or 0)
        value = count / den_value * 100 if den_value and den_value >= MIN_BASE_FOR_SHARE else None
        compare = (den_value or 0) >= FEATURE_PEER_MIN_ORIGINATIONS
        peer_vals = peer_rate(num, den_fn)
        outcomes.append({
            'label': label, 'count': count, 'base': den_value,
            'pct': round(value, 1) if value is not None else None,
            'peer_median_pct': median(peer_vals) if compare else None,
            'percentile': (percentile(value, peer_vals)
                           if compare and value is not None and count >= MIN_COUNT_FOR_PERCENTILE else None),
        })

    return {
        'available': True, 'has_data': True, 'year': year,
        'lender_type': subject.get('type_name'),
        'peer_count': len(peers),
        'peer_count_reporting': sum(1 for p in peers if base(p, True) >= FEATURE_PEER_MIN_ORIGINATIONS),
        'peer_min_originations': FEATURE_PEER_MIN_ORIGINATIONS,
        'min_base_for_share': MIN_BASE_FOR_SHARE,
        'min_count_for_percentile': MIN_COUNT_FOR_PERCENTILE,
        'small_lender': int(subject['originations']) < FEATURE_PEER_MIN_ORIGINATIONS,
        'originations': int(subject['originations']),
        'applications': int(apps),
        'exempt_originations': int(subject.get('orig_exempt') or 0),
        'features': feature_rows,
        'outcomes': outcomes,
    }


def purpose_mix(client, lei: str, year: int) -> List[Dict[str, Any]]:
    """Originations by HMDA loan purpose from the loan features table."""
    sql = f"""
    SELECT loan_purpose, SUM(originations) AS originations, SUM(orig_open_end) AS open_end
    FROM `{LOAN_FEATURES}`
    WHERE lei = @lei AND activity_year = @year
      AND loan_purpose IN ('1', '31', '32', '2', '4')  -- loan purpose 5 is never counted
    GROUP BY loan_purpose
    ORDER BY originations DESC
    """
    rows = _run(client, sql, [
        bigquery.ScalarQueryParameter('lei', 'STRING', lei),
        bigquery.ScalarQueryParameter('year', 'INT64', year),
    ])
    rows = [r for r in rows if r.get('originations')]
    total = sum(r['originations'] or 0 for r in rows)
    for r in rows:
        r['label'] = PURPOSE_LABELS.get(str(r['loan_purpose']), f"Purpose {r['loan_purpose']}")
        r['pct'] = round((r['originations'] or 0) / total * 100, 1) if total >= MIN_BASE_FOR_SHARE else None
    return rows
