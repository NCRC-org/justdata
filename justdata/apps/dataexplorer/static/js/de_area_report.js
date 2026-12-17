/**
 * DataExplorer Area Report page: title and facts, notices, summary tiles,
 * Section 1 (population, lending over time, housing), Section 4 (HHI), then
 * hands off to DEAreaTables (Sections 2 and 3) and DEAreaExport (Excel).
 * Data is injected by area_report.html as window.DE_AREA.
 *
 * Chart colors follow LendSight (ls_charts.js): home purchase --ncrc-blue-500,
 * refinance --ncrc-cyan-500, home equity --ncrc-gold.
 */
(function (root) {
  'use strict';

  var R = root.AppReport, esc = R.esc, C = R.charts;
  var T = root.DEAreaTables;
  var U = root.DEUnits;
  var DASH = '—';
  var cfg = root.DE_AREA || {};
  var rd = cfg.reportData || {}, md = cfg.metadata || {}, census = cfg.census || {};
  var APPS = U.isApplications(rd, md);
  var UNIT = APPS ? 'Applications' : 'Originations';
  var LOANS = APPS ? 'applications' : 'loans';
  // Purposes the report was run for: charts and the HHI table show only these.
  var CHOSEN = U.chosenPurposes((md.filters || {}).loanPurpose);
  var KEY_OF = { purchase: 'Home Purchase', refinance: 'Refinance', equity: 'Home Equity' };
  var MIN = T.MIN_BASE;

  var PURPOSES = [
    { key: 'Home Purchase', color: '--ncrc-blue-500' },
    { key: 'Refinance', color: '--ncrc-cyan-500' },
    { key: 'Home Equity', color: '--ncrc-gold' }
  ].filter(function (p) { return CHOSEN.some(function (c) { return KEY_OF[c] === p.key; }); });

  function $(id) { return document.getElementById(id); }
  function years() { return ((rd.section2 || {}).years || md.years || []).map(Number).sort(); }
  function fmtInt(v) { return (v === null || v === undefined || isNaN(v)) ? DASH : Math.round(v).toLocaleString('en-US'); }
  function fmtPct(v) { return (v === null || v === undefined || isNaN(v)) ? DASH : Number(v).toFixed(1) + '%'; }
  function fmtUsd(v) { return (v === null || v === undefined || isNaN(v)) ? DASH : '$' + Math.round(v).toLocaleString('en-US'); }

  // ---- Geography and facts ------------------------------------------------

  /** Plain description of the geography, e.g. "Philadelphia-Camden-Wilmington, PA-NJ-DE-MD, all 11 counties". */
  function geoLine(meta) {
    meta = meta || md;
    var n = (meta.counties || []).length;
    var names = meta.county_names || [];
    var total = meta.cbsa_total_counties;
    var word = function (k) { return k === 1 ? 'county' : 'counties'; };
    if (meta.cbsa_name) {
      var part = total && n < total ? n + ' of ' + total + ' counties'
        : total ? 'all ' + n + ' ' + word(n) : n + ' ' + word(n);
      return meta.cbsa_name + ', ' + part;
    }
    if (n === 1 && names[0]) return names[0];
    return n + ' ' + word(n);
  }

  var FILTER_NAMES = {
    'owner-occupied': 'Owner-occupied', 'second-home': 'Second home', 'investor': 'Investment',
    'site-built': 'Site-built', 'manufactured': 'Manufactured',
    'home-purchase': 'Home purchase', 'refinance': 'Refinance', 'home-equity': 'Home equity',
    'conventional': 'Conventional', 'fha': 'FHA', 'va': 'VA', 'rhs': 'USDA'
  };
  function names(list) { return [].concat(list || []).map(function (v) { return FILTER_NAMES[v] || v; }).join(', '); }

  function filtersText(f) {
    if (!f || !Object.keys(f).length) return null;
    var parts = [];
    if (f.occupancy && f.occupancy.length) parts.push('Occupancy: ' + names(f.occupancy));
    if (f.totalUnits) parts.push('Units: ' + (f.totalUnits === '1-4' ? '1 to 4' : f.totalUnits === '5+' ? '5 or more' : f.totalUnits));
    if (f.construction && f.construction.length) parts.push('Construction: ' + names(f.construction));
    if (f.loanPurpose && f.loanPurpose.length) parts.push('Loan purpose: ' + names(f.loanPurpose));
    if (f.loanType && f.loanType.length) parts.push('Loan type: ' + names(f.loanType));
    parts.push(f.lienStatus === 'all' ? 'All liens' : 'First lien for purchase and refinance');
    if (f.reverseMortgage !== undefined) parts.push(f.reverseMortgage === false ? 'Reverse mortgages included' : 'Reverse mortgages excluded');
    return parts.join('. ') || null;
  }

  function facts() {
    var ys = years();
    var rows = [
      ['Geography', geoLine()],
      ['Years', T.yearsLabel(ys)],
      [U.t(APPS, 'Loans counted'), APPS ? 'Applications (action taken 1 to 5)' : 'Originations (action taken 1)'],
      ['HMDA filters', filtersText(md.filters)],
      ['Area median family income', md.amfi ? fmtUsd(md.amfi) : null],
      ['People of color', md.minority_population_pct !== null && md.minority_population_pct !== undefined ? fmtPct(md.minority_population_pct) + ' of the population' : null]
    ];
    $('deFacts').innerHTML = rows.filter(function (r) { return r[1]; }).map(function (r) {
      return '<div><dt>' + esc(r[0]) + '</dt><dd>' + esc(r[1]) + '</dd></div>';
    }).join('');
    $('deTitle').textContent = geoLine() + ', ' + T.yearsLabel(ys);
    var cn = md.county_names || [];
    if (cn.length > 1) {
      $('deCountiesDetails').hidden = false;
      $('deCountiesSummary').textContent = 'Counties analyzed (' + cn.length + ')';
      $('deCountiesList').innerHTML = cn.map(function (c) { return '<li>' + esc(c) + '</li>'; }).join('');
    }
  }

  /** The purpose views the report holds (one per chosen purpose; a stored report may hold only the old "all"). */
  function views() {
    var by = (rd.section2 || {}).by_purpose || (rd.section3 || {}).by_purpose || {};
    return U.purposeViews(APPS, (md.filters || {}).loanPurpose, Object.keys(by));
  }
  function purposeData(key) { return ((rd.section2 || {}).by_purpose || {})[key] || {}; }

  function notices() {
    var msgs = [];
    var ys = years();
    if (APPS) msgs.push('This report counts applications (action taken 1 to 5).');
    var ly = ys[ys.length - 1];
    var small = [];
    views().views.forEach(function (v) {
      var b = T.basesFrom(purposeData(v.key).loans_by_race_ethnicity, ys);
      if (ly && b[ly] !== null && b[ly] !== undefined && b[ly] < MIN) small.push('The selected area had ' + fmtInt(b[ly]) + ' ' + v.word + ' ' + LOANS + ' in ' + ly + '.');
    });
    if (small.length) msgs.push(small.join(' ') + ' Shares and market measures that rest on fewer than ' + MIN + ' ' + LOANS + ' are not shown, so some of this report shows dashes.');
    if (!msgs.length) return;
    var el = $('deStatus');
    el.textContent = msgs.join(' ');
    el.hidden = false;
  }

  // ---- Summary tiles ------------------------------------------------------

  /**
   * Minority borrowers tile (Jay, 2026-12-13), as in LendSight: reported a race or ethnicity and not non-Hispanic
   * White, over loans with race and ethnicity data (the race table's base). Read from the stored race rows, which
   * carry every group. The note is the share of residents who are not non-Hispanic White, from the race table's
   * White row. Null when the year has no race count.
   */
  function minorityTile(all, y, small) {
    var row = (((all.race_disclosure || {}).rows) || []).filter(function (r) { return String(r.year) === String(y); })[0];
    if (!row || !row.available || !(row.loans_with_race_data > 0) || row.white === undefined || row.white > row.loans_with_race_data) return null;
    var white = (all.loans_by_race_ethnicity || []).filter(function (r) { return String(r.Metric || '').indexOf('White') === 0; })[0];
    var whitePop = parseFloat((white || {})['Population Share (%)']);
    var share = (row.loans_with_race_data - row.white) / row.loans_with_race_data * 100;
    return { fig: small ? DASH : share.toFixed(1) + '%', label: 'To minority borrowers, ' + y,
             note: isNaN(whitePop) ? 'Of ' + LOANS + ' with race and ethnicity data' : 'Population share ' + (100 - whitePop).toFixed(1) + '%' };
  }

  /** Summary tiles for one loan purpose view (the Section 2 tab). The caption above the tiles and the first tile name the purpose. */
  function summary(key, pv) {
    var all = purposeData(key);
    var view = pv.views.filter(function (v) { return v.key === key; })[0] || { word: '' };
    var cap = $('deSummaryPurpose');
    if (cap) cap.textContent = view.word ? 'Summary for ' + view.word + ', most recent year' : '';
    var ys = years();
    var y = ys[ys.length - 1];
    if (!y) { $('deSummary').hidden = true; return; }
    var bases = T.basesFrom(all.loans_by_race_ethnicity, ys);
    var small = bases[y] !== null && bases[y] < MIN;
    var find = function (table, starts) { return (all[table] || []).filter(function (r) { return String(r.Metric || '').indexOf(starts) === 0; })[0]; };
    var tiles = [{ fig: bases[y] === null ? DASH : fmtInt(bases[y]), label: (view.word ? view.word.charAt(0).toUpperCase() + view.word.slice(1) + ' ' : '') + LOANS + ', ' + y, note: 'In the selected counties' }];
    [['loans_by_borrower_income', 'Low to Moderate Income Borrowers', 'To LMI borrowers', 'Population share'],
     ['loans_by_neighborhood_income', 'Low to Moderate Income Census Tracts', 'In LMI census tracts', 'Population share'],
     ['loans_by_neighborhood_demographics', 'Majority Minority', 'In majority-minority tracts', 'Population share']].forEach(function (t) {
      var r = find(t[0], t[1]);
      if (!r) return;
      var pop = r['Population Share (%)'];
      tiles.push({ fig: small ? DASH : (r[String(y)] || DASH), label: t[2] + ', ' + y, note: pop ? t[3] + ' ' + pop : '' });
    });
    var m = minorityTile(all, y, small);
    if (m) {
      var at = tiles.map(function (t) { return t.label.indexOf('In LMI census tracts') === 0; }).indexOf(true);
      tiles.splice(at < 0 ? tiles.length : at, 0, m);
    }
    $('deSummary').innerHTML = tiles.map(function (t) {
      return '<div><p class="app-summary-figure">' + esc(t.fig) + '</p><p class="app-summary-label">' + esc(t.label) + '</p><p class="app-summary-note">' + esc(t.note) + '</p></div>';
    }).join('');
  }

  // ---- Section 1: population ---------------------------------------------

  var POP_GROUPS = [
    ['white_percentage', 'White'], ['black_percentage', 'Black'], ['hispanic_percentage', 'Hispanic'],
    ['asian_percentage', 'Asian'], ['native_american_percentage', 'Native American'],
    ['hopi_percentage', 'Hawaiian or Pacific Islander'], ['multi_racial_percentage', 'Multiracial']
  ];
  var PERIODS = [
    { key: 'census2010', color: '--ncrc-neutral-300' },
    { key: 'census2020', color: '--ncrc-cyan-500' },
    { key: 'acs', color: '--ncrc-blue-500' }
  ];

  function periodLabel(key, p) {
    if (key === 'census2010') return '2010 Census';
    if (key === 'census2020') return '2020 Census';
    var y = parseInt(String((p && (p.year || p.data_year)) || ''), 10);
    return y ? (y - 4) + ' to ' + y + ' ACS' : 'Latest ACS';
  }

  /** Population-weighted shares across the selected counties, per period. */
  function aggregatePopulation(data) {
    var out = [];
    PERIODS.forEach(function (per) {
      var total = 0, sums = {}, sample = null;
      Object.keys(data || {}).forEach(function (g) {
        var p = ((data[g] || {}).time_periods || {})[per.key];
        var d = p && p.demographics;
        if (!d || !d.total_population) return;
        sample = sample || p;
        total += d.total_population;
        POP_GROUPS.forEach(function (gr) { sums[gr[0]] = (sums[gr[0]] || 0) + (d[gr[0]] || 0) * d.total_population / 100; });
      });
      if (!total) return;
      var shares = {};
      POP_GROUPS.forEach(function (gr) { shares[gr[0]] = sums[gr[0]] / total * 100; });
      out.push({ key: per.key, label: periodLabel(per.key, sample), color: per.color, total: total, shares: shares });
    });
    return out;
  }

  function population() {
    var periods = aggregatePopulation(census);
    if (!periods.length) { $('dePopBlock').hidden = true; return null; }
    var latest = periods[periods.length - 1];
    var groups = POP_GROUPS.filter(function (g) { return latest.shares[g[0]] >= 1; });
    var t = $('dePopTable');
    t.tHead.innerHTML = '<tr><th scope="col">Group</th>' + periods.map(function (p) { return '<th scope="col" class="num">' + esc(p.label) + '</th>'; }).join('') + '</tr>';
    t.tBodies[0].innerHTML = '<tr class="de-total"><th scope="row">Population</th>' + periods.map(function (p) { return '<td class="num">' + fmtInt(p.total) + '</td>'; }).join('') + '</tr>' +
      groups.map(function (g) {
        return '<tr><th scope="row">' + esc(g[1]) + '</th>' + periods.map(function (p) { return '<td class="num">' + fmtPct(p.shares[g[0]]) + '</td>'; }).join('') + '</tr>';
      }).join('');
    $('dePopCaption').innerHTML = '<strong>Source:</strong> U.S. Census Bureau, 2010 and 2020 Censuses (all persons of all ages) and ACS 5-year estimates, combined across the selected counties. ' +
      'Hispanic includes people of any race. Groups under 1% of the latest population are not shown.' +
      // A period with no figures has no column. Say why for Connecticut planning regions.
      (!periods.some(function (p) { return p.key === 'census2010'; }) &&
        Object.keys(census).some(function (g) { return /^091/.test(String(g)); })
        ? ' The 2010 Census is not shown because it was not published for Connecticut planning regions.' : '');
    return { periods: periods, groups: groups };
  }

  function popChart(pop) {
    if (!pop) return;
    C.draw($('dePopChart'), {
      type: 'bar',
      data: { labels: pop.groups.map(function (g) { return g[1]; }), datasets: pop.periods.map(function (p) {
        return { label: p.label, data: pop.groups.map(function (g) { return Math.round(p.shares[g[0]] * 10) / 10; }), backgroundColor: C.token(p.color), borderWidth: 0, maxBarThickness: 36 };
      }) },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { position: 'bottom', labels: { boxWidth: 12 } },
          tooltip: { callbacks: { label: function (c) { return c.dataset.label + ': ' + c.parsed.y.toFixed(1) + '%'; } } } },
        scales: { x: { grid: { display: false } },
          y: { beginAtZero: true, grid: { color: C.token('--ncrc-neutral-100') }, ticks: { callback: function (v) { return v + '%'; } } } }
      }
    });
  }

  // ---- Section 1: lending over time ---------------------------------------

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

  // ---- Section 1: housing tables -----------------------------------------

  function acsLabel(row) {
    var m = String(row.time_period || '').match(/acs_(\d{4})_(\d{4})/);
    if (m) return m[1] + ' to ' + m[2];
    var y = parseInt(String(row.year || ''), 10);
    return y ? (y - 4) + ' to ' + y : 'Latest';
  }

  /** rows: periods from the server. metrics: [label, key, kind('usd'|'pct'|'int')].
   *  Returns true if any figure in the table is blank (shown as a dash). */
  function periodTable(tableId, blockId, rows, metrics) {
    if (!rows || !rows.length) { $(blockId).hidden = true; return false; }
    var anyBlank = false;
    var first = rows[0], last = rows[rows.length - 1];
    var t = $(tableId);
    // Earlier periods carry de-y-old so tablets and phones show the latest period and the change.
    var old = function (r) { return r === last ? '' : ' de-y-old'; };
    t.classList.add('de-area-table');
    t.tHead.innerHTML = '<tr><th scope="col">Measure</th>' + rows.map(function (r) { return '<th scope="col" class="num' + old(r) + '">ACS ' + esc(acsLabel(r)) + '</th>'; }).join('') +
      '<th scope="col" class="num">Change since ' + esc(acsLabel(first)) + '</th></tr>';
    t.tBodies[0].innerHTML = metrics.map(function (m) {
      var get = typeof m[1] === 'function' ? m[1] : function (r) { return r[m[1]]; };
      var f = m[2] === 'usd' ? fmtUsd : m[2] === 'pct' ? fmtPct : fmtInt;
      var a = get(first), b = get(last), ch = DASH;
      rows.forEach(function (r) { var v = get(r); if (v === null || v === undefined || isNaN(v)) anyBlank = true; });
      // No change is computed against a blank figure.
      if (rows.length > 1 && a !== null && a !== undefined && b !== null && b !== undefined && !isNaN(a) && !isNaN(b)) {
        if (m[2] === 'pct') ch = (b - a >= 0 ? '+' : '') + (b - a).toFixed(1) + ' pts';
        else if (a) ch = ((b - a) / a * 100 >= 0 ? '+' : '') + ((b - a) / a * 100).toFixed(1) + '%';
      }
      return '<tr' + (m[3] ? ' class="de-total"' : '') + '><th scope="row">' + esc(m[0]) + '</th>' +
        rows.map(function (r) { return '<td class="num' + old(r) + '">' + esc(f(get(r))) + '</td>'; }).join('') + '<td class="num">' + esc(ch) + '</td></tr>';
    }).join('');
    return anyBlank;
  }

  var RACE_KEYS = [['white', 'White'], ['black', 'Black'], ['hispanic', 'Hispanic'], ['asian', 'Asian'],
    ['native_american', 'Native American'], ['hopi', 'Hawaiian or Pacific Islander'], ['multi', 'Multiracial']];

  var CT_BLANK_NOTE = 'A dash means the Census Bureau did not publish this figure for Connecticut planning regions in this period.';
  function hasCtRegion() {
    return Object.keys(census || {}).some(function (g) { return /^091/.test(String(g)); });
  }

  function housing() {
    var blank = periodTable('deHousingCostsTable', 'deHousingCostsBlock', rd.housing_costs, [
      ['Median household income', 'median_household_income', 'usd'],
      ['Median home value', 'median_home_value', 'usd'],
      ['Median monthly owner costs', 'median_owner_costs', 'usd'],
      ['Owners paying 30% or more of income for housing', 'owner_cost_burden_pct', 'pct'],
      ['Median monthly rent', 'median_rent', 'usd'],
      ['Renters paying 30% or more of income for rent', 'rental_burden_pct', 'pct']
    ]);
    var occ = rd.owner_occupancy || [];
    var latest = occ.length ? occ[occ.length - 1] : {};
    var shares = latest.population_shares || {};
    var occMetrics = [['All households', 'owner_occupied_pct_overall', 'pct', true]].concat(
      RACE_KEYS.filter(function (k) { return (shares[k[0]] || 0) >= 1 && occ.some(function (r) { return (r.owner_occupied_by_race || {})[k[0]] !== undefined; }); })
        .map(function (k) { return [k[1] + ' households', function (r) { var v = (r.owner_occupied_by_race || {})[k[0]]; return v === undefined ? null : v; }, 'pct']; }));
    blank = periodTable('deOccupancyTable', 'deOccupancyBlock', occ, occMetrics) || blank;
    blank = periodTable('deUnitsTable', 'deUnitsBlock', rd.housing_units, [
      ['Housing units', 'total_units', 'int', true],
      ['In buildings with 1 to 4 units', 'pct_1_4_units', 'pct'],
      ['Manufactured or mobile homes', 'pct_manufactured_mobile', 'pct'],
      ['In buildings with 5 or more units', 'pct_5_plus_units', 'pct'],
      ['Occupied 1 to 4 unit homes that are owner-occupied', 'pct_1_4_owner_occupied', 'pct']
    ]) || blank;
    $('deHousingCaption').innerHTML = '<strong>Source:</strong> U.S. Census Bureau, ACS 5-year estimates, combined across the selected counties. Medians for one county are the published Census medians. For several counties they are calculated from the combined distribution of households, homes or rents across the selected counties. ' +
      'Change is the percent change from the first period to the last, or the change in percentage points (pts) for shares. Homeownership is shown for groups that are at least 1% of the population.' +
      (blank && hasCtRegion() ? ' ' + CT_BLANK_NOTE : '');
  }

  // ---- Section 4: HHI ------------------------------------------------------

  function hhi() {
    var rows = ((rd.section4 || {}).hhi_by_year_purpose || []).slice().sort(function (a, b) { return a.year - b.year; });
    if (!rows.length) { $('deSection4').hidden = true; return null; }
    var counts = {};
    (rd.loan_purpose_over_time || []).forEach(function (r) { counts[r.year] = r; });
    var hidden = 0;
    var value = function (r, p) {
      var n = (counts[r.year] || {})[p];
      if (n !== undefined && n !== null && n < MIN) { hidden++; return null; }
      var v = r[p];
      return v === null || v === undefined ? null : Number(v);
    };
    var level = function (v) { return v === null ? '' : v < 1500 ? 'low' : v <= 2500 ? 'moderate' : 'high'; };
    var t = $('deHhiTable');
    t.tHead.innerHTML = '<tr><th scope="col">Year</th>' + PURPOSES.map(function (p) { return '<th scope="col" class="num">' + esc(p.key) + '</th>'; }).join('') + '</tr>';
    var table = rows.map(function (r) { return { year: r.year, vals: PURPOSES.map(function (p) { return value(r, p.key); }) }; });
    t.tBodies[0].innerHTML = table.map(function (r) {
      return '<tr><th scope="row">' + r.year + '</th>' + r.vals.map(function (v) {
        return '<td class="num">' + (v === null ? DASH : esc(fmtInt(v)) + ' <span class="de-muted">' + level(v) + '</span>') + '</td>';
      }).join('') + '</tr>';
    }).join('');
    $('deHhiCaption').innerHTML = '<strong>Source:</strong> HMDA. HHI uses each lender’s share of the area’s loan dollar volume for the loan purpose and year. ' +
      'Below 1,500 is low concentration, 1,500 to 2,500 moderate and above 2,500 high.' +
      (hidden ? esc(' A dash marks a loan purpose and year with fewer than ' + MIN + ' ' + LOANS + ', too few for a meaningful measure.') : '');
    return table;
  }

  function hhiChart(table) {
    if (!table) return;
    var maxV = 2500;
    table.forEach(function (r) { r.vals.forEach(function (v) { if (v !== null) maxV = Math.max(maxV, v); }); });
    C.draw($('deHhiChart'), {
      type: 'bar',
      data: { labels: table.map(function (r) { return String(r.year); }), datasets: PURPOSES.map(function (p, i) {
        return { label: p.key, data: table.map(function (r) { return r.vals[i]; }), backgroundColor: C.token(p.color), borderWidth: 0, maxBarThickness: 36 };
      }) },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: {
          legend: { position: 'bottom', labels: { boxWidth: 12 } },
          tooltip: { callbacks: { label: function (c) { return c.dataset.label + ': ' + Math.round(c.parsed.y).toLocaleString('en-US'); } } },
          annotation: C.thresholds([
            { value: 1500, label: 'Moderate (1,500)', color: C.token('--ncrc-gold') },
            { value: 2500, label: 'High (2,500)', color: C.token('--ncrc-red') }
          ])
        },
        scales: { x: { grid: { display: false } },
          y: { beginAtZero: true, max: Math.min(Math.max(maxV * 1.15, 3000), 10000), grid: { color: C.token('--ncrc-neutral-100') },
               ticks: { callback: function (v) { return Number(v).toLocaleString('en-US'); } } } }
      }
    });
  }

  function init() {
    notices();
    facts();
    var pop = population();
    $('deCountChartTitle').textContent = 'Table 2: ' + UNIT + (CHOSEN.length === 1 ? ' for ' + { purchase: 'home purchase', refinance: 'refinance', equity: 'home equity' }[CHOSEN[0]] : ' by loan purpose');
    $('dePurposeChart').setAttribute('aria-label', UNIT + ' by loan purpose and year');
    $('deLendingCaption').innerHTML = '<strong>Source:</strong> HMDA, ' + esc(T.yearsLabel(years())) + ', every lender in the selected counties with the filters listed above. ' +
      'Home equity is HMDA loan purposes 2 and 4.';
    housing();
    var hhiTable = hhi();
    T.init(rd, md, APPS, summary);
    // Fixed text of the page (headings, captions, Methods) follows the unit chosen.
    if (APPS) ['deSection1', 'deSection4', 'deMethods', 'deSection2Intro', 'deSection3Intro'].forEach(function (id) { U.relabelDom(APPS, $(id)); });
    C.ready().then(function () {
      popChart(pop);
      barChart($('dePurposeChart'), rd.loan_purpose_over_time, false);
      barChart($('deAmountChart'), rd.loan_amount_purpose_over_time, true);
      hhiChart(hhiTable);
    }).catch(function () {
      document.querySelectorAll('#deReport .app-chart').forEach(function (f) { f.insertAdjacentHTML('beforeend', '<p class="app-empty">The chart library did not load.</p>'); });
    });
    $('deExportXlsx').addEventListener('click', function () { root.DEAreaExport.exportExcel(rd, md, census, geoLine()); });
    var dataBtn = $('deExportData');
    if (dataBtn) dataBtn.addEventListener('click', function () { root.DEDataExport.download('area', cfg.jobId, dataBtn); });
  }

  root.DEAreaReport = { geoLine: geoLine, aggregatePopulation: aggregatePopulation, filtersText: filtersText, housing: housing, minorityTile: minorityTile };
  if (typeof document !== 'undefined' && document.getElementById('deReport')) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
  }
})(window);
