/**
 * DataExplorer Lender Report page: header facts, summary tiles, Section 1
 * charts and top metros, then hands off to DELenderBackground (Lender
 * Background), DELenderTables (Section 2) and DELenderExport (Excel).
 * Data is injected by lender_report.html as window.DE_LENDER.
 *
 * Chart colors follow LendSight (ls_charts.js): home purchase --ncrc-blue-500,
 * refinance --ncrc-cyan-500, home equity --ncrc-gold.
 */
(function (root) {
  'use strict';

  var R = root.AppReport, esc = R.esc, C = R.charts;
  var DASH = '—';
  var U = root.DEUnits;
  var cfg = root.DE_LENDER || {};
  var rd = cfg.reportData || {}, md = cfg.metadata || {};
  // Applications mode (action taken 1 to 5) counts applications, not originations.
  var APPS = U.isApplications(rd, md);
  var UNIT = APPS ? 'Applications' : 'Originations';
  var UNIT_LOWER = APPS ? 'applications' : 'originations';
  var ALL_UNIT = APPS ? 'All applications' : 'All loans';

  var PURPOSES = [
    { key: 'Home Purchase', color: '--ncrc-blue-500' },
    { key: 'Refinance', color: '--ncrc-cyan-500' },
    { key: 'Home Equity', color: '--ncrc-gold' }
  ];
  var CODES = {
    action_taken: { 1: 'Originations', 2: 'Approved but not accepted', 3: 'Denied', 4: 'Withdrawn', 5: 'File closed', 6: 'Purchased' },
    occupancy_type: { 1: 'Owner-occupied', 2: 'Second home', 3: 'Investment' },
    construction_method: { 1: 'Site-built', 2: 'Manufactured' },
    loan_type: { 1: 'Conventional', 2: 'FHA', 3: 'VA', 4: 'USDA' },
    loan_purpose: { purchase: 'Home purchase', refinance: 'Refinance', equity: 'Home equity' }
  };

  function $(id) { return document.getElementById(id); }
  function yearsLabel(ys) { ys = (ys || []).slice().sort(); return ys.length ? (ys.length > 1 ? ys[0] + ' to ' + ys[ys.length - 1] : String(ys[0])) : DASH; }
  function codes(field, list) { return [].concat(list || []).map(function (c) { return (CODES[field] || {})[c] || c; }).join(', '); }

  function filtersText(f) {
    if (!f) return DASH;
    var parts = [];
    if (f.action_taken) parts.push('Action: ' + codes('action_taken', f.action_taken));
    if (f.occupancy_type) parts.push('Occupancy: ' + codes('occupancy_type', f.occupancy_type));
    if (f.total_units) parts.push('Units: ' + [].concat(f.total_units).join(', '));
    if (f.construction_method) parts.push('Construction: ' + codes('construction_method', f.construction_method));
    if (f.loan_purpose) parts.push('Loan purpose: ' + codes('loan_purpose', f.loan_purpose));
    if (f.loan_type) parts.push('Loan type: ' + codes('loan_type', f.loan_type));
    if (f.reverse_mortgage) parts.push('Reverse mortgages ' + f.reverse_mortgage);
    parts.push(f.lien_status === 'all' ? 'All liens' : 'First lien for purchase and refinance');
    return parts.join('; ');
  }

  // Plain-language description of the geography chosen in the wizard, used by the
  // title, the Geography fact and the first summary tile.
  function geo() {
    var scope = md.geography_scope, mk = md.markets_analyzed || [];
    var n = mk.length, plural = n === 1 ? 'market' : 'markets';
    if (scope === 'custom' && n === 1) {
      var m = mk[0], short = String(m.name).split(/[-,]/)[0];
      var cs = m.total_counties && m.counties < m.total_counties
        ? m.counties + ' of ' + m.total_counties + ' counties'
        : 'all ' + m.counties + ' ' + (m.counties === 1 ? 'county' : 'counties');
      var nonMetro = /non-metro$/.test(m.name);
      // One county of several: name the county, so the figures are not read as the whole metro's.
      var picked = md.selected_counties || [];
      if (picked.length === 1 && m.counties === 1 && m.total_counties !== 1 && picked[0].name) {
        return { title: ' in ' + picked[0].name, line: picked[0].name + ' (' + cs + ' in ' + m.name + ')', tile: 'In ' + picked[0].name };
      }
      if (m.total_counties && m.counties < m.total_counties && !nonMetro) {
        return { title: ' in ' + m.counties + ' counties of ' + m.name, line: m.name + ', ' + cs, tile: 'In ' + cs + ' of the ' + short + ' metro' };
      }
      return { title: ' in ' + m.name, line: m.name + ', ' + cs, tile: nonMetro ? 'In ' + m.name + ' counties' : 'In the ' + short + ' metro' };
    }
    if (scope === 'loan_cbsas') return { title: ' in ' + n + ' ' + plural, line: U.t(APPS, 'Metros with at least 1% of the lender’s loans, ' + n + ' ' + plural), tile: 'In the ' + n + ' ' + plural + ' analyzed' };
    if (scope === 'branch_cbsas') return { title: ' in ' + n + ' ' + plural, line: 'Metros with more than 1% of the lender’s branches, ' + n + ' ' + plural + (md.branch_source ? ' (' + md.branch_source + ')' : ''), tile: 'In the ' + n + ' ' + plural + ' analyzed' };
    if (scope === 'all_cbsas') return { title: ', nationwide', line: 'Nationwide, every county where the lender made loans', tile: 'Nationwide' };
    return { title: '', line: (md.geographic_selection_method || DASH) + (md.geography ? ', ' + md.geography : ''), tile: 'In the analysis geography' };
  }

  // All-caps names from lender lists ("NAVY FCU", "PARK RIVER") in title case; short forms stay capitals.
  function niceName(v) {
    var t = String(v || '');
    if (!t || t !== t.toUpperCase() || !/[A-Z]/.test(t)) return t;
    return t.toLowerCase().replace(/(^|[\s\-\/(&])([a-z])/g, function (m, p, c) { return p + c.toUpperCase(); })
      .replace(/\b(Fcu|Cu|Na|Usa|Llc|Fsb|Ssb|Ii|Iii|Iv)\b/g, function (m) { return m.toUpperCase(); })
      .replace(/\bN\.a\./g, 'N.A.')
      .replace(/(\s)(Of|And|The|For|In|At)(?=\s)/g, function (m, sp, w) { return sp + w.toLowerCase(); });
  }

  function facts() {
    var l = md.lender || rd.lender_info || {};
    // RSSD: HMDA uses -1 or 0 for "none on file"; leading zeros dropped. The parent company is in
    // Table A (Lender profile), from the FDIC holding company or GLEIF, so it is not repeated here.
    var rssd = /^-?\d+$/.test(String(l.rssd || '')) && Number(l.rssd) > 0 ? String(Number(l.rssd)) : null;
    var rows = [
      ['Lender', niceName(l.name)],
      ['Type', l.type_name || l.type],
      ['Location', [niceName(l.city), l.state].filter(Boolean).join(', ')],
      ['LEI', l.lei], ['RSSD', rssd],
      ['Years analyzed', yearsLabel(rd.years || md.years)],
      ['Peers', (root.DELenderPeers ? root.DELenderPeers.noPeersText(md) : '') || (md.peer_selection_method || DASH) + (md.peer_count !== undefined && !md.peers_chosen_by_user ? ', ' + Number(md.peer_count).toLocaleString('en-US') + (Number(md.peer_count) === 1 ? ' lender' : ' lenders') + (md.peers_by_purpose ? ' in all, counting each lender once across all years and loan purposes' : '') : '')],
      ['Geography', geo().line],
      ['HMDA filters', filtersText(md.hmda_filters)]
    ];
    $('deFacts').innerHTML = rows.filter(function (r) { return r[1]; }).map(function (r) {
      return '<div><dt>' + esc(r[0]) + '</dt><dd>' + esc(r[1]) + '</dd></div>';
    }).join('');
    $('deTitle').textContent = (l.name || 'Lender') + geo().title + ', ' + yearsLabel(rd.years || md.years);

    var markets = md.markets_analyzed || [];
    if (markets.length) {
      $('deMarketsDetails').hidden = false;
      $('deMarketsSummary').textContent = 'Markets analyzed (' + markets.length + ')';
      $('deMarketsList').innerHTML = markets.map(function (m) {
        return '<li>' + esc(m.name) + ' <span class="de-muted">(' + m.counties + ' ' + (m.counties === 1 ? 'county' : 'counties') + ')</span></li>';
      }).join('');
    }
  }

  // Summary tiles: latest year, lender against peers, from the Section 2 tables of the loan purpose tab selected.
  // The caption above the tiles and the first tile name the purpose. There is no combined view.
  function summary(key, pv) {
    var all = (rd.section2 && rd.section2.by_purpose && rd.section2.by_purpose[key]) || {};
    var view = (pv.views || []).filter(function (v) { return v.key === key; })[0] || { word: '' };
    var cap = $('deSummaryPurpose');
    if (cap) cap.textContent = view.word ? 'Summary for ' + view.word + ', most recent year' : '';
    var years = (rd.section2 && rd.section2.years) || rd.years || [];
    var y = years.length ? years[years.length - 1] : null;
    if (!y) { $('deSummary').hidden = true; return; }
    var find = function (table, starts) { return (all[table] || []).filter(function (r) { return String(r.Metric || '').indexOf(starts) === 0; })[0]; };
    var tiles = [];
    var total = find('loans_by_race_ethnicity', 'Total Loans');
    // A lender with no loans in the latest year: every tile is a dash with that reason, never 0.0% or N/A.
    var none = total ? !(parseFloat(String(total[y + '_Subject'] || '').replace(/,/g, '')) > 0) : false;
    var NONE_NOTE = 'The lender had no ' + UNIT_LOWER + ' in ' + y + '.';
    if (total) tiles.push({ fig: none ? DASH : total[y + '_Subject'], label: (view.word ? view.word.charAt(0).toUpperCase() + view.word.slice(1) + ' ' : '') + UNIT_LOWER + ', ' + y, note: none ? NONE_NOTE : geo().tile });
    // No share rests on fewer than MIN_BASE loans (shared with the Area Report tables).
    // The base is the Total Loans row: the lender's count for its figure, the combined
    // peer count for the peer figure.
    var MIN = root.DEAreaTables.MIN_BASE;
    var count = function (v) { var n = parseFloat(String(v === undefined || v === null ? '' : v).replace(/,/g, '')); return isNaN(n) ? null : n; };
    var lenderBase = total ? count(total[y + '_Subject']) : null;
    var peerBase = total ? count(total[y + '_Peer']) : null;
    var lenderSmall = lenderBase !== null && lenderBase < MIN;
    var noPeers = peerBase === 0 || (peerBase === null && Number(md.peer_count) === 0);
    var peerSmall = peerBase !== null && peerBase < MIN;
    [['loans_by_borrower_income', 'Low to Moderate Income Borrowers', 'To LMI borrowers'],
     ['loans_by_neighborhood_income', 'Low to Moderate Income Census Tracts', 'In LMI census tracts'],
     ['loans_by_neighborhood_demographics', 'Majority Minority', 'In majority-minority tracts']].forEach(function (t) {
      var r = find(t[0], t[1]);
      if (!r) return;
      var peerText = noPeers ? 'none in ' + y : peerSmall ? DASH + ' (the peer group had fewer than ' + MIN + ' ' + UNIT_LOWER + ')' : (r[y + '_Peer'] || DASH);
      tiles.push({
        fig: (lenderSmall || none) ? DASH : r[y + '_Subject'],
        label: t[2] + ', ' + y,
        note: (none ? NONE_NOTE + ' ' : lenderSmall ? 'Fewer than ' + MIN + ' ' + UNIT_LOWER + ', so no share is shown. ' : '') + 'Peers: ' + peerText
      });
    });
    // Minority borrowers (Jay, 2026-12-13), as in LendSight: the lender's share of loans to borrowers who reported a
    // race or ethnicity and are not non-Hispanic White, beside its peers', over loans with race and ethnicity data.
    // It sits before the LMI tracts tile. No tile for a report stored before the White count was kept.
    var white = find('loans_by_race_ethnicity', 'White');
    var mine = root.DECounts.minorityShare(white, y, 'Subject'), theirs = root.DECounts.minorityShare(white, y, 'Peer');
    if (white && (mine !== null || theirs !== null || none)) {
      var minorityPeers = noPeers ? 'none in ' + y : peerSmall ? DASH + ' (the peer group had fewer than ' + MIN + ' ' + UNIT_LOWER + ')' : (theirs === null ? DASH : theirs.toFixed(1) + '%');
      var at = tiles.map(function (t) { return t.label.indexOf('In LMI census tracts') === 0; }).indexOf(true);
      tiles.splice(at < 0 ? tiles.length : at, 0, {
        fig: (lenderSmall || none || mine === null) ? DASH : mine.toFixed(1) + '%',
        label: 'To minority borrowers, ' + y,
        note: (none ? NONE_NOTE + ' ' : lenderSmall ? 'Fewer than ' + MIN + ' ' + UNIT_LOWER + ', so no share is shown. ' : '') + 'Peers: ' + minorityPeers
      });
    }
    $('deSummary').innerHTML = tiles.map(function (t) {
      return '<div><p class="app-summary-figure">' + esc(t.fig || DASH) + '</p><p class="app-summary-label">' + esc(t.label) + '</p><p class="app-summary-note">' + esc(t.note) + '</p></div>';
    }).join('');
  }

  function compactDollars(v) {
    var a = Math.abs(v);
    if (a >= 1e9) return '$' + (v / 1e9).toFixed(1) + 'B';
    if (a >= 1e6) return '$' + (v / 1e6).toFixed(0) + 'M';
    if (a >= 1e3) return '$' + (v / 1e3).toFixed(0) + 'K';
    return '$' + v;
  }

  function barChart(canvas, rows, dollars) {
    if (!rows || !rows.length) { canvas.closest('figure').hidden = true; return; }
    var ys = rows.map(function (r) { return String(r.year); });
    var sets = PURPOSES.filter(function (p) { return rows.some(function (r) { return r[p.key]; }); }).map(function (p) {
      return { label: p.key, data: rows.map(function (r) { return r[p.key] || 0; }), backgroundColor: C.token(p.color), borderWidth: 0, maxBarThickness: 48 };
    });
    C.draw(canvas, {
      type: 'bar',
      data: { labels: ys, datasets: sets },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: {
          legend: { position: 'bottom', labels: { boxWidth: 12 } },
          tooltip: { callbacks: { label: function (c) { return c.dataset.label + ': ' + (dollars ? '$' + Math.round(c.parsed.y).toLocaleString('en-US') : c.parsed.y.toLocaleString('en-US')); } } }
        },
        scales: {
          x: { grid: { display: false } },
          y: { beginAtZero: true, grid: { color: C.token('--ncrc-neutral-100') }, ticks: { callback: function (v) { return dollars ? compactDollars(v) : Number(v).toLocaleString('en-US'); } } }
        }
      }
    });
  }

  // Metros at 1% or more of the lender's loans (up to 10), then grouped rows.
  // The rule lives on the server (top_metros.py); grouped rows stay at the bottom.
  // Single-metro ("custom") reports: the selected area by county, every selected county listed.
  function counties() {
    var v = rd.top_counties;
    if (!v || !v.rows || !v.rows.length) { $('deMetrosBlock').hidden = true; return; }
    var n = function (x) { return (x === null || x === undefined) ? DASH : Number(x).toLocaleString('en-US'); };
    var p = function (x) { return (x === null || x === undefined) ? DASH : Number(x).toFixed(1) + '%'; };
    var area = (md.markets_analyzed || []).map(function (m) { return m.name; }).join('; ');
    $('deMetrosHeading').textContent = 'Where the lender lends' + (area ? ' in ' + area : ', by county');
    var t = $('deMetrosTable');
    t.tHead.innerHTML = '<tr><th scope="col">County</th><th scope="col" class="num">Share of ' + (APPS ? 'applications' : 'loans') + ' in this area</th><th scope="col" class="num">' + ALL_UNIT + '</th>' +
      '<th scope="col" class="num de-purpose">Home purchase</th><th scope="col" class="num de-purpose">Refinance</th><th scope="col" class="num de-purpose">Home equity</th></tr>';
    t.tBodies[0].innerHTML = v.rows.map(function (r) {
      return '<tr><th scope="row">' + esc(r.name) + '</th><td class="num">' + p(r.share_pct) + '</td><td class="num">' + n(r.all_loans) +
        '</td><td class="num de-purpose">' + n(r.home_purchase) + '</td><td class="num de-purpose">' + n(r.refinance) + '</td><td class="num de-purpose">' + n(r.home_equity) + '</td></tr>';
    }).join('');
    var context = v.area_share_of_national_pct !== null && v.area_share_of_national_pct !== undefined
      ? U.t(APPS, ' This area holds ' + p(v.area_share_of_national_pct) + ' of the lender’s loans nationwide (' + n(v.area_loans) + ' of ' + n(v.national_loans) + ').') : '';
    $('deMetrosCaption').innerHTML = '<strong>Source:</strong> HMDA, ' + esc(yearsLabel(rd.years)) + ', with the filters listed above. Every county selected for this report is listed, ' +
      'including counties with no ' + (APPS ? 'applications' : 'loans') + ' from the lender.' + esc(context);
  }

  function metros() {
    if (md.geography_scope === 'custom') { counties(); return; }
    var rows = rd.top_metros || [];
    if (!rows.length) { $('deMetrosBlock').hidden = true; return; }
    var n = function (v) { return (v === null || v === undefined) ? DASH : Number(v).toLocaleString('en-US'); };
    var p = function (v) { return (v === null || v === undefined) ? DASH : Number(v).toFixed(1) + '%'; };
    var t = $('deMetrosTable');
    t.tHead.innerHTML = '<tr><th scope="col">Metro</th><th scope="col" class="num">Share of ' + (APPS ? 'applications' : 'loans') + '</th><th scope="col" class="num">' + ALL_UNIT + '</th>' +
      '<th scope="col" class="num de-purpose">Home purchase</th><th scope="col" class="num de-purpose">Refinance</th><th scope="col" class="num de-purpose">Home equity</th></tr>';
    t.tBodies[0].innerHTML = rows.map(function (r) {
      var grouped = r.row_type === 'other' || r.row_type === 'nonmetro';
      return '<tr' + (grouped ? ' class="de-grouped"' : '') + '><th scope="row">' + esc(r.cbsa_name) + '</th><td class="num">' + p(r.share_pct) +
        '</td><td class="num">' + n(r.all_loans) + '</td><td class="num de-purpose">' + n(r.home_purchase) + '</td><td class="num de-purpose">' + n(r.refinance) +
        '</td><td class="num de-purpose">' + n(r.home_equity) + '</td></tr>';
    }).join('');
    var hasOther = rows.some(function (r) { return r.row_type === 'other'; });
    var hasRural = rows.some(function (r) { return r.row_type === 'nonmetro'; });
    var selectedOnly = md.national_data_unavailable || (rd.section1_scope || {}).all_metros === 'selected';
    var scope = md.national_data_unavailable
      ? 'limited to the selected geography because the lender\u2019s national data could not be loaded. '
      : selectedOnly ? 'limited to the selected geography. '
      : 'all of the lender\u2019s lending, not limited to the selected geography. ';
    $('deMetrosCaption').innerHTML = '<strong>Source:</strong> HMDA, ' + esc(yearsLabel(rd.years)) + ', ' + scope +
      'Metros listed individually hold at least 1% of the lender\u2019s ' + (APPS ? 'applications' : 'loans') + ', up to 10, or the 10 largest if none reach 1%. ' +
      (hasOther ? 'Smaller metros are grouped in one row. ' : '') + (hasRural ? 'Counties outside any metro are combined as non-metro areas. ' : '') +
      'The Excel download lists every metro and each state\u2019s non-metro area.';
  }

  function notices() {
    var msgs = [];
    if (md.national_data_unavailable) {
      msgs.push('The lender\u2019s national lending could not be loaded. The lending over time chart and the metros table cover only the selected geography.');
    }
    // Reports stored before peers were chosen by loan purpose: one message for the whole report.
    // Newer reports say it on each loan purpose tab (de_lender_tables.js, metadata.peers_by_purpose).
    if (!md.peers_by_purpose) {
      if (md.peer_count === 0) {
        msgs.push('No peer lending was found for the group chosen (' + (md.peer_selection_method || 'peers') + ') in this geography with these filters, so the tables show the lender without a peer comparison.');
      }
      if (md.peer_selection_strategy && md.peer_selection_strategy !== 'standard' && md.peer_selection_strategy !== 'custom') {
        msgs.push('No lenders fell in the requested peer range, so the peer group was widened. Peers are ' + (md.peer_selection_method || DASH) + '.');
      }
    }
    if (!msgs.length) return;
    var el = $('deStatus');
    el.textContent = msgs.join(' ');
    el.hidden = false;
  }

  function init() {
    notices();
    var chosen = U.chosenPurposes((md.hmda_filters || {}).loan_purpose);
    var title = $('deCountChartTitle');
    // Section 1 scope (report_data.section1_scope): the count chart is nationwide when national
    // rows loaded; the dollar chart always covers the analysis geography. Titles and caption say which.
    var sc = rd.section1_scope || {};
    var natCount = sc.loan_purpose === 'nationwide', natAmount = sc.loan_amounts === 'nationwide';
    if (title) title.textContent = UNIT + (chosen.length === 1 ? ' for ' + { purchase: 'home purchase', refinance: 'refinance', equity: 'home equity' }[chosen[0]] : ' by loan purpose') + (natCount ? ', nationwide' : ', analysis geography');
    var amtTitle = $('deAmountChartTitle');
    if (amtTitle) amtTitle.textContent = 'Dollar volume by loan purpose' + (natAmount ? ', nationwide' : ', analysis geography');
    var s1cap = $('deSection1Caption');
    if (s1cap) {
      var scopeText = natCount === natAmount
        ? (natCount ? 'Both charts cover all of the lender’s lending nationwide' : 'Both charts cover the lender’s lending in the analysis geography')
        : (natCount ? 'The count chart covers all of the lender’s lending nationwide. The dollar volume chart covers the analysis geography only'
                    : 'The count chart covers the analysis geography only. The dollar volume chart covers all of the lender’s lending nationwide');
      s1cap.innerHTML = '<strong>Source:</strong> HMDA, compiled and maintained in NCRC’s curated databases. ' + scopeText + ', with the filters listed above.';
    }
    var cv = $('dePurposeChart');
    if (cv) cv.setAttribute('aria-label', UNIT + ' by loan purpose and year');
    facts();
    root.DELenderBackground.render(rd.lender_background, md.lender || rd.lender_info);
    metros();
    root.DELenderTables.init(rd, md, summary);
    // Fixed text of the page (captions, legend, Methods) follows the unit chosen.
    if (APPS) {
      ['deSection1', 'deSection2Intro', 'deMethods'].forEach(function (id) { U.relabelDom(APPS, $(id)); });
      U.relabelDom(APPS, document.querySelector('.de-legend'));
    }
    C.ready().then(function () {
      barChart($('dePurposeChart'), rd.loan_purpose_over_time, false);
      barChart($('deAmountChart'), rd.loan_amount_purpose_over_time, true);
    }).catch(function () {
      document.querySelectorAll('.de-chart-pair figure').forEach(function (f) { f.insertAdjacentHTML('beforeend', '<p class="app-empty">The chart library did not load.</p>'); });
    });
    $('deExportXlsx').addEventListener('click', function () { root.DELenderExport.exportExcel(rd, md, cfg.jobId); });
    var dataBtn = $('deExportData');
    if (dataBtn) dataBtn.addEventListener('click', function () { root.DEDataExport.download('lender', cfg.jobId, dataBtn); });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})(window);
