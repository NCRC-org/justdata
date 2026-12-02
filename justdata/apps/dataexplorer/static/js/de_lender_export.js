/**
 * DataExplorer Lender Report, Excel download. Carried over from the former
 * page's exportToExcel(). The server returns the cached run (by job id), so
 * the analysis is not run again. Adds the Lender Background tables as sheets.
 * Status goes to #deStatus instead of browser alert dialogs.
 */
(function (root) {
  'use strict';

  function status(text, isError) {
    var el = document.getElementById('deStatus');
    if (!el) return;
    el.hidden = !text;
    el.textContent = text || '';
    el.classList.toggle('is-error', !!isError);
  }

  function toNumber(value) {
    if (typeof value !== 'string') return value;
    var m = value.replace(/,/g, '').match(/^([\d.]+)/);
    return (m && !isNaN(parseFloat(m[1]))) ? parseFloat(m[1]) : value;
  }

  function sheet(data) {
    if (!data || !data.length) return XLSX.utils.aoa_to_sheet([['No data available']]);
    var headers = Object.keys(data[0]);
    var rows = [headers].concat(data.map(function (r) { return headers.map(function (h) { return toNumber(r[h]); }); }));
    return XLSX.utils.aoa_to_sheet(rows);
  }

  function add(wb, data, name) {
    if (data && data.length) XLSX.utils.book_append_sheet(wb, sheet(data), name.substring(0, 30));
  }

  function backgroundSheets(wb, bg) {
    if (!bg) return;
    if (bg.institution) {
      var inst = bg.institution;
      add(wb, Object.keys(inst).map(function (k) { return { Field: k, Value: inst[k] }; }), 'BG-Institution');
    }
    add(wb, (bg.history || []).map(function (e) { return { Date: e.date, Event: e.event, 'Other institution': e.other_institution || '', 'Other cert': e.other_cert || '', Detail: e.detail || '' }; }), 'BG-History');
    add(wb, bg.financials, 'BG-Financials');
    add(wb, bg.branches, 'BG-Branches');
    add(wb, bg.markets && bg.markets.rows, 'BG-Markets');
    add(wb, bg.cra_ratings, 'BG-CRA Ratings');
    var lf = bg.loan_features;
    if (lf && lf.available && lf.has_data) add(wb, (lf.features || []).concat(lf.outcomes || []), 'BG-Loan Features ' + lf.year);
  }

  function notes(metadata, reportData) {
    var l = metadata.lender || {}, f = metadata.hmda_filters || {}, years = reportData.years || [];
    var rows = [
      ['LENDER ANALYSIS REPORT - NOTES AND METHODOLOGY'], [],
      ['LENDER INFORMATION'],
      ['Lender Name:', l.name || 'N/A'], ['Type:', l.type_name || l.type || 'N/A'],
      ['Location:', [l.city, l.state].filter(Boolean).join(', ')], ['LEI:', l.lei || 'N/A'], ['RSSD:', l.rssd || 'N/A'],
      ['Years Analyzed:', years.join(', ')],
      ['Peer Selection Method:', metadata.peer_selection_method || 'N/A'],
      ['National Data:', metadata.national_data_unavailable ? 'Could not be loaded. The All Metros sheet and lending over time cover only the selected geography' : 'Loaded'], ['Peer Count:', metadata.peer_count === undefined ? 'N/A' : metadata.peer_count],
      ['Geographic Selection Method:', metadata.geographic_selection_method || 'N/A'],
      ['Markets Analyzed:', (metadata.markets_analyzed || []).map(function (m) { return m.name; }).join('; ') || 'N/A'], [],
      ['HMDA FILTERS']
    ];
    ['action_taken', 'occupancy_type', 'total_units', 'construction_method', 'loan_type'].forEach(function (k) {
      if (f[k]) rows.push([k.replace(/_/g, ' ') + ':', [].concat(f[k]).join(', ')]);
    });
    rows.push([], ['DATA SOURCES'],
      ['HMDA Data:', 'Home Mortgage Disclosure Act (HMDA) data, compiled and maintained in NCRC\'s curated databases'],
      ['Lender Background:', 'FDIC BankFind (institution, structural history, Call Reports), FDIC Summary of Deposits, federal CRA exam ratings, HMDA loan features'],
      [], ['DEFINITIONS'],
      ['Low Income Borrowers:', '≤50% of Area Median Family Income (AMFI)'], ['Moderate Income Borrowers:', '>50% and ≤80% of AMFI'],
      ['Middle Income Borrowers:', '>80% and ≤120% of AMFI'], ['Upper Income Borrowers:', '>120% of AMFI'],
      ['Majority Minority Census Tracts (MMCT):', 'Census tracts where minority population ≥50%'],
      ['High / Middle / Moderate / Low Minority Tracts:', '≥80% / 50-80% / 20-50% / <20% minority population (fixed thresholds)'],
      ['Home Equity:', 'HMDA loan purposes 2 (home improvement) and 4 (other purpose). HMDA has no separate home equity purpose'],
      ['Race/Ethnicity Classification:', 'NCRC methodology - Hispanic borrowers counted in Hispanic category regardless of race'],
      [], ['CALCULATIONS'],
      ['Subject Lender Percentages:', '(metric count / total ' + (reportData.data_type === 'applications' ? 'applications' : 'originations') + ') × 100 for each year'],
      ['Peer Shares:', 'Pooled across all peer lenders (all peer loans with the characteristic divided by all peer loans). Peer Total Loans is the combined count for all peers. N/A means the peer group had no loans that year'],
      ['Difference:', 'Subject percentage - Peer average percentage, shown in percentage points (pp)'],
      ['Statistical Significance:', 'Chi-squared tests. Asterisk (*) indicates a significant negative difference (p < 0.05)'],
      [], ['DATA NOTES'],
      ['All Metros Sheet:', 'Every metro (CBSA) and each state\u2019s non-metro area where the subject lender made loans, not limited to the selected geography'],
      ['Peer Sheet:', 'All peer lenders with loan counts by CBSA and year'],
      ['Years:', 'The three most recent years of HMDA data'],
      ['BG sheets:', 'Lender Background tables. Small-number rules: shares hidden under 30 loans, no peer comparison under 100, no percentile under 10 loans with the feature']);
    var ws = XLSX.utils.aoa_to_sheet(rows);
    ws['!cols'] = [{ wch: 44 }, { wch: 90 }];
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
      var full = d.report_data || reportData, wb = XLSX.utils.book_new();
      add(wb, full.loan_purpose_over_time, 'S1-Loan Purpose');
      add(wb, full.loan_amount_purpose_over_time, 'S1-Loan Amounts');
      add(wb, d.all_metros_data, 'S1-All Metros');
      var labels = { all: 'All Loans', purchase: 'Purchase', refinance: 'Refinance', equity: 'Equity' };
      var tables = [['loans_by_race_ethnicity', 'Race'], ['loans_by_borrower_income', 'Borrower'], ['loans_by_neighborhood_income', 'Tract Inc'],
        ['loans_by_neighborhood_demographics', 'Tract Demo'], ['loans_by_loan_costs', 'Loan Costs']];
      var bp = (full.section2 && full.section2.by_purpose) || {};
      Object.keys(labels).forEach(function (p) {
        if (!bp[p]) return;
        tables.forEach(function (t) { add(wb, bp[p][t[0]], 'S2-' + labels[p] + '-' + t[1]); });
      });
      add(wb, d.peer_data, 'Peers by CBSA & Year');
      backgroundSheets(wb, full.lender_background || reportData.lender_background);
      XLSX.utils.book_append_sheet(wb, notes(metadata, full), 'Notes & Methodology');
      var name = (metadata.lender.name || 'Lender').replace(/[^a-z0-9]/gi, '_');
      var ys = full.years || reportData.years || [];
      var range = ys.length ? Math.min.apply(null, ys) + '-' + Math.max.apply(null, ys) : 'Report';
      XLSX.writeFile(wb, 'Lender_Analysis_' + name + '_' + range + '_' + new Date().toISOString().split('T')[0] + '.xlsx');
      status('');
    }).catch(function (e) { status('The Excel file could not be created: ' + e.message, true); });
  }

  root.DELenderExport = { exportExcel: exportExcel };
})(window);
