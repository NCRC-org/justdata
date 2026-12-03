/**
 * DataExplorer Area Report Excel download (SheetJS). Keeps the former page's
 * sheets (Section 1 population, loan purpose and amounts, Section 2 and 3
 * tables by loan purpose, Section 4 HHI, Notes) and adds the loan cost and
 * housing tables the page shows. Built from the report data already on the
 * page. Used by de_area_report.js as window.DEAreaExport.
 */
(function (root) {
  'use strict';

  var PURPOSES = ['all', 'purchase', 'refinance', 'equity'];
  var PURPOSE_LABELS = { all: 'All Loans', purchase: 'Home Purchase', refinance: 'Refinance', equity: 'Home Equity' };

  function sheetName(s) { return String(s).replace(/[\\\/?*\[\]:]/g, ' ').substring(0, 31); }

  /** "1,935" -> 1935, "85.1%" -> 85.1, "$554,232" -> 554232, "-0.4pp" -> -0.4. Anything else unchanged. */
  function cell(v) {
    if (typeof v !== 'string') return v === undefined ? null : v;
    var s = v.trim();
    if (/^[+-]?\$?[\d,]*\.?\d+(%|pp)?$/.test(s)) {
      var n = parseFloat(s.replace(/[$,%]|pp$/g, ''));
      if (!isNaN(n)) return n;
    }
    return v;
  }

  var LEAD = ['Metric', 'Lender', 'year', 'time_period', 'Lender Type', 'Total Loans'];
  function headerRank(k) {
    var i = LEAD.indexOf(k);
    if (i !== -1) return i;
    if (/^\d{4}$/.test(k)) return 10 + Number(k) - 2000;
    if (k.indexOf('Population Share') === 0) return 900;
    if (k.indexOf('Change') === 0) return 901;
    var T = root.DEAreaTables;
    return 200 + (T && T.orderRank ? T.orderRank(k) : 0);
  }

  function rowsToSheet(rows) {
    var X = root.XLSX;
    if (!rows || !rows.length) return X.utils.aoa_to_sheet([['No data available']]);
    // Flask's tojson sorts keys alphabetically, so put the columns back in report order.
    var headers = Object.keys(rows[0]).filter(function (k) { return k.charAt(0) !== '_'; })
      .sort(function (a, b) { return headerRank(a) - headerRank(b); });
    return X.utils.aoa_to_sheet([headers].concat(rows.map(function (r) { return headers.map(function (h) { return cell(r[h]); }); })));
  }

  function add(wb, name, ws) { root.XLSX.utils.book_append_sheet(wb, ws, sheetName(name)); }

  function exportExcel(rd, md, census, geoLine) {
    var X = root.XLSX;
    if (!X) { root.alert('The Excel library did not load. Refresh the page and try again.'); return; }
    md = md || {};
    var wb = X.utils.book_new();

    // Section 1: population (per county and period, as before)
    // County GEOID, not name: metadata.county_names is not in the same order as metadata.counties.
    var pop = [['Population Demographics'], [], ['County GEOID', 'Time Period', 'Total Population', 'White %', 'Black %', 'Hispanic %', 'Asian %', 'Native American %', 'HoPI %', 'Multi-Racial %']];
    Object.keys(census || {}).forEach(function (geoid) {
      var tp = (census[geoid] || {}).time_periods || {};
      Object.keys(tp).forEach(function (k) {
        var d = tp[k].demographics;
        if (!d) return;
        pop.push([geoid, tp[k].year || k, d.total_population || 0, d.white_percentage || 0, d.black_percentage || 0, d.hispanic_percentage || 0,
          d.asian_percentage || 0, d.native_american_percentage || 0, d.hopi_percentage || 0, d.multi_racial_percentage || 0]);
      });
    });
    if (pop.length > 3) add(wb, 'Section 1 - Population', X.utils.aoa_to_sheet(pop));
    if (rd.loan_purpose_over_time) add(wb, 'Section 1 - Loan Purpose', rowsToSheet(rd.loan_purpose_over_time));
    if (rd.loan_amount_purpose_over_time) add(wb, 'Section 1 - Loan Amounts', rowsToSheet(rd.loan_amount_purpose_over_time));
    if (rd.housing_costs && rd.housing_costs.length) add(wb, 'Section 1 - Housing Costs', rowsToSheet(rd.housing_costs));
    if (rd.owner_occupancy && rd.owner_occupancy.length) {
      add(wb, 'Section 1 - Homeownership', rowsToSheet(rd.owner_occupancy.map(function (r) {
        var o = { time_period: r.time_period, year: r.year, owner_occupied_pct_overall: r.owner_occupied_pct_overall };
        Object.keys(r.owner_occupied_by_race || {}).forEach(function (k) { o['owner_occupied_pct_' + k] = r.owner_occupied_by_race[k]; });
        return o;
      })));
    }
    if (rd.housing_units && rd.housing_units.length) add(wb, 'Section 1 - Housing Units', rowsToSheet(rd.housing_units));

    // Section 2
    var s2 = (rd.section2 || {}).by_purpose || {};
    PURPOSES.forEach(function (p) {
      var d = s2[p];
      if (!d) return;
      var L = PURPOSE_LABELS[p];
      if (d.loans_by_race_ethnicity && d.loans_by_race_ethnicity.length) add(wb, 'S2-' + L + '-Race', rowsToSheet(d.loans_by_race_ethnicity));
      if (d.loans_by_borrower_income && d.loans_by_borrower_income.length) add(wb, 'S2-' + L + '-Borrower', rowsToSheet(d.loans_by_borrower_income));
      if (d.loans_by_neighborhood_income && d.loans_by_neighborhood_income.length) add(wb, 'S2-' + L + '-Tract Income', rowsToSheet(d.loans_by_neighborhood_income));
      if (d.loans_by_neighborhood_demographics && d.loans_by_neighborhood_demographics.length) add(wb, 'S2-' + L + '-Tract Demo', rowsToSheet(d.loans_by_neighborhood_demographics));
      if (d.loans_by_loan_costs && d.loans_by_loan_costs.length) add(wb, 'S2-' + L + '-Costs', rowsToSheet(d.loans_by_loan_costs));
    });

    // Section 3
    var s3 = (rd.section3 || {}).by_purpose || {};
    PURPOSES.forEach(function (p) {
      var d = s3[p];
      if (!d) return;
      var L = PURPOSE_LABELS[p];
      if (d.loans_by_race_ethnicity && d.loans_by_race_ethnicity.length) add(wb, 'S3-' + L + '-Lender Race', rowsToSheet(d.loans_by_race_ethnicity));
      if (d.loans_by_borrower_income && d.loans_by_borrower_income.length) add(wb, 'S3-' + L + '-Borrower', rowsToSheet(d.loans_by_borrower_income));
      if (d.loans_by_neighborhood_income && d.loans_by_neighborhood_income.length) add(wb, 'S3-' + L + '-Tract Income', rowsToSheet(d.loans_by_neighborhood_income));
      if (d.loans_by_neighborhood_demographics && d.loans_by_neighborhood_demographics.length) add(wb, 'S3-' + L + '-Tract Demo', rowsToSheet(d.loans_by_neighborhood_demographics));
      var costs = d.loans_by_loan_costs || {};
      if (costs.All && costs.All.length) add(wb, 'S3-' + L + '-Costs', rowsToSheet(costs.All));
    });

    // Section 4
    var hhi = (rd.section4 || {}).hhi_by_year_purpose;
    if (hhi && hhi.length) {
      add(wb, 'Section 4 - HHI', X.utils.aoa_to_sheet([['Year', 'Home Purchase HHI', 'Refinance HHI', 'Home Equity HHI']].concat(hhi.map(function (r) {
        return [r.year, r['Home Purchase'] === undefined ? null : r['Home Purchase'], r.Refinance === undefined ? null : r.Refinance, r['Home Equity'] === undefined ? null : r['Home Equity']];
      }))));
    }

    // Notes
    var ys = (md.years || []).slice().sort();
    var f = md.filters || {};
    var notes = [
      ['AREA REPORT, NOTES AND METHODS'], [],
      ['Geography', geoLine || ''],
      ['Counties', (md.county_names || []).join('; ')],
      ['Years', ys.join(', ')],
      ['Loans counted', f.actionTaken === 'application' ? 'Applications (action taken 1 to 5)' : 'Originations (action taken 1)'],
      ['Generated', new Date().toLocaleString()]
    ];
    if (md.amfi) notes.push(['Area median family income', md.amfi]);
    if (md.minority_population_pct !== null && md.minority_population_pct !== undefined) notes.push(['People of color, share of population', md.minority_population_pct]);
    notes.push([], ['FILTERS'],
      ['Occupancy', [].concat(f.occupancy || []).join(', ')],
      ['Units', f.totalUnits || ''],
      ['Construction', [].concat(f.construction || []).join(', ')],
      ['Loan purpose', [].concat(f.loanPurpose || []).join(', ')],
      ['Loan type', [].concat(f.loanType || []).join(', ')],
      ['Reverse mortgages', f.reverseMortgage === false ? 'Included' : 'Excluded'],
      [], ['METHODS'],
      ['Data', 'HMDA data compiled and maintained in NCRC’s curated databases. Census 2010 and 2020 and ACS 5-year estimates. HUD low and moderate income data and FFIEC AMFI.'],
      ['Section 2', 'All lenders in the selected counties, by year. Race and ethnicity shares are of loans with race and ethnicity data. Groups under 1% of loans are not shown.'],
      ['Section 3', 'The 10 lenders with the most loans in the latest year, chosen separately for each loan purpose. Loans and shares add up all years shown. Loan costs use the latest year.'],
      ['Small numbers', 'The web page does not show shares based on fewer than 30 loans. This workbook keeps every figure so it can be checked. Use small counts with care.'],
      ['Loan costs', 'Averages weighted by loans, counting only loans that report each value. Down payment or equity is averaged over loans that report both property value and loan amount.'],
      ['Home equity', 'HMDA loan purposes 2 and 4 (home improvement and other purpose).'],
      ['HHI', 'Sum of squared lender shares of loan dollar volume, 0 to 10,000. Below 1,500 low, 1,500 to 2,500 moderate, above 2,500 high.'],
      ['Known data issue', 'NCRC’s working copy of HMDA repeats some Connecticut loans under counties in other states for 2018 to 2023. Counts for those years can run high in some counties. 2024 and later are not affected.']);
    var ws = X.utils.aoa_to_sheet(notes);
    ws['!cols'] = [{ wch: 36 }, { wch: 110 }];
    add(wb, 'Notes & Methodology', ws);

    var first = ((md.county_names || [])[0] || 'Area').replace(/[^a-z0-9]/gi, '_');
    var name = md.cbsa_name ? String(md.cbsa_name).split(/[,-]/)[0].replace(/[^a-z0-9]/gi, '_') : first;
    var range = ys.length ? ys[0] + '-' + ys[ys.length - 1] : 'Report';
    X.writeFile(wb, 'Area_Analysis_' + name + '_' + range + '_' + new Date().toISOString().split('T')[0] + '.xlsx');
  }

  root.DEAreaExport = { exportExcel: exportExcel, cell: cell };
})(window);
