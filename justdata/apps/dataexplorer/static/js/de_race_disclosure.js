/**
 * Race and ethnicity data in the DataExplorer Excel downloads (Area and Lender Reports).
 *
 * Shares are of loans with race and ethnicity data. The reports store, for each loan purpose, the loans with and
 * without that data by year (race_disclosure: rows, and peer_rows for the Lender Report) and a sentence that says
 * how many were left out. This file turns them into the "Loans without race and ethnicity data" sheet, with real
 * numbers, and holds the methods text for the Notes sheets. Used by de_area_export.js and de_lender_export.js as
 * window.DERaceDisclosure.
 */
(function (root) {
  'use strict';

  var METHODS = 'Loans with race and ethnicity data are counted. Loans with none are left out of the base for race and ethnicity shares and are never shown as a group. Each share is the loans in a group divided by loans with race and ethnicity data. The lending shares and the population shares must describe the same group of people. A lending share computed over all loans, including those with no race and ethnicity data, is lower for every group and cannot be compared with the population. The share of loans with no race and ethnicity data varies by lender and by year. A lender with a high excluded share has a less reliable race and ethnicity share.';
  var HEAD = ['Year', 'Total loans', 'Loans with race and ethnicity data', 'Loans without race and ethnicity data',
    'Percent of all loans without race and ethnicity data (%)'];
  var TITLE = 'Loans without race and ethnicity data';
  var N0 = '#,##0', PC = '0.0"%"';

  function n(v, z) { return v === null || v === undefined || isNaN(Number(v)) ? null : { t: 'n', v: Number(v), z: z }; }

  /**
   * The sheet as rows of cells. groups: [[label, rows], ...]. With a label a Group column leads (Lender, Peers);
   * without one the table starts with Year. A year the report holds no count for is blank, never estimated. A
   * single group with several years and every count known gets an "All years" row. unitText wording is applied
   * to the header and the note.
   */
  function block(info, unitText, groups) {
    if (!info) return null;
    var grouped = !!groups;
    groups = groups || [[null, info.rows]];
    var out = [(grouped ? ['Group'] : []).concat(HEAD).map(unitText)];
    groups.forEach(function (g) {
      var rows = g[1] || [];
      rows.forEach(function (r) {
        out.push((grouped ? [g[0]] : []).concat([r.year, n(r.total_loans, N0), n(r.loans_with_race_data, N0), n(r.loans_without_race_data, N0), n(r.pct_without_race_data, PC)]));
      });
      var known = rows.length > 1 && rows.every(function (r) { return r.loans_with_race_data !== null && r.loans_with_race_data !== undefined; });
      if (known) {
        var total = 0, withData = 0;
        rows.forEach(function (r) { total += r.total_loans; withData += r.loans_with_race_data; });
        if (total > 0) out.push((grouped ? [g[0]] : []).concat(['All years', n(total, N0), n(withData, N0), n(total - withData, N0), n(Math.round((total - withData) / total * 10000) / 100, PC)]));
      }
    });
    if (out.length < 2) return null;
    out.push([], [unitText(TITLE + '. ' + (info.text || ''))]);
    return out;
  }

  root.DERaceDisclosure = { METHODS: METHODS, TITLE: TITLE, block: block };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DERaceDisclosure;
})(typeof window !== 'undefined' ? window : this);
