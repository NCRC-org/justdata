/**
 * Number formats for the Area Report workbook (Jay, 2026-12-12).
 * The Area exporter (de_area_export.js) writes bare numbers: the "$", "%" and "pp" of the
 * page's text are stripped. apply() gives every number cell a format that carries the unit
 * again: dollars, percent, percentage points, counts with thousands separators and years plain.
 * Values stay numbers, so they still sort, filter and add up. Used as window.DEFormats.
 */
(function (root) {
  'use strict';

  var F = {
    N0: '#,##0', M0: '$#,##0', PC: '0.0"%"', PC2: '0.00"%"', YR: '0',
    PP: '+0.0"pp";-0.0"pp";0.0"pp"', PP2: '+0.00"pp";-0.00"pp";0.00"pp"', CH: '+0.0"%";-0.0"%";0.0"%"'
  };
  var DOLLARS = /^(Property Value|Loan Amount|Downpayment|Closing Costs|Origination Fees)/i;

  /** The format for the number in row r, column c of a sheet whose first row is the header row. */
  function formatFor(aoa, r, c, sheet) {
    var h = String(aoa[0][c] === undefined || aoa[0][c] === null ? '' : aoa[0][c]);
    var first = String(aoa[r][0] === undefined || aoa[r][0] === null ? '' : aoa[r][0]);
    var v = aoa[r][c];
    if (/^(Year|Period)$/i.test(h) || (/^\d{4}$/.test(String(v)) && /^year$/i.test(h))) return F.YR;
    var name = String(sheet || '');
    if (/^S4 /.test(name)) return F.N0;
    if (/^S1 Loan Amounts/.test(name)) return F.M0;
    if (/^S1 Loan Purpose/.test(name)) return F.N0;
    if (aoa[0][0] === 'Metric') {                       // Section 2 sheets: one row per measure
      var isChange = /^Change/.test(h);
      if (/^(Total (loans|applications)|Loans counted)/i.test(first)) return isChange ? F.CH : F.N0;
      if (DOLLARS.test(first)) return isChange ? F.CH : F.M0;
      if (/^Interest Rate/i.test(first)) return isChange ? F.PP2 : F.PC2;
      return isChange ? F.PP : F.PC;                    // a share of loans, and its change in points
    }
    if (aoa[0][0] === 'Lender' || h === 'Total Loans' || h === 'Total Applications') {   // Section 3 sheets
      if (/^Total (Loans|Applications)$/.test(h)) return F.N0;
      if (/^Interest Rate/i.test(h)) return F.PC2;
      return DOLLARS.test(h) ? F.M0 : F.PC;
    }
    if (/^Median/i.test(h)) return F.M0;                // Section 1 housing and population sheets
    if (/\(%\)\s*$/.test(h)) return F.PC;
    return Math.floor(Number(v)) === Number(v) ? F.N0 : F.PC;
  }

  /** Set the format on every number cell of ws (built from aoa with aoa_to_sheet). */
  function apply(ws, aoa, X, sheet) {
    for (var r = 1; r < aoa.length; r++) {
      for (var c = 0; c < aoa[r].length; c++) {
        if (typeof aoa[r][c] !== 'number') continue;
        var cellRef = ws[X.utils.encode_cell({ r: r, c: c })];
        // A block of loan counts under the table (de_counts.js appendBlock) is whole numbers, never shares.
        if (cellRef) cellRef.z = aoa.countsFrom !== undefined && r >= aoa.countsFrom ? F.N0 : formatFor(aoa, r, c, sheet);
      }
    }
    return ws;
  }

  root.DEFormats = { apply: apply, formatFor: formatFor, FORMATS: F };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DEFormats;
})(typeof window !== 'undefined' ? window : this);
