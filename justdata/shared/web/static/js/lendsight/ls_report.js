/**
 * LendSight report body (spec 04 Part B items 5 to 7): fills the cloned
 * #lsReportTemplate from /report-data. Ported from the former report page;
 * wording is unchanged except where noted in the PR. AI narrative is escaped
 * before its light markdown is turned into HTML (AppReport.formatNarrative).
 */
(function (root) {
  'use strict';

  var T = root.LendSight.tables;
  var esc = root.AppReport.esc;
  var formatNarrative = root.AppReport.formatNarrative;
  var R = root.AppReport;

  var PURPOSE_NAMES = {
    purchase: 'home purchase loans',
    refinance: 'refinance and cash-out refinance loans',
    equity: 'home equity lending'
  };
  var PURPOSE_CODES = {
    purchase: 'home purchase loans (code 1)',
    refinance: 'refinance and cash-out refinance loans (codes 31 and 32)',
    equity: 'home equity lending (codes 2 and 4)'
  };
  var PURPOSE_ROWS = { purchase: 'Home Purchase', refinance: 'Refinance', equity: 'Home Equity' };

  function $(id) { return document.getElementById(id); }

  function list(items) {
    if (items.length < 2) return items.join('');
    if (items.length === 2) return items[0] + ' and ' + items[1];
    return items.slice(0, -1).join(', ') + ', and ' + items[items.length - 1];
  }

  function purposes(metadata) {
    var p = metadata.loan_purpose;
    p = (Array.isArray(p) ? p : [p || 'purchase']).filter(function (x) { return x && x !== 'all'; });
    var all = !p.length || ['purchase', 'refinance', 'equity'].every(function (x) { return p.indexOf(x) >= 0; });
    return { selected: p, all: all };
  }

  function yearSpan(years) {
    var ys = (years || []).map(Number).sort(function (a, b) { return a - b; });
    return { first: ys[0], last: ys[ys.length - 1], text: ys.length > 1 ? ys[0] + ' to ' + ys[ys.length - 1] : String(ys[0] || '') };
  }

  function narrative(id, text, expected, isAi, explanation) {
    root.AppReport.narrative($(id), text, expected, isAi, explanation);
  }

  /** The 2022 tract boundary notes, shown only when the years include 2021 and 2022. */
  function censusNotes(span) {
    var spans = span.first <= 2021 && span.last >= 2022;
    Array.prototype.forEach.call(document.querySelectorAll('[data-ls-census-note]'), function (el) { el.hidden = !spans; });
  }

  /* Washington, DC in titles and on first mention; DC in later sentences (Jay, 2026-12-09). */
  function inText(p) { return p === 'Washington, DC' ? 'DC' : p; }
  function intro(metadata, span, p) {
    var counties = metadata.counties || [];
    var what = p.all
      ? 'all loan purposes (home purchase loans, refinance and cash-out refinance loans, and home equity lending)'
      : list(p.selected.map(function (x) { return PURPOSE_NAMES[x] || x; }));
    $('lsIntro').innerHTML = '<p>' + esc('This report examines ' + what + ' in ' + list(counties) + ' from ' + span.text + '. ' +
      'The analysis includes only loans that were completed (originations) for owner-occupied properties, which means homes where the borrower actually lives rather than investment properties. ' +
      'The data is filtered to include only site-built homes (traditional homes constructed on-site, not manufactured or mobile homes), forward mortgages (regular mortgages where the borrower makes payments to the bank, not reverse mortgages where the bank pays the homeowner), and properties with 1-4 units (single-family homes, duplexes, triplexes, and four-unit buildings).') + '</p>';
  }

  /** Latest-year figures read from the report's own tables (no new statistics). */
  function summary(data, span) {
    var latest = String(span.last);
    function find(rows, test) { return (rows || []).filter(function (r) { return test(String(r.Metric || '')); })[0]; }
    var items = [];
    var total = find(data.demographic_overview, function (m) { return m === 'Total Loans'; });
    if (total && total[latest] !== undefined) {
      var change = Object.keys(total).filter(function (c) { return c.indexOf('Change') === 0; })[0];
      items.push({ figure: total[latest], label: 'Loan originations, ' + latest,
                   note: change && total[change] ? 'Change since ' + span.first + ': ' + total[change] : '' });
    }
    var lmib = find(data.income_borrowers, function (m) { return /Low[- ]to[- ]Moderate/.test(m); });
    if (lmib && lmib[latest] !== undefined) items.push({ figure: lmib[latest], label: 'To low- and moderate-income borrowers, ' + latest });
    // Minority borrowers (Jay, 2026-12-13): borrowers who reported a race or ethnicity and are not
    // non-Hispanic White, over loans with race and ethnicity data (the race table's base). Read from the
    // stored race rows, which carry every group; hidden when that year has no race count.
    var raceRows = ((data.race_disclosure || {}).rows || []).filter(function (r) { return String(r.year) === latest; })[0];
    if (raceRows && raceRows.available && raceRows.loans_with_race_data > 0 && raceRows.white !== undefined && raceRows.white <= raceRows.loans_with_race_data) {
      var minorityShare = (raceRows.loans_with_race_data - raceRows.white) / raceRows.loans_with_race_data * 100;
      items.push({ figure: minorityShare.toFixed(1) + '%', label: 'To minority borrowers, ' + latest,
                   note: 'Of loans with race and ethnicity data' });
    }
    var lmict = find(data.income_tracts, function (m) { return /Low[- ]to[- ]Moderate/.test(m); });
    if (lmict && lmict[latest] !== undefined) items.push({ figure: lmict[latest], label: 'In low- and moderate-income tracts, ' + latest });
    var mmct = find(data.minority_tracts, function (m) { return /Majority Minority/.test(m); });
    if (mmct && mmct[latest] !== undefined) items.push({ figure: mmct[latest], label: 'In majority-minority tracts, ' + latest });
    var box = $('lsSummary');
    box.innerHTML = items.map(function (i) {
      return '<div><p class="app-summary-figure">' + esc(i.figure) + '</p><p class="app-summary-label">' + esc(i.label) + '</p>' +
        (i.note ? '<p class="app-summary-note">' + esc(i.note) + '</p>' : '') + '</div>';
    }).join('');
    box.hidden = !items.length;
  }

  /** NCRC's white paper on how race and ethnicity are assigned, linked from the source line under each race table. */
  function raceLink() {
    var root = document.querySelector('[data-race-method-url]');
    var url = root ? root.getAttribute('data-race-method-url') : '';
    return url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener">NCRC\'s race and ethnicity methodology</a>' : 'NCRC\'s race and ethnicity methodology';
  }

  /** The sentence under a race and ethnicity table, written by the report (race_disclosure) with the real count. */
  function raceText(data, latest) {
    var d = (data && data.race_disclosure) || {};
    return d[latest ? 'latest_text' : 'text'] || 'Shares are of loans with race and ethnicity data. Loans with none are excluded.';
  }

  /** The loans behind a share, for the hover (app_peek.js; Jay, 2026-12-13): the report's own count for that table row and year. */
  function peekFor(data, key) {
    var by = {};
    ((data.loan_counts || {})[key] || []).forEach(function (r) { by[r.Metric] = r; });
    return function (metric, y) {
      var v = (by[metric] || {})[y];
      return v === undefined || v === null || v === '' || v === '\u2014' ? null : v;
    };
  }

  function tables(data, metadata, span) {
    $('lsDemographicIntro').textContent = 'This table shows lending activity by race and ethnicity over the time period ' + span.text + ', including the number and percentage of loans to each race and ethnic group. Percentages are calculated using loans with demographic data as the denominator (loans without race/ethnicity data are excluded from the calculation). The table includes a change column showing the increase or decrease of each group over the entire span of years in the report, with positive changes displayed in blue and negative changes in red.';
    T.unified($('lsDemographicTable'), data.demographic_overview, { mode: 'shareBar', hidePopShare: true, metricLabel: 'Race / Ethnicity', boundary: false, peek: peekFor(data, 'demographic_overview') });
    $('lsDemographicCaption').innerHTML = esc(raceText(data)) + ' <strong>Source:</strong> Home Mortgage Disclosure Act (HMDA) data, compiled and maintained in NCRC\'s curated databases. Race and ethnicity are assigned as described in ' + raceLink() + '. ' +
      '<strong>Methodology:</strong> Percentages are calculated as (group loans / loans with demographic data) × 100. A group is left out if it is under 1% of loans with demographic data in every year. ' +
      '<strong>Note:</strong> Change column shows ' + esc(span.first) + ' through ' + esc(span.last) + '. | <strong>Counties:</strong> ' +
      esc((metadata.counties || []).join(', ')) + ' | <strong>Years:</strong> ' + esc(span.first + '-' + span.last);

    var lowMod = function (m) { return m.indexOf('Low-to-Moderate') >= 0 || m.indexOf('Low to Moderate') >= 0; };
    T.unified($('lsIncomeBorrowersTable'), data.income_borrowers, {
      // Population against lending bars, as in Section 1 (Jay, 2026-12-13); they replace the Pop. share column.
      boundary: false, mode: 'shareBar', hidePopShare: true, peek: peekFor(data, 'income_borrowers'), metricLabel: 'Borrower Income', isAggregate: lowMod,
      isDetail: function (m) { return /^(Low|Moderate)\s+Income\s+Borrower/i.test(m); },
      shorten: function (m) { return m.replace(/\s+Income\s+Borrowers?/i, '').replace('Low-to-Moderate', 'Low to Moderate'); }
    });
    // Loans left out of the borrower income shares (zero or no reported
    // income), for the latest year (2026-12-07).
    var excl = (data.income_exclusions || []).filter(function (r) { return r && r.note; });
    if (excl.length && $('lsIncomeBorrowersNote')) {
      $('lsIncomeBorrowersNote').innerHTML = '<strong>Note:</strong> ' + esc(excl[excl.length - 1].note);
      $('lsIncomeBorrowersNote').hidden = false;
    }
    T.unified($('lsIncomeTractsTable'), data.income_tracts, {
      mode: 'shareBar', hidePopShare: true, peek: peekFor(data, 'income_tracts'), metricLabel: 'Tract Median Income', isAggregate: lowMod,
      isDetail: function (m) { return /^(Low|Moderate)\s+Income\s+Census/i.test(m); },
      shorten: function (m) { return m.replace(/\s+Income\s+Census\s+Tracts?\*?/i, '').replace('Low-to-Moderate', 'Low to Moderate'); }
    });
    T.unified($('lsMinorityTractsTable'), data.minority_tracts, {
      mode: 'shareBar', hidePopShare: true, peek: peekFor(data, 'minority_tracts'), metricLabel: 'Tract Minority Population',
      isAggregate: function (m) { return m.indexOf('Majority Minority') >= 0; },
      isDetail: function (m) { return /^(Low|Moderate|Middle|High)\s+Minority/i.test(m); },
      shorten: function (m) {
        if (m.indexOf('Majority Minority') >= 0) return 'Majority Minority (≥50%)';
        var x = m.match(/^(\w+)\s+Minority\s+Census\s+Tracts?\s*(\(.*\))?/i);
        return x ? x[1] + (x[2] ? ' ' + x[2] : '') : m;
      }
    });
    Array.prototype.forEach.call(document.querySelectorAll('[data-ls="first-year"]'), function (el) { el.textContent = span.first; });
    Array.prototype.forEach.call(document.querySelectorAll('[data-ls="last-year"]'), function (el) { el.textContent = span.last; });

    var county = (metadata.counties || [])[0];
    var notes = [];
    function starred(rows, label) { return (rows || []).some(function (r) { return String(r.Metric || '').indexOf(label) >= 0; }); }
    if (county && starred(data.income_tracts, 'Low Income Census Tracts*')) {
      notes.push('<strong>Note:</strong> Columns marked with an asterisk * show 0% because ' + esc(inText(county)) + ' has no census tracts classified as Low Income based on Area Median Income (AMI).');
    }
    if (county && starred(data.minority_tracts, 'Majority Minority Census Tracts*')) {
      notes.push('<strong>Note:</strong> The asterisk * following "Majority Minority Census Tracts" indicates that ' + esc(county) + ' has no census tracts that meet the qualifications (≥50% minority population).');
    }
    if (data.tract_universe_note) notes.push('<strong>Note:</strong> ' + esc(data.tract_universe_note));
    if (notes.length) { $('lsAsteriskNote').innerHTML = notes.join(' '); $('lsAsteriskNote').hidden = false; }

    T.lenders($('lsLendersTable'), data.top_lenders_detailed, { type: $('lsLenderType'), expand: $('lsLendersExpand') });
    $('lsLendersCaption').innerHTML = esc(raceText(data, true)) + ' <strong>Source:</strong> Home Mortgage Disclosure Act (HMDA) data, compiled and maintained in NCRC\'s curated databases. Race and ethnicity are assigned as described in ' + raceLink() + '. ' +
      '<strong>Year:</strong> ' + esc(span.last) + ' (most recent year in report). <strong>Methodology:</strong> Lenders are sorted in descending order by total loans. ' +
      'Race/ethnicity percentages use denominator = loans with demographic data. The LMI borrower percentage uses denominator = loans with reported income above zero, and shows a dash for a lender with fewer than 30 such loans. Neighborhood indicator percentages use denominator = total loans. ' +
      'A race/ethnicity group is included if it is at least 1% of loans with demographic data in any one year. <strong>Note:</strong> All categories are in percentages. ' +
      '<strong>Abbreviations:</strong> Native Am. = Native American; Hawaiian/PI = Hawaiian/Pacific Islander. | <strong>Counties:</strong> ' + esc((metadata.counties || []).join(', '));
  }

  /**
   * Section 3: the county beside the rest of its metro, its state and the
   * nation, on the table the three Sight apps share (area_comparison.js). The
   * lead-in is written by code on the server (comparison.py), so the page and
   * the PDF say the same thing.
   */
  function comparison(data) {
    var rows = data.comparison || [];
    var info = data.comparison_info || {};
    if (!rows.length || !window.AreaComparison) return;
    var words = window.AreaComparison.wording(!!info.dc, window.AreaComparison.hasMetro(rows) ? info.metro : null,
      info.dc ? 'DC' : 'this county');
    window.AreaComparison.renderTable($('lsComparisonTable'), rows, {
      metroLabel: words.metroLabel, trend: info.trend,
      format: function (m, c, v) {
        var n = v === null || v === undefined || v === '' ? NaN : Number(v);
        if (isNaN(n)) return '\u2014';
        return String(m).indexOf('%') >= 0 ? n.toFixed(1) + '%' : Math.round(n).toLocaleString('en-US');
      }
    });
    $('lsComparisonTitle').textContent = 'Section 3: ' + words.title;
    $('lsComparisonIntro').textContent = info.intro || '';
    $('lsComparisonCaption').innerHTML = esc(info.race_text || 'Shares are of loans with race and ethnicity data. Loans with none are excluded.') +
      ' <strong>Source:</strong> HMDA data and FFIEC census tract data. Race and ethnicity are assigned as described in ' + raceLink() + '. ' + esc(info.bases || '') + (words.metroNote ? ' ' + esc(words.metroNote) : '') + ' ' + esc(words.scopeNote);
    $('lsSection3').hidden = false;
  }

  /**
   * Low- and moderate-income in dollars (Jay, 2026-12-10): the FFIEC area
   * figure and cutoffs after the Table 1 and Table 2 lead-ins, and the Methods
   * paragraph and the metro's counties. Written by code on the server
   * (shared/reporting/lmi_definition.py), so the page and the PDF match.
   */
  function lmiDefinition(data) {
    var t = data.lmi_definition || {};
    [['lsIncomeBorrowersTable', t.borrower], ['lsIncomeTractsTable', t.tract]].forEach(function (pair) {
      var wrap = $(pair[0]) && $(pair[0]).closest('.app-table-wrap');
      var lead = wrap && wrap.previousElementSibling;
      if (!pair[1] || !lead || !lead.classList.contains('app-table-intro')) return;
      var span = document.createElement('span');
      span.setAttribute('data-ls-lmi', '');
      span.textContent = ' ' + pair[1];
      lead.insertBefore(span, lead.querySelector('[data-ls-census-note]'));
    });
    [['lsLmiMethods', t.methods], ['lsMetroCounties', t.metro_counties]].forEach(function (pair) {
      var el = $(pair[0]);
      if (el && pair[1]) { el.textContent = pair[1]; el.hidden = false; }
    });
  }

  /** County HHI beside the statewide HHI for the same loans and years. */
  function hhiCompare(countyRows, states, years, area) {
    if (!states.length) return;
    var fmt = function (v) { var n = parseFloat(v); return isNaN(n) ? '-' : Math.round(n).toLocaleString(); };
    var rows = [];
    countyRows.forEach(function (c) {
      var purpose = c['Loan Purpose'];
      rows.push([purpose + ', ' + area, c]);
      states.forEach(function (s) {
        var match = (s.rows || []).filter(function (r) { return r['Loan Purpose'] === purpose; })[0];
        if (match) rows.push([purpose + ', ' + s.state + ' (statewide)', match]);
      });
    });
    var table = $('lsHhiCompare');
    table.tHead.innerHTML = '<tr><th scope="col">Market</th>' + years.map(function (y) { return '<th scope="col" class="num">' + y + '</th>'; }).join('') + '</tr>';
    table.tBodies[0].innerHTML = rows.map(function (r) {
      return '<tr><th scope="row">' + esc(r[0]) + '</th>' + years.map(function (y) { return '<td class="num">' + esc(fmt(r[1][y])) + '</td>'; }).join('') + '</tr>';
    }).join('');
    $('lsHhiCompareWrap').hidden = false;
  }

  function concentration(data, metadata, p) {
    var rows = data.market_concentration || [];
    var years = (metadata.years || []).map(Number).sort(function (a, b) { return a - b; });
    if (!rows.length || !years.length) return null;
    var shown;
    if (p.all) {
      shown = rows.filter(function (r) { return ['All Loans', 'Home Purchase', 'Refinance', 'Home Equity'].indexOf(r['Loan Purpose']) >= 0; });
    } else {
      var names = p.selected.map(function (x) { return PURPOSE_ROWS[x]; });
      shown = rows.filter(function (r) { return names.indexOf(r['Loan Purpose']) >= 0; });
      if (!shown.length) shown = [rows[0]];
    }
    $('lsSection5').hidden = false;
    var counties = metadata.counties || [];
    hhiCompare(shown, data.market_concentration_state || [], years, counties.length === 1 ? counties[0] : 'selected counties');
    return root.LendSight.charts.hhi($('lsHhiChart'), shown, years);
  }

  function methods(metadata, p) {
    $('lsLoanPurposeCoverage').textContent = 'The analysis covers the loan purposes selected for the report. The default is home purchase only. This report includes ' +
      (p.all
        ? 'all three: home purchase loans (code 1), refinance and cash-out refinance loans (codes 31 and 32) and home equity lending (codes 2 and 4).'
        : list(p.selected.map(function (x) { return PURPOSE_CODES[x] || x; })) + '.');
    // The Connecticut geography note is for Connecticut areas only.
    var ctArea = (metadata.counties || []).some(function (c) { return /,\s*Connecticut\s*$/.test(String(c)); });
    ['methods-geography', 'lsGeographyNavItem'].forEach(function (id) { if ($(id)) $(id).hidden = !ctArea; });
    var census = metadata.census_data || {};
    var first = census[Object.keys(census)[0]];
    if (first) {
      var acs = ((first.time_periods || {}).acs || {}).data_year || 'the most recent available ACS 5-year estimates';
      // The product actually used: the 1-year estimates are the fallback when the 5-year call fails.
      var acsTerm = /1-year/.test(acs) ? '1-year' : '5-year';
      $('lsCensusSourceText').innerHTML = esc('Population demographic data is sourced from the U.S. Census Bureau. The Population Demographics table shows change over time using three data sources: (1) the most recent American Community Survey (ACS) ' + acsTerm + ' estimates (' + acs + '), (2) the 2020 Decennial Census, and (3) the 2010 Decennial Census. Census data is used to provide context about the racial and ethnic composition of the selected geography and how it has changed over time. For more information about Census data, visit the ') +
        '<a href="https://www.census.gov/data/developers/data-sets.html" target="_blank" rel="noopener">U.S. Census Bureau Data API website</a>.';
    } else {
      $('lsCensusSourceText').textContent = 'Population demographic data from the U.S. Census Bureau was not available for the selected geography.';
    }
    var bounds = (document.getElementById('lsMinorityTractsTable').tBodies[0].textContent.match(/\(([0-9.]+)%?-([0-9.]+)%?\)/g) || [])
      .map(function (b) { return b.match(/-([0-9.]+)/)[1]; });
    if (bounds.length >= 3) {
      $('lsQuartiles').innerHTML = '<strong>Quartile breakpoints for this geography:</strong> 25th percentile = ' + esc(bounds[0]) +
        '%, 50th percentile = ' + esc(bounds[1]) + '%, 75th percentile = ' + esc(bounds[2]) + '%';
      $('lsQuartiles').hidden = false;
    }
    if (metadata.lendsight_version) $('lsVersion').textContent = 'LendSight v' + metadata.lendsight_version;
  }

  /** Fill the narrative slots (again when the text arrives after the tables). */
  function narratives(metadata) {
    var ai = metadata.ai_insights || {};
    // Section text and Key Findings are written by code (analysis.py); the
    // overview is the one AI slot, captioned only when the model wrote it.
    R.overview($('lsAiOverview'), ai);
    narrative('lsKeyFindings', ai.key_findings, true);
    narrative('lsDemographicNarrative', ai.demographic_overview_discussion, true, R.isAi(ai, 'demographic_overview_discussion'),
      R.explanation(ai, 'demographic_overview_discussion'));
    narrative('lsIncomeBorrowersNarrative', ai.income_borrowers_discussion, false, R.isAi(ai, 'income_borrowers_discussion'),
      R.explanation(ai, 'income_borrowers_discussion'));
    narrative('lsIncomeTractsNarrative', ai.income_tracts_discussion, false, R.isAi(ai, 'income_tracts_discussion'),
      R.explanation(ai, 'income_tracts_discussion'));
    narrative('lsMinorityTractsNarrative', ai.minority_tracts_discussion, false, R.isAi(ai, 'minority_tracts_discussion'),
      R.explanation(ai, 'minority_tracts_discussion'));
    narrative('lsNeighborhoodOverview', ai.income_neighborhood_discussion, true);
    narrative('lsLendersNarrative', ai.top_lenders_detailed_discussion, true, R.isAi(ai, 'top_lenders_detailed_discussion'),
      R.explanation(ai, 'top_lenders_detailed_discussion'));
    if (!$('lsSection3').hidden) {
      narrative('lsComparisonNarrative', ai.comparison_discussion, true, R.isAi(ai, 'comparison_discussion'),
        R.explanation(ai, 'comparison_discussion'));
    }
    if (!$('lsSection5').hidden) {
      narrative('lsConcentrationNarrative', ai.market_concentration_discussion, true,
        R.isAi(ai, 'market_concentration_discussion'), R.explanation(ai, 'market_concentration_discussion'));
    }
  }

  /** Fill the cloned report. Returns a promise that settles when charts are drawn. */
  function display(data, metadata) {
    var span = yearSpan(metadata.years);
    var p = purposes(metadata);
    intro(metadata, span, p);
    censusNotes(span);
    summary(data, span);
    tables(data, metadata, span);
    comparison(data);
    lmiDefinition(data);
    methods(metadata, p);
    var charts = [
      root.LendSight.charts.census($('lsCensusChart'), metadata.census_data).then(function (drawn) {
        if (!drawn) { $('lsCensusChart').parentNode.hidden = true; $('lsCensusEmpty').hidden = false; return; }
        $('lsCensusCaption').innerHTML = '<strong>Source:</strong> U.S. Census Bureau - 2010 Decennial Census, 2020 Decennial Census, and American Community Survey. Population figures represent ' +
          esc((metadata.counties || [])[0] || Object.keys(metadata.census_data)[0]) + '.';
      }),
      concentration(data, metadata, p)
    ];
    narratives(metadata);
    return Promise.all(charts);
  }

  root.LendSight.report = { display: display, narratives: narratives, formatNarrative: formatNarrative, yearSpan: yearSpan };
})(window);
