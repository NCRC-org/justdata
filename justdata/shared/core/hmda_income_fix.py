"""Lenders that reported a year's HMDA income in the wrong units.

HMDA income is annual, in thousands of dollars. Two lenders reported 2025
income as monthly income (2026-12-07, checked against their own 2023 and 2024
quartiles):

- Nova Financial & Investment: monthly, in thousands. 2025 quartiles 6, 9, 13
  against 72, 100, 148 in 2024; times 12 gives 72, 108, 156.
- BoxCar Mortgage: monthly, in dollars. 2025 quartiles 6,650, 10,019, 16,625
  against 80, 120, 195 in 2023; times 12 over 1,000 gives 80, 120, 200.

Uncorrected, nearly all of Nova's 2025 borrowers read as low income and none
of BoxCar's do. Jay (2026-12-07): convert them in the report queries, with no
note in the reports.

corrected_hmda(table) returns a subquery to use in place of the de_hmda table:
every column is kept, and for these lender years income and the borrower
income flags are recomputed the way de_hmda computes them (borrower income
over the FFIEC MSA/MD median family income, with the published edges: low is
50 percent or less, moderate is over 50 up to 80, middle is over 80 up to 120,
upper is over 120; LMIB is low or moderate, so 80 or less). Rows of other lenders and years are unchanged.
"""

# (LEI, year): (multiply by, divide by) to reach annual income in thousands.
MONTHLY_INCOME = {
    ("549300HIVO8XPBPNVG69", 2025): (12, 1),     # Nova Financial & Investment
    ("549300T7HRS5DVBUPQ06", 2025): (12, 1000),  # BoxCar Mortgage
}


def _fixed_rows() -> str:
    return " OR ".join(f"(lei = '{lei}' AND CAST(activity_year AS INT64) = {year})"
                       for (lei, year) in MONTHLY_INCOME)


def _income() -> str:
    cases = " ".join(
        f"WHEN lei = '{lei}' AND CAST(activity_year AS INT64) = {year} "
        f"THEN CAST(ROUND(income * {mul} / {div}) AS INT64)"
        for (lei, year), (mul, div) in MONTHLY_INCOME.items())
    return f"CASE {cases} ELSE income END"


def corrected_hmda(table: str = "justdata-ncrc.shared.de_hmda") -> str:
    """A subquery over `table` with the monthly incomes made annual."""
    fixed = _fixed_rows()
    pct = f"SAFE_DIVIDE(({_income()}) * 1000, ffiec_msa_md_median_family_income) * 100"
    bands = {
        "is_low_income_borrower": f"{pct} <= 50",
        "is_moderate_income_borrower": f"{pct} > 50 AND {pct} <= 80",
        "is_middle_income_borrower": f"{pct} > 80 AND {pct} <= 120",
        "is_upper_income_borrower": f"{pct} > 120",
        "is_lmib": f"{pct} <= 80",
    }
    flags = ",\n        ".join(
        f"IF({fixed}, COALESCE({rule}, FALSE), {col}) AS {col}" for col, rule in bands.items())
    return (f"(SELECT * REPLACE(\n        {_income()} AS income,\n        {flags}\n    )"
            f" FROM `{table}`)")


def use_corrected_hmda(sql: str, table: str) -> str:
    """Put corrected_hmda(table) in place of every `table` reference in sql."""
    return sql.replace(f"`{table}`", corrected_hmda(table))
