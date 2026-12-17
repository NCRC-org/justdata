"""LendSight's plain-dollar LMI definition (Jay, 2026-12-10): the borrower
sentence leads Section 2 Table 1, the tract sentence Table 2, and Methods gets
the paragraph and the metro's counties, on the page, in the PDF and in Excel.
The texts come from the shared lmi_definition module and are stored with the
report as report_data['lmi_definition']."""

from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from reportlab.platypus import paragraph

from justdata.apps.lendsight import lmi_text
from justdata.shared.reporting import lmi_definition as L

ROOT = Path(__file__).resolve().parents[3]
YEARS = [2021, 2025]
ROW = {'msamd': '23224', 'mfi': 165100, 'msa_name': None, 'county': 'Montgomery County', 'state': 'Maryland',
       'cbsa_code': '47900', 'cbsa_name': 'Washington-Arlington-Alexandria, DC-VA-MD-WV', 'metro_micro': '1',
       'other_counties': 2,
       'counties': [{'geoid5': '11001', 'county': 'District of Columbia', 'state': 'District of Columbia'},
                    {'geoid5': '24031', 'county': 'Montgomery County', 'state': 'Maryland'},
                    {'geoid5': '24033', 'county': "Prince George's County", 'state': 'Maryland'}]}


class Done:
    def __init__(self, value):
        self.value = value

    def result(self, timeout=None):
        return self.value


def stored():
    return lmi_text.finish(Done(L.build_info(ROW, '24031', 2025)), YEARS)


def income_rows(prefix):
    names = (['Low to Moderate Income Borrowers', 'Low Income Borrowers', 'Moderate Income Borrowers',
              'Middle Income Borrowers', 'Upper Income Borrowers'] if prefix == 'b' else
             ['Low to Moderate Income Census Tracts', 'Low Income Census Tracts', 'Moderate Income Census Tracts',
              'Middle Income Census Tracts', 'Upper Income Census Tracts'])
    return [{'Metric': n, '2021': '100 (10.0%)', '2025': '120 (12.0%)'} for n in names]


def test_finish_stores_the_texts_and_a_failure_leaves_them_out():
    t = stored()[lmi_text.KEY]
    assert '$165,100 in 2025' in t['borrower'] and 'A borrower is low income at or below 50%' in t['borrower']
    assert t['tract'].startswith("Tract income levels compare each census tract's median family income")
    assert 'Frederick-Gaithersburg-Bethesda, MD metropolitan division' in t['methods']
    assert t['metro_counties'].startswith('The Washington-Arlington-Alexandria, DC-VA-MD-WV metro area includes '
                                          'Montgomery County, MD, the county in this report')

    class Boom:
        def result(self, timeout=None):
            raise RuntimeError('no')
    assert lmi_text.finish(Boom(), YEARS) == {} and lmi_text.finish(None, YEARS) == {}
    assert lmi_text.texts({})['tract'] == '' and lmi_text.start(['A', 'B'], [], 2025) is None


def test_pdf_lead_ins_and_methods_carry_the_text(monkeypatch):
    from justdata.apps.lendsight.pdf_report import generate_lendsight_pdf
    printed = []
    wrap = paragraph.Paragraph.wrap

    def record(self, *args):
        printed.append(self.getPlainText())
        return wrap(self, *args)
    monkeypatch.setattr(paragraph.Paragraph, 'wrap', record)
    report = dict(stored(), income_borrowers=income_rows('b'), income_tracts=income_rows('t'))
    pdf = generate_lendsight_pdf(report, {'counties': ['Montgomery County, Maryland'], 'years': YEARS}, {})
    assert pdf.getvalue().startswith(b'%PDF')
    t = report[lmi_text.KEY]
    text = '\n'.join(printed)
    assert any(t['borrower'] in p and p.startswith('This table shows lending activity by borrower') for p in printed)
    assert any(t['tract'] in p and p.startswith('This table shows lending activity by census tract') for p in printed)
    assert t['methods'] in text and t['metro_counties'] in text


def test_excel_notes_and_methods_carry_the_text(tmp_path):
    from justdata.apps.lendsight.report_builder.excel_export.writer import save_mortgage_excel_report
    path = tmp_path / 'ls.xlsx'
    report = dict(stored(), income_borrowers=pd.DataFrame(income_rows('b')),
                  income_tracts=pd.DataFrame(income_rows('t')), comparison=[{'Metric': 'Total Loans'}],
                  comparison_info={'metro_note': 'Metro: the other 2 counties.'})
    save_mortgage_excel_report(report, str(path), {'years': YEARS, 'counties': ['Montgomery County, Maryland']})
    wb = load_workbook(path)
    t = report[lmi_text.KEY]
    assert wb['Section 2a - Income Borrowers'].cell(row=8, column=1).value == 'Note: ' + t['borrower']
    assert wb['Section 2b - Income Tracts'].cell(row=8, column=1).value == 'Note: ' + t['tract']
    methods = [c.value for c in wb['Methods and Definitions']['B'] if c.value]
    assert t['methods'] in methods and t['metro_counties'] in methods


def test_page_fills_the_lead_ins_and_methods():
    js = (ROOT / 'justdata/shared/web/static/js/lendsight/ls_report.js').read_text(encoding='utf-8')
    assert 'data.lmi_definition' in js and 'lmiDefinition(data);' in js
    assert "'lsIncomeBorrowersTable', t.borrower" in js and "'lsIncomeTractsTable', t.tract" in js
    methods = (ROOT / 'justdata/apps/lendsight/templates/partials/lendsight_methods.html').read_text(encoding='utf-8')
    assert 'id="lsLmiMethods"' in methods and 'id="lsMetroCounties"' in methods


def test_narrative_gets_the_area_figure_as_a_dollar_fact():
    from justdata.apps.lendsight.analysis import build_facts
    import inspect
    assert 'add_lmi_fact(fs, lmi_info(report_data))' in inspect.getsource(build_facts)
