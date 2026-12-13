/**
 * County comparison with the rest of its metro, its state and the nation,
 * shared by BizSight, LendSight and BranchSight (Jay, 2026-12-10).
 * Mirrors justdata/shared/reporting/area_comparison.py and
 * justdata/shared/pdf/area_comparison_table.py: column order Change, County,
 * Metro, State, National (DC has no State column), two heading rows (the
 * years on top), and the same wording. NCRC style: no Oxford comma.
 */
(function () {
  'use strict';

  var NO_DATA = '—';
  var AREAS = ['County', 'Metro', 'State', 'National'];

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v) {
    if (v === null || v === undefined || v === '') return null;
    var n = typeof v === 'number' ? v : parseFloat(String(v).replace(/[$,%]/g, ''));
    return isFinite(n) ? n : null;
  }

  /** Title (without its section number), areas compared, metro label and note. */
  function wording(dc, metro, placeText) {
    var micro = !!(metro && metro.kind === 'micro');
    var label = micro ? 'Micro area' : 'Metro';
    var parts = [dc ? 'DC' : 'County'].concat(metro ? [micro ? 'Micro Area' : 'Metro'] : [], dc ? [] : ['State'], ['National']);
    var areas = (metro ? ['the rest of its ' + (micro ? 'micropolitan' : 'metro') + ' area'] : []).concat(dc ? [] : ['the state'], ['the nation']);
    var note = '';
    if (metro) {
      var n = metro.other_counties || 0;
      note = label + ': ' + (n === 1 ? 'the one other county' : 'the other ' + n + ' counties') + ' of the ' +
        metro.name + ' ' + (micro ? 'micropolitan area' : 'metro area') + ', not counting ' + (placeText || 'the county') + '.';
    }
    return {
      title: parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] + ' Comparison',
      areas: areas.length === 1 ? areas[0] : areas.slice(0, -1).join(', ') + ' and ' + areas[areas.length - 1],
      metroLabel: label,
      metroNote: note,
      // State and National include the county; Metro leaves it out (Jay, 2026-12-13).
      scopeNote: dc ? 'National includes ' + (placeText || 'DC') + '.' : 'State and National include ' + (placeText || 'the county') + '.'
    };
  }

  /** Change since the first year: points for a share row, percent for a total. */
  function changeCell(metric, v) {
    var n = num(v);
    if (n === null) return NO_DATA;
    return (n > 0 ? '+' : '') + n.toFixed(1) + (String(metric).indexOf('%') >= 0 ? 'pp' : '%');
  }

  /**
   * The county's trend over the report's years, LendSight's sparkline style:
   * blue when the last year is at or above the first, red when below
   * (Jay, 2026-12-10). Years with no figure are skipped, never drawn as 0.
   */
  function sparkline(values) {
    var v = (values || []).map(num).filter(function (x) { return x !== null; });
    if (v.length < 2) return '';
    var w = 48, h = 18, p = 2, pw = w - p * 2, ph = h - p * 2;
    var mn = Math.min.apply(null, v), mx = Math.max.apply(null, v), rng = mx - mn || 1;
    var pts = v.map(function (x, i) {
      return (p + i / (v.length - 1) * pw).toFixed(1) + ',' + (p + ph - (x - mn) / rng * ph).toFixed(1);
    });
    var last = pts[pts.length - 1].split(',');
    var cls = v[v.length - 1] >= v[0] ? 'is-up' : 'is-down';
    return '<svg class="app-spark ' + cls + '" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h +
      '" aria-hidden="true"><polyline points="' + pts.join(' ') + '"/><circle cx="' + last[0] + '" cy="' + last[1] + '" r="2.5"/></svg>';
  }

  /** The comparison columns present in rows, in the shared order. */
  function columns(rows) {
    if (!rows || !rows.length) return [];
    var keys = Object.keys(rows[0]);
    return ['% Change'].concat(AREAS).map(function (p) {
      return keys.filter(function (k) { return k.indexOf(p === '% Change' ? p : p + ' (') === 0; })[0];
    }).filter(Boolean);
  }

  function hasMetro(rows) {
    return columns(rows).some(function (c) { return c.indexOf('Metro (') === 0; });
  }

  /**
   * Fill table (thead and first tbody) with two heading rows and the rows.
   * opts.format(metric, column, value) formats an area cell; opts.metroLabel
   * names the metro column; opts.metricKey (default "Metric"); opts.trend
   * maps a metric to the county's values by year, drawn as a sparkline
   * beside the change.
   */
  function renderTable(table, rows, opts) {
    opts = opts || {};
    if (!table || !rows || !rows.length) return;
    var key = opts.metricKey || 'Metric';
    var cols = columns(rows);
    table.classList.add('area-compare');
    var yr = function (c) { var m = /\((\d{4})\)$/.exec(c); return m ? m[1] : ''; };
    var top = cols.map(function (c) { var m = /^% Change Since (\d{4})/.exec(c); return m ? 'Since ' + m[1] : yr(c); });
    var name = function (c) {
      if (c.indexOf('% Change') === 0) return 'Change';
      var b = c.replace(/ \(\d{4}\)$/, '');
      return b === 'Metro' ? (opts.metroLabel || 'Metro') : b;
    };
    var groups = [];
    top.forEach(function (t) { var g = groups[groups.length - 1]; if (g && g.t === t) g.n++; else groups.push({ t: t, n: 1 }); });
    table.tHead.innerHTML = '<tr><th scope="col" rowspan="2">Metric</th>' +
      groups.map(function (g) { return '<th scope="colgroup" class="num" colspan="' + g.n + '">' + esc(g.t) + '</th>'; }).join('') + '</tr>' +
      '<tr>' + cols.map(function (c) { return '<th scope="col" class="num">' + esc(name(c)) + '</th>'; }).join('') + '</tr>';
    // Row names without their base in parentheses; each app's source line
    // states the bases (Jay, 2026-12-10).
    // Mirrors area_comparison.short_metric and DISPLAY_NAMES.
    var DISPLAY = { 'Low to Moderate Income Borrowers': 'LMI Borrowers', 'Low to Moderate Income Census Tracts': 'LMI Census Tracts',
                    'Majority Minority Census Tracts': 'Majority-Minority Census Tracts', 'Total loan amount': 'Total Loan Amount' };
    var shortName = function (m) { var s = String(m).replace(/\s*\([^()]*\)\s*$/, '') || String(m); return DISPLAY[s] || s; };
    table.tBodies[0].innerHTML = rows.map(function (r) {
      var m = r[key] || '';
      return '<tr><th scope="row">' + esc(shortName(m)) + '</th>' + cols.map(function (c) {
        if (c.indexOf('% Change') === 0) {
          return '<td class="num area-change">' + sparkline((opts.trend || {})[m]) + ' <span>' + esc(changeCell(m, r[c])) + '</span></td>';
        }
        return '<td class="num">' + esc(opts.format(m, c, r[c])) + '</td>';
      }).join('') + '</tr>';
    }).join('');
  }

  window.AreaComparison = { wording: wording, renderTable: renderTable, columns: columns, hasMetro: hasMetro, changeCell: changeCell, sparkline: sparkline };
})();
