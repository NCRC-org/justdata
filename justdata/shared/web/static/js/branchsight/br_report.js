/**
 * BranchSight report body (spec 04 Part B items 5 to 7): fills the cloned
 * #brReportTemplate from /report-data. Ported from the former report page;
 * years come from the data rather than literals.
 *
 * Summary strip: latest-year total, LMI only, MMCT only and both, from
 * Table 1's latest column, each with its net change since the first year.
 *
 * Section 2: the county beside the rest of its metro, its state and the
 * nation, drawn by the shared area_comparison.js (Jay, 2026-12-10). The
 * lead-in and caption are code's fixed text from the server (comparison.py).
 *
 * Geography Context: tract counts and population from /geography-context
 * (FFIEC census data, data_utils.tract_context), on the branch flags'
 * definitions. The county comes from the branch rows' geoid5.
 *
 * Chart colours: HHI bars --ncrc-blue-500; thresholds moderate (1,500)
 * --ncrc-gold and high (2,500) --ncrc-red.
 */
(function (root) {
  'use strict';

  var R = root.AppReport;
  var esc = R.esc;
  function BASE() { return (root.BRANCHSIGHT || {}).baseUrl || '/branchsight'; }

  // No data is an em dash; a missing year is a gap (Jad, 2026-11-17).
  var NO_DATA = '\u2014';

  function $(id) { return document.getElementById(id); }
  function num(v) { return v === null || v === undefined || v === '' ? null : R.sortNumber(v); }
  function fmtInt(v) { var n = num(v); return n === null ? NO_DATA : Math.round(n).toLocaleString(); }
  function signed(v) {
    var n = num(v);
    if (n === null) return NO_DATA;
    return (n > 0 ? '+' : '') + Math.round(n).toLocaleString();
  }
  // A bank's net change, or "New to this county" (T4), as the server sends it.
  function netChange(v) { return typeof v === 'string' && !/^[-+\d.,\s]+$/.test(v) && v !== NO_DATA ? v : signed(v); }
  // Branch change footnote, the same line as the PDF and Excel (report_builder.BANK_CHANGE_NOTE).
  var BANK_CHANGE_NOTE = "Net change counts all of a bank's branches.";

  function fill(attr, value) {
    Array.prototype.forEach.call(document.querySelectorAll('[data-br="' + attr + '"]'), function (el) { el.textContent = value; });
  }

  function yearsOf(rows) {
    return Object.keys(rows[0] || {}).filter(function (k) { return /^\d{4}$/.test(k); }).sort();
  }

  function rowFor(rows, variable) {
    return (rows || []).filter(function (r) { return r.Variable === variable; })[0];
  }

  // ---- Summary strip --------------------------------------------------------

  var CATEGORIES = [['Total Branches', 'Branches'], ['LMI Only Branches', 'LMI only'],
                    ['MMCT Only Branches', 'MMCT only'], ['Both LMICT/MMCT Branches', 'Both LMICT and MMCT']];

  function summary(rows, years) {
    var first = years[0], last = years[years.length - 1];
    var total = num((rowFor(rows, 'Total Branches') || {})[last]);
    var cards = CATEGORIES.map(function (c, i) {
      var r = rowFor(rows, c[0]);
      if (!r) return '';
      var n = num(r[last]);
      var share = i && total && n !== null ? ' (' + (n / total * 100).toFixed(1) + '%)' : '';
      return '<div><p class="app-summary-figure">' + esc(fmtInt(n)) + '</p>' +
        '<p class="app-summary-label">' + esc(c[1] + ', ' + last + share) + '</p>' +
        (num(r['Net Change']) === null ? '' : '<p class="app-summary-note">' + esc(signed(r['Net Change']) + ' since ' + first) + '</p>') + '</div>';
    });
    // The net change card sits right after Total Branches (Jay, 2026-12-13).
    cards.splice(1, 0, netChangeCard(rows, years));
    $('brSummary').innerHTML = cards.join('');
  }

  /** Net change card (Jay, 2026-12-13): the gain or loss of branches over the whole study period,
   *  last year minus first year, with the two counts behind it. Nothing when either year is missing. */
  function netChangeCard(rows, years) {
    var first = years[0], last = years[years.length - 1];
    var r = rowFor(rows, 'Total Branches');
    var a = r ? num(r[first]) : null, b = r ? num(r[last]) : null;
    if (a === null || b === null || first === last) return '';
    return '<div><p class="app-summary-figure">' + esc(signed(b - a)) + '</p>' +
      '<p class="app-summary-label">' + esc('Net change in branches, ' + first + ' to ' + last) + '</p>' +
      '<p class="app-summary-note">' + esc(fmtInt(a) + ' in ' + first + ', ' + fmtInt(b) + ' in ' + last) + '</p></div>';
  }

  // ---- Executive summary ----------------------------------------------------

  /* Washington, DC in titles and on first mention; DC in later sentences (Jay, 2026-12-09). */
  function inText(p) { return p === 'Washington, DC' ? 'DC' : p; }
  function executiveSummary(place, years, comp) {
    var first = years[0], last = years[years.length - 1];
    var compared = comp && (comp.rows || []).length ? window.AreaComparison.wording(!!comp.dc, comp.metro || null, '').areas : '';
    $('brExecutiveSummary').innerHTML = '<p>' + esc(
      'This report provides an analysis of bank branch locations and distribution patterns in ' + place + '. ' +
      'The analysis covers the period from ' + first + ' through ' + last + ' and examines branch distribution patterns, ' +
      'including the location of branches in Low-to-Moderate Income (LMI) census tracts and Majority-Minority Census Tracts (MMCT). ' +
      'The data for this report comes from the Federal Deposit Insurance Corporation (FDIC) Summary of Deposits (SOD), ' +
      'which is compiled annually by the FDIC and maintained in NCRC\'s curated databases. ' +
      'The report presents data in tables showing yearly breakdowns, ' +
      (compared ? 'a comparison with ' + compared + ', ' : '') + 'and analysis by bank.') + '</p>';
    $('brCensusNote').hidden = !(years.indexOf('2021') >= 0 && years.indexOf('2022') >= 0);
  }

  // ---- Geography context (FFIEC census data) -------------------------------

  function geography(geoid5) {
    if (!/^\d{5}$/.test(geoid5 || '')) return Promise.resolve();
    return root.AppRun.getJSON(BASE() + '/geography-context/' + geoid5).then(function (res) {
      if (res.status !== 200 || !res.body.groups) throw new Error('no context');
      var g = res.body.groups, totalPop = g.all.population;
      var rows = [['All census tracts', 'all'], ['LMI tracts, majority white', 'lmi_only'],
                  ['Majority-minority tracts, middle or upper income', 'mmct_only'], ['Both LMI and majority-minority', 'both']];
      $('brGeographyTable').tBodies[0].innerHTML = rows.map(function (r) {
        var x = g[r[1]];
        return '<tr><th scope="row">' + esc(r[0]) + '</th><td class="num">' + x.tracts.toLocaleString() + '</td><td class="num">' +
          x.population.toLocaleString() + '</td><td class="num">' + (totalPop ? (x.population / totalPop * 100).toFixed(1) + '%' : NO_DATA) + '</td></tr>';
      }).join('');
      $('brGeographyCaption').textContent = 'Source: FFIEC census data' + (res.body.ffiec_year ? ', ' + res.body.ffiec_year : '') + ', compiled by NCRC. ' +
        'LMI tracts are FFIEC low- or moderate-income tracts (median family income below 80% of the area median); ' +
        'majority-minority tracts have a minority share of 50% or more. These are the definitions the branch counts use. Tracts with no population are left out.';
      $('brGeography').hidden = false;
    }).catch(function () { $('brGeography').hidden = true; });
  }

  // ---- Section 1: yearly breakdown -----------------------------------------

  function summaryTable(rows, years, place, lmi, pop) {
    var first = years[0], last = years[years.length - 1];
    // Drawn by LendSight's year-by-year table (trend line, colored change), so the apps match.
    // Each tract type is a share of that year's total branches; the Total row stays a count. Hovering
    // a column of percentages shows the number of branches behind each and goes back when the pointer moves off
    // (app_peek.js; Jay, 2026-12-13). The trend line and Net Change are branch counts.
    var totalRow = rowFor(rows, 'Total Branches') || {};
    var raw = {}, counts = {};
    rows.forEach(function (r) {
      raw[r.Variable] = years.map(function (y) { return num(r[y]); });
      counts[r.Variable] = r;
    });
    // Population Share (Jay, 2026-12-14): the share of the county's population living in each tract type,
    // the figures of the Geography Context table below (stored with the report as population_share).
    var POP_KEY = { 'LMI Only Branches': 'lmi_only', 'MMCT Only Branches': 'mmct_only', 'Both LMICT/MMCT Branches': 'both' };
    var popShares = pop && pop.shares ? pop.shares : null;
    var data = rows.map(function (r) {
      var row = { Metric: r.Variable };
      if (popShares) {
        var ps = r.Variable === 'Total Branches' ? 100 : num(popShares[POP_KEY[r.Variable]]);
        row['Population Share (%)'] = ps === null ? NO_DATA : ps.toFixed(1) + '%';
      }
      years.forEach(function (y) {
        var n = num(r[y]), t = num(totalRow[y]);
        row[y] = r.Variable !== 'Total Branches' ? (n === null || !t ? NO_DATA : (n / t * 100).toFixed(1) + '%') : fmtInt(r[y]);
      });
      row.Change = signed(r['Net Change']);
      return row;
    });
    root.LendSight.tables.unified($('brSummaryTable'), data, {
      metricLabel: 'Variable', isTotal: function (m) { return m === 'Total Branches'; },
      trend: function (row) { return raw[row.Metric] || null; },
      peek: function (metric, y) { var n = num((counts[metric] || {})[y]); return n === null ? null : fmtInt(n); }
    });
    $('brSummaryIntro').innerHTML = '<p>' + esc(
      'This table presents the yearly summary of bank branch activity in ' + inText(place) + ' from ' + first + ' to ' + last + '. ' +
      'The data shows total branch counts, as well as branches located in Low-to-Moderate Income (LMI) census tracts, ' +
      'Majority-Minority Census Tracts (MMCT), and tracts that qualify as both.') + '</p><p>' + esc(
      'The Net Change column shows the difference between the first and last year of the analysis period, ' +
      'helping identify overall trends in branch presence across different community types.') + '</p>' +
      ((lmi || {}).tract ? '<p>' + esc(lmi.tract) + '</p>' : '');
    $('brSummaryCaption').textContent = 'Source: FDIC Summary of Deposits. County: ' + place + '. Years: ' + first + '-' + last +
      '. Tract types are shares of that year\'s total branches. Hover over a column of percentages to see the number of branches. The trend line and Net Change are branch counts.' +
      (popShares ? ' Pop. share is the share of the county\'s population living in each tract type, from FFIEC census data' +
        (pop.ffiec_year ? ', ' + pop.ffiec_year : '') + '.' : '') + ' The Excel download has every number.';
  }

  /* LMI in dollars and the metro's counties, written by code on the server (lmi_definition). */
  function lmiMethods(lmi) {
    var box = $('brLmiMethods');
    if (!box) return;
    var texts = [(lmi || {}).methods, (lmi || {}).metro_counties].filter(Boolean);
    box.innerHTML = texts.map(function (t) { return '<p>' + esc(t) + '</p>'; }).join('');
    box.hidden = !texts.length;
  }

  // ---- Section 2: county, metro, state and national comparison --------------

  function comparisonValue(metric, v) {
    var n = num(v);
    if (n === null) return NO_DATA;
    return metric.indexOf('%') >= 0 ? n.toFixed(1) + '%' : fmtInt(n);
  }

  function comparison(comp) {
    var rows = (comp && comp.rows) || [];
    if (!rows.length) { $('brSection2').hidden = true; return; }
    var words = window.AreaComparison.wording(!!comp.dc, window.AreaComparison.hasMetro(rows) ? comp.metro : null,
                                              comp.dc ? 'DC' : 'this county');
    $('brComparisonTitle').textContent = 'Section 2: ' + words.title;
    fill('comparison-year', comp.year || '');
    window.AreaComparison.renderTable($('brComparisonTable'), rows, {
      metroLabel: words.metroLabel, trend: comp.trend, format: function (m, c, v) { return comparisonValue(m, v); } });
    $('brComparisonIntro').textContent = comp.intro || '';
    $('brComparisonCaption').textContent = comp.caption || '';
    $('brSection2').hidden = false;
  }

  // ---- Section 3: bank networks ---------------------------------------------

  function bankTable(rows, years, place) {
    var first = years[0], last = years[years.length - 1];
    if (last) fill('bank-year', last);
    // No branch rows for the county in the latest year: say so and hide the empty table.
    var empty = !rows || !rows.length;
    var wrap = $('brBankTable').parentNode;
    wrap.hidden = empty;
    $('brBankCaption').hidden = empty;
    $('brBankExpand').parentNode.hidden = empty;
    if (empty) {
      $('brBankIntro').innerHTML = '<p>' + esc('There are no branch data for ' + inText(place) + ' in ' + last + ', so no bank table is shown.') + '</p>';
      $('brBankCaption').textContent = '';
      return;
    }
    // The tract columns arrive as "3 (30.0%)". The table shows the share and sorts on it; hovering a column of
    // shares shows the number of branches and goes back when the pointer moves off (Jay, 2026-12-13).
    var TRACT = ['LMI Only Branches', 'MMCT Only Branches', 'Both LMICT/MMCT Branches'];
    var fmtShare = function (v) { return v === null || v === undefined ? NO_DATA : v.toFixed(1) + '%'; };
    var split = rows.map(function (r) {
      var out = Object.assign({}, r);
      TRACT.forEach(function (k) {
        var m = String(r[k] === null || r[k] === undefined ? '' : r[k]).match(/^\s*([\d,]+)\s*(?:\(\s*([\d.]+)%\s*\))?/);
        out[k + ' #'] = m ? parseInt(m[1].replace(/,/g, ''), 10) : null;
        out[k + ' %'] = m && m[2] !== undefined ? parseFloat(m[2]) : null;
      });
      return out;
    });
    function peekCount(k) {
      return function (row) {
        var n = row[k + ' #'];
        return n === null || n === undefined ? '' : Math.round(n).toLocaleString();
      };
    }
    var columns = [
      { key: 'Bank Name', label: 'Bank' },
      { key: 'Total Branches', label: 'Branches', numeric: true, format: fmtInt },
      { key: 'Deposits ($ Millions)', label: 'Deposits ($M)', numeric: true, format: fmtInt },
      { key: TRACT[0] + ' %', label: 'LMI only', numeric: true, format: fmtShare, peek: peekCount(TRACT[0]) },
      { key: TRACT[1] + ' %', label: 'MMCT only', numeric: true, format: fmtShare, peek: peekCount(TRACT[1]) },
      { key: TRACT[2] + ' %', label: 'Both', numeric: true, format: fmtShare, peek: peekCount(TRACT[2]) },
      { key: 'Net Change', label: 'Net change', numeric: true, format: netChange }
    ];
    R.sortableTable($('brBankTable'), split, columns, {
      topN: 10, expandButton: $('brBankExpand'),
      labels: { noun: 'banks' },
      defaultSort: function (a, b) { return num(b['Total Branches']) - num(a['Total Branches']); }
    });

    $('brBankIntro').innerHTML = '<p>' + esc(
      'This table shows the top bank networks by branch count in ' + inText(place) + ', ranked by total branches in the most recent year (' + last + '). ' +
      'The table includes branch distribution across LMI and majority-minority census tracts, as well as net changes over the analysis period.') +
      '</p><p><strong>Note on significant changes:</strong> ' + esc(
      'Large changes in branch counts may reflect mergers, acquisitions, divestitures, or branch network restructuring rather than organic growth or decline. ' +
      'Researchers should consult FDIC merger records for the ' + first + ' to ' + last + ' period to identify specific transactions that may have affected these figures.') + '</p>';
    $('brBankCaption').textContent = 'Source: FDIC Summary of Deposits. Year: ' + last + ' (most recent year in report). ' +
      'Deposits in millions of dollars. LMI only, MMCT only and Both show each bank\'s share of its branches in those tracts; hover over a column of shares to see the number of branches. ' +
      'Both means tracts that are LMI and majority-minority. Net change is ' + first + ' to ' + last +
      ', with banks matched across years on their FDIC RSSD ID. ' + BANK_CHANGE_NOTE;
  }

  // ---- Section 4: HHI -------------------------------------------------------

  function hhi(rows) {
    var data = (rows || []).slice().sort(function (a, b) { return a.year - b.year; });
    if (!data.length) return Promise.resolve();
    $('brSection4').hidden = false;
    var C = R.charts, blue = C.token('--ncrc-blue-500');
    var values = data.map(function (d) { return num(d.hhi_value); });   // null stays a gap
    var present = values.filter(function (v) { return v !== null; });
    return C.ready().then(function () {
      C.draw($('brHhiChart'), {
        type: 'bar',
        data: { labels: data.map(function (d) { return String(d.year); }),
                datasets: [{ label: 'HHI', data: values, backgroundColor: blue, borderColor: blue, borderWidth: 1 }] },
        options: {
          responsive: true, maintainAspectRatio: false,
          plugins: {
            legend: { display: false },
            tooltip: { callbacks: { label: function (ctx) { return 'HHI: ' + Math.round(ctx.parsed.y).toLocaleString(); } } },
            annotation: C.thresholds([
              { value: 1500, label: 'Moderate (1,500 and above)', color: C.token('--ncrc-gold') },
              { value: 2500, label: 'High (above 2,500)', color: C.token('--ncrc-red') }
            ])
          },
          scales: { y: { beginAtZero: true, max: Math.max(Math.max.apply(null, present.concat([2500])) * 1.15, 3000),
                         title: { display: true, text: 'HHI' }, ticks: { callback: function (v) { return v.toLocaleString(); } } },
                    x: { title: { display: true, text: 'Year' } } }
        }
      });
    });
  }

  /** Fill the narrative slots (again when the text arrives after the tables). */
  function narratives(data, md) {
    var ai = md.ai_insights || {};
    var tn = ai.table_narratives || {};
    // Key Findings and sections are written by code; the overview is the one AI slot,
    // captioned only when the model wrote it.
    R.overview($('brAiOverview'), ai);
    R.narrative($('brKeyFindings'), ai.key_findings, true);
    R.narrative($('brSummaryNarrative'), tn.table1, (data.summary || []).length > 0, R.isAi(ai, 'table1'), R.explanation(ai, 'table1'));
    R.narrative($('brComparisonNarrative'), tn.comparison, ((data.comparison || {}).rows || []).length > 0,
      R.isAi(ai, 'comparison'), R.explanation(ai, 'comparison'));
    R.narrative($('brBankNarrative'), tn.table2, (data.by_bank || []).length > 0, R.isAi(ai, 'table2'), R.explanation(ai, 'table2'));
    R.narrative($('brHhiNarrative'), ai.hhi_trends_discussion || ai.market_concentration_discussion, (data.hhi_by_year || []).length > 0,
      R.isAi(ai, 'hhi_trends_discussion'), R.explanation(ai, 'hhi_trends_discussion'));
  }

  /** Fill the cloned report; returns a promise that settles when the chart is drawn. */
  function display(data, md) {
    var rows = data.summary || [];
    var years = yearsOf(rows);
    if (!years.length) years = (md.years || []).map(String).sort();
    var place = (md.counties || []).join('; ') || 'the selected county';
    fill('place', place);

    summary(rows, years);
    executiveSummary(place, years, data.comparison);
    var lmi = data.lmi_definition || md.lmi_definition;
    summaryTable(rows, years, place, lmi, data.population_share);
    lmiMethods(lmi);
    comparison(data.comparison);
    bankTable(data.by_bank || [], years, place);

    narratives(data, md);

    var raw = data.raw_data || [];
    geography(raw.length ? String(raw[0].geoid5 || '') : '');
    return hhi(data.hhi_by_year);
  }

  root.BranchSight = root.BranchSight || {};
  root.BranchSight.report = { display: display, narratives: narratives, yearsOf: yearsOf, summary: summary };
})(window);
