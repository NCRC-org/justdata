"""Mortgage-report Excel workbook writer."""
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import numpy as np

from datetime import datetime
import os
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from justdata.shared.core.hmda_years import is_valid_hmda_year
from justdata.apps.lendsight.report_builder.formatting import sanitize_sheet_name
from justdata.apps.lendsight.report_builder.income_base import INCOME_METHOD_SENTENCE
from justdata.apps.lendsight.comparison import COMPARISON_METHOD, PP_FORMAT, write_comparison_sheet
from justdata.apps.lendsight.census_utils import acs_product_label
from justdata.apps.lendsight.lmi_text import texts as lmi_texts
from justdata.apps.lendsight.method_notes import CENSUS_FILES, CONNECTICUT_NOTE, LIEN_RULE, LOAN_PURPOSE_RULE, POPULATION_WHO, is_connecticut
from justdata.apps.lendsight.report_builder.sections.concentration import HHI_METHOD_SENTENCE, hhi_comparison_rows
from justdata.shared.utils.hhi import SOURCE_SENTENCE
from justdata.shared.utils.no_data import apply_text_number_formats, dash_missing, text_numbers_to_numbers
from justdata.shared.utils import race_disclosure as race_data
from justdata.shared.reporting import loan_counts as LC
from justdata.shared.utils.excel_columns import YEARS, fix_year_cells, order_columns
from justdata.shared.utils.report_time import analysis_date, analysis_stamp
from justdata.apps.lendsight.report_builder.excel_export.demographic import (
    create_demographic_overview_table_for_excel,
    create_population_demographics_table_for_excel,
)
from justdata.apps.lendsight.report_builder.excel_export.top_lenders import (
    create_top_lenders_table_for_excel,
    create_top_lenders_by_year_table_for_excel,
)

# Section 4 columns in the web table's order (ls_tables.js): name, type, total, the race
# groups, then the income and neighborhood shares. Multi-Racial follows the race groups
# (as in the PDF) and No Data comes last.
TOP_LENDER_LABELS = ('Lender Name',)
TOP_LENDER_ORDER = ['Lender Type', 'Total Loans', 'Hispanic (%)', 'Black (%)', 'White (%)', 'Asian (%)',
                    'Native American (%)', 'Hawaiian/Pacific Islander (%)', 'Multi-Racial (%)',
                    'LMIB (%)', 'LMICT (%)', 'MMCT (%)', 'No Data (%)']


def _by_metric(table: pd.DataFrame) -> pd.DataFrame:
    """A year-by-year table (stored rows come back with alphabetical columns):
    Metric first, the years oldest to newest, Change, then Population Share."""
    return order_columns(table, ('Metric',), [YEARS, 'Change Over Time', 'Change', 'Population Share (%)'])


def _top_lenders(table: pd.DataFrame) -> pd.DataFrame:
    return order_columns(table, TOP_LENDER_LABELS, TOP_LENDER_ORDER)


def _add_note(worksheet, n_rows: int, text: str) -> None:
    """A note line two rows below a table (the LMI definition in dollars)."""
    if text:
        worksheet.cell(row=n_rows + 3, column=1, value='Note: ' + text)


def save_mortgage_excel_report(report_data: Dict[str, pd.DataFrame], output_path: str, metadata: Dict[str, Any] = None):
    """
    Save the mortgage report data to an Excel file with multiple sheets.
    
    Sheets:
    1. Methods and Definitions
    2. Population Demographics (Census data across time periods)
    3. Section 1: Demographic Overview (with ALL categories and No Data)
    4. Section 2: Income and Neighborhood Indicators
    5. Section 3: County, Metro, State and National Comparison (one county)
    6. Section 4: Top Lenders (with ALL categories and No Data)
    7. Section 5: Market Concentration (county and statewide HHI)
    8. Raw Data (all raw data used in the report)
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    
    # Ensure output directory exists
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    
    # Get raw data for creating Excel-specific tables
    raw_df = report_data.get('raw_data', pd.DataFrame())
    years = metadata.get('years', []) if metadata else []

    # Check if raw_data is available (it's not stored in cache due to size)
    if raw_df.empty:
        # For cached results, raw_data is not available
        # Create a minimal Excel with just the summary tables
        print("[WARNING] raw_data not available - creating Excel from summary tables only")
        raw_df = None  # Signal that we don't have raw data

    if not years:
        raise ValueError("Cannot create Excel report: missing years information")
    
    post_formats = []   # (sheet name, table) pairs whose text numbers need their page formats
    block_name = ''

    # Create Excel writer
    with pd.ExcelWriter(output_path, engine='openpyxl') as writer:
        
        # Get workbook and remove default sheet if it exists
        workbook = writer.book
        # Remove default "Sheet" if it exists
        if 'Sheet' in workbook.sheetnames:
            workbook.remove(workbook['Sheet'])
        
        # Create Methods and Definitions sheet (first sheet)
        methods_sheet = workbook.create_sheet(sanitize_sheet_name('Methods and Definitions'), 0)
        
        # Prepare methods content
        methods_content = []
        
        methods_content.append(('METHODS AND DEFINITIONS', ''))
        methods_content.append(('', ''))
        
        methods_content.append(('Data Sources', ''))
        methods_content.append(('', 'Home Mortgage Disclosure Act (HMDA) via FFIEC, accessed through NCRC\'s BigQuery data warehouse'))
        methods_content.append(('', 'U.S. Census Bureau American Community Survey (ACS) '
                               + acs_product_label((metadata or {}).get('census_data')).replace('ACS ', '', 1).replace('year', 'Year').replace('estimates', 'Estimates')
                               + ' for demographic context'))
        methods_content.append(('', 'Census data retrieved via U.S. Census Bureau API (https://api.census.gov)'))
        methods_content.append(('', 'Census tract income and minority classifications and tract populations: FFIEC census tract data'))
        methods_content.append(('', 'Borrower income population shares: U.S. Department of Housing and Urban Development (HUD) Low-Mod Summary Data (ACS 2016 to 2020)'))
        methods_content.append(('', 'HUD sets its own income limits by household size, so these shares are not measured against the FFIEC area median used for the lending shares. Compare them with care in high-income areas.'))
        methods_content.append(('', CENSUS_FILES))
        methods_content.append(('', POPULATION_WHO))
        if is_connecticut(metadata):
            methods_content.append(('', CONNECTICUT_NOTE))
        if metadata and 'census_data' in metadata and metadata.get('census_data'):
            census_year = None
            for county_data in metadata.get('census_data', {}).values():
                if 'data_year' in county_data:
                    census_year = county_data['data_year']
                    break
            if census_year:
                methods_content.append(('', f'Census data year: {census_year}'))
        methods_content.append(('', ''))

        methods_content.append(('Report Configuration', ''))
        if metadata and metadata.get('counties'):
            counties_list = metadata['counties']
            if isinstance(counties_list, list):
                methods_content.append(('', f'Geography: {", ".join(str(c) for c in counties_list)}'))
            else:
                methods_content.append(('', f'Geography: {counties_list}'))
        if metadata and metadata.get('years'):
            report_years = metadata['years']
            if isinstance(report_years, list) and len(report_years) > 0:
                methods_content.append(('', f'Years Analyzed: {min(report_years)}-{max(report_years)}'))
        methods_content.append(('', ''))
        
        methods_content.append(('Race and Ethnicity Classification', ''))
        methods_content.append(('', 'Race and ethnicity are determined using the COALESCE function across applicant_race_1 through applicant_race_5 and applicant_ethnicity_1 through applicant_ethnicity_5 fields.'))
        methods_content.append(('', 'Hispanic classification takes precedence (if any ethnicity field indicates Hispanic, the borrower is classified as Hispanic).'))
        methods_content.append(('', 'For non-Hispanic borrowers, the first valid race code (excluding codes 6, 7, 8 which indicate "Not Provided", "Not Applicable", or "Information not provided") is used from race_1 through race_5.'))
        methods_content.append(('', 'Percentages are calculated as: (group loans / loans with demographic data) × 100, where loans with demographic data = all loans minus loans lacking race/ethnicity data.'))
        methods_content.append(('', ''))

        race_info = report_data.get('race_disclosure') or {}
        race_rows = race_info.get('rows') or []
        race_text = race_info.get('text') or race_data.disclosure_sentence(None, None)
        methods_content.append((race_data.METHODS_HEADING, ''))
        for _paragraph in race_data.METHODS_PARAGRAPHS:
            methods_content.append(('', _paragraph))
        methods_content.append(('', race_text))
        methods_content.append(('', ''))
        
        methods_content.append(('Income and Neighborhood Indicators', ''))
        methods_content.append(('LMIB', 'Low to Moderate Income Borrower: Borrowers with income at or below 80% of the area median family income'))
        methods_content.append(('LMICT', 'Low to Moderate Income Census Tract: Census tracts where median family income is at or below 80% of the area median family income'))
        methods_content.append(('MMCT', 'Majority Minority Census Tract: Census tracts where minority populations represent 50% or more of total population'))
        methods_content.append(('', 'Neighborhood percentages are calculated as: (category loans / total loans) × 100'))
        methods_content.append(('', 'Borrower income percentages are calculated as: (category loans / loans with reported income above zero) × 100'))
        methods_content.append(('', INCOME_METHOD_SENTENCE))
        if report_data.get('tract_universe_note'):
            methods_content.append(('', report_data['tract_universe_note']))
        for _row in (report_data.get('income_exclusions') or []):
            if isinstance(_row, dict) and _row.get('note'):
                methods_content.append(('', _row['note']))
        # LMI in dollars (Jay, 2026-12-10).
        if lmi_texts(report_data)['methods']:
            methods_content.append(('', lmi_texts(report_data)['methods']))
        methods_content.append(('', ''))
        
        if report_data.get('comparison'):
            _cmp = report_data.get('comparison_info') or {}
            methods_content.append(('County Comparison (Section 3)', ''))
            methods_content.append(('', COMPARISON_METHOD))
            if _cmp.get('metro_note'):
                methods_content.append(('', _cmp['metro_note']))
            if _cmp.get('scope_note'):
                methods_content.append(('', _cmp['scope_note']))
            if lmi_texts(report_data)['metro_counties']:
                methods_content.append(('', lmi_texts(report_data)['metro_counties']))
            methods_content.append(('', ''))

        methods_content.append(('Market Concentration (HHI)', ''))
        methods_content.append(('', HHI_METHOD_SENTENCE))
        methods_content.append(('', 'HHI below 1,500 = low concentration; 1,500 to 2,500 = moderate concentration; above 2,500 = high concentration.'))
        methods_content.append(('', SOURCE_SENTENCE))
        methods_content.append(('', ''))

        methods_content.append(('Data Filters Applied', ''))
        methods_content.append(('', 'Originations only (action taken = 1)'))
        methods_content.append(('', 'Owner-occupied properties (occupancy type = 1)'))
        methods_content.append(('', 'Forward loans (excludes reverse mortgages)'))
        methods_content.append(('', 'Site-built properties (construction method = 1)'))
        methods_content.append(('', '1-4 unit properties (total_units IN (1, 2, 3, 4))'))
        methods_content.append(('', LIEN_RULE))
        methods_content.append(('', LOAN_PURPOSE_RULE))
        if metadata and 'loan_purpose' in metadata:
            loan_purpose = metadata['loan_purpose']
            if isinstance(loan_purpose, list):
                if len(loan_purpose) == 0 or set(loan_purpose) == {'purchase', 'refinance', 'equity'} or 'all' in loan_purpose:
                    methods_content.append(('', 'Loan Purpose: All report purpose groups: home purchase, refinance and cash-out refinance, and home equity'))
                else:
                    purpose_map = {
                        'purchase': 'Home Purchase (code 1)',
                        'refinance': 'Refinance & Cash-Out (codes 31 and 32)',
                        'equity': 'Home Equity (codes 2 and 4)'
                    }
                    purposes = [purpose_map.get(p, p) for p in loan_purpose if p != 'all']
                    methods_content.append(('', f'Loan Purpose: {", ".join(purposes)}'))
        methods_content.append(('', ''))
        
        methods_content.append(('Abbreviations', ''))
        methods_content.append(('HMDA', 'Home Mortgage Disclosure Act'))
        methods_content.append(('CFPB', 'Consumer Financial Protection Bureau'))
        methods_content.append(('NCRC', 'National Community Reinvestment Coalition'))
        methods_content.append(('LMI', 'Low-to-Moderate Income'))
        methods_content.append(('LMIB', 'Low-to-Moderate Income Borrower'))
        methods_content.append(('LMICT', 'Low-to-Moderate Income Census Tract'))
        methods_content.append(('MMCT', 'Majority-Minority Census Tract'))
        methods_content.append(('AMFI', 'Area Median Family Income'))
        methods_content.append(('pp', 'Percentage Points'))
        methods_content.append(('', ''))

        methods_content.append(('Disclaimer', ''))
        methods_content.append(('', 'This report was generated by NCRC\'s JustData LendSight application using publicly available HMDA data.'))
        methods_content.append(('', 'Data accuracy is dependent on lender reporting to the FFIEC.'))
        methods_content.append(('', 'This analysis is provided for informational purposes and does not constitute legal or financial advice.'))
        methods_content.append(('', ''))

        methods_content.append(('', f'Generated: {analysis_stamp(metadata)}'))
        from justdata.apps.lendsight.version import __version__ as lendsight_version
        methods_content.append(('', f'Platform: JustData LendSight v{lendsight_version}'))
        
        # Write methods content
        for row_idx, (label, value) in enumerate(methods_content, start=1):
            methods_sheet.cell(row=row_idx, column=1, value=label)
            methods_sheet.cell(row=row_idx, column=2, value=value)
            if label and label != '':
                methods_sheet.cell(row=row_idx, column=1).font = Font(bold=True)
        
        # Population Demographics table (from Census data)
        census_data_for_excel = metadata.get('census_data', {}) if metadata else {}
        population_demo_table = create_population_demographics_table_for_excel(census_data=census_data_for_excel)
        if not population_demo_table.empty:
            population_demo_table.to_excel(writer, sheet_name=sanitize_sheet_name('Population Demographics'), index=False)
        
        # Section 1: Demographic Overview (with ALL categories and No Data)
        # Pass census_data if available for population share column
        # The workbook holds EVERY race and ethnicity group, however small (the web
        # report and PDF hide groups under 1% of loans). With the raw rows the table
        # is built from them; a stored report has no raw rows, so it is built from
        # the per-year group counts the report stored (race_disclosure rows).
        s1_name = sanitize_sheet_name('Section 1 - Demographic Overview')
        demo_table = pd.DataFrame()
        if raw_df is not None:
            demo_table = create_demographic_overview_table_for_excel(raw_df, years, census_data=census_data_for_excel)
            if not race_rows:
                race_rows = race_data.year_rows(raw_df, years)
                race_text = race_data.report_sentence(race_rows)
        elif race_rows:
            demo_table = create_demographic_overview_table_for_excel(
                race_data.rows_to_frame(race_rows), years, census_data=census_data_for_excel)
        s1_all_groups = not demo_table.empty
        if s1_all_groups:
            dash_missing(demo_table).to_excel(writer, sheet_name=s1_name, index=False)
        else:
            # Older stored report: only the page's table, which hides groups under 1% of loans.
            demographic_overview = report_data.get('demographic_overview', pd.DataFrame())
            if isinstance(demographic_overview, list):
                demographic_overview = pd.DataFrame(demographic_overview)
            if not demographic_overview.empty:
                demo_table = text_numbers_to_numbers(_by_metric(demographic_overview))
                demo_table.to_excel(writer, sheet_name=s1_name, index=False)
                post_formats.append((s1_name, demo_table))
        if not demo_table.empty:
            _add_note(writer.sheets[s1_name], len(demo_table), race_text)
            writer.sheets[s1_name].cell(row=len(demo_table) + 4, column=1, value='Note: ' + (
                race_data.EXCEL_HIDE_NOTE if s1_all_groups else
                'This sheet comes from the stored report table, which hides groups under 1% of loans. '
                'Run the report again to get every group.'))

        # Loans without race and ethnicity data, by year, as real numbers.
        block = race_data.excluded_block_frame(race_rows)
        block_name = sanitize_sheet_name('Section 1b - No Race Data')
        if not block.empty:
            block.to_excel(writer, sheet_name=block_name, index=False)
            writer.sheets[block_name].cell(row=len(block) + 3, column=1, value=(
                race_data.EXCEL_BLOCK_TITLE + '. ' + race_text))

        # Section 2: Income and Neighborhood Indicators (3 tables)
        # Table 1: Lending to Income Borrowers
        income_borrowers = report_data.get('income_borrowers', pd.DataFrame())
        if isinstance(income_borrowers, list):
            income_borrowers = pd.DataFrame(income_borrowers)
        if not income_borrowers.empty:
            # The page holds these cells as text ("14,754", "47.3%"); Excel gets real numbers.
            income_borrowers = text_numbers_to_numbers(_by_metric(income_borrowers))
            income_borrowers.to_excel(writer, sheet_name=sanitize_sheet_name('Section 2a - Income Borrowers'), index=False)
            post_formats.append((sanitize_sheet_name('Section 2a - Income Borrowers'), income_borrowers))
            _add_note(writer.sheets[sanitize_sheet_name('Section 2a - Income Borrowers')], len(income_borrowers),
                      lmi_texts(report_data)['borrower'])

        # Table 2: Lending to Census Tracts by Income
        income_tracts = report_data.get('income_tracts', pd.DataFrame())
        if isinstance(income_tracts, list):
            income_tracts = pd.DataFrame(income_tracts)
        if not income_tracts.empty:
            income_tracts = text_numbers_to_numbers(_by_metric(income_tracts))
            income_tracts.to_excel(writer, sheet_name=sanitize_sheet_name('Section 2b - Income Tracts'), index=False)
            post_formats.append((sanitize_sheet_name('Section 2b - Income Tracts'), income_tracts))
            _add_note(writer.sheets[sanitize_sheet_name('Section 2b - Income Tracts')], len(income_tracts),
                      lmi_texts(report_data)['tract'])

        # Table 3: Lending to Census Tracts by Minority Population
        minority_tracts = report_data.get('minority_tracts', pd.DataFrame())
        if isinstance(minority_tracts, list):
            minority_tracts = pd.DataFrame(minority_tracts)
        if not minority_tracts.empty:
            minority_tracts = text_numbers_to_numbers(_by_metric(minority_tracts))
            minority_tracts.to_excel(writer, sheet_name=sanitize_sheet_name('Section 2c - Minority Tracts'), index=False)
            post_formats.append((sanitize_sheet_name('Section 2c - Minority Tracts'), minority_tracts))

        # The number of loans behind each share table, in a second block under it on the same sheet
        # (Jay, 2026-12-13). Recorded here and written after the generic number formats below, which
        # would otherwise read these counts as shares.
        _count_blocks = []
        for _key, _sheet, _table in (('demographic_overview', s1_name, demo_table),
                                     ('income_borrowers', sanitize_sheet_name('Section 2a - Income Borrowers'), income_borrowers),
                                     ('income_tracts', sanitize_sheet_name('Section 2b - Income Tracts'), income_tracts),
                                     ('minority_tracts', sanitize_sheet_name('Section 2c - Minority Tracts'), minority_tracts)):
            _count_rows = (report_data.get('loan_counts') or {}).get(_key)
            if _count_rows and len(_table):
                _count_blocks.append((_sheet, len(_table), text_numbers_to_numbers(_by_metric(pd.DataFrame(_count_rows)))))

        # Section 4: Top Lenders (with ALL categories and No Data)
        # This matches the report table exactly but includes ALL categories
        if raw_df is not None:
            top_lenders_table, _lender_counts = LC.split_hidden(create_top_lenders_table_for_excel(raw_df, years))
            if not top_lenders_table.empty:
                if _lender_counts is not None:
                    _count_blocks.append((sanitize_sheet_name(f'Section 4 - Top Lenders ({max(years)})'), len(top_lenders_table), text_numbers_to_numbers(_lender_counts)))
                dash_missing(_top_lenders(top_lenders_table)).to_excel(writer, sheet_name=sanitize_sheet_name(f'Section 4 - Top Lenders ({max(years)})'), index=False)

            # Section 4b: Top 10 Lenders Over Time - Excel Export Only
            # Guard to the exposed HMDA year range (see shared/core/hmda_years.py).
            export_years = [y for y in years if is_valid_hmda_year(y)]
            if export_years:
                top_lenders_by_year_table = create_top_lenders_by_year_table_for_excel(raw_df, export_years, top_n=10)
                if not top_lenders_by_year_table.empty:
                    top_lenders_by_year_table.to_excel(writer, sheet_name=sanitize_sheet_name('Top 10 Lenders Over Time'), index=False)

            # Raw Data sheet - all raw data used in the report
            if not raw_df.empty:
                raw_export_df = raw_df.copy()
                raw_export_df.to_excel(writer, sheet_name=sanitize_sheet_name('Raw Data'), index=False)
        else:
            # Use pre-computed top_lenders_detailed table from report_data if available
            top_lenders_detailed = report_data.get('top_lenders_detailed', pd.DataFrame())
            if isinstance(top_lenders_detailed, list):
                top_lenders_detailed = pd.DataFrame(top_lenders_detailed)
            top_lenders_detailed, _lender_counts = LC.split_hidden(top_lenders_detailed)
            if not top_lenders_detailed.empty:
                if _lender_counts is not None:
                    _count_blocks.append((sanitize_sheet_name(f'Section 4 - Top Lenders ({max(years)})'), len(top_lenders_detailed), text_numbers_to_numbers(_lender_counts)))
                # The report holds these cells as text ("1,234", "12.3"); Excel gets real numbers.
                top_lenders_numbers = text_numbers_to_numbers(_top_lenders(top_lenders_detailed))
                top_lenders_numbers.to_excel(writer, sheet_name=sanitize_sheet_name(f'Section 4 - Top Lenders ({max(years)})'), index=False)
                post_formats.append((sanitize_sheet_name(f'Section 4 - Top Lenders ({max(years)})'), top_lenders_numbers))
        
        # Section 5: county and statewide HHI by year and loan purpose
        counties_meta = (metadata or {}).get('counties') or []
        area = counties_meta[0] if len(counties_meta) == 1 else 'Selected counties'
        market_concentration = report_data.get('market_concentration', [])
        if isinstance(market_concentration, pd.DataFrame):
            market_concentration = market_concentration.to_dict('records')
        hhi_rows = hhi_comparison_rows(market_concentration, report_data.get('market_concentration_state') or [],
                                       years, area)
        if hhi_rows:
            dash_missing(pd.DataFrame(hhi_rows)).to_excel(writer, sheet_name=sanitize_sheet_name('Section 5 - Concentration (HHI)'), index=False)

        # Style the header row for all data sheets (not Methods sheet)
        from openpyxl.styles import NamedStyle
        from openpyxl.styles.numbers import FORMAT_NUMBER, FORMAT_PERCENTAGE
        
        header_fill = PatternFill(start_color='003366', end_color='003366', fill_type='solid')
        header_font = Font(bold=True, color='FFFFFF')
        
        # Number format styles
        integer_format = '#,##0'  # Format: 1,234
        percentage_format = '#,##0.00'  # Format: 12.34
        
        for sheet_name in writer.sheets:
            if sheet_name != 'Methods and Definitions':
                worksheet = writer.sheets[sheet_name]
                if worksheet.max_row > 0:
                    # Style header row
                    for cell in worksheet[1]:
                        cell.fill = header_fill
                        cell.font = header_font
                        cell.alignment = Alignment(horizontal='center', vertical='center')
                    
                    # Apply number formatting to data cells
                    # Get header row to identify column types
                    header_row = worksheet[1]
                    headers = [cell.value for cell in header_row]
                    
                    # Iterate through data rows (skip header row)
                    for row_idx in range(2, worksheet.max_row + 1):
                        for col_idx, header in enumerate(headers, start=1):
                            cell = worksheet.cell(row=row_idx, column=col_idx)
                            
                            # Skip if cell is empty or not a number
                            if cell.value is None:
                                continue
                            
                            # Determine format based on header name and value type
                            header_str = str(header) if header else ''
                            
                            # Get the metric value from first column to determine row type
                            metric_cell = worksheet.cell(row=row_idx, column=1)
                            metric_value = metric_cell.value if metric_cell else ''
                            metric_str = str(metric_value) if metric_value else ''
                            
                            # Special handling for Population Demographics sheet
                            if sheet_name == 'Population Demographics':
                                if isinstance(cell.value, (int, float)):
                                    # Total Population row: format as integer
                                    if 'Total Population' in metric_str:
                                        cell.number_format = integer_format
                                    # All other rows (demographic percentages): format as percentage
                                    elif '(%)' in metric_str:
                                        cell.number_format = percentage_format
                            # A Year column shows 2021, never 2,021.00
                            elif header_str.strip().lower() == 'year':
                                if isinstance(cell.value, (int, float)):
                                    cell.number_format = '0'
                            # Check if it's a percentage column
                            elif '%' in header_str or 'percent' in header_str.lower() or 'Population Share' in header_str:
                                # Format as percentage with 2 decimal places
                                if isinstance(cell.value, (int, float)):
                                    cell.number_format = percentage_format
                            # Dollar amounts in thousands are whole numbers
                            elif header_str.endswith('Amount ($000s)'):
                                if isinstance(cell.value, (int, float)):
                                    cell.number_format = integer_format
                            # Check if it's a year column - format based on row type
                            elif header_str.isdigit() or 'year' in header_str.lower():
                                # Year columns - format based on metric row
                                if isinstance(cell.value, (int, float)):
                                    # If row is "Total Loans" or "Loans", format as integer
                                    if 'Total Loans' in metric_str or metric_str == 'Loans':
                                        cell.number_format = integer_format
                                    else:
                                        # All other rows in year columns are percentages
                                        cell.number_format = percentage_format
                            # Check if it's "Change Over Time" - could be integer or percentage
                            elif 'Change Over Time' in header_str:
                                # Use the metric_str we already determined above
                                # If metric is "Total Loans" or "Loans", it's a count (integer)
                                # Otherwise it's a percentage change
                                if 'Total Loans' in metric_str or metric_str == 'Loans':
                                    if isinstance(cell.value, (int, float)):
                                        cell.number_format = integer_format
                                else:
                                    # Percentage point change
                                    if isinstance(cell.value, (int, float)):
                                        cell.number_format = percentage_format
                            # Check if it's "Net Change" - usually integer
                            elif 'Net Change' in header_str:
                                if isinstance(cell.value, (int, float)):
                                    cell.number_format = integer_format
                            # Check if it's a metric column (first column) - no formatting
                            elif col_idx == 1:
                                pass
                            # Default: if it's a number and not a percentage, format as integer
                            elif isinstance(cell.value, (int, float)):
                                # Check if value looks like a percentage (between 0 and 100, likely decimal)
                                if 0 <= cell.value <= 100 and isinstance(cell.value, float) and cell.value != int(cell.value):
                                    # Likely a percentage value stored as number
                                    cell.number_format = percentage_format
                                else:
                                    # Integer value
                                    cell.number_format = integer_format
        
        # Number formats that keep the page's look for cells written as numbers
        # ("47.3%" shows as 47.3%), written after the generic formatting above.
        for _sheet, _frame in post_formats:
            if _sheet in writer.sheets:
                apply_text_number_formats(writer.sheets[_sheet], _frame)
        if s1_all_groups and s1_name in writer.sheets:
            # (After the generic formats.) Same look as the income sheets: shares and population share as
            # 0.0"%", a share's change in percentage points as +0.0"pp", the Total Loans row as a whole number
            # with its change as a percent change.
            _s1 = writer.sheets[s1_name]
            for _c in range(1, _s1.max_column + 1):
                _h = str(_s1.cell(row=1, column=_c).value or '')
                for _r in range(2, len(demo_table) + 2):
                    _cell = _s1.cell(row=_r, column=_c)
                    if _c == 1 or not isinstance(_cell.value, (int, float)):
                        continue
                    _total = str(_s1.cell(row=_r, column=1).value or '').startswith('Total Loans')
                    if _h.startswith('Change Over Time'):
                        _cell.number_format = '0.0"%"' if _total else PP_FORMAT
                    elif _h == 'Year':
                        continue
                    else:
                        _cell.number_format = '#,##0' if _total else '0.0"%"'
        if block_name in writer.sheets:
            _ws = writer.sheets[block_name]
            for _r in range(2, len(block) + 2):
                for _c in (2, 3, 4):
                    _ws.cell(row=_r, column=_c).number_format = '#,##0'
                _ws.cell(row=_r, column=5).number_format = '0.0"%"'

        # The loan counts block under each share table, after every generic format.
        for _sheet, _n, _frame in _count_blocks:
            if _sheet in writer.sheets:
                _ws = writer.sheets[_sheet]
                _ws.cell(row=_n + 6, column=1, value='Number of loans behind each share')
                dash_missing(_frame).to_excel(writer, sheet_name=_sheet, index=False, startrow=_n + 6)
                for _row in _ws.iter_rows(min_row=_n + 8, max_row=_n + 7 + len(_frame)):
                    for _c in _row[1:]:
                        if isinstance(_c.value, (int, float)) and not isinstance(_c.value, bool):
                            _c.number_format = '#,##0'

        # Section 3: the county comparison, after Section 2, with its own
        # number formats (written after the generic formatting above).
        _after = [i for i, n in enumerate(workbook.sheetnames) if n.startswith(('Section 1', 'Section 2'))]
        write_comparison_sheet(workbook, report_data, (_after[-1] + 1) if _after else len(workbook.sheetnames),
                               sanitize_sheet_name('Section 3 - Comparison'))

        # Year cells are plain years on every sheet.
        for _name in writer.sheets:
            if _name != 'Methods and Definitions':
                fix_year_cells(writer.sheets[_name])

        # Auto-adjust column widths
        for sheet_name in writer.sheets:
            worksheet = writer.sheets[sheet_name]
            for column in worksheet.columns:
                max_length = 0
                column_letter = column[0].column_letter
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width

