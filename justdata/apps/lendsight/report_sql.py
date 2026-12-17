"""The SQL LendSight's report counts loans with, read from mortgage_report.sql.

Sections 1 and 2 are built from mortgage_report.sql: its WHERE clause picks
the loans (originations, owner-occupied, 1-4 units, site-built, not reverse,
the selected loan purposes) and its COUNTIF columns classify them (race and
ethnicity, loans with race or ethnicity data, reported borrower income, tract
income, majority-minority tracts). Other queries that must count loans the
same way, such as the county comparison (Section 3), take these pieces from
the template itself instead of restating them, so the two cannot drift apart
(Jay, 2026-12-10). The template is read through core.load_sql_template, so the
2025 income correction (shared/core/hmda_income_fix.py) applies here too.
"""

import re
from typing import Dict


def report_template() -> str:
    """mortgage_report.sql as Sections 1 and 2 run it (income correction applied)."""
    from justdata.apps.lendsight.core import load_sql_template
    return load_sql_template()


def _balanced(text: str, start: int) -> int:
    """Index just past the parenthesis that closes the one at text[start]."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == '(':
            depth += 1
        elif text[i] == ')':
            depth -= 1
            if depth == 0:
                return i + 1
    raise ValueError('unbalanced parentheses in mortgage_report.sql')


def measures(sql: str) -> Dict[str, str]:
    """{column alias: condition} for every `COUNTIF(condition) as alias` in
    the template's SELECT list, conditions exactly as written there."""
    out = {}
    for m in re.finditer(r'COUNTIF\(', sql):
        end = _balanced(sql, m.end() - 1)
        alias = re.match(r'\s+as\s+(\w+)', sql[end:], re.IGNORECASE)
        if alias:
            out[alias.group(1)] = ' '.join(sql[m.end():end - 1].split())
    return out


def source(sql: str) -> str:
    """The template's FROM source (the de_hmda table, or the income-corrected
    subquery in its place) with its alias, without the FROM keyword."""
    m = re.search(r'^FROM\s+(.*?)^WHERE\s', sql, re.MULTILINE | re.DOTALL)
    if not m:
        raise ValueError('mortgage_report.sql has no FROM ... WHERE')
    lines = [ln for ln in m.group(1).splitlines() if not ln.strip().startswith('--')]
    return '\n'.join(lines).strip()


def loan_filter(sql: str, year: int, loan_purpose_str: str) -> str:
    """The template's WHERE conditions for one year and loan purpose
    selection, without its county condition, so a query can apply them to any
    area. loan_purpose_str is the value execute_mortgage_query sends ('all'
    or e.g. 'purchase,refinance')."""
    m = re.search(r'^WHERE\s+(.*?)^GROUP BY', sql, re.MULTILINE | re.DOTALL)
    if not m:
        raise ValueError('mortgage_report.sql has no WHERE ... GROUP BY')
    where = m.group(1)
    where, n = re.subn(r'h\.county_state\s*=\s*@county\s+AND\s+', '', where, count=1)
    if n != 1:
        raise ValueError('mortgage_report.sql county condition not found')
    if not re.fullmatch(r'[a-z,]+', loan_purpose_str):
        raise ValueError(f'unexpected loan purpose value: {loan_purpose_str!r}')
    # Comments end at the line break; keep the lines so they still do.
    return where.replace('@year', str(int(year))).replace('@loan_purpose', f"'{loan_purpose_str}'").strip()
