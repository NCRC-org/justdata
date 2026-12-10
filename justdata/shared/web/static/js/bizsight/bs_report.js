/**
 * BizSight report body (spec 04 Part B items 5 to 7): fills the cloned
 * #bsReportTemplate from /report-data. Ported from the former report page;
 * years come from the data rather than literals.
 *
 * Summary strip: latest-year loans, amount, average loan, amount to
 * businesses under $1M revenue and amount in LMI tracts, each with its
 * change since the first year computed from that year's actual figures
 * (the first-year LMI amount is summary_table.lmi_tract_amount_first_year;
 * without it the change is omitted).
 *
 * Tract income shares divide by loans with a tract classification; Section 3
 * notes how many loans that leaves out (summary_table.unclassified_loans).
 *
 * Chart colours: HHI series --ncrc-blue-500; thresholds moderate (1,500)
 * --ncrc-gold and high (2,500) --ncrc-red.
 */
(function (root) {
  'use strict';

  var R = root.AppReport;
  var esc = R.esc;

  function $(id) { return document.getElementById(id); }

  // No data is an em dash; a missing year is a gap (Jad, 2026-11-17).
  var NO_DATA = '\u2014';

  function num(v) { var n = parseFloat(v); return isNaN(n) ? null : n; }

  function fmtInt(v) { var n = num(v); return n === null ? NO_DATA : Math.round(n).toLocaleString(); }
  function fmtPct(v, digits) { var n = num(v); return n === null ? NO_DATA : n.toFixed(digits === undefined ? 1 : digits) + '%'; }
  // Amounts are whole dollars; one formatter for every figure (T6, bs_money.js).
  var money = root.BizSightMoney.format;
  function isAmount(label) { return label.indexOf('%') < 0 && /amount/i.test(label); }

  function yearsOf(rows) {
    var keys = Object.keys(rows[0] || {}).filter(function (k) { return /^\d{4}$/.test(k); });
    return keys.sort();
  }

  function rowFor(rows, variable) {
    return (rows || []).filter(function (r) { return (r.Variable || r.variable) === variable; })[0];
  }

  function pctChange(now, then) {
    if (now === null || then === null || !then) return null;
    return (now - then) / then * 100;
  }

  function changeNote(change, firstYear) {
    if (change === null || isNaN(change)) return '';
    return (change >= 0 ? '+' : '') + change.toFixed(1) + '% since ' + firstYear;
  }

  // ---- Summary strip --------------------------------------------------------

  function ppNote(now, then, firstYear) {
    if (now === null || then === null) return '';
    var d = now - then;
    return (d >= 0 ? '+' : '') + d.toFixed(1) + 'pp since ' + firstYear;
  }

  // Four cards, like LendSight and BranchSight (Jay, 2026-12-06): loans and
  // dollars with their change, then two shares of loans. The per-loan average
  // card was dropped; the tables show loans and dollars. The LMI tract share has
  // no change note when the years cross the census tract boundary year.
  function summary(s, county, years) {
    var first = years[0], last = years[years.length - 1];
    function at(variable, year) { var r = rowFor(county, variable); return r ? num(r[year]) : null; }
    var loans = num(s.total_loans), amount = num(s.total_loan_amount);
    var loans0 = at('Total Loans', first), amount0 = at('Total loan amount', first);
    var SB = 'Loans to Businesses Under $1M Revenue (% of Total)', LMI = 'Loans to LMI Tracts (% of Classified Loans)';
    var crossesTracts = Number(first) < R.TRACT_BOUNDARY_YEAR && Number(last) >= R.TRACT_BOUNDARY_YEAR;

    var items = [
      { figure: fmtInt(loans), label: 'Small business loans, ' + last, note: changeNote(pctChange(loans, loans0), first) },
      { figure: money(amount), label: 'Amount of loans, ' + last, note: changeNote(pctChange(amount, amount0), first) },
      { figure: fmtPct(at(SB, last)), label: 'To businesses under $1M revenue, ' + last,
        note: ppNote(at(SB, last), at(SB, first), first) },
      { figure: fmtPct(at(LMI, last)), label: 'In LMI tracts, ' + last,
        note: 'Of loans with a tract income level' + (crossesTracts ? '' : '; ' + ppNote(at(LMI, last), at(LMI, first), first)) }
    ];
    $('bsSummary').innerHTML = items.map(function (i) {
      return '<div><p class="app-summary-figure">' + esc(i.figure) + '</p><p class="app-summary-label">' + esc(i.label) + '</p>' +
        (i.note ? '<p class="app-summary-note">' + esc(i.note) + '</p>' : '') + '</div>';
    }).join('');
  }

  // ---- Section 1 ------------------------------------------------------------

  function intro(md, years) {
    var place = (md.county_name || 'the selected county') + (md.state_name && md.county_name !== 'Washington, DC' && (md.county_name || '').indexOf(md.state_name) < 0 ? ', ' + md.state_name : '');
    Array.prototype.forEach.call(document.querySelectorAll('[data-bs="place"]'), function (el) { el.textContent = place; });
    // Section 1 opens with the template's paragraph (Jad, 2026-10-07: it keeps
    // the small business loan definition; the generated paragraph that
    // repeated it was dropped).
    $('bsIntro').innerHTML = [
      'The analysis examines lending patterns by loan size, revenue category of borrowers, and neighborhood income levels. ' +
        'Low- and Moderate-Income (LMI) tracts are census tracts where the median family income is less than 80% of the area median income. ' +
        'Loans to businesses with revenues under $1 million are considered lending to small businesses.'
    ].map(function (t) { return '<p>' + esc(t) + '</p>'; }).join('');
    // Connecticut: old counties and planning regions cover different years.
    var ct = $('bsCtNote');
    if (ct) {
      ct.innerHTML = md.ct_note ? '<strong>Connecticut.</strong> ' + esc(md.ct_note) : '';
      ct.hidden = !md.ct_note;
    }
  }

  // ---- Section 2: county summary -------------------------------------------

  function countyValue(variable, v) {
    if (variable.indexOf('%') >= 0) return fmtPct(v);
    if (variable === 'Total Loans') return fmtInt(v);
    if (isAmount(variable)) return money(v);
    return fmtInt(v);
  }

  /** Change first to last year, in LendSight's format: shares in pp (one decimal), totals in %. */
  function countyChange(variable, a, b) {
    a = num(a); b = num(b);
    if (a === null || b === null) return NO_DATA;
    if (variable.indexOf('%') >= 0) { var pp = b - a; return (pp >= 0 ? '+' : '') + pp.toFixed(1) + 'pp'; }
    if (!a) return NO_DATA;
    var pc = (b - a) / a * 100;
    return (pc >= 0 ? '+' : '') + pc.toFixed(1) + '%';
  }

  function isCountyTotal(variable) { return variable === 'Total Loans' || variable === 'Total loan amount'; }

  /** Drawn by LendSight's year-by-year table (shading, trend line, colored change), so the apps match. */
  function countyTable(table, rows, years) {
    var first = years[0], last = years[years.length - 1];
    var raw = {};
    var data = rows.map(function (r) {
      var v = r.Variable || r.variable || '';
      var row = { Metric: v };
      years.forEach(function (y) { row[y] = countyValue(v, r[y]); });
      row.Change = countyChange(v, r[first], r[last]);
      // Dollar cells are formatted at their own scale, so the trend line reads the whole dollars.
      if (isAmount(v)) raw[v] = years.map(function (y) { return num(r[y]); });
      return row;
    });
    root.LendSight.tables.unified(table, data, {
      metricLabel: 'Variable', isTotal: isCountyTotal,
      trend: function (row) { return raw[row.Metric] || null; }
    });
  }

  // ---- Section 3: comparison ------------------------------------------------

  function comparisonValue(metric, v) {
    if (metric.indexOf('%') >= 0) return fmtPct(v);
    if (metric === 'Total Loans') return fmtInt(v);
    if (isAmount(metric)) return money(v);
    return fmtInt(v);
  }

  /* Section 3 wording, mirroring report_builder.comparison_wording (Jay, 2026-12-10). */
  function comparisonWording(dc, metro, placeText) {
    var micro = metro && metro.kind === 'micro';
    var label = micro ? 'Micro area' : 'Metro';
    var parts = [dc ? 'DC' : 'County'].concat(metro ? [micro ? 'Micro Area' : 'Metro'] : [], dc ? [] : ['State'], ['National']);
    var areas = (metro ? ['the rest of its ' + (micro ? 'micropolitan' : 'metro') + ' area'] : []).concat(dc ? [] : ['the state'], ['the nation']);
    var note = '';
    if (metro) {
      var n = metro.other_counties || 0;
      note = label + ': ' + (n === 1 ? 'the one other county' : 'the other ' + n + ' counties') + ' of the ' + metro.name + ' ' + (micro ? 'micropolitan area' : 'metro area') + ', not counting ' + placeText + '.';
    }
    return { title: 'Section 3: ' + parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] + ' Comparison',
             areas: areas.length === 1 ? areas[0] : areas.slice(0, -1).join(', ') + ' and ' + areas[areas.length - 1],
             metroLabel: label, metroNote: note };
  }

  function comparisonTable(table, rows, metroLabel) {
    if (!rows.length) return;
    var keys = Object.keys(rows[0]);
    // Change, then the county, then wider areas nearest to farthest (Jay, 2026-12-10).
    // DC has no State column: it is its own state.
    var cols = ['% Change', 'County', 'Metro', 'State', 'National'].map(function (p) { return keys.filter(function (k) { return k.indexOf(p) === 0; })[0]; })
      .filter(Boolean);
    var cell = function (m, c, v) {
      if (c.indexOf('% Change') !== 0) return comparisonValue(m, v);
      var n = num(v);
      if (n === null) return NO_DATA;
      return (n > 0 ? '+' : '') + n.toFixed(1) + (m.indexOf('%') >= 0 ? 'pp' : '%');
    };
    // Two heading rows (Jay, 2026-12-10): the years on top, spanning their columns.
    var yr = function (c) { var m = /\((\d{4})\)$/.exec(c); return m ? m[1] : ''; };
    var top = cols.map(function (c) {
      var m = /^% Change Since (\d{4})/.exec(c);
      return m ? 'Since ' + m[1] : yr(c);
    });
    var name = function (c) { var b = c.replace(/ \(\d{4}\)$/, ''); return c.indexOf('% Change') === 0 ? 'Change' : (b === 'Metro' ? (metroLabel || 'Metro') : b); };
    var groups = [];
    top.forEach(function (t) { var g = groups[groups.length - 1]; if (g && g.t === t) g.n++; else groups.push({ t: t, n: 1 }); });
    table.tHead.innerHTML = '<tr><th scope="col" rowspan="2">Metric</th>' +
      groups.map(function (g) { return '<th scope="colgroup" class="num" colspan="' + g.n + '">' + esc(g.t) + '</th>'; }).join('') + '</tr>' +
      '<tr>' + cols.map(function (c) { return '<th scope="col" class="num">' + esc(name(c)) + '</th>'; }).join('') + '</tr>';
    table.tBodies[0].innerHTML = rows.map(function (r) {
      var m = r.Metric || r.metric || '';
      return '<tr><th scope="row">' + esc(m) + '</th>' + cols.map(function (c) { return '<td class="num">' + esc(cell(m, c, r[c])) + '</td>'; }).join('') + '</tr>';
    }).join('');
  }

  // ---- Section 4: top lenders -----------------------------------------------

  // The source reports middle and upper income tracts together.
  var INCOME_COLS = [['Low', 'Low Income'], ['Mod', 'Moderate Income'], ['Mid/Upper', 'Middle or Upper Income']];

  function lenderColumns(kind) {
    var n = kind === 'number';
    return [{ key: 'Lender Name', label: 'Lender' },
            { key: n ? 'Num Total' : 'Amt Total', label: n ? 'Total' : 'Amount', numeric: true, format: n ? fmtInt : money },
            { key: (n ? 'Num' : 'Amt') + ' Under 100K %', label: '<100K', numeric: true, format: fmtPct },
            { key: (n ? 'Num' : 'Amt') + ' 100K 250K %', label: '100-250K', numeric: true, format: fmtPct },
            { key: (n ? 'Num' : 'Amt') + ' 250K 1M %', label: '250K-1M', numeric: true, format: fmtPct },
            { key: n ? 'Numsb Under 1M %' : 'Amtsb Under 1M %', label: 'Sm Biz', numeric: true, format: fmtPct }]
      .concat(INCOME_COLS.map(function (c) {
        return { key: c[1] + (n ? ' %' : ' Amt %'), label: c[0], numeric: true, format: fmtPct };
      }));
  }

  // ---- Section 5: HHI ---------------------------------------------------------

  /** County HHI beside the statewide HHI for the same years (state_hhi_value). */
  /* Washington, DC in titles and on first mention; DC in later sentences (Jay, 2026-12-09). */
  function inText(p) { return p === 'Washington, DC' ? 'DC' : p; }
  function hhiCompare(data, place) {
    var withState = data.filter(function (d) { return num(d.state_hhi_value) !== null; });
    if (!withState.length) return;
    var fmt = function (v) { var n = num(v); return n === null ? NO_DATA : Math.round(n).toLocaleString(); };
    var table = $('bsHhiCompare');
    table.tHead.innerHTML = '<tr><th scope="col">Market</th>' + data.map(function (d) { return '<th scope="col" class="num">' + esc(String(Math.round(d.year))) + '</th>'; }).join('') + '</tr>';
    table.tBodies[0].innerHTML = [[place || 'County', 'hhi_value'], [(withState[0].state_name || 'State') + ' (statewide)', 'state_hhi_value']].map(function (r) {
      return '<tr><th scope="row">' + esc(r[0]) + '</th>' + data.map(function (d) { return '<td class="num">' + esc(fmt(d[r[1]])) + '</td>'; }).join('') + '</tr>';
    }).join('');
    $('bsHhiCompareWrap').hidden = false;
  }

  function hhi(rows, place) {
    var data = (rows || []).filter(function (d) { var y = parseFloat(d.year); return Math.abs(y - Math.round(y)) < 0.01; })
      .sort(function (a, b) { return a.year - b.year; });
    if (!data.length) return Promise.resolve();
    $('section5').hidden = false;
    hhiCompare(data, place);
    var C = R.charts, blue = C.token('--ncrc-blue-500');
    var values = data.map(function (d) { return num(d.hhi_value); });   // null stays a gap
    var present = values.filter(function (v) { return v !== null; });
    return C.ready().then(function () {
      C.draw($('bsHhiChart'), {
        // Bars, as in LendSight and BranchSight.
        type: 'bar',
        data: { labels: data.map(function (d) { return String(Math.round(d.year)); }),
                // A missing year stays an empty slot, never a zero bar.
                datasets: [{ label: 'HHI', data: values, backgroundColor: blue, borderColor: blue, borderWidth: 1, spanGaps: false }] },
        options: {
          responsive: true, maintainAspectRatio: false,
          plugins: {
            legend: { display: false },
            tooltip: { callbacks: { label: function (ctx) { return 'HHI: ' + Math.round(ctx.parsed.y).toLocaleString(); } } },
            annotation: C.thresholds([
              { value: 1500, label: 'Moderate (1,500)', color: C.token('--ncrc-gold') },
              { value: 2500, label: 'High (2,500)', color: C.token('--ncrc-red') }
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
  function narratives(res) {
    var ai = res.ai_insights || {};
    // Sections are written by code; the overview is the one AI slot, captioned only when the model wrote it.
    R.overview($('bsOverviewNarrative'), ai);
    R.narrative($('bsCountyNumberNarrative'), ai.county_summary_number_discussion, true, R.isAi(ai, 'county_summary_number_discussion'), R.explanation(ai, 'county_summary_number_discussion'));
    R.narrative($('bsCountyAmountNarrative'), ai.county_summary_amount_discussion, true, R.isAi(ai, 'county_summary_amount_discussion'), R.explanation(ai, 'county_summary_amount_discussion'));
    R.narrative($('bsComparisonNumberNarrative'), ai.comparison_number_discussion, true, R.isAi(ai, 'comparison_number_discussion'), R.explanation(ai, 'comparison_number_discussion'));
    R.narrative($('bsComparisonAmountNarrative'), ai.comparison_amount_discussion, true, R.isAi(ai, 'comparison_amount_discussion'), R.explanation(ai, 'comparison_amount_discussion'));
    R.narrative($('bsLendersNumberNarrative'), ai.top_lenders_number_discussion, true, R.isAi(ai, 'top_lenders_number_discussion'), R.explanation(ai, 'top_lenders_number_discussion'));
    R.narrative($('bsLendersAmountNarrative'), ai.top_lenders_amount_discussion, true, R.isAi(ai, 'top_lenders_amount_discussion'), R.explanation(ai, 'top_lenders_amount_discussion'));
    R.narrative($('bsHhiNarrative'), ai.hhi_trends_discussion, true, R.isAi(ai, 'hhi_trends_discussion'), R.explanation(ai, 'hhi_trends_discussion'));
  }

  /** Fill the cloned report; returns a promise that settles when the chart is drawn. */
  function display(res, citation) {
    var md = res.metadata || {};
    var county = res.county_summary_table || [];
    var years = yearsOf(county);
    if (!years.length) years = (md.years || []).map(String);
    var first = years[0], last = years[years.length - 1];
    var place = md.county_name || 'the county';
    function fill(attr, value) {
      Array.prototype.forEach.call(document.querySelectorAll('[data-bs="' + attr + '"]'), function (el) { el.textContent = value; });
    }
    fill('first-year', first); fill('last-year', last); fill('latest-year', last);

    summary(res.summary_table || {}, county, years);
    intro(md, years);

    var numberRows = county.filter(function (r) { var v = r.Variable || ''; return v.indexOf('Loans') >= 0 && v.indexOf('Amount') < 0; });
    var amountRows = county.filter(function (r) { return (r.Variable || '').indexOf('Amount') >= 0; });
    countyTable($('bsCountyNumberTable'), numberRows, years);
    countyTable($('bsCountyAmountTable'), amountRows, years);
    $('bsCountyNumberIntro').textContent = 'Table 1 presents the number of small business loans originated in ' + inText(place) + ' from ' + first + '-' + last + '. The data is broken down by loan size category and shows lending to businesses with revenue under $1 million. The rightmost column shows the percentage change comparing ' + last + ' to the ' + first + ' baseline.';
    $('bsCountyAmountIntro').textContent = 'Table 2 shows the dollar amount of small business loans originated in ' + inText(place) + ' from ' + first + '-' + last + '. The breakdown by loan size category reveals patterns in how lending volume is distributed. Note that 2020 and 2021 data may be influenced by Paycheck Protection Program (PPP) lending activity.';

    var comp = res.comparison_table || [];
    var isDc = md.county_name === 'Washington, DC';
    var hasMetro = comp.length && Object.keys(comp[0]).some(function (k) { return k.indexOf('Metro (') === 0; });
    var words = comparisonWording(isDc, hasMetro ? md.comparison_metro : null, isDc ? 'DC' : 'this county');
    comparisonTable($('bsComparisonNumberTable'), comp.filter(function (r) { return (r.Metric || '').indexOf('Amount') < 0; }), words.metroLabel);
    comparisonTable($('bsComparisonAmountTable'), comp.filter(function (r) { return (r.Metric || '').indexOf('Amount') >= 0; }), words.metroLabel);
    $('bsComparisonTitle').textContent = words.title;
    $('bsComparisonNumberIntro').textContent = 'Table 1 compares the number of small business loans in ' + inText(place) + ' with ' + words.areas + (isDc ? ' (DC is its own state)' : '') + ' for ' + last + '. ' + (words.metroNote ? words.metroNote + ' ' : '') + 'This comparison helps identify whether local lending patterns are consistent with broader trends or represent unique local market conditions.';
    var unclassified = num((res.summary_table || {}).unclassified_loans);
    if (unclassified) {
      $('bsUnclassifiedNote').textContent = 'Excludes ' + fmtInt(unclassified) + ' loan' + (unclassified === 1 ? '' : 's') + ' with no tract classification.';
      $('bsUnclassifiedNote').hidden = false;
    }
    $('bsComparisonAmountIntro').textContent = 'Table 2 compares the dollar amount of small business lending in ' + inText(place) + ' with ' + words.areas + ' for ' + last + '. Loan amounts reveal how local lending volume compares to broader geographic benchmarks.';

    var lenders = res.top_lenders_table || [];
    var byLoans = function (a, b) { return (num(b['Num Total']) || 0) - (num(a['Num Total']) || 0); };
    R.sortableTable($('bsLendersNumberTable'), lenders, lenderColumns('number'), { topN: 10, expandButton: $('bsLendersNumberExpand'), defaultSort: byLoans });
    R.sortableTable($('bsLendersAmountTable'), lenders, lenderColumns('amount'), { topN: 10, expandButton: $('bsLendersAmountExpand'),
      defaultSort: function (a, b) { return (num(b['Amt Total']) || 0) - (num(a['Amt Total']) || 0); } });
    $('bsLendersNumberIntro').textContent = 'Table 1 ranks the top ' + Math.min(lenders.length, 10) + ' small business lenders in ' + inText(place) + ' by number of loans originated in ' + last + '. The table shows each lender\'s total loan count and the percentage distribution across loan size categories. The Small Biz column indicates the share of loans going to businesses with under $1 million in revenue.';
    $('bsLendersAmountIntro').textContent = 'Table 2 shows the same top lenders ranked by loan amount for ' + last + '. Comparing this table to Table 1 reveals differences in lending patterns - some lenders may originate many small loans while others focus on fewer, larger transactions.';

    narratives(res);

    $('bsCitation').textContent = root.AppStates.formatCitation('BizSight', citation);
    return hhi(res.hhi_by_year, md.county_name);
  }

  root.BizSight = root.BizSight || {};
  root.BizSight.report = { display: display, narratives: narratives, yearsOf: yearsOf };
})(window);
