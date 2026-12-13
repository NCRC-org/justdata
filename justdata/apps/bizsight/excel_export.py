# EXPORT STORE: finished PDF, Excel and PowerPoint files are stored and served
# again (shared/reporting/export_store.py). Raise export_store.EXPORT_REVISION
# whenever a change here alters what a downloaded file holds.
#!/usr/bin/env python3
"""
Excel export functionality for BizSight reports.
Creates Excel files with multiple sheets including Notes, all table tabs, and data.
Each tabbed table gets separate sheets (e.g., "County Summary - Number" and "County Summary - Amount").
"""

from justdata.shared.utils.geo_data import place_label
import pandas as pd
from justdata.shared.reporting.area_comparison import ordered_rows
import os
from justdata.shared.utils.report_time import download_stamp
from justdata.shared.utils.report_time import analysis_date, analysis_stamp
from justdata.apps.bizsight.config import BizSightConfig
from typing import Dict, Any, List
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from justdata.shared.utils.no_data import dash_missing
from justdata.shared.utils.excel_columns import YEARS, fix_year_cells, order_columns
from justdata.apps.bizsight.money import AMOUNT_LABEL, raw_frame_to_dollars

DOLLAR_FORMAT = '"$"#,##0'
# Shares are stored on the 0-100 scale, so the format adds a literal percent sign.
SHARE_FORMAT = '0.0"%"'

# The Income Group Codes legend. It restates the code lists in scripts/sync/main.py
# (the sb_county_summary query); tests/apps/bizsight checks the two agree.
INCOME_CODE_LEGEND = (
    ('Low Income', '1, 5, 001-005 or 101'),
    ('Moderate Income', '2, 6-8, 006-008 or 102'),
    ('Middle and Upper Income (combined by NCRC)', '3, 4, 9-13, 009-013, 103 or 104'),
    ('Unknown', '14, 15, 014, 015, 105 or 106'),
)
INCOME_CODE_NOTE = 'A code not listed here counts in no category.'

# Connecticut, as BizSight treats it (the generic note says records are placed by tract).
CT_BIZSIGHT_NOTE = (
    'Connecticut can be analyzed by old county or by planning region. The state abolished county '
    'government in 1960, and the Census Bureau now uses nine planning regions in place of the eight old counties. '
    'Planning region borders do not follow the old county '
    'lines, so a region is not a group of old counties. No figures are allocated between the two.'
)
# Lender amount columns, in whole dollars, and their Excel headers (T6).
LENDER_DOLLAR_HEADERS = {'Amt Total': AMOUNT_LABEL, 'Amt Under 100K': 'Amount under $100K',
                         'Amt 100K 250K': 'Amount $100K-$250K', 'Amt 250K 1M': 'Amount $250K-$1M'}


def _is_dollar_row(label) -> bool:
    label = str(label)
    return '%' not in label and 'amount' in label.lower()


def write_dollar_rows(writer, df: pd.DataFrame, sheet: str, label_col: str):
    """Write a table whose dollar rows ("Total loan amount", "Amount to LMI
    Tracts") hold whole dollars as numbers with a dollar format."""
    dash_missing(df).to_excel(writer, sheet_name=sheet, index=False)
    ws = writer.sheets[sheet]
    for r, label in enumerate(df[label_col].tolist(), start=2):
        if _is_dollar_row(label):
            for c in range(2, len(df.columns) + 1):
                if isinstance(ws.cell(row=r, column=c).value, (int, float)):
                    ws.cell(row=r, column=c).number_format = DOLLAR_FORMAT
        elif '%' in str(label):
            for c in range(2, len(df.columns) + 1):
                v = ws.cell(row=r, column=c).value
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    ws.cell(row=r, column=c).number_format = SHARE_FORMAT
        else:
            # A count of loans: whole numbers with separators.
            for c in range(2, len(df.columns) + 1):
                v = ws.cell(row=r, column=c).value
                if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer():
                    ws.cell(row=r, column=c).number_format = '#,##0'


def write_counts_block(writer, table_df: pd.DataFrame, table_rows, prefix: str, sheet: str, counts):
    """The loans (prefix 'Loans') or dollars (prefix 'Amount') behind each share row, in a second block under
    the table on the same sheet (Jay, 2026-12-13). Share rows lose their "(% of ...)" so each reads as the count
    or the dollars itself; the table's own total row heads the block."""
    import re
    behind = [dict(r, Variable=re.sub(r'\s*\(%[^)]*\)', '', r['Variable'])) for r in (counts or [])
              if str(r.get('Variable', '')).startswith(prefix)]
    if not behind:
        return
    totals = [r for r in table_rows if r.get('Variable', r.get('variable', '')) in ('Total Loans', 'Total loan amount')]
    block = order_columns(pd.DataFrame(totals + behind), ('Variable',), [YEARS])
    top = len(table_df)
    ws = writer.sheets[sheet]
    ws.cell(row=top + 3, column=1, value='Number of loans behind each share' if prefix == 'Loans' else 'Dollars behind each share')
    dash_missing(block).to_excel(writer, sheet_name=sheet, index=False, startrow=top + 3)
    for r, label in enumerate(block['Variable'].tolist(), start=top + 5):
        for c in range(2, len(block.columns) + 1):
            cell = ws.cell(row=r, column=c)
            if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                cell.number_format = DOLLAR_FORMAT if _is_dollar_row(label) else '#,##0'


def write_lender_block(writer, lenders_df: pd.DataFrame, sheet: str, top: int, dollars: bool):
    """The loans (Number sheet) or dollars (Amount sheet) behind the income shares, in a second block under the
    lender table (Jay, 2026-12-13). The size bands already show counts or dollars in the table above, so the
    block carries what the shares sit on: each income group, and the small business column on the Amount sheet."""
    names = [('Low Income', 'Low Income'), ('Moderate Income', 'Moderate Income'), ('Middle or Upper Income', 'Middle or Upper Income')]
    cols = {'Lender Name': lenders_df['Lender Name']}
    if dollars and 'Amtsb Under 1M' in lenders_df.columns:
        cols['Small business (dollars)'] = lenders_df['Amtsb Under 1M']
    for label, key in names:
        src = '_n:' + key + (' Amt %' if dollars else ' %')
        if src in lenders_df.columns:
            cols[label + (' (dollars)' if dollars else ' (loans)')] = lenders_df[src]
    if len(cols) < 2:
        return
    block = pd.DataFrame(cols)
    if dollars and 'Amt Total' in lenders_df.columns:      # same order as the dollar table above
        block = block.loc[pd.to_numeric(lenders_df['Amt Total'], errors='coerce').sort_values(
            ascending=False, na_position='last', kind='stable').index].reset_index(drop=True)
    ws = writer.sheets[sheet]
    ws.cell(row=top + 3, column=1, value='Dollars behind each share' if dollars else 'Number of loans behind each share')
    dash_missing(block).to_excel(writer, sheet_name=sheet, index=False, startrow=top + 3)
    for row in ws.iter_rows(min_row=top + 5, max_row=top + 4 + len(block), min_col=2, max_col=len(block.columns)):
        for cell in row:
            if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                cell.number_format = DOLLAR_FORMAT if dollars else '#,##0'


def write_dollar_columns(writer, df: pd.DataFrame, sheet: str, columns):
    """Write a table whose listed columns hold whole dollars as numbers."""
    dash_missing(df).to_excel(writer, sheet_name=sheet, index=False)
    ws = writer.sheets[sheet]
    for c, name in enumerate(df.columns, start=1):
        if str(name).startswith('Num ') and name not in columns:
            for r in range(2, len(df) + 2):
                if isinstance(ws.cell(row=r, column=c).value, (int, float)):
                    ws.cell(row=r, column=c).number_format = '#,##0'
        if name in columns:
            for r in range(2, len(df) + 2):
                if isinstance(ws.cell(row=r, column=c).value, (int, float)):
                    ws.cell(row=r, column=c).number_format = DOLLAR_FORMAT
        elif '%' in str(name):
            for r in range(2, len(df) + 2):
                v = ws.cell(row=r, column=c).value
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    ws.cell(row=r, column=c).number_format = SHARE_FORMAT


PP_FORMAT = '+0.0"pp";-0.0"pp";0.0"pp"'
PCT_CHANGE_FORMAT = '+0.0"%";-0.0"%";0.0"%"'


def write_comparison(writer, df: pd.DataFrame, sheet: str):
    """Columns in the shared comparison order (never the stored order). Comparison sheet. The change column is labeled per row: share rows
    hold the change of the share in percentage points ("pp", as on the page),
    total rows the relative change in percent. The header drops its "%"."""
    df = pd.DataFrame(ordered_rows(df.to_dict('records')))
    df = df.rename(columns={c: c.replace('% Change', 'Change') for c in df.columns if str(c).startswith('% Change')})
    write_dollar_rows(writer, df, sheet, 'Metric')
    ws = writer.sheets[sheet]
    for c, name in enumerate(df.columns, start=1):
        if str(name).startswith('Change'):
            for r, metric in enumerate(df['Metric'].tolist(), start=2):
                if isinstance(ws.cell(row=r, column=c).value, (int, float)):
                    ws.cell(row=r, column=c).number_format = PP_FORMAT if '%' in str(metric) else PCT_CHANGE_FORMAT


def sanitize_sheet_name(name: str, max_length: int = 31) -> str:
    """
    Sanitize sheet name for Excel compatibility.

    Excel sheet names cannot contain: \\ / ? * [ ]
    And must be <= 31 characters.
    """
    # Remove invalid characters
    invalid_chars = ['\\', '/', '?', '*', '[', ']', ':']
    for char in invalid_chars:
        name = name.replace(char, '_')
    
    # Truncate if too long
    if len(name) > max_length:
        name = name[:max_length]
    
    return name


def save_bizsight_excel_report(analysis_result: Dict[str, Any], output_path: str, metadata: Dict[str, Any] = None):
    """
    Save the BizSight report data to an Excel file with multiple sheets.
    
    Sheets:
    1. Notes (Methods, Definitions, Calculations)
    2. County Summary - Number of Loans (Section 2, Number tab)
    3. County Summary - Amount of Loans (Section 2, Amount tab)
    4. Comparison - Number of Loans (Section 3, Number tab)
    5. Comparison - Amount of Loans (Section 3, Amount tab)
    6. Top Lenders - Number of Loans (Section 4, Number tab)
    7. Top Lenders - Amount of Loans (Section 4, Amount tab)
    8. HHI by Year (Section 5)
    9. Raw Data (if available)
    """
    from openpyxl import Workbook
    
    # Ensure output directory exists
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else '.', exist_ok=True)
    
    # Get data from analysis_result
    county_summary_table = analysis_result.get('county_summary_table', [])
    comparison_table = analysis_result.get('comparison_table', [])
    top_lenders_table = analysis_result.get('top_lenders_table', [])
    hhi_by_year = analysis_result.get('hhi_by_year', [])
    report_data = analysis_result.get('report_data', {})
    aggregate_df = report_data.get('aggregate_data', pd.DataFrame()) if isinstance(report_data, dict) else pd.DataFrame()
    
    # Get metadata
    county_name = metadata.get('county_name', 'Unknown County') if metadata else 'Unknown County'
    state_name = metadata.get('state_name', '') if metadata else ''
    years = (metadata or {}).get('years') or BizSightConfig.SB_YEARS
    years_str = f"{min(years)}-{max(years)}"
    
    # Create Excel writer
    with pd.ExcelWriter(output_path, engine='openpyxl') as writer:
        
        # Get workbook and remove default sheet if it exists
        workbook = writer.book
        if 'Sheet' in workbook.sheetnames:
            workbook.remove(workbook['Sheet'])
        
        # Create Methods & Definitions sheet (first sheet)
        notes_sheet = workbook.create_sheet(sanitize_sheet_name('Methods & Definitions'), 0)
        
        # Prepare notes content
        notes_content = []
        
        notes_content.append(('METHODS AND DEFINITIONS', ''))
        notes_content.append(('', ''))
        
        notes_content.append(('Data Sources', ''))
        notes_content.append(('', 'Community Reinvestment Act (CRA) small business lending disclosure data from the FFIEC, summarized by NCRC by lender, county and year and accessed through NCRC\'s BigQuery data warehouse'))
        notes_content.append(('', 'The area median family income and the dollar cutoffs shown for tract income groups come from the FFIEC census tract file. Which counties form a metro area comes from the CBSA crosswalk.'))
        notes_content.append(('', 'The workbook holds no Section 1071 data and no American Community Survey (ACS) tables.'))
        notes_content.append(('', ''))
        
        notes_content.append(('Report Configuration', ''))
        notes_content.append(('', f'County: {county_name}'))
        if state_name:
            notes_content.append(('', f'State: {state_name}'))
        notes_content.append(('', f'Years: {years_str}'))
        notes_content.append(('', f'Generated: {analysis_stamp(metadata or analysis_result.get("metadata"))}'))
        from justdata.shared.utils.versions import get_version
        notes_content.append(('', f'Application Version: {get_version("bizsight")}'))
        notes_content.append(('', ''))
        
        notes_content.append(('Data Limitations', ''))
        notes_content.append(('', 'The data in this report reflects only lending activity reported by financial institutions subject to CRA reporting requirements.'))
        notes_content.append(('', 'It does not include lending by institutions that are exempt from reporting, nor does it include non-traditional lending sources.'))
        notes_content.append(('', 'Additionally, the data may not capture the full extent of small business lending activity, particularly for very small loans.'))
        notes_content.append(('', 'Important Note: In 2020 and 2021, the Paycheck Protection Program (PPP) significantly impacted small business lending patterns.'))
        notes_content.append(('', ''))
        
        ct_note = (metadata or {}).get('ct_note') or (analysis_result.get('metadata') or {}).get('ct_note')
        if ct_note:
            notes_content.append(('Connecticut', ''))
            notes_content.append(('', ct_note))
            notes_content.append(('', CT_BIZSIGHT_NOTE))
            notes_content.append(('', ''))

        notes_content.append(('Income Classifications', ''))
        notes_content.append(('', 'Low Income: below 50% of Area Median Income (AMI)'))
        notes_content.append(('', 'Moderate Income: 50% to under 80% of AMI'))
        notes_content.append(('', 'Middle Income: 80% to under 120% of AMI'))
        notes_content.append(('', 'Upper Income: 120% of AMI or more'))
        notes_content.append(('', 'LMI (Low-to-Moderate Income): Low and Moderate together, below 80% of AMI'))
        # LMI in dollars and the comparison metro's counties (lmi_definition.py, Jay, 2026-12-10).
        lmi_text = (metadata or {}).get('lmi_definition') or \
            (analysis_result.get('metadata') or {}).get('lmi_definition') or {}
        for key in ('methods', 'metro_counties'):
            if lmi_text.get(key):
                notes_content.append(('', lmi_text[key]))
        notes_content.append(('', ''))
        
        notes_content.append(('Income Group Codes', ''))
        for _label, _codes in INCOME_CODE_LEGEND:
            notes_content.append(('', f'{_label}: {_codes}'))
        notes_content.append(('', INCOME_CODE_NOTE))
        notes_content.append(('', ''))
        
        notes_content.append(('Loan Size Categories', ''))
        notes_content.append(('', 'Under $100K: Loans with original amount < $100,000'))
        notes_content.append(('', '$100K-$250K: Loans with original amount between $100,000 and $250,000'))
        notes_content.append(('', '$250K-$1M: Loans with original amount between $250,000 and $1,000,000'))
        notes_content.append(('', 'Under $1M (SB): Loans to businesses with gross annual revenue of $1 million or less'))
        notes_content.append(('', ''))
        
        notes_content.append(('Market Concentration (HHI)', ''))
        notes_content.append(('', 'Herfindahl-Hirschman Index (HHI): Market concentration measured using the sum of squared market shares.'))
        notes_content.append(('', 'HHI scale ranges from 0 to 10,000:'))
        notes_content.append(('', '  - HHI < 1,500: Low concentration'))
        notes_content.append(('', '  - HHI 1,500-2,500: Moderate concentration'))
        notes_content.append(('', '  - HHI > 2,500: High concentration'))
        notes_content.append(('', 'These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.'))
        notes_content.append(('', 'The bands use the unrounded HHI, so a value shown as 2,500 can be just above or below the line.'))
        notes_content.append(('', 'HHI is calculated using the total dollar amount of loans by all lenders in each year.'))
        notes_content.append(('', 'The statewide HHI applies the same calculation to the same lending data and years across every county in the state.'))
        notes_content.append(('', ''))
        
        notes_content.append(('Calculations', ''))
        notes_content.append(('', 'Percent of loans to income tracts: (Loans in income category / Loans with a tract income classification) × 100'))
        notes_content.append(('', 'Percent of dollars to income tracts: (Dollars in income category / Dollars with a tract income classification) × 100'))
        notes_content.append(('', 'Loans with no tract income classification are left out of every tract income share (county, state, national and lender); totals include them.'))
        notes_content.append(('', 'Amounts are in whole dollars.'))
        notes_content.append(('', ''))
        
        notes_content.append(('Table Descriptions', ''))
        notes_content.append(('', f'Section 2: County Summary - County-level aggregate data for {min(years)}-{max(years)}.'))
        notes_content.append(('', '  - Number of Loans tab: Shows loan counts by category and year.'))
        notes_content.append(('', '  - Amount of Loans tab: Shows loan amounts by category and year.'))
        from justdata.apps.bizsight.report_builder import comparison_wording
        _dc = bool(comparison_table) and not any(str(k).startswith('State (') for k in comparison_table[0])
        _metro = (metadata or {}).get('comparison_metro') if comparison_table and any(
            str(k).startswith('Metro (') for k in comparison_table[0]) else None
        _w = comparison_wording(_dc, _metro, 'DC' if _dc else 'this county')
        notes_content.append(('', f"Section 3: Comparison - Compares {'DC' if _dc else 'county'} {max(years)} data with {_w['areas']}" + (' (DC is its own state).' if _dc else '.')))
        if _w['metro_note']:
            notes_content.append(('', '  - ' + _w['metro_note']))
        notes_content.append(('', '  - ' + _w['scope_note']))
        notes_content.append(('', '  - Number of Loans tab: Loan count comparisons.'))
        notes_content.append(('', '  - Amount of Loans tab: Loan amount comparisons.'))
        notes_content.append(('', f'  - Change Since {min(years)}: for share rows (% of total or % of classified), the change in percentage points (pp); for total rows, the percent change.'))
        notes_content.append(('', f'Section 4: Top Lenders - Lenders for {max(years)} only. Each tab lists every lender, ranked independently by number of loans or by dollar amount. The web report shows the top ten of each ranking. The loan size columns hold counts or dollars; the web report shows them as percentages.'))
        notes_content.append(('', '  - Number of Loans tab: Loan count metrics by lender.'))
        notes_content.append(('', '  - Amount of Loans tab: Loan amount metrics by lender, ranked by total loan amount.'))
        notes_content.append(('', f'Section 5: Market Concentration Trends - HHI by year from {min(years)} to {max(years)}.'))
        notes_content.append(('', ''))
        
        notes_content.append(('How the Report Text Is Written', ''))
        notes_content.append(('', 'This workbook holds the data only. The figures, tables and charts in the report come from public data and NCRC\u2019s own code.'))
        notes_content.append(('', 'The narrative text in the web and PDF report marked \u201cAI-generated text\u201d is written with a woven method. An AI model (Claude Opus 5.5, developed by Anthropic) writes the prose, and every figure, year, lender name, definition and statement of fact in it is filled in by NCRC\u2019s code from the tables.'))
        notes_content.append(('', 'Code then checks each sentence: a figure must sit with the group it belongs to, a word such as \u201cabove\u201d or \u201crose\u201d must match the figures beside it, and the AI\u2019s own words may not add a figure, a cause or a judgment. A second AI model (Claude Haiku 5.5, developed by Anthropic) then reads each narrative beside the figures and statements it was written from, and refuses any sentence they do not support.'))
        notes_content.append(('', 'A narrative that fails either check is written again and told what went wrong, up to six times. If it still fails, the section shows sentences written by code alone, with no mark. The AI never calculates a figure. If the AI is not available, all text is written by code.'))
        notes_content.append(('', 'All data and statistics are sourced from the databases described above.'))
        notes_content.append(('', 'See the report’s Methods section for details.'))
        notes_content.append(('', ''))
        
        notes_content.append(('Data Access', ''))
        notes_content.append(('', 'This workbook holds the report tables: County Summary, Comparison and Top Lenders (each with a Number tab and an Amount tab) and HHI by Year. It is not loan-level or tract-level data.'))
        if not aggregate_df.empty:
            notes_content.append(('', 'A Raw Data sheet adds the county and lender summary the report is built from, with one row per lender, county and year and lending grouped by tract income category. Its tract identifier is built from the county, year and lender, and its tract Census columns are empty.'))
        notes_content.append(('', 'For official CRA data and documentation, visit the appropriate regulatory agency websites.'))
        notes_content.append(('', ''))

        notes_content.append(('Disclaimer', ''))
        notes_content.append(('', 'This report was generated by NCRC\'s JustData BizSight application using publicly available CRA small business lending disclosure data.'))
        notes_content.append(('', 'This analysis is provided for informational purposes and does not constitute legal or financial advice.'))
        notes_content.append(('', ''))
        
        # Write notes content to sheet
        for row_idx, (label, value) in enumerate(notes_content, start=1):
            notes_sheet.cell(row=row_idx, column=1, value=label)
            notes_sheet.cell(row=row_idx, column=2, value=value)
            if label and label.isupper() and not value:  # Headers
                notes_sheet.cell(row=row_idx, column=1).font = Font(bold=True, size=12)
            elif label and not value:  # Section headers
                notes_sheet.cell(row=row_idx, column=1).font = Font(bold=True)
        
        # Adjust column widths
        notes_sheet.column_dimensions['A'].width = 30
        notes_sheet.column_dimensions['B'].width = 80
        
        # Section 2: County Summary - Split into Number and Amount tabs
        if county_summary_table:
            county_df = pd.DataFrame(county_summary_table)
            
            # Separate into number and amount rows
            number_rows = []
            amount_rows = []
            
            for row in county_summary_table:
                var_name = row.get('Variable', row.get('variable', ''))
                if var_name:
                    if 'Total Loans' in var_name or ('Loans' in var_name and 'Amount' not in var_name):
                        number_rows.append(row)
                    elif 'amount' in var_name.lower():
                        amount_rows.append(row)
            
            # County Summary - Number of Loans
            if number_rows:
                number_df = pd.DataFrame(number_rows)
                write_dollar_rows(writer, order_columns(number_df, ('Variable',), [YEARS]), sanitize_sheet_name('County Summary - Number'), 'Variable')
                write_counts_block(writer, number_df, number_rows, 'Loans', sanitize_sheet_name('County Summary - Number'),
                                   analysis_result.get('county_summary_counts'))
            
            # County Summary - Amount of Loans
            if amount_rows:
                amount_df = pd.DataFrame(amount_rows)
                write_dollar_rows(writer, order_columns(amount_df, ('Variable',), [YEARS]), sanitize_sheet_name('County Summary - Amount'), 'Variable')
                write_counts_block(writer, amount_df, amount_rows, 'Amount', sanitize_sheet_name('County Summary - Amount'),
                                   analysis_result.get('county_summary_counts'))

        # Section 3: Comparison Table - Split into Number and Amount tabs
        if comparison_table:
            comparison_df = pd.DataFrame(comparison_table)
            
            # Separate into number and amount rows
            number_rows = []
            amount_rows = []
            
            for row in comparison_table:
                metric = row.get('Metric', row.get('metric', ''))
                if metric:
                    if 'amount' in metric.lower():
                        amount_rows.append(row)
                    else:
                        number_rows.append(row)
            
            # Comparison - Number of Loans
            if number_rows:
                write_comparison(writer, pd.DataFrame(number_rows), sanitize_sheet_name('Comparison - Number'))
            
            # Comparison - Amount of Loans
            if amount_rows:
                write_comparison(writer, pd.DataFrame(amount_rows), sanitize_sheet_name('Comparison - Amount'))
        
        # Section 4: Top Lenders - Split into Number and Amount tabs
        if top_lenders_table:
            lenders_df = pd.DataFrame(top_lenders_table)
            
            # Determine which columns belong to number vs amount
            number_cols = ['Lender Name', 'Num Total', 'Num Under 100K', 'Num 100K 250K', 'Num 250K 1M', 
                          'Numsb Under 1M', 'Low Income %', 'Moderate Income %',
                          'Middle or Upper Income %']
            amount_cols = ['Lender Name', 'Amt Total', 'Amt Under 100K', 'Amt 100K 250K', 
                          'Amt 250K 1M', 'Amtsb Under 1M %', 'Low Income Amt %', 'Moderate Income Amt %', 
                          'Middle or Upper Income Amt %']
            
            # Filter to available columns
            available_cols = lenders_df.columns.tolist()
            number_cols = [col for col in number_cols if col in available_cols]
            amount_cols = [col for col in amount_cols if col in available_cols]
            
            # Top Lenders - Number of Loans
            if number_cols:
                number_df = lenders_df[number_cols].copy()
                write_dollar_columns(writer, number_df, sanitize_sheet_name(f'Top Lenders - Number ({max(years)})'), set())
                write_lender_block(writer, lenders_df, sanitize_sheet_name(f'Top Lenders - Number ({max(years)})'), len(number_df), False)
            
            # Top Lenders - Amount of Loans
            if amount_cols:
                amount_df = lenders_df[amount_cols].copy()
                if 'Amt Total' in amount_df.columns:
                    # The amount sheet ranks lenders by dollars, not by loan count
                    order = pd.to_numeric(amount_df['Amt Total'], errors='coerce').sort_values(
                        ascending=False, na_position='last', kind='stable').index
                    amount_df = amount_df.loc[order].reset_index(drop=True)
                amount_df = amount_df.rename(columns=LENDER_DOLLAR_HEADERS)
                write_dollar_columns(writer, amount_df, sanitize_sheet_name(f'Top Lenders - Amount ({max(years)})'),
                                     set(LENDER_DOLLAR_HEADERS.values()))
                write_lender_block(writer, lenders_df, sanitize_sheet_name(f'Top Lenders - Amount ({max(years)})'), len(amount_df), True)
        
        # Section 5: HHI by Year
        if hhi_by_year:
            hhi_df = pd.DataFrame(hhi_by_year)
            if not hhi_df.empty:
                # Reorder columns if they exist
                preferred_order = ['year', 'hhi_value', 'concentration_level', 'state_name', 'state_hhi_value']
                columns = [col for col in preferred_order if col in hhi_df.columns]
                columns.extend([col for col in hhi_df.columns if col not in columns])
                hhi_df = hhi_df[columns].rename(columns={
                    'year': 'Year', 'hhi_value': 'County HHI', 'concentration_level': 'County concentration',
                    'state_name': 'State', 'state_hhi_value': 'Statewide HHI'})
                dash_missing(hhi_df).to_excel(writer, sheet_name=sanitize_sheet_name('HHI by Year'), index=False)
        
        # Raw Data sheet (if available)
        if not aggregate_df.empty:
            # The raw frame is in thousands of dollars; the sheet is in whole dollars.
            raw_frame_to_dollars(aggregate_df).to_excel(writer, sheet_name=sanitize_sheet_name('Raw Data'), index=False)
        
        # Style the header rows for all data sheets
        header_fill = PatternFill(start_color='552D87', end_color='552D87', fill_type='solid')  # NCRC purple
        header_font = Font(bold=True, color='FFFFFF', size=11)
        header_alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        thin_border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin')
        )
        
        for sheet_name in writer.sheets:
            if sheet_name == 'Methods & Definitions':
                continue  # Skip Methods & Definitions sheet
            
            sheet = writer.sheets[sheet_name]
            
            # Style header row
            for cell in sheet[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = header_alignment
                cell.border = thin_border
            
            # Style data rows with alternating colors
            even_fill = PatternFill(start_color='FAFAFA', end_color='FAFAFA', fill_type='solid')
            for row_idx, row in enumerate(sheet.iter_rows(min_row=2, max_row=sheet.max_row), start=2):
                for cell in row:
                    cell.border = thin_border
                    if row_idx % 2 == 0:  # Even rows
                        cell.fill = even_fill
            
            # Auto-adjust column widths
            for column in sheet.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if cell.value:
                            cell_str = str(cell.value)
                            if len(cell_str) > max_length:
                                max_length = len(cell_str)
                    except:
                        pass
                adjusted_width = min(max(max_length + 2, 10), 50)
                sheet.column_dimensions[column_letter].width = adjusted_width
            
            # Freeze header row
            sheet.freeze_panes = 'A2'
            fix_year_cells(sheet)


def download_excel(analysis_result, metadata):
    """Download Excel file bundled as ZIP."""
    import tempfile
    import zipfile
    import io
    from flask import send_file, jsonify

    try:
        # Create a temporary file for Excel
        tmp_fd, tmp_path = tempfile.mkstemp(suffix='.xlsx')
        os.close(tmp_fd)

        save_bizsight_excel_report(analysis_result, tmp_path, metadata=metadata)

        # Generate filenames
        county_data = metadata.get('county_data', {})
        county_name = metadata.get('county_name') or (place_label(county_data.get('name')) if isinstance(county_data, dict) else str(county_data) if county_data else '') or 'County'
        timestamp = download_stamp()
        from justdata.shared.reporting.export_names import export_filename
        xlsx_filename = export_filename('bizsight', county_name, 'xlsx', stamp=timestamp)
        zip_filename = export_filename('bizsight', county_name, 'zip', stamp=timestamp)

        # Bundle Excel into ZIP
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_path, xlsx_filename)
        zip_buffer.seek(0)

        # Clean up temp file
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

        return send_file(
            zip_buffer,
            as_attachment=True,
            download_name=zip_filename,
            mimetype='application/zip'
        )
    except Exception as e:
        from justdata.shared.utils.error_ref import user_error
        return jsonify({'error': user_error("We couldn't create the Excel export.", exc=e, context='bizsight excel export')[0]}), 500
