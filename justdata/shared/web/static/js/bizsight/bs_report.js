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
    var lmi = md.lmi_definition || {};
    $('bsIntro').innerHTML = [
      'The analysis examines lending patterns by loan size, revenue category of borrowers, and neighborhood income levels. ' +
        'Low- and Moderate-Income (LMI) tracts are census tracts where the median family income is less than 80% of the area median income. ' +
        'Loans to businesses with gross annual revenue of $1 million or less are considered lending to small businesses.' +
        // LMI in dollars for this county's FFIEC area (lmi_definition.py, Jay, 2026-12-10).
        (lmi.tract ? ' ' + lmi.tract : '')
    ].map(function (t) { return '<p>' + esc(t) + '</p>'; }).join('');
    // Connecticut: old counties and planning regions cover different years, so the
    // five-year wording is dropped for them.
    if (md.ct_note) {
      Array.prototype.forEach.call(document.querySelectorAll('[data-bs="years-lead"]'), function (el) { el.textContent = 'the years the data cover'; });
    }
    // The Connecticut planning-region note in the methods is for Connecticut areas only.
    var ctArea = /,\s*Connecticut\s*$/.test(String(md.county_name || '')) || String(md.geoid5 || '').indexOf('09') === 0;
    var ctMethods = $('bsMethodsCt');
    if (ctMethods) ctMethods.hidden = !ctArea;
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
  function countyTable(table, rows, years, counts) {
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
    // A column of shares shows the loans or dollars behind each on hover (app_peek.js; Jay, 2026-12-13).
    var behind = {};
    (counts || []).forEach(function (c) { behind[c.Variable] = c; });
    root.LendSight.tables.unified(table, data, {
      metricLabel: 'Variable', isTotal: isCountyTotal,
      trend: function (row) { return raw[row.Metric] || null; },
      peek: function (metric, y) {
        var v = num((behind[metric] || {})[y]);
        return v === null ? null : /^amount/i.test(metric) ? money(v) : fmtInt(v);
      }
    });
  }

  // ---- Section 3: comparison ------------------------------------------------

  function comparisonValue(metric, v) {
    if (metric.indexOf('%') >= 0) return fmtPct(v);
    if (metric === 'Total Loans') return fmtInt(v);
    if (isAmount(metric)) return money(v);
    return fmtInt(v);
  }

  /* The comparison table the three Sight apps share (area_comparison.js). */
  function comparisonTable(table, rows, metroLabel, trend) {
    window.AreaComparison.renderTable(table, rows, { metroLabel: metroLabel, trend: trend, format: function (m, c, v) { return comparisonValue(m, v); } });
  }

  // ---- Section 4: top lenders -----------------------------------------------

  // The source reports middle and upper income tracts together.
  var INCOME_COLS = [['Low', 'Low Income'], ['Mod', 'Moderate Income'], ['Mid/Upper', 'Middle or Upper Income']];

  /** The loans or dollars behind a lender's share, for the hover (app_peek.js; Jay, 2026-12-13): the count column the
   *  table already carries (Num Under 100K for Num Under 100K %), else the hidden _n: field. */
  function lenderPeek(key, amounts) {
    return function (row) {
      var v = num(row[key.replace(/ %$/, '')]);
      if (v === null) v = num(row['_n:' + key]);
      return v === null ? '' : amounts ? money(v) : fmtInt(v);
    };
  }

  function lenderColumns(kind) {
    var n = kind === 'number';
    return [{ key: 'Lender Name', label: 'Lender' },
            { key: n ? 'Num Total' : 'Amt Total', label: n ? 'Total' : 'Amount', numeric: true, format: n ? fmtInt : money },
            { key: (n ? 'Num' : 'Amt') + ' Under 100K %', label: '<100K', numeric: true, format: fmtPct, peek: lenderPeek((n ? 'Num' : 'Amt') + ' Under 100K %', !n) },
            { key: (n ? 'Num' : 'Amt') + ' 100K 250K %', label: '100-250K', numeric: true, format: fmtPct, peek: lenderPeek((n ? 'Num' : 'Amt') + ' 100K 250K %', !n) },
            { key: (n ? 'Num' : 'Amt') + ' 250K 1M %', label: '250K-1M', numeric: true, format: fmtPct, peek: lenderPeek((n ? 'Num' : 'Amt') + ' 250K 1M %', !n) },
            { key: n ? 'Numsb Under 1M %' : 'Amtsb Under 1M %', label: 'Sm Biz', numeric: true, format: fmtPct, peek: lenderPeek(n ? 'Numsb Under 1M %' : 'Amtsb Under 1M %', !n) }]
      .concat(INCOME_COLS.map(function (c) {
        var k = c[1] + (n ? ' %' : ' Amt %');
        return { key: k, label: c[0], numeric: true, format: fmtPct, peek: lenderPeek(k, !n) };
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

    // "Total loan amount" has a lowercase "amount" and no "Loans", so it used to match neither table
    // and Table 2 had no total row (Jay, 2026-12-13). Match the dollar rows without regard to case.
    var isDollarRow = function (r) { return /amount/i.test(r.Variable || ''); };
    var numberRows = county.filter(function (r) { return !isDollarRow(r) && (r.Variable || '').indexOf('Loans') >= 0; });
    // The "Amount to LMI Tracts" dollar row is not shown (Jay, 2026-12-14): hovering the share row above it gives the
    // same dollars. The row stays in the data for the Excel counts block, the PDF and the narrative.
    var amountRows = county.filter(function (r) { return isDollarRow(r) && r.Variable !== 'Amount to LMI Tracts'; });
    countyTable($('bsCountyNumberTable'), numberRows, years, res.county_summary_counts);
    countyTable($('bsCountyAmountTable'), amountRows, years, res.county_summary_counts);
    $('bsCountyNumberIntro').textContent = 'Table 1 presents the number of small business loans originated or purchased in ' + inText(place) + ' from ' + first + '-' + last + '. The data is broken down by loan size category and shows lending to businesses with gross annual revenue of $1 million or less. The rightmost column shows the percentage change comparing ' + last + ' to the ' + first + ' baseline.';
    $('bsCountyAmountIntro').textContent = 'Table 2 shows the dollar amount of small business loans originated or purchased in ' + inText(place) + ' from ' + first + '-' + last + '. The breakdown by loan size category reveals patterns in how lending volume is distributed. Note that 2020 and 2021 data may be influenced by Paycheck Protection Program (PPP) lending activity.';

    var comp = res.comparison_table || [];
    var isDc = md.county_name === 'Washington, DC';
    var hasMetro = window.AreaComparison.hasMetro(comp);
    var words = window.AreaComparison.wording(isDc, hasMetro ? md.comparison_metro : null, isDc ? 'DC' : 'this county');
    comparisonTable($('bsComparisonNumberTable'), comp.filter(function (r) { return (r.Metric || '').toLowerCase().indexOf('amount') < 0; }), words.metroLabel, md.comparison_trend);
    comparisonTable($('bsComparisonAmountTable'), comp.filter(function (r) { return (r.Metric || '').toLowerCase().indexOf('amount') >= 0; }), words.metroLabel, md.comparison_trend);
    $('bsComparisonTitle').textContent = 'Section 3: ' + words.title;
    $('bsComparisonNumberIntro').textContent = 'Table 1 compares the number of small business loans in ' + inText(place) + ' with ' + words.areas + (isDc ? ' (DC is its own state)' : '') + ' for ' + last + '. ' + (words.metroNote ? words.metroNote + ' ' : '') + 'This comparison helps identify whether local lending patterns are consistent with broader trends or represent unique local market conditions.';
    // State and National include the county; Metro leaves it out. Said in the source line under each table.
    ['bsComparisonNumberCaption', 'bsComparisonAmountCaption'].forEach(function (id) {
      var cap = $(id);
      if (cap && !cap.getAttribute('data-scope')) { cap.textContent += ' ' + words.scopeNote; cap.setAttribute('data-scope', '1'); }
    });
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
    $('bsLendersNumberIntro').textContent = 'Table 1 ranks the top ' + Math.min(lenders.length, 10) + ' small business lenders in ' + inText(place) + ' by number of loans originated or purchased in ' + last + '. The table shows each lender\'s total loan count and the percentage distribution across loan size categories. The Small Biz column indicates the share of loans going to businesses with under $1 million in revenue.';
    $('bsLendersAmountIntro').textContent = 'Table 2 ranks the top ' + Math.min(lenders.length, 10) + ' small business lenders in ' + inText(place) + ' by loan amount for ' + last + '. Each table lists its own top ten lenders.';

    // Methods: the LMI rule and figure, and the comparison metro's counties.
    [['bsLmiMethods', (md.lmi_definition || {}).methods], ['bsMetroCounties', (md.lmi_definition || {}).metro_counties]].forEach(function (p) {
      var el = $(p[0]);
      if (el) { el.textContent = p[1] || ''; el.hidden = !p[1]; }
    });
    narratives(res);

    $('bsCitation').textContent = root.AppStates.formatCitation('BizSight', citation);
    return hhi(res.hhi_by_year, md.county_name);
  }

  root.BizSight = root.BizSight || {};
  root.BizSight.report = { display: display, narratives: narratives, yearsOf: yearsOf };
})(window);
