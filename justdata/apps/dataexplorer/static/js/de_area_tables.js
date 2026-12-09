/**
 * DataExplorer Area Report, Sections 2 and 3 (loan-purpose tabs).
 *
 * Section 2: the area's lending by borrower race and income and by
 * neighborhood income and demographics, years as columns, plus loan costs.
 * Section 3: the top 10 lenders for each loan purpose, sortable.
 *
 * Small-number rule (Jay, 2026-12-02): no share is shown when it rests on
 * fewer than MIN_BASE loans. The cell shows a dash and the table gets a note.
 * Used by de_area_report.js as window.DEAreaTables.
 */
(function (root) {
  'use strict';

  var R = root.AppReport, esc = R.esc;
  var U = root.DEUnits || (typeof require === 'function' ? require('./de_units.js') : null);
  var DASH = '—';
  var MIN_BASE = 30;

  /** "1,935" -> 1935, "85.1%" -> 85.1, "$554,232" -> 554232, "+0.8pp" -> 0.8. Blank or N/A -> null. */
  function num(v) {
    if (v === null || v === undefined) return null;
    if (typeof v === 'number') return isFinite(v) ? v : null;
    var s = String(v).replace(/[$,%\s]/g, '').replace(/pp$/, '');
    if (s === '' || /^n\/?a$/i.test(s)) return null;
    var n = parseFloat(s);
    return isNaN(n) ? null : n;
  }

  function yearsLabel(ys) {
    ys = (ys || []).slice().sort();
    return ys.length ? (ys.length > 1 ? ys[0] + ' to ' + ys[ys.length - 1] : String(ys[0])) : DASH;
  }

  /** Data labels from the server, tidied for the page. */
  // HMDA reports these fields only for loans that were made, so in an applications report they describe originations.
  var COSTS_APPS_NOTE = 'HMDA reports loan costs only for loans that were made, so this table describes originations, not all applications.';
  var COST_LABELS = { 'Property Value': 'Property value', 'Loan Amount': 'Loan amount', 'Downpayment/Equity': 'Down payment or equity',
    'Interest Rate': 'Interest rate', 'Closing Costs': 'Closing costs', 'Origination Fees': 'Origination fees' };

  function label(s) {
    s = String(s || '');
    if (COST_LABELS[s]) return COST_LABELS[s];
    return s
      .replace(/\s*\(%\)/g, '')
      .replace(/\*+$/, '')
      .replace(/Multi-Racial( \(non-Hispanic and two or more races\))?/, 'Multiracial')
      .replace(/Hawaiian\/Pacific Islander/, 'Hawaiian or Pacific Islander')
      // ">50% and ≤80% of AMFI" first, then the one-sided bands
      .replace(/>(\d+)% and ≤(\d+)% of AMFI/g, 'more than $1% to $2% of AMFI')
      .replace(/>(\d+)% of AMFI/g, 'more than $1% of AMFI')
      .replace(/≤(\d+)% of AMFI/g, '$1% of AMFI or less')
      // quartile bands such as "(16.2%-26.7%)" or "(0-16.2%)"
      .replace(/\((\d+(?:\.\d+)?)%?-(\d+(?:\.\d+)?)%\)/g, '($1% to $2%)')
      .trim();
  }

  // Flask's tojson sorts object keys, so Section 3 columns are put back in report order.
  var COLUMN_ORDER = [/^White/, /^Black/, /^Hispanic/, /^Asian/, /^Native/, /^Hawaiian/, /^Multi/,
    /^Majority Minority/, /^Low to Moderate/, /^Low (Income|Minority)/, /^Moderate/, /^Middle/, /^Upper/, /^High/,
    /^Property Value/, /^Loan Amount/, /^Downpayment/, /^Interest Rate/, /^Closing/, /^Origination/];
  function orderRank(k) {
    for (var i = 0; i < COLUMN_ORDER.length; i++) { if (COLUMN_ORDER[i].test(k)) return i; }
    return COLUMN_ORDER.length;
  }

  function changeKey(row) {
    return Object.keys(row || {}).filter(function (k) { return k.indexOf('Change') === 0; })[0];
  }

  /** Year -> total loans from a Section 2 table's "Total Loans" row. */
  function basesFrom(rows, years) {
    var total = (rows || []).filter(function (r) { return r.Metric === 'Total Loans'; })[0] || {};
    var out = {};
    years.forEach(function (y) { out[y] = num(total[String(y)]); });
    return out;
  }

  var S2_TABLES = [
    { key: 'loans_by_race_ethnicity', title: 'Loans by race and ethnicity', pop: 'Population share',
      note: 'Shares are of loans with race and ethnicity data. Population share is the adult population from the latest Census data.' },
    { key: 'loans_by_borrower_income', title: 'Loans by borrower income', pop: 'Population share',
      note: 'Shares are of all loans. Population share is the share of the area’s people in each income band, from HUD data.' },
    { key: 'loans_by_neighborhood_income', title: 'Loans by neighborhood income', pop: 'Population share',
      note: 'Shares are of all loans. Population share is the share of the area’s people living in tracts of each income band (FFIEC tract populations).' },
    { key: 'loans_by_neighborhood_demographics', title: 'Loans by neighborhood demographics', pop: 'Population share',
      note: 'Shares are of all loans. Population share is the share of the area’s people living in each kind of tract.' },
    { key: 'loans_by_loan_costs', title: 'Loan costs', pop: null, costs: true,
      note: 'Averages weighted by loans, counting only loans that report each value. Partially exempt lenders do not report some of these fields.' }
  ];

  function s2Table(def, rows, years, bases, apps, n) {
    var title = U.t(apps, def.title);
    if (!rows || !rows.length) {
      return '<h4 class="app-table-title">Table ' + n + ': ' + esc(title) + '</h4><p class="app-empty">No data for this loan purpose.</p>';
    }
    var latest = years[years.length - 1];
    var ck = changeKey(rows[0]);
    var hidden = 0;
    var head = '<tr><th scope="col">' + (def.costs ? 'Measure' : 'Group') + '</th>' + years.map(function (y) {
      return '<th scope="col" class="num' + (y === latest ? '' : ' de-y-old') + '">' + y + '</th>';
    }).join('') + (def.pop ? '<th scope="col" class="num">' + esc(def.pop) + '</th>' : '') +
      (ck ? '<th scope="col" class="num de-y-old">Change, ' + years[0] + ' to ' + latest + '</th>' : '') + '</tr>';
    var body = rows.map(function (r) {
      var isTotal = r.Metric === 'Total Loans';
      var cells = years.map(function (y) {
        var v = r[String(y)];
        var small = !isTotal && bases[y] !== null && bases[y] !== undefined && bases[y] < MIN_BASE;
        if (small) hidden++;
        var shown = small ? DASH : (v === null || v === undefined || v === '' || v === 'N/A' ? DASH : v);
        return '<td class="num' + (y === latest ? '' : ' de-y-old') + '">' + esc(shown) + '</td>';
      }).join('');
      var pop = def.pop ? '<td class="num">' + esc(isTotal || !r['Population Share (%)'] ? '' : r['Population Share (%)']) + '</td>' : '';
      var chSmall = !isTotal && [years[0], latest].some(function (y) { return bases[y] !== null && bases[y] !== undefined && bases[y] < MIN_BASE; });
      var ch = ck ? '<td class="num de-y-old">' + esc(chSmall ? DASH : (r[ck] && r[ck] !== 'N/A' ? r[ck] : DASH)) + '</td>' : '';
      var name = isTotal ? U.t(apps, 'Total loans') : label(r.Metric);
      return '<tr' + (isTotal ? ' class="de-total"' : '') + '><th scope="row">' + esc(name) + '</th>' + cells + pop + ch + '</tr>';
    }).join('');
    var smallNote = hidden ? U.t(apps, ' A dash marks a year with fewer than ' + MIN_BASE + ' loans for this loan purpose, too few to report shares.') : '';
    return '<h4 class="app-table-title">Table ' + n + ': ' + esc(title) + '</h4>' +
      '<div class="app-table-wrap"><table class="app-table de-area-table"><thead>' + head + '</thead><tbody>' + body + '</tbody></table></div>' +
      '<p class="app-caption"><strong>Source:</strong> HMDA, ' + esc(yearsLabel(years)) + '. ' + esc(U.t(apps, def.note)) + esc(smallNote) + (apps && def.costs ? ' ' + esc(COSTS_APPS_NOTE) : '') + '</p>';
  }

  // ---- Section 3 ------------------------------------------------------------

  var S3_TABLES = [
    { key: 'loans_by_race_ethnicity', title: 'Top lenders by borrower race and ethnicity', base: '_share_base',
      note: 'Shares are of each lender’s loans with race and ethnicity data.' },
    { key: 'loans_by_borrower_income', title: 'Top lenders by borrower income',
      note: 'Shares are of each lender’s loans in the area. Income not reported covers loans filed without borrower income, such as streamline refinances, so the bands add to 100%.' },
    { key: 'loans_by_neighborhood_income', title: 'Top lenders by neighborhood income', note: 'Shares are of each lender’s loans in the area.' },
    { key: 'loans_by_neighborhood_demographics', title: 'Top lenders by neighborhood demographics', note: 'Shares are of each lender’s loans in the area.' }
  ];

  var FIRST_COLS = ['Lender', 'Lender Type', 'Total Loans'];

  function columnsFor(rows) {
    var keys = Object.keys(rows[0]).filter(function (k) { return k.charAt(0) !== '_'; });
    return FIRST_COLS.filter(function (k) { return keys.indexOf(k) !== -1; })
      .concat(keys.filter(function (k) { return FIRST_COLS.indexOf(k) === -1; }).sort(function (a, b) { return orderRank(a) - orderRank(b); }));
  }

  function sortableBlock(apps, id, n, title, rows, cols, fmt, caption) {
    var wrap = document.createElement('div');
    wrap.className = 'de-s3-block';
    wrap.innerHTML = '<h4 class="app-table-title">Table ' + n + ': ' + esc(U.t(apps, title)) + '</h4>' +
      '<div class="app-table-wrap"><table class="app-table de-area-table de-s3" id="' + id + '"><thead></thead><tbody></tbody></table></div>' +
      '<p class="app-caption">' + caption + '</p>';
    return { el: wrap, draw: function () {
      R.sortableTable(wrap.querySelector('table'), rows, cols.map(function (k, i) {
        return { key: k, label: k === 'Total Loans' ? U.t(apps, 'Loans') : k === 'Lender Type' ? 'Type' : label(k), numeric: i >= 2 || k === 'Total Loans',
          format: function (v, row) { return fmt(k, v, row); } };
      }));
    } };
  }

  function s3Tables(container, purposeData, years, apps, purposeLabel) {
    container.innerHTML = '';
    var latest = years[years.length - 1];
    var n = 0;
    var blocks = [];
    S3_TABLES.forEach(function (def) {
      var rows = (purposeData || {})[def.key] || [];
      n++;
      if (!rows.length) {
        var empty = document.createElement('div');
        empty.innerHTML = '<h4 class="app-table-title">Table ' + n + ': ' + esc(U.t(apps, def.title)) + '</h4><p class="app-empty">No lender data for this loan purpose.</p>';
        container.appendChild(empty);
        return;
      }
      var hidden = 0;
      var fmt = function (k, v, row) {
        if (k === 'Lender' || k === 'Lender Type') return v || DASH;
        if (k === 'Total Loans') return v;
        var base = num(def.base ? row[def.base] : row['Total Loans']);
        if (base !== null && base < MIN_BASE) { hidden++; return DASH; }
        var x = num(v);
        return x === null ? DASH : x.toFixed(1) + '%';
      };
      var caption = '<strong>Source:</strong> HMDA, ' + esc(yearsLabel(years)) + '. ' + esc(U.t(apps, 'The 10 lenders with the most loans in ' + latest + ' for ' + purposeLabel + '. Loans and shares add up ' + yearsLabel(years) + '. ' + def.note));
      var b = sortableBlock(apps, 'deS3_' + def.key, n, def.title, rows, columnsFor(rows), fmt, caption);
      container.appendChild(b.el);
      b.draw();
      if (hidden) {
        b.el.querySelector('.app-caption').insertAdjacentHTML('beforeend', esc(U.t(apps, ' A dash marks a lender with fewer than ' + MIN_BASE + ' loans here, too few to report shares.')));
      }
      blocks.push(b);
    });
    // Loan costs: latest year, with a lender-type choice.
    n++;
    var costs = (purposeData || {}).loans_by_loan_costs || {};
    var types = ['All', 'Bank', 'Mortgage Company', 'Credit Union'].filter(function (t) { return costs[t] && costs[t].length; });
    var holder = document.createElement('div');
    holder.className = 'de-s3-costs';
    if (!types.length) {
      holder.innerHTML = '<h4 class="app-table-title">Table ' + n + ': Loan costs by lender</h4><p class="app-empty">No loan cost data for this loan purpose.</p>';
      container.appendChild(holder);
      return;
    }
    var names = { 'All': 'All lenders', 'Bank': 'Banks and bank affiliates', 'Mortgage Company': 'Mortgage companies', 'Credit Union': 'Credit unions' };
    // Caption wording: "the 10 lenders", "the 10 banks and bank affiliates" (not "the 10 all lenders").
    var captionNames = { 'All': 'lenders', 'Bank': 'banks and bank affiliates', 'Mortgage Company': 'mortgage companies', 'Credit Union': 'credit unions' };
    holder.innerHTML = '<div class="de-costs-head"><h4 class="app-table-title">Table ' + n + ': Loan costs by lender, ' + latest + '</h4>' +
      '<label class="de-inline-select">Lender type <select>' + types.map(function (t) { return '<option value="' + esc(t) + '">' + esc(names[t]) + '</option>'; }).join('') + '</select></label></div>' +
      '<div class="de-costs-body"></div>';
    container.appendChild(holder);
    var body = holder.querySelector('.de-costs-body');
    function drawCosts(type) {
      var rows = costs[type];
      var hidden = 0;
      var fmt = function (k, v, row) {
        if (k === 'Lender' || k === 'Total Loans') return v;
        var base = num(row['Total Loans']);
        if (base !== null && base < MIN_BASE) { hidden++; return DASH; }
        return v && v !== 'N/A' ? v : DASH;
      };
      body.innerHTML = '';
      var b = sortableBlock(apps, 'deS3_costs', '', '', rows, columnsFor(rows), fmt,
        '<strong>Source:</strong> HMDA, ' + latest + '. ' + esc(U.t(apps, 'The 10 ' + (captionNames[type] || names[type].toLowerCase()) + ' with the most loans in ' + latest + ' for ' + purposeLabel + '. Averages weighted by loans, counting only loans that report each value.')));
      b.el.querySelector('.app-table-title').remove();
      body.appendChild(b.el);
      b.draw();
      if (hidden) b.el.querySelector('.app-caption').insertAdjacentHTML('beforeend', esc(U.t(apps, ' A dash marks a lender with fewer than ' + MIN_BASE + ' loans in ' + latest + ', too few to report averages.')));
    }
    holder.querySelector('select').addEventListener('change', function (e) { drawCosts(e.target.value); });
    drawCosts(types[0]);
  }

  var PURPOSE_LABELS = { purchase: 'home purchase', refinance: 'refinance', equity: 'home equity' };

  /** Words for a view in captions: "all loan purposes", "purchase and refinance" or one purpose. */
  function purposeText(key, pv) {
    if (key !== 'all') return PURPOSE_LABELS[key];
    if (pv.chosen.length === 3) return 'all loan purposes';
    return pv.chosen.map(function (k) { return PURPOSE_LABELS[k]; }).join(' and ');
  }

  function init(rd, md, apps) {
    var s2 = rd.section2 || {}, s3 = rd.section3 || {};
    var y2 = (s2.years || md.years || []).map(Number).sort();
    var y3 = (s3.years || md.years || []).map(Number).sort();
    // Tabs follow the purposes chosen (see DEUnits.purposeViews). One purpose: no tab bar.
    var pv = U.purposeViews(apps, (md.filters || {}).loanPurpose, Object.keys(s2.by_purpose || s3.by_purpose || { all: 1 }));

    function drawS2(purpose) {
      var p = (s2.by_purpose || {})[purpose] || {};
      var bases = basesFrom(p.loans_by_race_ethnicity, y2);
      document.getElementById('deSection2Tables').innerHTML = S2_TABLES.map(function (def, i) {
        return s2Table(def, p[def.key], y2, bases, apps, i + 1);
      }).join('');
    }
    function drawS3(purpose) {
      s3Tables(document.getElementById('deSection3Tables'), (s3.by_purpose || {})[purpose], y3, apps, purposeText(purpose, pv));
    }
    document.getElementById('deSection2Intro').textContent = pv.single
      ? 'The area’s lending for each year, compared with its population, for ' + pv.single + '.'
      : 'The area’s lending for each year, compared with its population. Choose a loan purpose to see each table for that purpose.';
    document.getElementById('deSection3Intro').textContent = U.t(apps,
      'The lenders with the most loans in the area in ' + (y3[y3.length - 1] || DASH) + ', chosen separately for each loan purpose. Select a column heading to sort.');
    if (pv.single) {
      // One purpose: the section headings name it instead of a tab bar.
      ['deSection2', 'deSection3'].forEach(function (id) {
        var h = document.querySelector('#' + id + ' h3');
        if (h) h.textContent += ', ' + pv.single;
      });
      document.getElementById('deSection3Intro').textContent = U.t(apps,
        'The lenders with the most loans in the area in ' + (y3[y3.length - 1] || DASH) + ' for ' + pv.single + '. Select a column heading to sort.');
    }

    document.querySelectorAll('.de-tabs').forEach(function (list) {
      var target = list.getAttribute('data-target');
      U.drawTabs(list, pv);
      list.addEventListener('click', function (e) {
        var tab = e.target.closest('.de-tab');
        if (!tab) return;
        list.querySelectorAll('.de-tab').forEach(function (t) { t.setAttribute('aria-selected', t === tab ? 'true' : 'false'); });
        var purpose = tab.getAttribute('data-purpose');
        if (target === 's2') drawS2(purpose); else drawS3(purpose);
      });
    });
    drawS2('all');
    drawS3('all');
  }

  root.DEAreaTables = { init: init, s2Table: s2Table, purposeText: purposeText, num: num, label: label, orderRank: orderRank, basesFrom: basesFrom, MIN_BASE: MIN_BASE, yearsLabel: yearsLabel };
})(window);
