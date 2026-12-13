/**
 * The loan counts behind DataExplorer's share tables (Jay, 2026-12-13).
 *
 * The page shows percentages. Hovering a column of shares shows the number of loans behind each one
 * (app_peek.js), and the Excel download carries the same numbers on a sheet of their own beside each
 * percentage sheet. The counts come from the report builders: a counts table per Section 2 table, and
 * hidden "_n:" fields on each lender row in Section 3. Used by de_area_tables.js and de_area_export.js
 * as window.DECounts.
 */
(function (root) {
  'use strict';

  /** "1,234 loans" (or applications); null when there is no count. */
  function peekText(apps, count) {
    var c = typeof count === 'number' ? count : parseFloat(String(count === undefined || count === null ? '' : count).replace(/,/g, ''));
    if (isNaN(c)) return null;
    return Number(c).toLocaleString('en-US') + ' ' + (apps ? (c === 1 ? 'application' : 'applications') : (c === 1 ? 'loan' : 'loans'));
  }

  /**
   * Rows for the numbers sheet of a lender table: Lender, Lender Type, Total Loans, the base each kind of
   * share uses, and one column per share column ("White (%)" becomes "White (loans)"). Null when the rows
   * carry no counts (a report stored before they were kept).
   */
  function lenderRows(rows) {
    if (!rows || !rows.length || !Object.keys(rows[0]).some(function (k) { return k.indexOf('_n:') === 0; })) return null;
    return rows.map(function (r) {
      var o = { Lender: r.Lender, 'Lender Type': r['Lender Type'], 'Total Loans': r['Total Loans'] };
      if (r._share_base !== undefined) o['Loans with race and ethnicity data'] = r._share_base;
      if (r._income_base !== undefined) o['Loans with reported income'] = r._income_base;
      Object.keys(r).forEach(function (k) { if (k.indexOf('_n:') === 0) o[k.slice(3).replace('(%)', '(loans)')] = r[k]; });
      return o;
    });
  }

  /**
   * Share of a lender's (who = 'Subject') or its peers' ('Peer') loans that went to minority borrowers in a year
   * (Jay, 2026-12-13): borrowers who reported a race or ethnicity and are not non-Hispanic White, over loans with
   * race and ethnicity data. Read from the White row of the Lender Report race table, which keeps the White
   * count and the base. Null when the row has neither (a report stored before they were kept) or the base is zero.
   */
  function minorityShare(whiteRow, year, who) {
    if (!whiteRow) return null;
    var base = parseFloat(whiteRow[year + '_' + who + '_base']), white = parseFloat(whiteRow[year + '_' + who + '_n']);
    return isNaN(base) || isNaN(white) || !(base > 0) || white > base ? null : (base - white) / base * 100;
  }

  /**
   * The numbers sheet for a Lender Report share table: Metric, then the lender's and its peers' loans for each
   * year, with the base the shares are taken over. Rows come from the server with hidden "_Subject_n" and
   * "_Peer_n" counts. {aoa, cols}, or null when the table has no share rows with counts (loan costs, or a report
   * stored before the counts were kept). unitText turns "loans" into "applications" when that is the report.
   */
  function s2Numbers(rows, unitText) {
    var t = unitText || function (s) { return s; };
    var withN = (rows || []).filter(function (r) { return Object.keys(r).some(function (k) { return /^\d{4}_Subject_n$/.test(k); }); });
    if (!withN.length) return null;
    var years = Object.keys(withN[0]).map(function (k) { var m = k.match(/^(\d{4})_Subject_n$/); return m && m[1]; }).filter(Boolean).sort();
    var cellN = function (v) { var n = parseFloat(String(v === undefined || v === null ? '' : v).replace(/,/g, '')); return isNaN(n) ? null : { t: 'n', v: n, z: '#,##0' }; };
    var both = function (label, get) { return [label].concat(years.reduce(function (acc, y) { return acc.concat([cellN(get(y, 'Subject')), cellN(get(y, 'Peer'))]); }, [])); };
    var total = rows.filter(function (r) { return /^Total Loans/.test(r.Metric || ''); })[0];
    var body = [];
    if (total) body.push(both(t('Total Loans'), function (y, w) { return total[y + '_' + w]; }));
    body.push(both(t('Loans the shares are taken over'), function (y, w) { return withN[0][y + '_' + w + '_base']; }));
    withN.forEach(function (r) { body.push(both(t(String(r.Metric).replace(/\s*\(%\)/, '')), function (y, w) { return r[y + '_' + w + '_n']; })); });
    var head = ['Metric'].concat(years.reduce(function (acc, y) { return acc.concat([y + ' Lender (loans)', y + ' Peers (loans)']); }, [])).map(t);
    return { aoa: [head].concat(body), cols: [{ wch: 46 }].concat(years.reduce(function (acc) { return acc.concat([{ wch: 18 }, { wch: 18 }]); }, [])) };
  }

  /**
   * Puts a second block under a sheet's table (Jay, 2026-12-13): a blank row, a title, then the block's own
   * header and rows. aoa.countsFrom records where the title sits so de_formats.js gives the block's numbers a
   * count format and not the percentage format of the table above it.
   */
  function appendBlock(aoa, block, title) {
    aoa.push([], [title]);
    aoa.countsFrom = aoa.length;
    block.forEach(function (r) { aoa.push(r); });
    return aoa;
  }

  root.DECounts = { peekText: peekText, lenderRows: lenderRows, minorityShare: minorityShare, s2Numbers: s2Numbers, appendBlock: appendBlock };
  if (typeof module !== 'undefined' && module.exports) module.exports = root.DECounts;
})(typeof window !== 'undefined' ? window : this);
