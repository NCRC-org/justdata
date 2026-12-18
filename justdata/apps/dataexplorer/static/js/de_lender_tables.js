/**
 * DataExplorer Lender Report, Section 2: subject lender against peers, by loan
 * purpose. Rows, numbers and significance flags come from the server
 * (lender_report_builder.py) unchanged. Display rules:
 *   significant difference: blue up arrow (higher) or red down arrow (lower), with the server's
 *   asterisk; difference not significant: neutral arrow in the same direction.
 *   Loan cost differences carry no color (higher is not better or worse).
 */
(function (root) {
  'use strict';

  var esc = root.AppReport.esc;
  var U = root.DEUnits || (typeof require === 'function' ? require('./de_units.js') : null);
  var C = root.DECounts || (typeof require === 'function' ? require('./de_counts.js') : null);
  var DASH = '—';
  // HMDA reports these fields only for loans that were made, so in an applications report they describe originations.
  var COSTS_APPS_NOTE = 'HMDA reports loan costs only for loans that were made, so this table describes originations, not all applications.';

  var TABLES = [
    { key: 'loans_by_race_ethnicity', title: 'Loans by race and ethnicity' },
    { key: 'loans_by_borrower_income', title: 'Loans by borrower income' },
    { key: 'loans_by_neighborhood_income', title: 'Loans by neighborhood income' },
    { key: 'loans_by_neighborhood_demographics', title: 'Loans by neighborhood demographics' },
    { key: 'loans_by_loan_costs', title: 'Loan costs', neutral: true }
  ];

  function yearsOf(row) {
    var ys = {};
    Object.keys(row).forEach(function (c) { var m = c.match(/^(\d{4})_Subject$/); if (m) ys[m[1]] = true; });
    return Object.keys(ys).sort();
  }

  // "Hispanic (%)" -> {label: "Hispanic", notes: []}; "LMI (≤80% of AMFI)" -> notes ["≤80% of AMFI"]
  function splitMetric(metric) {
    var notes = [], m, re = /\(([^)]+)\)/g;
    while ((m = re.exec(metric)) !== null) { if (m[1].trim() !== '%') notes.push(m[1]); }
    return { label: metric.replace(/\([^)]+\)/g, '').trim(), notes: notes };
  }

  function rowClass(tableKey, label) {
    if (label === 'Total Loans') return 'de-total';
    if (tableKey === 'loans_by_borrower_income' || tableKey === 'loans_by_neighborhood_income') {
      if (label.indexOf('Low to Moderate Income') !== -1) return 'de-subtotal';
      if ((label.indexOf('Low Income') !== -1 || label.indexOf('Moderate Income') !== -1)) return 'de-detail';
    }
    if (tableKey === 'loans_by_neighborhood_demographics') {
      if (label.indexOf('Majority Minority') !== -1) return 'de-subtotal';
      if (label.indexOf('High Minority') !== -1 || label.indexOf('Middle Minority') !== -1) return 'de-detail';
    }
    return '';
  }

  function isTrue(v) { return v === true || v === 'true'; }

  function diffCell(row, year, neutral) {
    var raw = row[year + '_Diff'];
    if (raw === null || raw === undefined || raw === '' || raw === DASH || raw === 'N/A') return '<td class="num de-diff">' + DASH + '</td>';
    var s = String(raw), signed = s.replace(/^\$/, '');
    var zero = /^[+-]?\$?0(\.0+)?(pp)?\*?$/i.test(signed);
    var up = !zero && signed.charAt(0) === '+';
    var down = !zero && (signed.charAt(0) === '-' || isTrue(row[year + '_Diff_IsNegative']));
    if (neutral || zero || (!up && !down)) return '<td class="num de-diff"><span class="de-change">' + esc(s) + '</span></td>';
    var cls = isTrue(row[year + '_Diff_Significant']) ? (up ? 'is-up' : 'is-down') : 'is-flat';
    // Too few loans to test: show the gap, make no claim about it.
    var untested = row[year + '_Diff_Tested'] === false;
    return '<td class="num de-diff"><span class="de-change ' + cls + '">' + (up ? '&#9650; ' : '&#9660; ') + esc(s) +
      (untested ? '<span class="de-nt" title="' + U.t(APPS, 'Too few loans to test') + '">&dagger;</span>' : '') + '</span></td>';
  }

  function value(v, isTotal) {
    if (v === null || v === undefined || v === '' || v === 'N/A') return DASH;
    var s = String(v);
    return esc(isTotal ? s : s.replace('%', ''));
  }

  // True when the report counts applications. Every label goes through U.t (de_units.js).
  var APPS = false;

  // Loan costs: a lender average resting on fewer loans than this is muted and marked (Jay, 2026-12-08).
  var CAUTION_BASE = 50;

  function toNum(v) {
    if (v === null || v === undefined || v === '') return null;
    var n = parseFloat(String(v).replace(/[$,%\s]/g, ''));
    return isNaN(n) ? null : n;
  }

  /** Year -> the lender's loan count, from a table's Total Loans row (the race table carries one). */
  function lenderCounts(rows) {
    var total = (rows || []).filter(function (r) { return splitMetric(r.Metric || '').label === 'Total Loans'; })[0] || {};
    var out = {};
    Object.keys(total).forEach(function (k) { var m = k.match(/^(\d{4})_Subject$/); if (m) out[m[1]] = toNum(total[k]); });
    return out;
  }

  function isSmall(counts, y) { var n = (counts || {})[y]; return n !== null && n !== undefined && n < CAUTION_BASE; }

  function tableHtml(spec, rows, idx, yearsAll, counts, raceText, incomeNote, cutoffNote) {
    if (!rows || !rows.length) return '';
    var years = yearsOf(rows[0]);
    var notes = {};
    // Earlier years carry de-y-old so narrow screens can show the latest year only.
    var last = years[years.length - 1];
    var yc = function (y) { return y === last ? '' : ' de-y-old'; };
    var head = '<thead><tr><th scope="col" rowspan="2" class="de-metric">Measure</th>' +
      years.map(function (y) {
        var n = spec.neutral && counts ? counts[y] : null;
        return '<th scope="colgroup" colspan="3" class="num de-year' + yc(y) + '">' + esc(y) +
          (n === null || n === undefined ? '' : '<br><span class="de-muted de-n">' + esc('Lender: ' + Number(n).toLocaleString('en-US') + ' ' + (APPS ? (n === 1 ? 'application' : 'applications') : (n === 1 ? 'loan' : 'loans'))) + '</span>') + '</th>';
      }).join('') +
      '</tr><tr>' + years.map(function (y) { return '<th scope="col" class="num' + yc(y) + '">Lender</th><th scope="col" class="num' + yc(y) + '">Peers</th><th scope="col" class="num' + yc(y) + '">Diff.</th>'; }).join('') + '</tr></thead>';
    var body = rows.map(function (r) {
      var sm = splitMetric(r.Metric || '');
      var isTotal = sm.label === 'Total Loans';
      if (!isTotal) sm.notes.forEach(function (n) { notes[n] = true; });
      var cells = years.map(function (y) {
        var c = diffCell(r, y, spec.neutral);
        if (isTotal) c = '<td class="num de-diff">' + DASH + '</td>';
        var subj = value(r[y + '_Subject'], isTotal);
        if (spec.neutral && isSmall(counts, y) && subj !== DASH) {
          // Few loans: the lender's average and its gap are muted and marked.
          subj = '<span class="de-muted">' + subj + '</span><span class="de-nt" title="' + esc(U.t(APPS, 'Fewer than ' + CAUTION_BASE + ' lender loans this year')) + '">&Dagger;</span>';
          c = c.replace('<span class="de-change">', '<span class="de-change de-muted">');
        }
        // A column of shares shows the loans behind each on hover (app_peek.js; Jay, 2026-12-13); the Diff column,
        // the Total row and the cost averages are not shares of loans.
        var pk = function (who, shown) {
          var t = isTotal || spec.neutral || shown === DASH ? null : C.peekText(APPS, r[y + '_' + who + '_n']);
          return t ? ' data-peek="' + esc(t) + '"' : '';
        };
        var peerShown = value(r[y + '_Peer'], isTotal);
        return '<td class="num' + yc(y) + '"' + pk('Subject', subj) + '>' + subj + '</td><td class="num' + yc(y) + '"' + pk('Peer', peerShown) + '>' + peerShown + '</td>' +
          c.replace('class="num de-diff"', 'class="num de-diff' + yc(y) + '"');
      }).join('');
      // Share rows say "(%)" in the measure name, so their figures are not read as
      // loan counts; Total Loans is a count and keeps its plain name (Jay, 2026-12-03).
      // The loan costs table (neutral) holds dollars and rates, not shares.
      var shown = U.t(APPS, isTotal || spec.neutral ? sm.label : sm.label + ' (%)');
      return '<tr class="' + rowClass(spec.key, sm.label) + '"><th scope="row">' + esc(shown) + '</th>' + cells + '</tr>';
    }).join('');
    // A year the lender made no loans is the lender's gap, not the peers': say so, and never blame the peers for it.
    var noLender = years.filter(function (y) { return rows.length && rows.every(function (r) { return r[y + '_Subject'] === 'N/A' || r[y + '_Subject'] == null; }); });
    var noPeers = years.filter(function (y) { return noLender.indexOf(y) === -1 && rows.some(function (r) { return r.Metric !== 'Total Loans' && r[y + '_Peer'] === 'N/A'; }); });
    var hasTotal = rows.some(function (r) { return splitMetric(r.Metric || '').label === 'Total Loans'; });
    var fewCost = spec.neutral && years.some(function (y) { return isSmall(counts, y); });
    var anyUntested = !spec.neutral && rows.some(function (r) { return years.some(function (y) { return r[y + '_Diff_Tested'] === false; }); });
    var defs = Object.keys(notes);
    var defText = defs.length ? (defs.join('; ').indexOf('two or more races') !== -1 ? ' <strong>Multi-racial definition:</strong> ' : ' <strong>Definitions:</strong> ') + esc(defs.join('; ')) + '.' : '';
    var yr = yearsAll.length ? ' <strong>Years:</strong> ' + esc(yearsAll[0]) + (yearsAll.length > 1 ? ' to ' + esc(yearsAll[yearsAll.length - 1]) : '') + '.' : '';
    return '<h4 class="app-table-title">Table ' + (idx + 1) + ': ' + esc(U.t(APPS, spec.title)) + '</h4>' +
      '<div class="app-table-wrap"><table class="app-table de-compare">' + head + '<tbody>' + body + '</tbody></table></div>' +
      '<p class="app-caption">' + U.t(APPS, '<strong>Source:</strong> HMDA, compiled and maintained in NCRC\'s curated databases. ' +
      (spec.neutral ? 'Averages per loan, weighted by the number of loans. Interest rate differences are in percentage points; dollar differences are lender minus peers.' + (APPS ? ' COSTSNOTE' : '')
                    : (spec.key === 'loans_by_race_ethnicity'
                        ? (raceText || 'Shares are of loans with race and ethnicity data. Loans with none are excluded.') + ' '
                        : spec.key === 'loans_by_borrower_income'
                          ? 'Shares are of loans that reported an income above zero. Loans with income left blank or reported as zero or less are left out of these shares and stay in Total Loans. ' + (incomeNote ? incomeNote + ' ' : '')
                          : 'Shares are of all loans. ') + 'Differences are lender minus peers, in percentage points.') + defText + yr +
      (cutoffNote && spec.key === 'loans_by_neighborhood_demographics' ? ' ' + esc(cutoffNote) : '') +   // the area's actual cutoffs (Jay, 2026-12-17)
      (hasTotal ? ' The peer Total Loans figure is the combined count for all peer lenders.' : '') +
      (noLender.length ? U.t(APPS, ' The lender had no loans in ' + esc(noLender.join(', ')) + ', so no comparison is shown for ' + (noLender.length > 1 ? 'those years.' : 'that year.')) : '') +
      (noPeers.length ? ' The peer group had no loans in ' + esc(noPeers.join(', ')) + ', so no comparison is shown for ' + (noPeers.length > 1 ? 'those years.' : 'that year.') : '') +
      (fewCost ? ' <strong>&Dagger;</strong> The lender’s average rests on fewer than ' + CAUTION_BASE + ' loans that year. A few large loans can move these averages a lot, so treat it and its gap with caution.' : '') +
      (anyUntested ? ' <strong>&dagger;</strong> Too few loans to test whether the gap is statistically significant (fewer than 30 lender loans that year, or fewer than 5 expected loans in the group), so no claim is made.' : '')).replace(' COSTSNOTE', ' ' + COSTS_APPS_NOTE) + '</p>';
  }

  function renderPurpose(section2, purpose, years) {
    var data = (section2 && section2.by_purpose && section2.by_purpose[purpose]) || {};
    var counts = lenderCounts(data.loans_by_race_ethnicity);
    var html = TABLES.map(function (spec, i) { return tableHtml(spec, data[spec.key], i, years, counts, (data.race_disclosure || {}).text, data.income_exclusion_note, (section2 || {}).minority_cutoff_note); }).join('');
    document.getElementById('deSection2Tables').innerHTML = html || '<p class="app-empty">No comparison data is available for this loan purpose.</p>';
  }

  function count(n) { return Number(n).toLocaleString('en-US'); }

  /** The peer list under Section 2 for one loan purpose tab. Rows carry data-purpose when peers are chosen by purpose. */
  function drawPeerList(metadata, view, PE) {
    var det = document.getElementById('dePeerList');
    if (!det) return;
    var rows = [].slice.call(det.querySelectorAll('tbody tr'));
    var byPurpose = rows.some(function (r) { return r.getAttribute('data-purpose'); });
    var shown = rows.filter(function (r) { var p = r.getAttribute('data-purpose'); return !p || p === view.purpose; });
    rows.forEach(function (r) { r.hidden = shown.indexOf(r) === -1; });
    var e = PE.purposeEntry(metadata, view.purpose);
    var total = byPurpose ? (e ? e.count : shown.length) : Number((det.querySelector('table') || det).getAttribute('data-total')) || shown.length;
    det.hidden = !shown.length;
    var user = !!metadata.peers_chosen_by_user;
    var sum = det.querySelector('summary');
    if (sum) sum.textContent = 'Who the peers are (' + count(total) + (total === 1 ? ' lender' : ' lenders') + (user ? ', chosen by the user' : '') + (byPurpose ? ', ' + view.word : '') + ')';
    var note = det.querySelector('.de-peers-note');
    if (note) note.textContent = (user ? 'You chose these peers. ' : '') + 'Loans are those counted in this report: the same counties, years and filters' + (byPurpose ? ', in this loan purpose' : '') + '.' +
      (total > shown.length ? ' The ' + count(shown.length) + ' largest are shown. The Excel download lists all ' + count(total) + '.' : '');
  }

  /** onPurpose(key, pv) is called with the view when it is first drawn and each time it changes (the page summary follows it). */
  function init(reportData, metadata, onPurpose) {
    APPS = U.isApplications(reportData, metadata);
    var PE = root.DELenderPeers || (typeof require === 'function' ? require('./de_lender_peers.js') : null);
    var s2 = reportData.section2, years = (s2 && s2.years) || reportData.years || [];
    var unit = APPS ? 'applications' : 'loans';
    // Tabs follow the purposes chosen (see DEUnits.purposeViews): one per purpose, no combined view. One purpose: no tab bar.
    var pv = U.purposeViews(APPS, (metadata.hmda_filters || {}).loan_purpose, Object.keys((s2 && s2.by_purpose) || {}));
    var list = document.querySelector('.de-tabs');
    var h = document.querySelector('#deSection2 h3');
    var heading = h ? h.textContent : '';
    function show(key) {
      var view = pv.views.filter(function (v) { return v.key === key; })[0] || { key: key, word: '', purpose: null };
      var peerNote = document.getElementById('deSection2PeerNote');
      document.getElementById('deSection2Intro').textContent = U.t(APPS, PE.introText(metadata, view.purpose));
      var text = view.word ? PE.statusNote(metadata, view.purpose, view.word, unit) : '';
      if (peerNote) { peerNote.textContent = text; peerNote.hidden = !text; }
      drawPeerList(metadata, view, PE);
      renderPurpose(s2, key, years);
      if (onPurpose) onPurpose(key, pv);
    }
    U.drawTabs(list, pv);
    if (pv.single && h) h.textContent = heading + ', ' + pv.single;
    if (list) list.addEventListener('click', function (e) {
      var t = e.target.closest('.de-tab');
      if (!t) return;
      list.querySelectorAll('.de-tab').forEach(function (o) { o.setAttribute('aria-selected', o === t ? 'true' : 'false'); });
      show(t.getAttribute('data-purpose'));
    });
    show(pv.first);
  }

  root.DELenderTables = { init: init, tableHtml: tableHtml, lenderCounts: lenderCounts, CAUTION_BASE: CAUTION_BASE };
})(window);
