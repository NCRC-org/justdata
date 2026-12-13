/**
 * LendSight tables (spec 04 Part B item 5): the year-by-year "unified"
 * tables (Section 1 and 2) and the top-lenders table (Section 4, on
 * AppReport.sortableTable). All values are escaped; dynamic sizes
 * (share-bar widths, heat-map strength) are CSS custom properties, styled in
 * lendsight.css.
 */
(function (root) {
  'use strict';

  var esc = root.AppReport.esc;
  // No data is an em dash (Jad, 2026-11-17); the server sends it as text.
  var NO_DATA = '\u2014';

  function pct(v) {
    if (v === null || v === undefined || v === '') return NaN;
    var s = String(v).trim();
    return s.slice(-1) === '%' ? parseFloat(s) : NaN;
  }

  /** A plain number from a cell: "5,789", "$183.1", "12" (NaN for text). */
  function amount(v) {
    if (v === null || v === undefined || v === '') return NaN;
    var s = String(v).replace(/[$,\s]/g, '');
    return /^-?\d+\.?\d*$/.test(s) ? parseFloat(s) : NaN;
  }

  function parseChange(v) {
    if (v === null || v === undefined || v === '') return null;
    var s = String(v).trim();
    var m = s.match(/^([+-]?)(\d+\.?\d*)\s*(pp|%)?$/);
    if (!m) return null;   // the em dash or any other text: no change to show
    var n = parseFloat(m[2]);
    // A bare number (a count, as in BranchSight) keeps no unit.
    return { value: m[1] === '-' ? -n : n, unit: m[3] || '', counted: !m[3], display: s };
  }

  function changeCell(v) {
    var c = parseChange(v);
    if (!c) return '<span class="ls-change">' + NO_DATA + '</span>';
    if (Math.abs(c.value) < 0.05) return '<span class="ls-change">' + (c.counted ? '0' : '0.0' + esc(c.unit)) + '</span>';
    var up = c.value > 0;
    return '<span class="ls-change ' + (up ? 'is-up' : 'is-down') + '">' +
      (up ? '&#9650; ' : '&#9660; ') + esc(c.display) + '</span>';
  }

  function sparkline(values) {
    if (!values || values.length < 2) return '';
    var w = 48, h = 18, p = 2, pw = w - p * 2, ph = h - p * 2;
    var mn = Math.min.apply(null, values), mx = Math.max.apply(null, values), rng = mx - mn || 1;
    var pts = values.map(function (v, i) {
      return (p + i / (values.length - 1) * pw).toFixed(1) + ',' + (p + ph - (v - mn) / rng * ph).toFixed(1);
    });
    var last = pts[pts.length - 1].split(',');
    var cls = values[values.length - 1] >= values[0] ? 'is-up' : 'is-down';
    return '<svg class="ls-spark ' + cls + '" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h +
      '" aria-hidden="true"><polyline points="' + pts.join(' ') + '"/><circle cx="' + last[0] + '" cy="' + last[1] + '" r="2.5"/></svg>';
  }

  function shareBar(pop, lend, max) {
    if (isNaN(pop) && isNaN(lend)) return '';
    var scale = 100 / ((max || 100) * 1.5);
    function row(v, cls) {
      if (isNaN(v)) return '<div class="ls-bar-row"></div>';
      return '<div class="ls-bar-row"><span class="ls-bar ' + cls + '" style="--w:' +
        Math.max(v * scale, 0.5).toFixed(1) + '%"></span><span class="ls-bar-label">' + v.toFixed(1) + '</span></div>';
    }
    return '<div class="ls-bars">' + row(pop, 'ls-bar--population') + row(lend, 'ls-bar--lending') + '</div>';
  }

  /**
   * Year-by-year table. opts: mode 'shareBar' (Section 1) or 'plain',
   * metricLabel, isAggregate(metric), isDetail(metric), shorten(metric),
   * hidePopShare.
   */
  function unified(table, data, opts) {
    if (!table || !data || !data.length) return;
    opts = opts || {};
    table.classList.add('ls-table');
    var cols = Object.keys(data[0]);
    var METRIC = 'Metric', POP = 'Population Share (%)';
    var hasPop = cols.indexOf(POP) >= 0 && !opts.hidePopShare;
    var changeCol = cols.filter(function (c) { return c === 'Change' || c.indexOf('Change Over Time') === 0; })[0];
    var years = cols.filter(function (c) {
      return c !== METRIC && c !== POP && c.indexOf('Change') !== 0 && !isNaN(parseInt(c, 10));
    }).sort(function (a, b) { return a - b; });
    var latest = years[years.length - 1];
    // The census boundary line only means something when an earlier year sits
    // before 2022; a report that starts in 2022 has nothing to divide.
    // Only tables about census tracts carry it: the borrower race and borrower income tables pass
    // boundary: false, since the tract change does not touch them (Jay, 2026-12-13).
    var has2022 = opts.boundary !== false && years.indexOf('2022') > 0;
    var isTotal = opts.isTotal || function (m) { return m === 'Total Loans'; };
    var isAgg = opts.isAggregate || function () { return false; };
    var isDet = opts.isDetail || function () { return false; };
    var shorten = opts.shorten || function (m) { return m; };
    var bars = opts.mode === 'shareBar';
    // Optional raw numbers for the trend line, when the cells show figures at
    // different scales ("$25K", "$1.2M") that a plain parse cannot compare.
    var trend = opts.trend || null;

    var hMin = Infinity, hMax = -Infinity, barMax = 0;
    data.forEach(function (row) {
      if (isTotal(row[METRIC])) return;
      years.forEach(function (y) { var v = pct(row[y]); if (!isNaN(v)) { hMin = Math.min(hMin, v); hMax = Math.max(hMax, v); } });
      if (bars) barMax = Math.max(barMax, pct(row[POP]) || 0, pct(row[latest]) || 0);
    });
    if (hMin === Infinity) { hMin = 0; hMax = 100; }

    function yearClass(y) {
      return 'num ls-year' + (y === latest ? ' is-latest' : '') + (has2022 && y === '2022' ? ' ls-boundary' : '');
    }
    var head = '';
    if (has2022) {
      head += '<tr class="ls-boundary-row"><th></th>' + (hasPop ? '<th></th>' : '') + (bars ? '<th></th>' : '') +
        years.map(function (y) { return y === '2022' ? '<th class="ls-boundary"><span class="ls-boundary-label">New census boundaries</span></th>' : '<th></th>'; }).join('') +
        '<th></th>' + (changeCol ? '<th></th>' : '') + '</tr>';
    }
    head += '<tr><th scope="col">' + esc(opts.metricLabel || 'Metric') + '</th>' +
      (hasPop ? '<th scope="col" class="num ls-pop">Pop. share</th>' : '') +
      (bars ? '<th scope="col" class="ls-bars-col"><span class="ls-head-pop">Population</span> vs <span class="ls-head-lend">lending</span></th>' : '') +
      years.map(function (y) { return '<th scope="col" class="' + yearClass(y) + '">' + esc(y) + '</th>'; }).join('') +
      '<th scope="col" class="is-latest">Trend</th>' + (changeCol ? '<th scope="col" class="num is-latest">Change</th>' : '') + '</tr>';
    table.tHead.innerHTML = head;

    table.tBodies[0].innerHTML = data.map(function (row) {
      var metric = row[METRIC];
      var total = isTotal(metric);
      var cls = total ? 'ls-total' : isAgg(metric) ? 'ls-aggregate' : isDet(metric) ? 'ls-detail' : '';
      var cells = '<th scope="row">' + esc(shorten(metric)) + '</th>';
      if (hasPop) cells += '<td class="num ls-pop">' + esc(row[POP]) + '</td>';
      if (bars) cells += '<td class="ls-bars-col">' + (total ? '' : shareBar(pct(row[POP]), pct(row[latest]), barMax)) + '</td>';
      var spark = [];
      years.forEach(function (y) {
        var val = row[y];
        if (val === null || val === undefined) val = NO_DATA;
        var p = pct(val);
        var heat = '';
        if (!total && !isNaN(p)) {
          spark.push(p);
          heat = ' style="--heat:' + (hMax === hMin ? 0 : (p - hMin) / (hMax - hMin)).toFixed(3) + '"';
        } else {
          // Totals, counts and dollar amounts: a trend line, no shading.
          var n = amount(val);
          if (!isNaN(n)) spark.push(n);
        }
        var pk = opts.peek && !total ? opts.peek(metric, y) : null;   // the number behind a percentage (Jay, 2026-12-13)
        cells += '<td class="' + yearClass(y) + (heat ? ' ls-heat' : '') + '"' + heat + (pk ? ' data-peek="' + esc(pk) + '"' : '') + '>' + esc(val) + '</td>';
      });
      if (trend) { var raw = trend(row); if (raw) spark = raw.filter(function (n) { return typeof n === 'number' && isFinite(n); }); }
      cells += '<td class="is-latest">' + sparkline(spark) + '</td>';
      if (changeCol) cells += '<td class="num is-latest">' + changeCell(row[changeCol]) + '</td>';
      return '<tr class="' + cls + '">' + cells + '</tr>';
    }).join('');
  }

  var RACE_ORDER = ['Hispanic (%)', 'Black (%)', 'White (%)', 'Asian (%)', 'Native American (%)', 'Hawaiian/Pacific Islander (%)'];
  var INDICATOR_ORDER = ['LMIB (%)', 'LMICT (%)', 'MMCT (%)'];
  var LENDERS_SHOWN = 10;

  function ordered(cols, order, test) {
    var hits = cols.filter(test);
    return order.filter(function (c) { return hits.indexOf(c) >= 0; })
      .concat(hits.filter(function (c) { return order.indexOf(c) < 0; }));
  }

  function shortCol(col) {
    var name = col.replace(' (%)', '');
    return { 'Native American': 'Native Am.', 'Hawaiian/Pacific Islander': 'Hawaiian/PI' }[name] || name;
  }

  function loans(row) { return parseInt(String(row['Total Loans']).replace(/,/g, ''), 10) || 0; }

  /** Top lenders: AppReport.sortableTable with a lender-type filter and top 10. */
  function lenders(table, data, controls) {
    if (!table || !data || !data.length) return;
    var base = ['Lender Name', 'Lender Type', 'Total Loans'];
    // Hidden "_n:" and "_base" fields carry the loan counts behind each share; they are never columns.
    var rest = Object.keys(data[0]).filter(function (c) { return base.indexOf(c) < 0 && c.charAt(0) !== '_'; });
    var cols = ordered(rest, RACE_ORDER, function (c) { return /Hispanic|Black|White|Asian|Native American|Hawaiian/.test(c); })
      .concat(ordered(rest, INDICATOR_ORDER, function (c) { return /LMIB|LMICT|MMCT/.test(c); }));
    var columns = [{ key: 'Lender Name', label: 'Lender' },
                   { key: 'Lender Type', label: 'Type' },
                   { key: 'Total Loans', label: 'Total', numeric: true }]
      .concat(cols.map(function (c) {
        // A column of shares shows each lender's loans on hover (app_peek.js; Jay, 2026-12-13).
        return { key: c, label: shortCol(c), numeric: true, peek: function (row) {
          var n = Number(row['_n:' + c]);
          return row['_n:' + c] === undefined || row['_n:' + c] === null || isNaN(n) || String(row[c]) === NO_DATA ? '' : n.toLocaleString('en-US') + (n === 1 ? ' loan' : ' loans');
        } };
      }));
    var view = root.AppReport.sortableTable(table, data, columns, {
      topN: LENDERS_SHOWN,
      expandButton: controls.expand,
      filter: function (r) { var t = controls.type ? controls.type.value : 'all'; return t === 'all' || r['Lender Type'] === t; },
      defaultSort: function (a, b) { return loans(b) - loans(a); }
    });
    if (controls.type) controls.type.addEventListener('change', view.render);
  }

  root.LendSight = root.LendSight || {};
  root.LendSight.tables = { unified: unified, lenders: lenders, esc: esc, pct: pct };
})(window);
