/**
 * DataExplorer Lender Report, Excel download. Carried over from the former
 * page's exportToExcel(). The server returns the cached run (by job id), so
 * the analysis is not run again. Adds the Lender Background tables as sheets.
 * Status goes to #deStatus instead of browser alert dialogs.
 */
(function (root) {
  'use strict';

  var U = root.DEUnits || (typeof require === 'function' ? require('./de_units.js') : null);
  var APPS = false;   // set per workbook; every label goes through unitText
  function unitText(s) { return U.t(APPS, s); }
  var PURPOSE_NAMES = { purchase: 'Home purchase', refinance: 'Refinance', equity: 'Home equity' };

  function status(text, isError) {
    var el = document.getElementById('deStatus');
    if (!el) return;
    el.hidden = !text;
    el.textContent = text || '';
    el.classList.toggle('is-error', !!isError);
  }

  var DASH = '\u2014';

  // Columns that hold identifiers (LEI, RSSD, codes): always written as text, never as numbers.
  var TEXT_HEADER = /(^|[\s_-])(lei|rssd|cert|geoid|fips|code|charter|id)($|[\s_-])/i;

  // A whole string that is a plain number ("1,234", "12.5" or "12.5%") becomes a number.
  // Anything else stays text. The old rule read only the leading digits, so an LEI
  // that starts with digits was cut down to a number (for example 2549005).
  function toNumber(value) {
    if (typeof value !== 'string') return value;
    var t = value.trim();
    if (!/^(\d[\d,]*\.?\d*|\.\d+)%?$/.test(t)) return value;
    if (/^0\d/.test(t)) return value; // zero-padded ("0123") stays text so the zeros are kept
    var n = parseFloat(t.replace(/,/g, '').replace(/%$/, ''));
    return isNaN(n) ? value : n;
  }

  // One cell of a data sheet. A lone dash, or a replacement character where a dash was meant, is
  // written as an em dash so it matches the page.
  function cell(header, value) {
    if (value === null || value === undefined) return value;
    if (typeof value === 'string' && /^[\s\u2014\u2013\u2212\uFFFD-]+$/.test(value) && value.trim() !== '') return DASH;
    if (TEXT_HEADER.test(String(header))) return value === null ? value : String(value);
    return toNumber(value);
  }

  function sheet(data, note) {
    if (!data || !data.length) return XLSX.utils.aoa_to_sheet([['No data available']]);
    var headers = Object.keys(data[0]);
    // Headers and the Metric column's total row say applications when applications were chosen.
    // A sheet with a note gets the note on its first row and a blank row before the table.
    var rows = (note ? [[unitText(note)], []] : []).concat([headers.map(unitText)]).concat(data.map(function (r) {
      return headers.map(function (h) { var v = cell(h, r[h]); return h === 'Metric' && v === 'Total Loans' ? unitText(v) : v; });
    }));
    return XLSX.utils.aoa_to_sheet(rows);
  }

  // The workbook is collected first so the Contents sheet can list every sheet.
  // A sheet with its own layout passes aoa (rows of cell values and cell objects) and cols (widths).
  // note is a line printed above the table (Section 1 scope).
  function add(wb, data, name, desc, aoa, cols, note) {
    if (data && data.length) wb.sheets.push({ name: name.substring(0, 30), data: data, desc: unitText(desc || ''), aoa: aoa || null, cols: cols || null, note: note || '' });
  }

  // Only https links are opened, the same rule as the report page.
  function isHttps(url) { return typeof url === 'string' && /^https:\/\//.test(url); }

  // BG-CRA Ratings: plain headers, and the PDF column as a real Excel hyperlink that shows "Open PDF".
  // Exam dates stay ISO text, as the server sends them.
  var CRA_HEADERS = ['Exam date', 'Agency', 'Rating', 'Exam method', 'Institution', 'PDF'];
  function craAoa(rows) {
    var text = function (v) { return (v === null || v === undefined || v === '') ? DASH : String(v); };
    return [CRA_HEADERS].concat((rows || []).map(function (r) {
      var url = r.pdf_url ? String(r.pdf_url).trim() : '';
      return [text(r.exam_date), text(r.agency_name), text(r.rating_name), text(r.exam_method_name), text(r.institution_name),
        isHttps(url) ? { t: 's', v: 'Open PDF', l: { Target: url, Tooltip: 'Open the CRA performance evaluation' } } : DASH];
    }));
  }
  var CRA_COLS = [{ wch: 12 }, { wch: 8 }, { wch: 26 }, { wch: 22 }, { wch: 44 }, { wch: 12 }];

  // Notes under the BG-Financials rows, the same context as the page's Table C caption.
  var CRE_NOTE = 'cre_to_capital_pct follows the 2006 interagency guidance on commercial real estate concentrations (OCC, Federal Reserve, FDIC): ' +
    'construction and land, multifamily and non-owner-occupied nonfarm nonresidential loans, plus commercial real estate loans not secured by real estate, divided by total risk-based capital ' +
    '(Tier 1 capital plus the allowance for loan losses where cre_capital_basis is tier1_plus_allowance). Regulators look more closely at 300% or more with 50% or more growth over the prior 36 months ' +
    '(cre_growth_36m_pct), or at construction and land loans of 100% or more (construction_to_capital_pct). It is a screen for closer supervisory review, not a limit.';
  var CRE_OLD_NOTE = 'cre_to_capital_pct in this stored report is construction, multifamily and all nonfarm nonresidential loans divided by Tier 1 capital plus the allowance for loan losses. ' +
    'It is broader than the 2006 interagency guidance measure and not directly comparable with its 300% screen.';
  function financialRows(fin) {
    if (!fin || !fin.length) return fin;
    var guidance = fin.every(function (f) { return f.cre_definition === 'interagency_2006'; });
    return fin.concat([{ report_date: '' }, { report_date: 'Note: ' + (guidance ? CRE_NOTE : CRE_OLD_NOTE) }]);
  }

  // Lender report loan costs: the lender's loan count for each year (from the race table's
  // Total Loans row) and a caution when a year rests on fewer than COST_CAUTION_BASE loans.
  var COST_CAUTION_BASE = 50;
  function costRows(rows, raceRows) {
    if (!rows || !rows.length) return rows;
    var total = (raceRows || []).filter(function (r) { return /^Total Loans/.test(r.Metric || ''); })[0] || {};
    var counts = { Metric: unitText('Lender loans counted') }, small = [];
    Object.keys(rows[0]).forEach(function (k) {
      var m = k.match(/^(\d{4})_Subject$/);
      if (!m || total[k] === undefined) return;
      var n = parseFloat(String(total[k]).replace(/,/g, ''));
      counts[k] = isNaN(n) ? null : n;
      if (!isNaN(n) && n < COST_CAUTION_BASE) small.push(m[1]);
    });
    var out = rows.concat([counts]);
    if (small.length) {
      out.push({ Metric: '' }, { Metric: unitText('Note: The lender’s average rests on fewer than ' + COST_CAUTION_BASE + ' loans in ' + small.join(', ') +
        '. A few large loans can move these averages a lot, so treat them with caution.') });
    }
    return out;
  }

  function backgroundSheets(wb, bg) {
    if (!bg) return;
    if (bg.institution) {
      var inst = bg.institution;
      add(wb, Object.keys(inst).map(function (k) { return { Field: k, Value: inst[k] }; }), 'BG-Institution', 'Lender Background. Institution facts from FDIC BankFind.');
    }
    add(wb, (bg.history || []).map(function (e) { return { Date: e.date, Event: e.event, 'Other institution': e.other_institution || '', 'Other cert': e.other_cert || '', Detail: e.detail || '' }; }), 'BG-History', 'Lender Background. Structural history: mergers, name changes and other events.');
    add(wb, financialRows(bg.financials), 'BG-Financials', 'Lender Background. Financials from Call Reports.');
    add(wb, bg.branches, 'BG-Branches', 'Lender Background. Branches, deposits and branch shares in LMI and majority-minority tracts, by year (FDIC Summary of Deposits).');
    add(wb, bg.markets && bg.markets.rows, 'BG-Markets', 'Lender Background. The lender’s markets with the most deposits, with branches, deposit share and loan share.');
    add(wb, bg.cra_ratings, 'BG-CRA Ratings', 'Lender Background. Federal CRA exam ratings, one row per exam, with a link to each exam’s PDF performance evaluation.', craAoa(bg.cra_ratings), CRA_COLS);
    // Credit unions: NCUA tables built by de_lender_background.js with the same labels as the page.
    if (bg.lender_kind === 'credit_union' && root.DELenderBackground && root.DELenderBackground.cuSheets) {
      root.DELenderBackground.cuSheets(bg).forEach(function (s) { add(wb, s.data, s.name, s.desc); });
    }
    if (bg.kind_note) add(wb, [{ Note: bg.kind_note }], 'BG-Note', 'Lender Background. Why the institution tables are not shown for this lender.');
    var lf = bg.loan_features;
    if (lf && lf.available && lf.has_data) add(wb, (lf.features || []).concat(lf.outcomes || []), 'BG-Loan Features ' + lf.year, 'Lender Background. HMDA loan features and outcomes, ' + lf.year + '.');
  }

  var CONTACT_EMAIL = 'research@ncrc.org';

  // "Generated" is the analysis time in ET when the report stored one, otherwise the download time in ET.
  function stamp(metadata) { return root.DETime ? root.DETime.etStamp((metadata || {}).generated_at) : ''; }

  // Notes & Methodology sheet. Same facts and wording as the "Methods and definitions" section of the
  // report page (partials/_lender_report_methodology.html). Change both together.
  // Branch data behind the "branches" option, by lender type. The server records the kind and,
  // when the option was used, the source and date; older runs fall back to the lender type.
  function branchInfo(metadata) {
    var l = metadata.lender || {};
    var t = String(l.type_name || l.type || '').toLowerCase();
    var kind = metadata.branch_data_kind || (t.indexOf('credit union') !== -1 ? 'credit_union' : t.indexOf('mortgage') !== -1 ? 'mortgage' : 'bank');
    if (kind === 'credit_union') {
      return { kind: kind, units: 'offices', source: metadata.branch_source || 'NCUA call report branch data (latest cycle)',
        data: 'NCUA call report branch data (the latest cycle) for office location information used in geographic selection methods.' };
    }
    if (kind === 'mortgage') {
      return { kind: kind, units: 'branches', source: '', data: 'Not used. Mortgage companies don’t report branch offices.',
        method: 'Not available for this lender. Mortgage companies don’t report branch offices.' };
    }
    return { kind: kind, units: 'branches', source: metadata.branch_source || 'FDIC Summary of Deposits, as of June 30 of the latest year',
      data: 'FDIC Summary of Deposits (SOD) data, as of June 30 of the latest year, for branch location information used in geographic selection methods.' };
  }

  // Section 1 scope, from the server's section1_scope flags. Table 1 is nationwide only when
  // nationwide rows exist. Loan amounts always cover the selected geography.
  var NATIONWIDE_NOTE = 'Nationwide: this lender’s loans across the US under the report’s filters, not limited to the selected geography.';
  var SELECTED_NOTE = 'Selected geography: this sheet covers only the geography chosen for the report.';
  function section1Scope(reportData, metadata) {
    var sc = (reportData && reportData.section1_scope) || null;
    var nat = sc ? sc.loan_purpose === 'nationwide' : !(metadata && metadata.national_data_unavailable);
    return { purpose: nat, amounts: sc ? sc.loan_amounts === 'nationwide' : false, metros: sc ? sc.all_metros === 'nationwide' : nat };
  }

  function scopeLine(sc) {
    return sc.purpose ? 'Section 1 sheets marked nationwide cover this lender’s loans across the US under the report’s filters. Section 2 and peer sheets cover the selected geography only. BG sheets describe the lender as a whole.'
      : 'National totals could not be loaded. Section 1, Section 2 and peer sheets cover the selected geography only.';
  }

  function notesRows(metadata, reportData, now) {
    var l = metadata.lender || {}, f = metadata.hmda_filters || {}, years = (reportData.years || []).slice().sort();
    APPS = U.isApplications(reportData, metadata);
    var units = APPS ? 'applications' : 'originations';
    // The workbook can cover more years than the page (report_data.page_years, from the server).
    var span = function (ys) { return ys.length ? ys[0] + (ys.length > 1 ? ' to ' + ys[ys.length - 1] : '') : ''; };
    var pageYs = (reportData.page_years || years).slice().sort(), longer = pageYs.length < years.length;
    var rows = [
      ['LENDER ANALYSIS REPORT: NOTES AND METHODOLOGY'], [],
      ['LENDER INFORMATION'],
      ['Lender Name:', l.name || 'N/A'], ['Type:', l.type_name || l.type || 'N/A'],
      ['Location:', [l.city, l.state].filter(Boolean).join(', ')], ['LEI:', l.lei || 'N/A'], ['RSSD:', l.rssd || 'N/A'],
      ['Years Analyzed:', years.join(', ')],
      ['Peer Selection Method:', metadata.peer_selection_method || 'N/A'],
      ['National Data:', metadata.national_data_unavailable ? 'Could not be loaded. The All Metros sheet and lending over time cover only the selected geography' : 'Loaded'], ['Peer Count:', metadata.peer_count === undefined ? 'N/A' : metadata.peer_count],
      ['Geographic Selection Method:', metadata.geographic_selection_method || 'N/A'],
      ['Markets Analyzed:', (metadata.markets_analyzed || []).map(function (m) { return m.name; }).join('; ') || 'N/A'],
      ['Generated:', now || ''], [],
      ['HMDA FILTERS']
    ];
    ['action_taken', 'occupancy_type', 'total_units', 'construction_method', 'loan_purpose', 'loan_type'].forEach(function (k) {
      if (f[k]) rows.push([k.replace(/_/g, ' ') + ':', [].concat(f[k]).map(function (c) { return (k === 'loan_purpose' && PURPOSE_NAMES[c]) || c; }).join(', ')]);
    });
    if (!f.loan_purpose) rows.push(['loan purpose:', 'Not recorded for this report']);
    if (f.reverse_mortgage) rows.push(['reverse mortgages:', f.reverse_mortgage]);
    rows.push([], ['DATA SOURCES'],
      ['HMDA Data:', 'Home Mortgage Disclosure Act (HMDA) data, compiled and maintained in NCRC\u2019s curated databases. Data includes loan-level information on mortgage applications and originations.'],
      ['Census Data:', 'U.S. Census Bureau American Community Survey (ACS) 5-year estimates for the most recent available year, the 2020 Decennial Census and the 2010 Decennial Census for historical comparisons.'],
      ['Income Benchmarks:', 'HUD Low/Moderate Income data and FFIEC MSA/MD Median Family Income for borrower and neighborhood income classifications.'],
      ['Branch Data:', branchInfo(metadata).data],
      ['Lender Information:', 'HMDA Lenders18 table and CFPB API for lender metadata including assets, type and location.'],
      ['Lender Background:', 'FDIC BankFind (institution, structural history, Call Reports), FDIC Summary of Deposits, federal CRA exam ratings (with links to each exam’s PDF) and HMDA loan features. For credit unions: NCUA call report data (year-end cycles for each year analyzed plus the latest quarter loaded) in place of the FDIC and CRA sources.'],
      [], ['PEER SELECTION'],
      ['Volume-Based Peer Selection:', 'Peer lenders are selected based on loan volume within the selected geography. By default, peers are lenders with loan volumes between 50% and 200% of the subject lender\u2019s volume in the selected geographic area. If no lender falls in that range, the report widens it to 25% to 400% and keeps the 20 largest. If there are still none, it uses the 20 largest lenders in the geography. The report states which rule it used.'],
      ['Comparison Group:', 'The analysis can be filtered by lender type (all lenders, banks, credit unions or mortgage companies). The type applies to the peers only. The subject lender is always kept in the analysis, whatever its own type.'],
      ['Geographic Scope:', 'Peer volume is calculated using the same geographic area selected for the subject lender analysis.'],
      [], ['GEOGRAPHIC SELECTION METHODS'],
      ['One metro:', 'The counties of one metro area (CBSA). All of its counties are included unless some were unchecked. The report lists each selected county.'],
      ['Nationwide:', 'Every county where the lender had loans in the selected years.'],
      ['Metros with more than 1% of the lender\u2019s branches:', branchInfo(metadata).method || ('Includes counties within metros where the lender has more than 1% of its total ' + branchInfo(metadata).units + ' (based on ' + branchInfo(metadata).source + '). All counties within those CBSAs are included.')],
      ['Metros with at least 1% of the lender\u2019s loans:', 'Includes every county in each metro area (CBSA) that holds at least 1% of the lender\u2019s loans nationwide, counting the selected years and filters. In applications mode the count is applications. Non-metro counties are grouped by state and treated the same way.'],
      [], ['DEFINITIONS'],
      ['Low Income Borrowers:', 'Income \u226450% of Area Median Family Income (AMFI)'], ['Moderate Income Borrowers:', 'Income >50% and \u226480% of AMFI'],
      ['Middle Income Borrowers:', 'Income >80% and \u2264120% of AMFI'], ['Upper Income Borrowers:', 'Income >120% of AMFI'],
      ['Low to Moderate Income (LMI):', 'Low and Moderate Income combined (\u226480% of AMFI)'],
      ['Neighborhood Income:', 'Low, Moderate, Middle and Upper Income Census Tracts use the same bands, applied to the tract median family income as a share of AMFI.'],
      ['Majority Minority Census Tracts (MMCT):', 'Census tracts where minority population \u226550%'],
      ['Minority Population:', 'Population that is not non-Hispanic White. Calculated as (total persons - total White) / total persons \u00d7 100, where total White is the non-Hispanic White population in the census tract.'],
      ['High / Middle / Moderate / Low Minority Tracts:', '\u226580% / 50-80% / 20-50% / <20% minority population. Fixed thresholds, not quartiles, because the analysis may span dozens of CBSAs.'],
      ['Hispanic:', 'Borrowers who indicated Hispanic or Latino ethnicity in any ethnicity field, regardless of race selection. NCRC methodology: Hispanic borrowers are counted in the Hispanic category regardless of race.'],
      ['Other race groups:', 'Non-Hispanic borrowers whose first valid race selection is Black, Asian, Native American, Hawaiian or Pacific Islander (HoPI) or White. Multi-Racial: non-Hispanic borrowers who selected 2 or more distinct main race categories.'],
      ['Home Purchase:', 'HMDA loan purpose code 1'], ['Refinance:', 'HMDA loan purpose codes 31 and 32'],
      ['Home Equity:', 'HMDA loan purposes 2 (home improvement) and 4 (other purpose). HMDA has no separate home equity purpose. NCRC groups these two codes under this label, the same way LendSight does. Many of these loans are home equity lines of credit or closed-end second liens, but not all of them.'],
      [], ['CALCULATIONS'],
      ['Subject Lender Percentages:', '(metric count / total ' + units + ') \u00d7 100 for each year'],
      ['Peer Shares:', 'Pooled across all peer lenders. The peer share is all peer loans with the characteristic divided by all peer loans, so larger peers count for more. The peer Total Loans row is the combined count for every peer lender, not the count for a typical peer.'],
      ['No Peer Data:', 'When the peer group has no loans in a year, the peer and difference cells show a dash or N/A. No comparison is made for that year.'],
      ['Difference:', 'Subject percentage - Peer average percentage, shown in percentage points (pp)'],
      ['Statistical Significance:', 'Chi-squared test of independence, significance level \u03b1 = 0.05, applied to race and ethnicity, neighborhood income and borrower income comparisons. An asterisk (*) indicates a statistically significant negative difference (subject lender below peers).'],
      ['When No Test Is Run:', 'The test runs only when the lender has at least 30 loans in the year and every expected cell in the table is at least 5. Otherwise the gap is shown with a dagger and no claim is made about it. No test is run when the peer group has no loans or the test cannot be computed.'],
      ['Loan Costs:', 'Weighted averages, where each loan is weighted by the number of originations in that tract and loan purpose combination. Downpayment/Equity is Property Value - Loan Amount. Peer values are weighted by each peer\u2019s total loan volume. The difference is Subject - Peer, in dollars, or in percentage points (pp) for interest rates.'],
      ['Top Metros Table:', 'Covers all of the lender\u2019s loans nationwide, regardless of the geographic scope selected for the main analysis. Metros holding at least 1% of the lender\u2019s loans are listed individually, up to 10. If none reach 1%, the 10 largest are listed. All other metros are combined in one row and non-metro areas in another. The Excel download lists every metro and each state\u2019s non-metro area.'],
      [], ['DATA NOTES'],
      ['Data Aggregation:', 'Source data is aggregated at the census tract and loan purpose level (lender, year, county, tract and loan purpose).'],
      ['Connecticut:', 'This report uses Connecticut’s nine planning regions in place of its eight former counties. The Census Bureau has treated planning regions as the state’s county equivalents since 2022, and mortgage and branch data have reported them since 2024. Records from earlier years are placed in a planning region by census tract. About 0.1% of Connecticut loans from 2018 to 2023 have a census tract that cannot be placed in a planning region. Those loans are counted in nationwide totals only.'],
      ['Section 1 Scope:', (function () {
        var sc = section1Scope(reportData, metadata);
        var parts = [];
        if (sc.purpose) parts.push('S1-Loan Purpose' + (sc.metros ? ' and S1-All Metros' : '') + ' are nationwide: this lender’s loans across the US under the report’s filters, not limited to the selected geography.');
        else parts.push('National totals could not be loaded, so S1-Loan Purpose covers the selected geography only.');
        parts.push('S1-Loan Amounts' + (sc.amounts ? ' is nationwide.' : ' covers the selected geography only.'));
        parts.push('Section 2 and peer sheets cover the selected geography only. BG sheets (Lender Background) describe the lender as a whole.');
        return parts.join(' ');
      })()],
      ['Years:', 'Section 1 tables show all selected years. Section 2 tables show the most recent 3 years of data.'],
      ['Loan Purpose Sheets:', 'Section 2 sheets follow the loan purposes chosen. With all three chosen there is a sheet set for all purposes and one for each purpose. With two chosen there is a combined set and one for each. With one chosen there is a single set.'],
      ['Rounding:', 'Dollar amounts are rounded to the nearest dollar. Percentages are rounded to one decimal place, except interest rates, which are shown to two decimal places.'],
      ['Suppressed Data:', 'Data may be suppressed or shown as N/A when there are insufficient loans for reliable calculation or when data is not available.'],
      ['All Metros Sheet:', 'Every metro (CBSA) and each state\u2019s non-metro area where the subject lender made loans, not limited to the selected geography'],
      ['Peer Sheet:', 'All peer lenders with loan counts by CBSA and year. LEIs are written as text.'],
      ['BG sheets:', 'Lender Background tables. Small-number rules: shares hidden under 30 loans, no peer comparison under 100, no percentile under 10 loans with the feature'],
      ['BG-CU sheets:', 'Credit union tables from NCUA call reports. Dollar amounts are whole dollars. LMI shares are among offices in tracts with a known income class and majority-minority shares are among offices with a known tract; both are shown only when 10 or more offices are in the base. Tracts come from the FFIEC census file for the cycle year, while bank branch shares use flags stored on the Summary of Deposits table. Offices versus lending compares offices, not deposits, because NCUA does not report deposits by office.'],
      [], ['CONTACT'], ['Questions:', 'NCRC Research, ' + CONTACT_EMAIL]);
    // Every label and note says applications when applications were chosen.
    rows = rows.map(function (r) { return r.map(function (c) { return typeof c === 'string' ? unitText(c) : c; }); });
    // Written after the unit wording is applied: the code 5 figure counts originations.
    var at = rows.map(function (r) { return r[0]; }).indexOf('Home Equity:') + 1;
    rows.splice(at, 0, ['Loan Purpose 5:', 'Loans with no applicable loan purpose (HMDA code 5) are not included. There were about 1,100 such originations nationwide in 2025, under 0.02% of the total.']);
    if (longer) {
      var put = function (after, row) { rows.splice(rows.map(function (r) { return r[0]; }).indexOf(after) + 1, 0, row); };
      put('Years Analyzed:', ['Web Page Years:', 'This workbook covers ' + span(years) + '. The web page shows the latest ' + pageYs.length + ' years, ' + span(pageYs) + '.']);
      put('Geographic Scope:', ['Peers in Earlier Years:', 'Peers and the geography are chosen on the ' + pageYs.length + ' years the web page shows (' + span(pageYs) +
        '), and the earlier years in this workbook add columns for that same peer group.']);
      rows[rows.map(function (r) { return r[0]; }).indexOf('Years:')] = ['Years:', 'The Section 1 lending sheets, the Section 2 sheets and the peer sheet cover ' + span(years) +
        '. The All Metros sheet adds up the web page years, ' + span(pageYs) + ', like the Top Metros table on the page.'];
    }
    return rows;
  }

  function notes(metadata, reportData) {
    var ws = XLSX.utils.aoa_to_sheet(notesRows(metadata, reportData, stamp(metadata)));
    ws['!cols'] = [{ wch: 44 }, { wch: 90 }];
    return ws;
  }

  function linkCell(text, target) {
    return { t: 's', v: text, l: { Target: "#'" + target.replace(/'/g, "''") + "'!A1", Tooltip: 'Go to ' + target } };
  }

  // Rows of the Contents sheet: the Notes sheet first, then every data sheet in workbook order.
  // Entries are plain {text, target} link descriptors so the list can be checked without a workbook.
  function contentsRows(sheets, lenderName, now, scopeLine) {
    var rows = [['CONTENTS'], [lenderName || ''], ['Generated ' + (now || '')]].concat(scopeLine ? [[scopeLine]] : []).concat([[], ['Sheet', 'What it holds'],
      [{ text: 'Notes & Methodology', target: 'Notes & Methodology' }, 'Sources, filters, peer selection, definitions, calculations and contact.']]);
    sheets.forEach(function (s) { rows.push([{ text: s.name, target: s.name }, s.desc]); });
    rows.push([], ['Questions: ' + CONTACT_EMAIL]);
    return rows;
  }

  function contentsSheet(sheets, lenderName, metadata, scopeLine) {
    var aoa = contentsRows(sheets, lenderName, stamp(metadata), scopeLine).map(function (r) {
      return r.map(function (c) { return (c && c.target) ? linkCell(c.text, c.target) : c; });
    });
    var ws = XLSX.utils.aoa_to_sheet(aoa);
    ws['!cols'] = [{ wch: 30 }, { wch: 100 }];
    return ws;
  }

  function exportExcel(reportData, metadata, jobId) {
    if (!root.XLSX) { status('The Excel library did not load. Refresh the page and try again.', true); return; }
    if (!metadata || !metadata.lender || !metadata.lender.lei) { status('This report is missing its lender details. Run the analysis again to download it.', true); return; }
    status('Preparing the Excel file...');
    var body = {
      job_id: jobId || null,
      lender: metadata.lender,
      wizard_data: {
        lender: metadata.lender, geography_scope: metadata.geography_scope || 'all_cbsas',
        comparison_group: metadata.comparison_group || 'all', years: metadata.years || reportData.years || [],
        filters: metadata.hmda_filters || {}
      }
    };
    fetch('/dataexplorer/api/export-lender-report-excel', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok || !d.success) throw new Error(d.error || 'The server could not prepare the export.');
        return d;
      });
    }).then(function (d) {
      var full = d.report_data || reportData, wb = { sheets: [] };
      APPS = U.isApplications(full, metadata);
      var bp = (full.section2 && full.section2.by_purpose) || {};
      // Sheets follow the loan purposes chosen (DEUnits.purposeViews): no empty or repeated purpose sheets.
      var pv = U.purposeViews(APPS, (metadata.hmda_filters || {}).loan_purpose, Object.keys(bp));
      var short = { purchase: 'Purchase', refinance: 'Refinance', equity: 'Equity' };
      var words = { purchase: 'home purchase', refinance: 'refinance', equity: 'home equity' };
      var viewLabel = function (k) { return k !== 'all' ? short[k] : pv.chosen.length === 3 ? (APPS ? 'All Applications' : 'All Loans') : pv.chosen.map(function (c) { return short[c]; }).join('+'); };
      var viewWords = function (k) { return k !== 'all' ? words[k] : pv.chosen.length === 3 ? 'all loan purposes' : pv.chosen.map(function (c) { return words[c]; }).join(' and '); };
      var keys = { purchase: 'Home Purchase', refinance: 'Refinance', equity: 'Home Equity' };
      var keep = function (rows) {
        return (rows || []).map(function (r) { var o = { year: r.year }; pv.chosen.forEach(function (c) { o[keys[c]] = r[keys[c]]; }); return o; });
      };
      var s1 = section1Scope(full, metadata);
      var SCOPE_LINE = unitText(scopeLine(s1));
      add(wb, keep(full.loan_purpose_over_time), 'S1-Loan Purpose', 'Section 1. Loans by loan purpose and year. ' + (s1.purpose ? 'Nationwide, under the report’s filters.' : 'Selected geography only.'), null, null, s1.purpose ? NATIONWIDE_NOTE : SELECTED_NOTE);
      add(wb, keep(full.loan_amount_purpose_over_time), 'S1-Loan Amounts', 'Section 1. Loan dollars by loan purpose and year. ' + (s1.amounts ? 'Nationwide, under the report’s filters.' : 'Selected geography only.'), null, null, s1.amounts ? NATIONWIDE_NOTE : SELECTED_NOTE);
      add(wb, d.all_metros_data, 'S1-All Metros', 'Every metro and each state’s non-metro area where the lender had loans. Nationwide.', null, null, NATIONWIDE_NOTE);
      var tables = [['loans_by_race_ethnicity', 'Race', 'by borrower race and ethnicity'], ['loans_by_borrower_income', 'Borrower', 'by borrower income'],
        ['loans_by_neighborhood_income', 'Tract Inc', 'by neighborhood (tract) income'], ['loans_by_neighborhood_demographics', 'Tract Demo', 'by neighborhood demographics'],
        ['loans_by_loan_costs', 'Loan Costs', 'average loan costs']];
      pv.views.forEach(function (v) {
        var p = v.key;
        if (!bp[p]) return;
        tables.forEach(function (t) { add(wb, t[0] === 'loans_by_loan_costs' ? costRows(bp[p][t[0]], bp[p].loans_by_race_ethnicity) : bp[p][t[0]],'S2-' + viewLabel(p) + '-' + t[1], 'Section 2, ' + viewWords(p) + ': lender compared with peers, ' + t[2] + ', by year.'); });
      });
      add(wb, d.peer_data, 'Peers by CBSA & Year', 'Every peer lender with loan counts by metro and year. LEIs are text.');
      backgroundSheets(wb, full.lender_background || reportData.lender_background);

      var book = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(book, contentsSheet(wb.sheets, metadata.lender.name, metadata, SCOPE_LINE), 'Contents');
      XLSX.utils.book_append_sheet(book, notes(metadata, full), 'Notes & Methodology');
      wb.sheets.forEach(function (s) {
        var ws = s.aoa ? XLSX.utils.aoa_to_sheet(s.aoa) : sheet(s.data, s.note);
        if (s.cols) ws['!cols'] = s.cols;
        XLSX.utils.book_append_sheet(book, ws, s.name);
      });
      wb = book;
      var name = (metadata.lender.name || 'Lender').replace(/[^a-z0-9]/gi, '_');
      var ys = full.years || reportData.years || [];
      var range = ys.length ? Math.min.apply(null, ys) + '-' + Math.max.apply(null, ys) : 'Report';
      XLSX.writeFile(wb, 'Lender_Analysis_' + name + '_' + range + '_' + new Date().toISOString().split('T')[0] + '.xlsx');
      status('');
    }).catch(function (e) { status('The Excel file could not be created: ' + e.message, true); });
  }

  root.DELenderExport = { exportExcel: exportExcel, cell: cell, toNumber: toNumber, notesRows: notesRows, contentsRows: contentsRows, craAoa: craAoa, financialRows: financialRows, costRows: costRows,
    section1Scope: section1Scope, scopeLine: scopeLine, branchInfo: branchInfo, NATIONWIDE_NOTE: NATIONWIDE_NOTE, SELECTED_NOTE: SELECTED_NOTE, backgroundSheets: backgroundSheets };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DELenderExport;
})(typeof window !== 'undefined' ? window : this);
