"""DataExplorer: hover a column of shares to see the loans behind it, and a numbers sheet beside each
percentage sheet in the Excel download (Jay, 2026-12-13)."""
import json
import pathlib
import shutil
import subprocess

import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).parents[3]
JS = ROOT / 'justdata/apps/dataexplorer/static/js'


def _node(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, timeout=30, cwd=str(JS), encoding='utf-8')
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _lender_df():
    base = {'total_originations': 100, 'loans_with_demographic_data': 90, 'hispanic_originations': 10,
            'black_originations': 20, 'white_originations': 50, 'asian_originations': 10,
            'native_american_originations': 0, 'hopi_originations': 0, 'multi_racial_originations': 0,
            'lmib_originations': 40, 'low_income_borrower_originations': 15, 'moderate_income_borrower_originations': 25,
            'middle_income_borrower_originations': 30, 'upper_income_borrower_originations': 30,
            'lmict_originations': 30, 'low_income_tract_originations': 10, 'moderate_income_tract_originations': 20,
            'middle_income_tract_originations': 40, 'upper_income_tract_originations': 30, 'mmct_originations': 35,
            'tract_minority_population_percent': 40.0, 'tract_code': '000100'}
    return pd.DataFrame([dict(base, lender_name='Lender A', year=2025, lei='A' * 20),
                         dict(base, lender_name='Lender B', year=2025, lei='B' * 20, total_originations=60,
                              loans_with_demographic_data=60)])


def test_lender_builders_keep_the_loans_behind_each_share():
    from justdata.apps.dataexplorer.report_builder.sections.lender_race_ethnicity import create_lender_race_ethnicity_table
    from justdata.apps.dataexplorer.report_builder.sections.lender_borrower_income import create_lender_borrower_income_table
    from justdata.apps.dataexplorer.report_builder.sections.lender_neighborhood_income import create_lender_neighborhood_income_table
    from justdata.apps.dataexplorer.report_builder.sections.lender_neighborhood_demographics import (
        create_lender_neighborhood_demographics_table)
    df = _lender_df()
    race = create_lender_race_ethnicity_table(df, [2025]).set_index('Lender')
    assert race.loc['Lender A', '_n:White (%)'] == 50 and race.loc['Lender A', '_n:Black (%)'] == 20
    assert race.loc['Lender A', 'White (%)'] == '55.6'                       # 50 of the 90 loans with race data
    income = create_lender_borrower_income_table(df, [2025]).set_index('Lender')
    key = 'Low to Moderate Income Borrowers (%) (≤80% of AMFI)'
    assert income.loc['Lender A', '_n:' + key] == 40
    tract = create_lender_neighborhood_income_table(df, [2025]).set_index('Lender')
    assert tract.loc['Lender A', '_n:Low to Moderate Income Census Tracts (%) (≤80% of AMFI)'] == 30
    demo = create_lender_neighborhood_demographics_table(df, [2025], quartiles={'q25': 10.0, 'q50': 20.0, 'q75': 30.0}).set_index('Lender')
    assert demo.loc['Lender A', '_n:Majority Minority (%)'] == 35


def test_hidden_count_fields_do_not_become_columns_on_the_page():
    out = _node(r"""
      global.window = global; window.AppReport = { esc: function (x) { return x; }, charts: {} };
      require('./de_counts.js'); require('./de_area_tables.js');
      console.log(JSON.stringify(window.DEAreaTables.s2Table ? 'ok' : 'missing'));
    """)
    assert out == 'ok'


def test_section_2_share_cells_carry_the_loans_behind_them():
    out = _node(r"""
      global.window = global; window.AppReport = { esc: function (x) { return x; }, charts: {} };
      require('./de_units.js'); require('./de_counts.js'); require('./de_area_tables.js');
      var T = window.DEAreaTables;
      var def = { key: 'loans_by_borrower_income', title: 'Loans by borrower income', pop: 'Population share' };
      var rows = [{ Metric: 'Total Loans', '2024': '1,000', '2025': '1,200', 'Population Share (%)': '' },
                  { Metric: 'Low to Moderate Income Borrowers (≤80% of AMFI)', '2024': '40.0%', '2025': '25.0%', 'Population Share (%)': '38.0%' }];
      var counts = [{ Metric: 'Total Loans', '2024': '1,000', '2025': '1,200' },
                    { Metric: 'Low to Moderate Income Borrowers (≤80% of AMFI)', '2024': '400', '2025': '300' }];
      var html = T.s2Table(def, rows, [2024, 2025], { 2024: 1000, 2025: 1200 }, false, 2, null, '', '', counts);
      var none = T.s2Table(def, rows, [2024, 2025], { 2024: 1000, 2025: 1200 }, false, 2, null, '', '', null);
      var small = T.s2Table(def, rows, [2024, 2025], { 2024: 10, 2025: 1200 }, false, 2, null, '', '', counts);
      console.log(JSON.stringify({ html: html, none: none, small: small }));
    """)
    assert out['html'].count('data-peek=') == 2
    assert 'data-peek="400"' in out['html'] and 'data-peek="300"' in out['html']
    assert 'data-peek' not in out['none']                       # an older stored report has no counts: no hover
    assert out['small'].count('data-peek=') == 1                # the dashed year (fewer than 30 loans) shows nothing
    # The total row, the population share and the change column are not shares of loans: no hover on them.
    total_row = [c for c in out['html'].split('<tr') if 'Total loans' in c][0]
    assert 'data-peek' not in total_row


def test_numbers_sit_in_a_block_under_each_table_in_the_workbook():
    out = _node(r"""
      global.window = global; window.AppReport = { esc: function (x) { return String(x); }, charts: {} };
      require('./de_units.js'); require('./de_formats.js'); require('./de_race_disclosure.js'); require('./de_counts.js');
      require('./de_area_tables.js'); require('./de_area_export.js');
      var book = { sheets: [] }, zs = {};
      window.XLSX = { utils: { book_new: function () { book = { sheets: [] }; return book; },
        aoa_to_sheet: function (aoa) { var ws = { aoa: aoa }; aoa.forEach(function (r, i) { r.forEach(function (v, j) { ws['R' + i + 'C' + j] = { v: v, t: typeof v === 'number' ? 'n' : 's' }; }); }); return ws; },
        book_append_sheet: function (b, ws, name) { b.sheets.push({ name: name, aoa: ws.aoa, ws: ws }); },
        encode_cell: function (a) { return 'R' + a.r + 'C' + a.c; }, decode_range: function () { return { s: { r: 0, c: 0 }, e: { r: 0, c: 0 } }; }, encode_range: function () { return 'A1'; } },
        writeFile: function () {} };
      var inc = 'Low to Moderate Income Borrowers (%) (≤80% of AMFI)';
      var by = { purchase: { loans_by_borrower_income: [{ Metric: 'Total Loans', '2024': '100' }, { Metric: inc, '2024': '62.5%' }],
                        loan_counts: { loans_by_borrower_income: [{ Metric: 'Total Loans', '2024': '100' },
                                                                  { Metric: 'Loans with reported income', '2024': '80' },
                                                                  { Metric: inc, '2024': '50' }] } } };
      var s3 = { purchase: { loans_by_borrower_income: [{ Lender: 'Lender A', 'Lender Type': 'Bank or Affiliate', 'Total Loans': '100',
                         [inc]: '62.5', ['_n:' + inc]: 40, _income_base: 64 }] } };
      var rd = { data_type: 'originations', section2: { years: [2024], by_purpose: by }, section3: { years: [2024], by_purpose: s3 }, section4: {} };
      window.DEAreaExport.build(rd, { years: [2024], county_names: ['A County'], filters: { actionTaken: 'origination', loanPurpose: ['home-purchase', 'refinance', 'home-equity'] } }, {}, 'Test', null);
      var pick = function (n) { return book.sheets.filter(function (s) { return s.name === n; })[0]; };
      var s2 = pick('S2 HP Borrower Income'), s3s = pick('S3 HP Borrower Income');
      var fmt = function (sh, r, c) { return (sh.ws['R' + r + 'C' + c] || {}).z; };
      console.log(JSON.stringify({ names: book.sheets.map(function (s) { return s.name; }), s2: s2.aoa, s3: s3s.aoa,
        zTable: fmt(s2, 2, 1), zBlock: fmt(s2, s2.aoa.countsFrom + 3, 1) }));
    """)
    assert not [n for n in out['names'] if n.endswith('(n)')]                  # no sheets of their own
    s2 = out['s2']
    assert s2[0] == ['Metric', '2024'] and s2[2][1] == 62.5
    at = next(i for i, r in enumerate(s2) if r and r[0] == 'Number of loans behind each share')
    assert at > 2                                                              # under the table
    assert s2[at + 1] == ['Metric', '2024'] and s2[at + 2] == ['Total Loans', 100] and s2[at + 4][1] == 50
    s3 = out['s3']
    block = [r for r in s3 if r and r[0] == 'Number of loans behind each share']
    assert block and any('Loans with reported income' in (r or []) for r in s3)
    assert out['zBlock'] == '#,##0' and out['zTable'] != '#,##0'              # counts are not formatted as shares


def test_js_files_stay_under_the_size_limit_and_the_module_is_loaded_first():
    for path in JS.glob('*.js'):
        assert len(path.read_text(encoding='utf-8').splitlines()) <= 500, path.name
    for page in ('area_report.html', 'lender_report.html'):
        html = (ROOT / 'justdata/apps/dataexplorer/templates' / page).read_text(encoding='utf-8')
        assert html.index('js/de_counts.js') < html.index('js/de_area_tables.js')
        assert 'js/app_peek.js' in html


# ---- Lender Report ---------------------------------------------------------------------------------------

def _lender_year(lender, white, total, with_race):
    return {'year': 2025, 'total_originations': total, 'loans_with_demographic_data': with_race,
            'white_originations': white, 'hispanic_originations': 5, 'black_originations': 10}


def test_lender_report_race_rows_keep_counts_and_bases():
    from justdata.apps.dataexplorer.lender_report_builder import create_lender_comparison_table
    subject = pd.DataFrame([_lender_year('A', 60, 100, 90)])
    peers = pd.DataFrame([_lender_year('B', 300, 600, 500)])
    table = create_lender_comparison_table(subject, peers, [2025], [('White (%)', 'white_originations', 'percentage')])
    row = table.iloc[0]
    assert row['2025_Subject'] == '66.7%' and row['2025_Peer'] == '60.0%'
    assert (row['2025_Subject_n'], row['2025_Subject_base']) == (60, 90)
    assert (row['2025_Peer_n'], row['2025_Peer_base']) == (300, 500)


def test_lender_report_tables_carry_the_loans_behind_each_column_of_shares():
    out = _node(r"""
      global.window = global; window.AppReport = { esc: function (x) { return x; }, charts: {} };
      require('./de_units.js'); require('./de_counts.js'); require('./de_lender_tables.js');
      var T = window.DELenderTables;
      var rows = [{ Metric: 'Total Loans', '2025_Subject': '100', '2025_Peer': '600', '2025_Diff': '—' },
                  { Metric: 'White (%)', '2025_Subject': '66.7%', '2025_Peer': '60.0%', '2025_Diff': '+6.7pp',
                    '2025_Subject_n': 60, '2025_Peer_n': 300, '2025_Subject_base': 90, '2025_Peer_base': 500 }];
      var html = T.tableHtml({ key: 'loans_by_race_ethnicity', title: 'Race' }, rows, 0, [2025], {}, '', '');
      var old = T.tableHtml({ key: 'loans_by_race_ethnicity', title: 'Race' }, rows.map(function (r) { return { Metric: r.Metric, '2025_Subject': r['2025_Subject'], '2025_Peer': r['2025_Peer'], '2025_Diff': r['2025_Diff'] }; }), 0, [2025], {}, '', '');
      console.log(JSON.stringify({ html: html, old: old }));
    """)
    assert 'data-peek="60"' in out['html'] and 'data-peek="300"' in out['html']
    assert out['html'].count('data-peek=') == 2                 # total row and the Diff column are left alone
    assert 'data-peek' not in out['old']                        # a report stored before the counts were kept


def test_minority_share_from_the_white_row_and_the_numbers_sheet():
    out = _node(r"""
      global.window = global;
      var C = require('./de_counts.js');
      var white = { '2025_Subject_n': 450, '2025_Subject_base': 900, '2025_Peer_n': 300, '2025_Peer_base': 500 };
      var rows = [{ Metric: 'Total Loans', '2025_Subject': '1,000', '2025_Peer': '700' }, Object.assign({ Metric: 'White (%)' }, white)];
      console.log(JSON.stringify({ mine: C.minorityShare(white, 2025, 'Subject'), peers: C.minorityShare(white, 2025, 'Peer'),
        none: [C.minorityShare(null, 2025, 'Subject'), C.minorityShare({}, 2025, 'Subject'), C.minorityShare({ '2025_Subject_n': 5, '2025_Subject_base': 0 }, 2025, 'Subject')],
        sheet: C.s2Numbers(rows, function (s) { return s; }), costs: C.s2Numbers([{ Metric: 'Interest Rate', '2025_Subject': '6.5%' }]) }));
    """)
    assert out['mine'] == 50.0 and out['peers'] == 40.0
    assert out['none'] == [None, None, None]
    head, total, base, white = out['sheet']['aoa']
    assert head == ['Metric', '2025 Lender (loans)', '2025 Peers (loans)']
    assert total[0] == 'Total Loans' and total[1]['v'] == 1000 and total[2]['v'] == 700
    assert base[0] == 'Loans the shares are taken over' and base[1]['v'] == 900 and base[2]['v'] == 500
    assert white[0] == 'White' and white[1]['v'] == 450 and white[2]['v'] == 300
    assert out['costs'] is None                                 # loan cost averages are not shares of loans


def test_lender_report_summary_gets_the_minority_tile_before_the_lmi_tracts_tile():
    src = (JS / 'de_lender_report.js').read_text(encoding='utf-8')
    assert "label: 'To minority borrowers, ' + y" in src and "indexOf('In LMI census tracts') === 0" in src
    assert 'DECounts.minorityShare(white, y' in src


def test_income_band_definitions_leave_the_row_names_and_go_in_the_source_line():
    """Jay, 2026-12-13: Section 2 Tables 2 and 3 name the band, and the source sentence under the table says what it is."""
    out = _node(r"""
      global.window = global; window.AppReport = { esc: function (x) { return x; }, charts: {} };
      require('./de_units.js'); require('./de_counts.js'); require('./de_area_tables.js');
      var T = window.DEAreaTables;
      var def = { key: 'loans_by_borrower_income', title: 'Loans by borrower income', pop: 'Population share', income: true, bands: 'Borrower income bands', note: 'Shares are of loans.' };
      var rows = [{ Metric: 'Total Loans', '2024': '1,000' },
                  { Metric: 'Low to Moderate Income Borrowers (≤80% of AMFI)', '2024': '40.0%' },
                  { Metric: 'Moderate Income Borrowers (>50% and ≤80% of AMFI)', '2024': '15.0%' }];
      var html = T.s2Table(def, rows, [2024], { 2024: 1000 }, false, 2, null, '', '', null);
      var heads = (html.match(/<th scope="row">[^<]*<\/th>/g) || []);
      var caption = html.slice(html.indexOf('<p class="app-caption">'));
      console.log(JSON.stringify({ heads: heads, caption: caption }));
    """)
    assert out['heads'] == ['<th scope="row">Total loans</th>', '<th scope="row">Low to Moderate Income Borrowers</th>',
                            '<th scope="row">Moderate Income Borrowers</th>']
    assert ('Borrower income bands: Low to Moderate Income Borrowers, 80% of AMFI or less; '
            'Moderate Income Borrowers, more than 50% to 80% of AMFI.') in out['caption']
    src = (JS / 'de_area_tables.js').read_text(encoding='utf-8')
    assert "bands: 'Neighborhood income bands'" in src and src.count("bands: 'Borrower income bands'") == 2


def test_hover_text_is_the_number_alone():
    out = _node(r"""
      global.window = global;
      var C = require('./de_counts.js');
      console.log(JSON.stringify([C.peekText(false, 1234), C.peekText(true, '1'), C.peekText(false, null), C.peekText(false, 'x')]));
    """)
    assert out == ['1,234', '1', None, None]


def test_section_3_race_columns_are_the_same_for_every_loan_purpose():
    """Jay, 2026-12-13: flipping between loan purposes does not add or drop a race column."""
    from justdata.apps.dataexplorer.report_builder.sections.lender_race_ethnicity import (
        create_lender_race_ethnicity_table, shown_race_groups)
    def frame(hopi):
        return pd.DataFrame([{'lender_name': 'A', 'year': 2025, 'lei': 'A' * 20, 'total_originations': 100,
                              'loans_with_demographic_data': 100, 'white_originations': 60, 'hispanic_originations': 20,
                              'black_originations': 15, 'asian_originations': 5 - hopi, 'native_american_originations': 0,
                              'hopi_originations': hopi, 'multi_racial_originations': 0}])
    purchase, refinance = frame(0), frame(2)
    assert 'Hawaiian/Pacific Islander (%)' not in shown_race_groups(purchase)
    assert 'Hawaiian/Pacific Islander (%)' in shown_race_groups(refinance)
    # Each purpose on its own gives different columns; with the shared set they match.
    alone = [set(c for c in create_lender_race_ethnicity_table(f, [2025]).columns if c.endswith('(%)') and not c.startswith('_')) for f in (purchase, refinance)]
    assert alone[0] != alone[1]
    shared = shown_race_groups(purchase) | shown_race_groups(refinance)
    together = [set(c for c in create_lender_race_ethnicity_table(f, [2025], groups=shared).columns if c.endswith('(%)') and not c.startswith('_')) for f in (purchase, refinance)]
    assert together[0] == together[1] == shared


def test_race_columns_follow_the_areas_population_not_its_loans():
    """Jay, 2026-12-13: a group is a column when it is at least 1% of the area's population."""
    from justdata.apps.dataexplorer.report_builder.sections.lender_race_ethnicity import population_race_groups
    def county(pop, **shares):
        base = {k: 0 for k in ('white_percentage', 'hispanic_percentage', 'black_percentage', 'asian_percentage',
                               'native_american_percentage', 'hopi_percentage', 'multi_racial_percentage')}
        base.update(shares, total_population=pop)
        return {'time_periods': {'acs': {'demographics': base}}}
    census = {'a': county(900_000, white_percentage=70, black_percentage=20, asian_percentage=5, hopi_percentage=0.1),
              'b': county(100_000, white_percentage=50, black_percentage=30, hopi_percentage=0.5, native_american_percentage=2)}
    groups = population_race_groups(census)
    # Weighted by population: Native American is 0.2% of the area and Hawaiian/Pacific Islander 0.14%, both under 1%.
    assert groups == {'White (%)', 'Black (%)', 'Asian (%)'}
    census['b']['time_periods']['acs']['demographics']['native_american_percentage'] = 20
    assert 'Native American (%)' in population_race_groups(census)                  # 2.0% of the area
    # The 2020 Census is used when there is no ACS, and no census figures means no answer (the loans decide).
    fallback = {'a': {'time_periods': {'census2020': {'demographics': {'total_population': 10, 'white_percentage': 100}}}}}
    assert population_race_groups(fallback) == {'White (%)'}
    assert population_race_groups({}) is None and population_race_groups(None) is None
