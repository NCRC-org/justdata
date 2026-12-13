"""Area Report Section 1 year charts and Section 2 tables, built for a given set of years.

Split out of coordinator.build_area_report so the same code builds the web page's
years and the Excel download's longer run of years (Jay, 2026-12-08: the page
shows the latest 3 years, the workbook the latest 5, to match LendSight).
"""
import logging
from typing import Any, Dict, List, Optional

import pandas as pd

from justdata.apps.dataexplorer.report_builder.sections.loan_costs import create_loan_costs_table
from justdata.apps.dataexplorer.report_builder.income_switch import (
    exclusion_note, income_bases, use_reported_income)
from justdata.apps.dataexplorer.shared.filters import filter_df_by_loan_purpose
from justdata.shared.reporting import loan_counts as LC
from justdata.shared.utils.race_disclosure import disclosure as race_disclosure, year_rows as race_year_rows
from justdata.apps.lendsight.report_builder import (
    create_demographic_overview_table,
    create_income_borrowers_table,
    create_income_tracts_table,
    create_minority_tracts_table,
)

logger = logging.getLogger(__name__)

# HMDA codes: 1 = purchase, 31/32 = refinance, 2/4 = home equity
PURPOSE_NAMES = {
    '1': 'Home Purchase', '31': 'Refinance', '32': 'Refinance',
    'purchase': 'Home Purchase', 'refinance': 'Refinance',
    '2': 'Home Equity', '4': 'Home Equity', 'equity': 'Home Equity',
    '3': 'Home Improvement', '33': 'Home Improvement', '34': 'Home Improvement',
    '5': 'Other', '35': 'Other',
}

BORROWER_INCOME_LABELS = {
    'Low Income Borrowers': 'Low Income Borrowers (≤50% of AMFI)',
    'Moderate Income Borrowers': 'Moderate Income Borrowers (>50% and ≤80% of AMFI)',
    'Middle Income Borrowers': 'Middle Income Borrowers (>80% and ≤120% of AMFI)',
    'Upper Income Borrowers': 'Upper Income Borrowers (>120% of AMFI)',
    'Low to Moderate Income Borrowers': 'Low to Moderate Income Borrowers (≤80% of AMFI)',
}

TRACT_INCOME_LABELS = {
    'Low Income Census Tracts': 'Low Income Census Tracts (≤50% of AMFI)',
    'Moderate Income Census Tracts': 'Moderate Income Census Tracts (>50% and ≤80% of AMFI)',
    'Middle Income Census Tracts': 'Middle Income Census Tracts (>80% and ≤120% of AMFI)',
    'Upper Income Census Tracts': 'Upper Income Census Tracts (>120% of AMFI)',
    'Low to Moderate Income Census Tracts': 'Low to Moderate Income Census Tracts (≤80% of AMFI)',
}


def _purpose_totals(year_df: pd.DataFrame, column: str) -> Dict[str, int]:
    totals: Dict[str, int] = {}
    for code in year_df['loan_purpose'].unique():
        total = year_df[year_df['loan_purpose'] == code][column].sum()
        total = int(total) if pd.notna(total) else 0
        name = PURPOSE_NAMES.get(str(code), 'Other')
        totals[name] = totals.get(name, 0) + total
    return totals


def purpose_over_time(df: pd.DataFrame, years: List[int], column: str) -> List[Dict[str, Any]]:
    """[{'year', 'Home Purchase', 'Refinance', 'Home Equity'}] summing `column`
    (total_originations or total_loan_amount) by year and loan purpose group."""
    if 'loan_purpose' not in df.columns or column not in df.columns or df.empty:
        return []
    out = []
    for year in sorted(years):
        year_df = df[df['year'] == year]
        if year_df.empty:
            continue
        totals = _purpose_totals(year_df, column)
        out.append({'year': year, 'Home Purchase': totals.get('Home Purchase', 0),
                    'Refinance': totals.get('Refinance', 0), 'Home Equity': totals.get('Home Equity', 0)})
    return out


def _tract_income_key(metric: str) -> Optional[str]:
    if 'Low to Moderate Income' in metric or 'LMI' in metric:
        return 'lmict'
    if 'Low Income' in metric and 'Moderate' not in metric:
        return 'low'
    if 'Moderate Income' in metric:
        return 'moderate'
    if 'Middle Income' in metric:
        return 'middle'
    if 'Upper Income' in metric:
        return 'upper'
    return None


def _minority_key(metric: str) -> Optional[str]:
    for label, key in (('Low Minority', 'low'), ('Moderate Minority', 'moderate'), ('Middle Minority', 'middle'),
                       ('High Minority', 'high'), ('Majority Minority', 'mmct')):
        if label in metric:
            return key
    return None


def _set_population_share(table, shares: Dict[str, float], key_for) -> None:
    """Replace the Population Share column with the area-wide shares, so it is the same
    on every loan purpose tab (and in the workbook's extra years)."""
    if not isinstance(table, pd.DataFrame) or table.empty or not shares or 'Population Share (%)' not in table.columns:
        return
    for idx, row in table.iterrows():
        key = key_for(row['Metric'])
        if key and key in shares:
            table.at[idx, 'Population Share (%)'] = f"{shares[key]:.1f}%"


def build_section2_tables(
    recent_years_df: pd.DataFrame,
    recent_years: List[int],
    loan_purposes: List[str],
    census_data: Dict = None,
    historical_census_data: Dict = None,
    hud_data: Dict = None,
    fixed_tract_income_shares: Dict[str, float] = None,
    fixed_quartile_shares: Dict[str, float] = None,
    quartiles_by_purpose: Optional[Dict[str, Dict[str, float]]] = None,
    cost_exempt_years: Optional[List[int]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Section 2 tables by loan purpose view for recent_years_df and recent_years.

    quartiles_by_purpose and cost_exempt_years are left out for the web page (each table
    works them out itself, as before). The Excel download's longer run of years passes the
    page's minority quartile cutoffs, so 2023 to 2025 are banded exactly as on the page,
    and cost_exempt_years (the page years), so the loan cost averages match too.
    """
    tables: Dict[str, Dict[str, Any]] = {}
    race_columns = ['hispanic_originations', 'black_originations', 'white_originations',
                    'asian_originations', 'native_american_originations', 'hopi_originations',
                    'multi_racial_originations']
    for purpose in loan_purposes:
        purpose_df = filter_df_by_loan_purpose(recent_years_df, purpose)
        if purpose_df.empty:
            logger.warning(f"[DEBUG] No data for loan purpose: {purpose}")
            tables[purpose] = {
                'loans_by_race_ethnicity': pd.DataFrame(),
                'loans_by_race_ethnicity_all': pd.DataFrame(),
                'race_disclosure': race_disclosure([]),
                'loans_by_borrower_income': pd.DataFrame(),
                'loans_by_neighborhood_income': pd.DataFrame(),
                'loans_by_neighborhood_demographics': pd.DataFrame()
            }
            continue

        # Table 1: race and ethnicity
        census_for_tables = historical_census_data if historical_census_data else census_data
        missing_race = [c for c in race_columns if c not in purpose_df.columns]
        if missing_race:
            logger.error(f"[DEBUG] CANNOT create demographic table for {purpose} - missing columns: {missing_race}")
            race = pd.DataFrame()
            race_all = pd.DataFrame()
        else:
            race = create_demographic_overview_table(purpose_df, recent_years, census_data=census_for_tables)
            # Every group, however small, for the Excel download; the page hides groups under 1% of loans.
            race_all = create_demographic_overview_table(purpose_df, recent_years, census_data=census_for_tables,
                                                         all_groups=True)
        # Loans with no race and ethnicity data, left out of the race shares, from the same rows.
        race_note = race_disclosure(race_year_rows(purpose_df, recent_years))

        # Table 2: borrower income, with the income band in each label
        borrower = create_income_borrowers_table(purpose_df, recent_years, hud_data=hud_data)
        if isinstance(borrower, pd.DataFrame) and not borrower.empty and 'Metric' in borrower.columns:
            borrower['Metric'] = borrower['Metric'].replace(BORROWER_INCOME_LABELS)
        # Loans in the borrower income base per year (the page's 30-loan rule) and the loans
        # left out of the shares, as LendSight does (income_switch.py).
        income_base_by_year = income_bases(purpose_df, recent_years)
        _, _income_ex = use_reported_income(purpose_df)
        income_note = exclusion_note(_income_ex)

        # Table 3: neighborhood income
        tract_income = create_income_tracts_table(purpose_df, recent_years, hud_data=hud_data, census_data=census_data)
        if isinstance(tract_income, pd.DataFrame) and not tract_income.empty and 'Metric' in tract_income.columns:
            tract_income['Metric'] = tract_income['Metric'].replace(TRACT_INCOME_LABELS)
        _set_population_share(tract_income, fixed_tract_income_shares, _tract_income_key)

        # Table 4: neighborhood demographics
        extra = {}
        if quartiles_by_purpose is not None and quartiles_by_purpose.get(purpose):
            extra['quartiles'] = quartiles_by_purpose[purpose]
        minority = create_minority_tracts_table(purpose_df, recent_years, census_data=census_for_tables, **extra)
        _set_population_share(minority, fixed_quartile_shares, _minority_key)

        # Table 5: loan costs
        costs = create_loan_costs_table(purpose_df, recent_years, exempt_basis_years=cost_exempt_years)

        # The loan counts behind each share table, with the same row labels as the table, for the
        # hover on the page and the numbers sheets in the Excel download (Jay, 2026-12-13).
        loan_counts = {}
        for key, table, labels in (('loans_by_race_ethnicity', race_all if not race_all.empty else race, None),
                                   ('loans_by_borrower_income', borrower, BORROWER_INCOME_LABELS),
                                   ('loans_by_neighborhood_income', tract_income, TRACT_INCOME_LABELS),
                                   ('loans_by_neighborhood_demographics', minority, None)):
            count_rows = LC.taken(table)
            if count_rows:
                loan_counts[key] = [dict(r, Metric=(labels or {}).get(r['Metric'], r['Metric'])) for r in count_rows]

        tables[purpose] = {
            'loans_by_race_ethnicity': race,
            'loans_by_race_ethnicity_all': race_all,
            'race_disclosure': race_note,
            'loans_by_borrower_income': borrower,
            'income_base': income_base_by_year,
            'income_exclusion_note': income_note,
            'loans_by_neighborhood_income': tract_income,
            'loans_by_neighborhood_demographics': minority,
            'loans_by_loan_costs': costs,
            'loan_counts': loan_counts
        }
    return tables
