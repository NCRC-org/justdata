/**
 * DataExplorer Area Report Excel download (SheetJS), used by de_area_report.js
 * as window.DEAreaExport.
 *
 * Workbook layout (Jay, 2026-12-03):
 *   1. Contents: one clickable line per sheet, with what it holds.
 *   2. Notes & Methods: sources and their years, definitions, methods, how to
 *      cite, and the NCRC contact (research@ncrc.org).
 *   3. The data sheets. Each has a "Back to contents" link to the right of its
 *      table, so the data still starts at A1 and sorts and filters cleanly.
 * Section 3 sheets list every lender in the area (fetched from
 * /api/report/<id>/all-lenders when the button is clicked); the web page shows
 * the top 10. If that request fails, the sheets fall back to the top 10 and say so.
 */
(function (root) {
  'use strict';

  var U = root.DEUnits || (typeof require === 'function' ? require('./de_units.js') : null);
  var RD = root.DERaceDisclosure || (typeof require === 'function' ? require('./de_race_disclosure.js') : null);
  var C = root.DECounts || (typeof require === 'function' ? require('./de_counts.js') : null);
  // Sheets follow the loan purposes chosen (DEUnits.purposeViews): no empty or repeated purpose sheets.
  var SHORT = { purchase: 'HP', refinance: 'Refi', equity: 'HE' };
  var WORDS = { purchase: 'home purchase', refinance: 'refinance', equity: 'home equity' };
  var HHI_KEYS = { purchase: 'Home Purchase', refinance: 'Refinance', equity: 'Home Equity' };
  var APPS = false;   // set per workbook in build() and notesAoa(); every label goes through unitText

  function unitText(s) { return U.t(APPS, s); }
  var PV = { views: [] };   // the purpose views of the workbook being built (set in build)
  /** The purpose a view stands for. A stored report that holds only the old combined view writes it as the one purpose chosen. */
  function viewPurpose(key) { return (PV.views.filter(function (v) { return v.key === key; })[0] || {}).purpose || null; }
  /** Sheet name part for a view: HP, Refi or HE. There is no combined view. */
  function viewShort(key) { var p = viewPurpose(key); return p ? SHORT[p] : 'Purpose'; }
  /** Words for a view in sheet descriptions: the purpose's name. */
  function viewWords(key) { var p = viewPurpose(key); return p ? WORDS[p] : 'the loan purpose chosen'; }
  var CONTACT_EMAIL = 'research@ncrc.org';

  function sheetName(s) { return String(s).replace(/[\\\/?*\[\]:]/g, ' ').substring(0, 31); }

  /** "1,935" -> 1935, "85.1%" -> 85.1, "$554,232" -> 554232, "-0.4pp" -> -0.4, "N/A" -> blank. */
  function cell(v) {
    if (v === undefined || v === null) return null;
    if (typeof v !== 'string') return v;
    var s = v.trim();
    if (s === '' || s === 'N/A' || s === 'n/a' || s === '—') return null;
    if (/^[+-]?\$?[\d,]*\.?\d+(%|pp)?$/.test(s)) {
      var n = parseFloat(s.replace(/[$,%]|pp$/g, ''));
      if (!isNaN(n)) return n;
    }
    return v;
  }

  function round(v, places) {
    if (typeof v !== 'number' || !isFinite(v)) return v === undefined ? null : v;
    var f = Math.pow(10, places);
    return Math.round(v * f) / f;
  }

  var LEAD = ['Metric', 'Lender', 'Period', 'Lender Type', 'Total Loans'];
  function headerRank(k) {
    var i = LEAD.indexOf(k);
    if (i !== -1) return i;
    if (/^\d{4}$/.test(k)) return 10 + Number(k) - 2000;
    if (k.indexOf('Population Share') === 0) return 900;
    if (k.indexOf('Change') === 0) return 901;
    if (k.indexOf('Income Not Reported') === 0) return 899;
    var T = root.DEAreaTables;
    return 200 + (T && T.orderRank ? T.orderRank(k) : 0);
  }

  /** Rows (objects) to an array of arrays, columns in report order. extra: {header: fn(row)}. */
  function rowsToAoa(rows, extra) {
    if (!rows || !rows.length) return [['No data available']];
    var headers = Object.keys(rows[0]).filter(function (k) { return k.charAt(0) !== '_'; });
    Object.keys(extra || {}).forEach(function (h) { if (headers.indexOf(h) === -1) headers.push(h); });
    headers.sort(function (a, b) { return headerRank(a) - headerRank(b); });
    // Headers and the Metric column's total row say applications when applications were chosen.
    return [headers.map(unitText)].concat(rows.map(function (r) {
      return headers.map(function (h) {
        var v = cell(extra && extra[h] && r[h] === undefined ? extra[h](r) : r[h]);
        return h === 'Metric' && v === 'Total Loans' ? unitText(v) : v;
      });
    }));
  }

  /**
   * Section 2 Costs sheet: the page's table plus the same context cues. A Nationally column
   * (same filters, latest year), a row with the loans each year's average rests on, and the
   * caution note when either end year of the change has fewer than DEAreaTables.CAUTION_BASE loans.
   */
  function costsAoa(d, section2, view) {
    var aoa = rowsToAoa(d.loans_by_loan_costs);
    var T = root.DEAreaTables;
    if (!T || !T.basesFrom || aoa.length < 2) return aoa;
    var head = aoa[0].slice();
    var years = head.filter(function (h) { return /^\d{4}$/.test(h); }).map(Number);
    var bases = T.basesFrom(d.loans_by_race_ethnicity, years);
    var nat = T.nationalFor(section2.national_costs, view);
    if (nat) {
      aoa[0].push(unitText('Nationally, ' + nat.year));
      d.loans_by_loan_costs.forEach(function (r, i) { aoa[i + 1].push(cell(nat.values[r.Metric] || null)); });
    }
    var counts = head.map(function (h, i) { return i === 0 ? unitText('Loans counted') : (/^\d{4}$/.test(h) ? bases[h] : null); });
    if (nat) counts.push(nat.loans);
    aoa.push(counts);
    var hasChange = head.some(function (h) { return h.indexOf('Change') === 0; });
    if (hasChange && years.length > 1 && T.cautionChange(bases, years)) {
      aoa.push([], [unitText('Based on fewer than ' + T.CAUTION_BASE + ' loans in at least one year. A few large loans can move these averages a lot, so treat the change with caution.')]);
    }
    if (nat) aoa.push([], [unitText('Nationally is the same average for loans nationwide in ' + nat.year + ' with this report’s filters, for the same loan purpose as the table, as a reference for what is typical.')]);
    return aoa;
  }

  // ---- Section 1 helpers: readable headers and periods --------------------

  var S1_HEADERS = {
    median_home_value: 'Median home value', median_household_income: 'Median household income',
    median_owner_costs: 'Median monthly owner costs', median_rent: 'Median monthly rent',
    owner_cost_burden_pct: 'Owners paying 30% or more of income (%)', rental_burden_pct: 'Renters paying 30% or more of income (%)',
    owner_occupied_pct_overall: 'All households (%)', owner_occupied_pct_white: 'White households (%)',
    owner_occupied_pct_black: 'Black households (%)', owner_occupied_pct_hispanic: 'Hispanic households (%)',
    owner_occupied_pct_asian: 'Asian households (%)', owner_occupied_pct_multi: 'Multiracial households (%)',
    owner_occupied_pct_native: 'Native American households (%)', owner_occupied_pct_hopi: 'Hawaiian or Pacific Islander households (%)',
    total_units: 'Housing units', pct_1_4_units: 'In buildings with 1 to 4 units (%)', pct_5_plus_units: 'In buildings with 5 or more units (%)',
    pct_manufactured_mobile: 'Manufactured or mobile homes (%)', pct_1_4_owner_occupied: 'Occupied 1 to 4 unit homes that are owner-occupied (%)'
  };

  /** "acs_2006_2010" -> "ACS 2006 to 2010"; "acs_recent" with year "2024 ACS" -> "ACS 2020 to 2024". */
  function acsPeriod(timePeriod, year) {
    var m = /^acs_(\d{4})_(\d{4})$/.exec(timePeriod || '');
    if (m) return 'ACS ' + m[1] + ' to ' + m[2];
    var y = parseInt(String(year || ''), 10);
    return y ? 'ACS ' + (y - 4) + ' to ' + y : String(year || timePeriod || '');
  }

  function section1Aoa(rows) {
    if (!rows || !rows.length) return [['No data available']];
    var keys = Object.keys(rows[0]).filter(function (k) { return k !== 'year' && k !== 'time_period' && k.charAt(0) !== '_'; });
    var order = Object.keys(S1_HEADERS);
    keys.sort(function (a, b) { return (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99); });
    return [['Period'].concat(keys.map(function (k) { return S1_HEADERS[k] || k; }))].concat(rows.map(function (r) {
      return [acsPeriod(r.time_period, r.year)].concat(keys.map(function (k) {
        var v = cell(r[k]);
        return /pct/.test(k) ? round(v, 1) : (typeof v === 'number' ? round(v, 0) : v);
      }));
    }));
  }

  var HOME_RACES = [['white', 'White'], ['black', 'Black'], ['hispanic', 'Hispanic'], ['asian', 'Asian'],
    ['native_american', 'Native American'], ['hopi', 'Hawaiian or Pacific Islander'], ['multi', 'Multiracial']];

  /** Homeownership by race and ethnicity: one column per group (the groups the web table shows: at least 1% of the
   *  population), read from the nested owner_occupied_by_race values. */
  function homeownershipAoa(rows) {
    if (!rows || !rows.length) return [['No data available']];
    var shares = (rows[rows.length - 1] || {}).population_shares || {};
    var races = HOME_RACES.filter(function (k) {
      return (shares[k[0]] || 0) >= 1 && rows.some(function (r) { return (r.owner_occupied_by_race || {})[k[0]] !== undefined; });
    });
    return [['Period', 'All households (%)'].concat(races.map(function (k) { return k[1] + ' households (%)'; }))].concat(rows.map(function (r) {
      return [acsPeriod(r.time_period, r.year), round(cell(r.owner_occupied_pct_overall), 1)].concat(races.map(function (k) {
        var v = (r.owner_occupied_by_race || {})[k[0]];
        return round(cell(v === undefined ? null : v), 1);
      }));
    }));
  }

  function populationPeriod(label) {
    var s = String(label || '');
    if (/census/i.test(s)) return s.replace(/(\d{4}).*/, '$1 Census');
    var y = parseInt(s, 10);
    return y ? 'ACS ' + (y - 4) + ' to ' + y : s;
  }

  function latestAcsYear(census) {
    var best = 0;
    Object.keys(census || {}).forEach(function (g) {
      var tp = (census[g] || {}).time_periods || {};
      Object.keys(tp).forEach(function (k) {
        var s = String(tp[k].year || k);
        if (/acs/i.test(s)) { var y = parseInt(s, 10); if (y > best) best = y; }
      });
    });
    return best || null;
  }

  // ---- Notes & Methods ----------------------------------------------------

  function yearRange(ys) {
    ys = (ys || []).slice().sort();
    return ys.length ? ys[0] + (ys.length > 1 ? ' to ' + ys[ys.length - 1] : '') : '';
  }

  function notesAoa(md, geoLine, census, s3Scope, raceNote) {
    var ys = (md.years || []).slice().sort();
    var f = md.filters || {};
    APPS = U.isApplications(null, md);
    var R = root.DEAreaReport || {};
    var acsY = latestAcsYear(census);
    var acs = acsY ? (acsY - 4) + ' to ' + acsY : 'the latest release';
    var hmdaYears = yearRange(ys);
    // The workbook can cover more years than the page (md.page_years, set in build()).
    var pageYs = (md.page_years || ys).slice().sort();
    var pageYears = yearRange(pageYs);
    var longer = pageYs.length < ys.length;
    var rows = [
      ['AREA REPORT: NOTES AND METHODS'], [],
      ['Report', 'DataExplorer Area Report, JustData, National Community Reinvestment Coalition (NCRC)'],
      ['Geography', geoLine || ''],
      ['Counties', (md.county_names || []).join('; ')],
      ['Years', hmdaYears],
      ['Loans counted', f.actionTaken === 'application' ? 'Applications (action taken 1 to 5)' : 'Originations (action taken 1)'],
      ['HMDA filters', (R.filtersText && R.filtersText(f)) || ''],
      ['Generated', root.DETime ? root.DETime.etStamp(md.generated_at) : ''],
      [],
      ['SOURCES'],
      ['Mortgage lending', 'Home Mortgage Disclosure Act (HMDA) loan records, ' + hmdaYears + ', from NCRC’s curated HMDA database. Tract income and minority fields are the FFIEC census tract values that come with the HMDA records.'],
      ['Population', 'U.S. Census Bureau, 2010 Census (Summary File 1) and 2020 Census (redistricting data file, PL 94-171, tables P1 and P2), all persons of all ages; American Community Survey (ACS) 5-year estimates, ' + acs + '.'],
      ['Housing', 'ACS 5-year estimates for 2006 to 2010, 2016 to 2020 and ' + acs + '. Medians for one county are the published Census medians. For several counties they are calculated from the combined distribution of households, homes or rents across the selected counties.'],
      ['Income benchmarks', 'Borrower income bands use the FFIEC area median family income (AMFI). Population shares by income band use HUD low and moderate income summary data (based on ACS 2016 to 2020). HUD sets its own income limits by household size, so these shares are not measured against the FFIEC area median used for the lending shares. Compare them with care in high-income areas.'],
      ['Tract population', 'FFIEC census tract file (total persons and minority share by tract).'],
      ['Lender type', 'NCRC’s reviewed HMDA lender table (one label per lender, revised November 2026).'],
      [],
      ['DEFINITIONS'],
      ['Low income', '50% of AMFI or less (borrowers) or a tract median family income of 50% of AMFI or less (tracts).'],
      ['Moderate income', 'More than 50% and up to 80% of AMFI.'],
      ['Middle income', 'More than 80% and up to 120% of AMFI.'],
      ['Upper income', 'More than 120% of AMFI.'],
      ['LMI', 'Low and moderate income together, 80% of AMFI or less.'],
      ['Income not reported', 'Loans with borrower income left blank or reported as zero or less. These loans are left out of borrower income shares and stay in Total Loans.'],
      ['Hispanic', 'Borrowers who reported Hispanic or Latino ethnicity, whatever race they reported.'],
      ['Race groups', 'Non-Hispanic borrowers by their first reported race. Multiracial: non-Hispanic borrowers who reported two or more main race groups.'],
      ['Majority-minority tracts', 'Tracts where people of color are at least half the population.'],
      ['Minority quartiles', 'Tracts are placed in four bands by the 25th, 50th and 75th percentile of minority population share; tracts with the same share stay together, so the bands can differ in size. The cutoffs come from the selected area, and each column header shows them.'],
      ['Home purchase', 'HMDA loan purpose 1.'],
      ['Refinance', 'HMDA loan purposes 31 and 32 (refinance and cash-out refinance).'],
      ['Home equity', 'HMDA loan purposes 2 and 4 (home improvement and other purpose).'],
      ['Bank or Affiliate', 'A bank or thrift, or a nonbank lender wholly owned by a bank or bank holding company.'],
      ['Credit Union', 'A credit union, a lender the NCUA regulates or a lender owned by credit unions.'],
      ['Mortgage Company', 'Any other lender, including builder-owned and independent lenders.'],
      [],
      ['METHODS'],
      ['Section 2', 'Every lender in the selected counties, by year. Race and ethnicity shares are of loans with race and ethnicity data. Borrower income shares are of loans that reported an income above zero and fall in an income group; the note under each borrower income sheet gives how many loans were left out. A report whose data lacks the reported-income counts uses all loans as the base.'],
      ['Race and ethnicity data', RD.METHODS],
      ['Section 3', s3Scope + ' Lenders are identified by LEI, so a lender that changed its name is counted under its latest name for every year. Lenders that share a name are numbered in LEI order. Loans and shares add up ' + (longer ? 'the years on the web page, ' + pageYears : 'all years shown') + '. Loan costs use the latest year. Lenders with the same loan count are ordered by LEI and then by lender name.'],
      ['Small numbers', 'The web page does not show a share based on fewer than 30 loans. This workbook keeps every figure so it can be checked. Use small counts with care.'],
      ['Loan costs', 'Averages weighted by loans, counting only loans that report each value. Down payment or equity is averaged over loans that report both property value and loan amount. Averages count every loan that reports the value, including values of zero. Lenders that are exempt from reporting a cost leave it blank, and blank values are not counted. A blank means no loans reported the value. When either end year of the change rests on fewer than 50 loans, the Costs sheet says so, because a few large loans can move these averages a lot. The Nationally column is the same average for the whole nation with the same filters and the same loan purpose in the latest year.'],
      ['HHI', 'The sum of each lender’s squared share of the area’s loan dollar volume, from 0 to 10,000. Below 1,500 is low concentration, 1,500 to 2,500 moderate and above 2,500 high. These bands follow the 2010 DOJ and FTC Horizontal Merger Guidelines.'],
      ['Connecticut', 'This report uses Connecticut’s nine planning regions in place of its eight former counties. The Census Bureau has treated planning regions as the state’s county equivalents since 2022, and mortgage and branch data have reported them since 2024. Records from earlier years are placed in a planning region by census tract. About 0.1% of Connecticut loans from 2018 to 2023 have a census tract that cannot be placed in a planning region. Those loans are counted in nationwide totals only.'],
      ['Connecticut housing', 'Where a Connecticut planning region is in the report, a blank housing figure means the Census Bureau did not publish it for planning regions in that period. Counts for 2016 to 2020 are the sum of the region’s census tracts. Medians cannot be added up, so they are blank before 2022. The 2006 to 2010 ACS uses older census tracts that cannot be placed in a planning region, so that period is blank. No change is computed from a blank figure.'],
      [],
      ['HOW TO CITE'],
      ['Citation', 'National Community Reinvestment Coalition, JustData DataExplorer Area Report: ' + (geoLine || '') + ', ' + hmdaYears + '. Generated ' + (root.DETime ? root.DETime.etDate(md.generated_at) : '') + '.'],
      [],
      ['CONTACT'],
      ['Questions', 'NCRC Research, ' + CONTACT_EMAIL],
      ['NCRC', 'National Community Reinvestment Coalition, Washington, DC, ncrc.org']
    ];
    // Every label and note says applications when applications were chosen.
    rows = rows.map(function (r) { return r.map(function (c) { return typeof c === 'string' ? unitText(c) : c; }); });
    // These two rows are written after the unit wording is applied: the code 5 figure counts originations.
    var at = rows.map(function (r) { return r[0]; }).indexOf('Home equity') + 1;
    rows.splice(at, 0,
      ['Loan purpose 5', 'Loans with no applicable loan purpose (HMDA code 5) are not included. There were about 1,100 such originations nationwide in 2025, under 0.02% of the total.']);
    if (raceNote) {
      var g = rows.map(function (r) { return r[0]; }).indexOf('Race and ethnicity data');
      rows.splice(g + 1, 0, ['Groups shown', unitText(raceNote)]);
    }
    var m = rows.map(function (r) { return r[0]; }).indexOf('Section 2');
    rows.splice(m + 1, 0, [unitText('Loan purpose sheets'), 'Sections 2 and 3 have one set of sheets for each loan purpose chosen (home purchase, refinance, home equity). There are no combined sheets, because shares, rates and rankings for different purposes should not be pooled.']);
    if (longer) {
      var y = rows.map(function (r) { return r[0]; }).indexOf('Years') + 1;
      rows.splice(y, 0, ['Web page years', 'This workbook covers ' + hmdaYears + '. The web page shows the latest ' + pageYs.length + ' years, ' + pageYears + '.']);
      m = rows.map(function (r) { return r[0]; }).indexOf('Section 2');
      rows.splice(m + 1, 0, ['Workbook years', 'The Section 1 lending charts and the Section 2 and Section 4 sheets cover every year from ' + hmdaYears +
        ', so their Change columns run from ' + ys[0] + ' to ' + ys[ys.length - 1] + '. Population shares and the minority quartile cutoffs are the same as on the web page, ' +
        'so the tract groups do not change by year. Section 3 sheets add up the web page years, ' + pageYears + '.']);
      m = rows.map(function (r) { return r[0]; }).indexOf('Workbook years');
      rows.splice(m + 1, 0, ['Loan costs by year', unitText('Averages count every loan that reports the value, including values of zero. Lenders that are exempt from reporting a cost leave it blank, and blank values are not counted.')]);
    }
    return rows;
  }

  // ---- Workbook assembly --------------------------------------------------

  function linkCell(text, target) {
    return { t: 's', v: text, l: { Target: "#'" + target.replace(/'/g, "''") + "'!A1", Tooltip: 'Go to ' + target } };
  }

  /** Put a "Back to contents" link one column to the right of the table's first row. */
  function addBackLink(ws, aoa) {
    var X = root.XLSX;
    var cols = aoa.reduce(function (m, r) { return Math.max(m, r.length); }, 1);
    var addr = X.utils.encode_cell({ r: 0, c: cols + 1 });
    ws[addr] = linkCell('Back to contents', 'Contents');
    var range = X.utils.decode_range(ws['!ref'] || 'A1');
    range.e.c = Math.max(range.e.c, cols + 1);
    ws['!ref'] = X.utils.encode_range(range);
  }

  /**
   * The workbook covers more years than the page when the report stored them (excel_years.py):
   * the Section 1 lending charts, Section 2 tables and Section 4 HHI come from `excel`, Section 3
   * and the national loan costs reference stay as on the page.
   */
  function withExcelYears(rd, md, excel) {
    if (!excel || !excel.years || !excel.years.length) return { rd: rd, md: md };
    var s2 = Object.assign({}, excel.section2 || {}, { national_costs: (rd.section2 || {}).national_costs });
    return {
      rd: Object.assign({}, rd, { loan_purpose_over_time: excel.loan_purpose_over_time, loan_amount_purpose_over_time: excel.loan_amount_purpose_over_time,
        section2: s2, section4: excel.section4 || rd.section4 }),
      md: Object.assign({}, md, { years: excel.years, page_years: excel.page_years || md.years })
    };
  }

  function build(rd, md, census, geoLine, allLenders, excel) {
    var X = root.XLSX;
    md = md || {};
    var wx = withExcelYears(rd, md, excel);
    rd = wx.rd;
    md = wx.md;
    APPS = U.isApplications(rd, md);
    var s2all = (rd.section2 || {}).by_purpose || {}, s3all = (rd.section3 || {}).by_purpose || {};
    var pv = U.purposeViews(APPS, (md.filters || {}).loanPurpose, Object.keys(s2all).length ? Object.keys(s2all) : Object.keys(s3all));
    PV = pv;
    var chosen = pv.chosen, VIEWS = pv.views.map(function (v) { return v.key; });
    // Charts and HHI hold only the purposes chosen.
    var keepPurposes = function (rows) {
      return (rows || []).map(function (r) {
        var o = { year: r.year };
        chosen.forEach(function (k) { o[HHI_KEYS[k]] = r[HHI_KEYS[k]]; });
        return o;
      });
    };
    var sheets = [];   // {name, desc, aoa, cols}
    function push(name, desc, aoa, cols) { sheets.push({ name: sheetName(name), desc: unitText(desc), aoa: aoa, cols: cols }); }

    // Section 1
    var popRows = [['County GEOID', 'Period', 'Population (all ages)', 'White (%)', 'Black (%)', 'Hispanic (%)', 'Asian (%)', 'Native American (%)', 'Hawaiian or Pacific Islander (%)', 'Multiracial (%)']];
    Object.keys(census || {}).forEach(function (geoid) {
      var tp = (census[geoid] || {}).time_periods || {};
      Object.keys(tp).forEach(function (k) {
        var d = tp[k].demographics;
        if (!d) return;
        popRows.push([geoid, populationPeriod(tp[k].year || k), d.total_population === undefined ? null : d.total_population]
          .concat(['white_percentage', 'black_percentage', 'hispanic_percentage', 'asian_percentage', 'native_american_percentage', 'hopi_percentage', 'multi_racial_percentage']
            .map(function (f) { return round(d[f] === undefined ? null : d[f], 1); })));
      });
    });
    if (popRows.length > 1) push('S1 Population', 'Section 1. Population by race and ethnicity, by county and period.', popRows);
    if (rd.loan_purpose_over_time) push('S1 Loan Purpose', 'Section 1. Originations by loan purpose and year.', rowsToAoa(keepPurposes(rd.loan_purpose_over_time)));
    if (rd.loan_amount_purpose_over_time) push('S1 Loan Amounts', 'Section 1. Dollar volume by loan purpose and year.', rowsToAoa(keepPurposes(rd.loan_amount_purpose_over_time)));
    if (rd.housing_costs && rd.housing_costs.length) push('S1 Housing Costs', 'Section 1. Housing costs and cost burden.', section1Aoa(rd.housing_costs));
    if (rd.owner_occupancy && rd.owner_occupancy.length) push('S1 Homeownership', 'Section 1. Homeownership by race and ethnicity.', homeownershipAoa(rd.owner_occupancy));
    if (rd.housing_units && rd.housing_units.length) push('S1 Housing Units', 'Section 1. Housing units by structure type.', section1Aoa(rd.housing_units));

    // Section 2
    var s2 = (rd.section2 || {}).by_purpose || {};
    var S2 = [['loans_by_race_ethnicity', 'Race', 'loans by borrower race and ethnicity'],
      ['loans_by_borrower_income', 'Borrower Income', 'loans by borrower income'],
      ['loans_by_neighborhood_income', 'Tract Income', 'loans by neighborhood (tract) income'],
      ['loans_by_neighborhood_demographics', 'Tract Demo', 'loans by neighborhood demographics'],
      ['loans_by_loan_costs', 'Costs', 'average loan costs']];
    VIEWS.forEach(function (p) {
      var d = s2[p];
      if (!d) return;
      S2.forEach(function (t) {
        // The race sheet holds every group, however small; the page hides groups under 1% of loans.
        var rows = t[0] === 'loans_by_race_ethnicity' && d.loans_by_race_ethnicity_all && d.loans_by_race_ethnicity_all.length ? d.loans_by_race_ethnicity_all : d[t[0]];
        if (rows && rows.length) {
          var aoa = t[0] === 'loans_by_loan_costs' ? costsAoa(d, rd.section2 || {}, p) : rowsToAoa(rows);
          if (t[0] === 'loans_by_race_ethnicity' && d.race_disclosure && d.race_disclosure.text) aoa.push([], [unitText(d.race_disclosure.text)]); if (t[0] === 'loans_by_borrower_income' && d.income_exclusion_note) aoa.push([], [unitText(d.income_exclusion_note)]);
          // The numbers behind the shares, in a second block under the table (Jay, 2026-12-13).
          var nums = (d.loan_counts || {})[t[0]];
          if (nums && nums.length) C.appendBlock(aoa, rowsToAoa(nums), unitText('Number of loans behind each share'));
          push('S2 ' + viewShort(p) + ' ' + t[1], 'Section 2, ' + viewWords(p) + ': ' + t[2] + ', by year.', aoa);
        }
        if (t[0] === 'loans_by_race_ethnicity') {
          var block = RD.block(d.race_disclosure, unitText);
          if (block) push('S2 ' + viewShort(p) + ' No Race Data', 'Section 2, ' + viewWords(p) + ': loans without race and ethnicity data, by year.', block);
        }
      });
    });

    // Section 3: every lender when the full tables arrived, else the top 10
    var s3 = (rd.section3 || {}).by_purpose || {};
    var full = allLenders || {};
    var gotAll = Object.keys(full).length > 0;
    var S3 = [['loans_by_race_ethnicity', 'Race', 'lenders by borrower race and ethnicity'],
      ['loans_by_borrower_income', 'Borrower Income', 'lenders by borrower income'],
      ['loans_by_neighborhood_income', 'Tract Income', 'lenders by neighborhood (tract) income'],
      ['loans_by_neighborhood_demographics', 'Tract Demo', 'lenders by neighborhood demographics']];
    VIEWS.forEach(function (p) {
      var top = s3[p];
      var all = full[p];
      if (!top && !all) return;
      var src = all || top;
      // The report page carries up to 250 ranked lenders; the fallback keeps the 10 largest, as the notes say.
      var keepTen = function (rows) { return all ? rows : (rows || []).filter(function (r) { return r._rank === undefined || r._rank < 10; }); };
      var scope = all ? 'every lender' : 'the 10 largest lenders';
      // Lender type for the Costs sheet, which does not carry it.
      var types = {};
      ['loans_by_race_ethnicity', 'loans_by_borrower_income'].forEach(function (k) {
        (src[k] || []).forEach(function (r) { if (r.Lender && r['Lender Type']) types[r.Lender] = r['Lender Type']; });
      });
      S3.forEach(function (t) {
        var rows = keepTen(src[t[0]]);
        if (rows && rows.length) {
          var s3aoa = rowsToAoa(rows);
          if (t[0] === 'loans_by_race_ethnicity' && src.race_disclosure && src.race_disclosure.text) s3aoa.push([], [unitText(src.race_disclosure.text)]); if (t[0] === 'loans_by_borrower_income' && src.income_exclusion_note) s3aoa.push([], [unitText(src.income_exclusion_note)]);
          var counts3 = C.lenderRows(rows);
          if (counts3) C.appendBlock(s3aoa, rowsToAoa(counts3), unitText('Number of loans behind each share'));
          push('S3 ' + viewShort(p) + ' ' + t[1], 'Section 3, ' + viewWords(p) + ': ' + scope + ' (' + rows.length.toLocaleString('en-US') + '), ' + t[2] + '.', s3aoa);
        }
      });
      var costs = all ? all.loans_by_loan_costs : keepTen(((top || {}).loans_by_loan_costs || {}).All);
      if (costs && costs.length) {
        push('S3 ' + viewShort(p) + ' Costs', 'Section 3, ' + viewWords(p) + ': ' + scope + ' (' + costs.length.toLocaleString('en-US') + '), average loan costs in the latest year.',
          rowsToAoa(costs, { 'Lender Type': function (r) { return types[r.Lender] || null; } }));
      }
    });

    // Section 4
    var hhi = (rd.section4 || {}).hhi_by_year_purpose;
    if (hhi && hhi.length) {
      push('S4 HHI', 'Section 4. Market concentration (HHI) by loan purpose and year.', [['Year'].concat(chosen.map(function (k) { return HHI_KEYS[k] + ' HHI'; }))].concat(hhi.map(function (r) {
        return [r.year].concat(chosen.map(function (k) { var v = r[HHI_KEYS[k]]; return round(v === undefined ? null : v, 0); }));
      })));
    }

    var s3Scope = gotAll
      ? 'Section 3 sheets list every lender with loans in the area. The web page shows the 10 with the most loans in the latest year, chosen separately for each loan purpose.'
      : 'Section 3 sheets list the 10 lenders with the most loans in the latest year, chosen separately for each loan purpose (the full lender list could not be loaded; rerun the report to include every lender).';

    // Contents and Notes go first.
    var wb = X.utils.book_new();
    var contents = [['CONTENTS'], [geoLine || ''], ['Generated ' + (root.DETime ? root.DETime.etStamp((md || {}).generated_at) : '')], [], ['Sheet', 'What it holds'],
      [linkCell('Notes & Methods', 'Notes & Methods'), 'Sources, definitions, methods, how to cite and contact.']];
    sheets.forEach(function (s) { contents.push([linkCell(s.name, s.name), s.desc]); });
    contents.push([], ['Questions: ' + CONTACT_EMAIL]);
    var cws = X.utils.aoa_to_sheet(contents);
    cws['!cols'] = [{ wch: 26 }, { wch: 110 }];
    X.utils.book_append_sheet(wb, cws, 'Contents');

    // Every race and ethnicity group is in the workbook when the report stored the full tables.
    var allS2 = VIEWS.every(function (p) { var d = s2[p]; return !d || !d.loans_by_race_ethnicity || !d.loans_by_race_ethnicity.length || (d.loans_by_race_ethnicity_all && d.loans_by_race_ethnicity_all.length); });
    var raceNote = allS2
      ? 'The web report and PDF hide groups under 1% of loans. This workbook includes every group.' + (gotAll ? '' : ' The Section 3 race sheet lists the 10 largest lenders only, and only the groups at or above 1% of loans.')
      : 'This report was stored before the workbook held every group, so the race sheets show only the groups at or above 1% of loans, as the web page does. Run the report again to include every group.';
    var naoa = notesAoa(md, geoLine, census, s3Scope, raceNote);
    var nws = X.utils.aoa_to_sheet(naoa);
    nws['!cols'] = [{ wch: 28 }, { wch: 120 }];
    addBackLink(nws, naoa.map(function (r) { return r.slice(0, 2); }));
    X.utils.book_append_sheet(wb, nws, 'Notes & Methods');

    sheets.forEach(function (s) {
      var ws = X.utils.aoa_to_sheet(s.aoa);
      if (root.DEFormats) root.DEFormats.apply(ws, s.aoa, X, s.name);
      addBackLink(ws, s.aoa);
      X.utils.book_append_sheet(wb, ws, s.name);
    });

    var ys = (md.years || []).slice().sort();
    var first = ((md.county_names || [])[0] || 'Area').replace(/[^a-z0-9]/gi, '_');
    var name = md.cbsa_name ? String(md.cbsa_name).split(/[,-]/)[0].replace(/[^a-z0-9]/gi, '_') : first;
    var range = ys.length ? ys[0] + '-' + ys[ys.length - 1] : 'Report';
    X.writeFile(wb, 'Area_Analysis_' + name + '_' + range + '_' + new Date().toISOString().split('T')[0] + '.xlsx');
  }

  function exportExcel(rd, md, census, geoLine) {
    if (!root.XLSX) { root.alert('The Excel library did not load. Refresh the page and try again.'); return; }
    var cfg = root.DE_AREA || {};
    var btn = root.document && root.document.getElementById('deExportXlsx');
    var label = btn ? btn.textContent : '';
    function done(all, excel) {
      if (btn) { btn.disabled = false; btn.textContent = label; }
      build(rd, md, census, geoLine, all, excel);
    }
    if (!cfg.jobId || !root.fetch) { done(null); return; }
    if (btn) { btn.disabled = true; btn.textContent = 'Preparing Excel…'; }
    var base = (cfg.baseUrl || '/dataexplorer');
    // Every lender for Section 3, and the workbook's longer run of years.
    root.fetch(base + '/api/report/' + encodeURIComponent(cfg.jobId) + '/all-lenders', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (b) { done(b && b.success ? b.by_purpose : null, b && b.success ? b.excel_years : null); })
      .catch(function () { done(null); });
  }

  root.DEAreaExport = { exportExcel: exportExcel, build: build, withExcelYears: withExcelYears, cell: cell, notesAoa: notesAoa, acsPeriod: acsPeriod, populationPeriod: populationPeriod, homeownershipAoa: homeownershipAoa };
})(window);
