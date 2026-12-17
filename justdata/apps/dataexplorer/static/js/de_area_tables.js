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
  var C = root.DECounts || (typeof require === 'function' ? require('./de_counts.js') : null);
  var DASH = '—';
  // Shown when a report holds no count of the loans left out (an older stored report).
  var RACE_RULE = 'Shares are of loans with race and ethnicity data. Loans with none are excluded.';
  var MIN_BASE = 30;
  // Loan cost averages resting on fewer loans than this in either end year get a caution (Jay, 2026-12-08).
  var CAUTION_BASE = 50;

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

  /** Year -> loans that reported income, from the server's income_base. */
  function incomeBases(src, years) {
    var out = {};
    years.forEach(function (y) { out[y] = num(src[String(y)]); });
    return out;
  }

  var S2_TABLES = [
    { key: 'loans_by_race_ethnicity', title: 'Loans by race and ethnicity', pop: 'Population share',
      note: 'Population share is the share of all persons in the latest Census data.', race: true },
    { key: 'loans_by_borrower_income', title: 'Loans by borrower income', pop: 'Population share', income: true, bands: 'Borrower income bands',
      note: 'Shares are of loans that reported an income above zero. Loans with income left blank or reported as zero or less are left out of these shares and stay in Total Loans. Population share is the share of people in each income band. Each person is counted in the band of the household they live in, from HUD Low-Mod Summary Data (ACS 2016 to 2020). HUD sets its own income limits by household size, so these shares are not measured against the FFIEC area median used for the lending shares. Compare them with care in high-income areas.' },
    { key: 'loans_by_neighborhood_income', title: 'Loans by neighborhood income', pop: 'Population share', bands: 'Neighborhood income bands',
      note: 'Shares are of all loans. Population share is the share of the area’s people living in tracts of each income band (FFIEC tract populations).' },
    { key: 'loans_by_neighborhood_demographics', title: 'Loans by neighborhood demographics', pop: 'Population share',
      note: 'Shares are of all loans. Population share is the share of the area’s people living in each kind of tract.' },
    { key: 'loans_by_loan_costs', title: 'Loan costs', pop: null, costs: true,
      note: 'Averages weighted by loans, counting only loans that report each value. Averages count every loan that reports the value, including values of zero. Lenders that are exempt from reporting a cost leave it blank, and blank values are not counted.' }
  ];

  /** True when a change from years[0] to the latest year rests on fewer than CAUTION_BASE loans at either end. */
  function cautionChange(bases, years) {
    return [years[0], years[years.length - 1]].some(function (y) {
      var b = bases[y];
      return b !== null && b !== undefined && b < CAUTION_BASE;
    });
  }

  function countLine(apps, n) {
    return (n === null || n === undefined) ? '' : '<br><span class="de-muted de-n">' + esc(Number(n).toLocaleString('en-US') + ' ' + (apps ? (n === 1 ? 'application' : 'applications') : (n === 1 ? 'loan' : 'loans'))) + '</span>';
  }

  /**
   * national (loan costs only): {year, loans, values: {Metric: '$X'}} for the whole nation with the
   * report's filters, from section2.national_costs. Shown as a muted reference column.
   */
  function s2Table(def, rows, years, bases, apps, n, national, raceText, incomeNote, counts) {
    var title = U.t(apps, def.title);
    if (!rows || !rows.length) {
      return '<h4 class="app-table-title">Table ' + n + ': ' + esc(title) + '</h4><p class="app-empty">No data for this loan purpose.</p>';
    }
    var latest = years[years.length - 1];
    var ck = changeKey(rows[0]);
    var hidden = 0;
    // Loan costs: each year's average says how many loans it rests on, and a change resting on
    // fewer than CAUTION_BASE loans at either end is muted and marked.
    var caution = def.costs && ck && cautionChange(bases, years);
    var nat = def.costs && national && national.values ? national : null;
    var head = '<tr><th scope="col">' + (def.costs ? 'Measure' : 'Group') + '</th>' + years.map(function (y) {
      return '<th scope="col" class="num' + (y === latest ? '' : ' de-y-old') + '">' + y + (def.costs ? countLine(apps, bases[y]) : '') + '</th>';
    }).join('') + (def.pop ? '<th scope="col" class="num">' + esc(def.pop) + '</th>' : '') +
      (ck ? '<th scope="col" class="num de-y-old">Change, ' + years[0] + ' to ' + latest + '</th>' : '') +
      (nat ? '<th scope="col" class="num de-nat">Nationally, ' + esc(String(nat.year)) + countLine(apps, nat.loans) + '</th>' : '') + '</tr>';
    var countRows = {};
    (counts || []).forEach(function (c) { countRows[c.Metric] = c; });
    // The income bands' definitions, "(more than 50% to 80% of AMFI)", leave the row names and go in the source
    // sentence below the table (Jay, 2026-12-13).
    var bandDefs = [];
    var body = rows.map(function (r) {
      var isTotal = r.Metric === 'Total Loans';
      var cells = years.map(function (y) {
        var v = r[String(y)];
        var small = !isTotal && bases[y] !== null && bases[y] !== undefined && bases[y] < MIN_BASE;
        if (small) hidden++;
        var shown = small ? DASH : (v === null || v === undefined || v === '' || v === 'N/A' ? DASH : v);
        // A year column of shares turns into the loan counts on hover; totals, dashes and costs do not.
        var pk = isTotal || shown === DASH || def.costs ? null : C.peekText(apps, (countRows[r.Metric] || {})[String(y)]);
        return '<td class="num' + (y === latest ? '' : ' de-y-old') + '"' + (pk ? ' data-peek="' + esc(pk) + '"' : '') + '>' + esc(shown) + '</td>';
      }).join('');
      var pop = def.pop ? '<td class="num">' + esc(isTotal || !r['Population Share (%)'] ? '' : r['Population Share (%)']) + '</td>' : '';
      var chSmall = !isTotal && [years[0], latest].some(function (y) { return bases[y] !== null && bases[y] !== undefined && bases[y] < MIN_BASE; });
      var chv = chSmall ? DASH : (r[ck] && r[ck] !== 'N/A' ? r[ck] : DASH);
      var ch = !ck ? '' : (caution && chv !== DASH)
        ? '<td class="num de-y-old de-caution"><span class="de-muted">' + esc(chv) + '</span><span class="de-nt" title="' + esc(U.t(apps, 'Fewer than ' + CAUTION_BASE + ' loans in at least one year')) + '">&dagger;</span></td>'
        : '<td class="num de-y-old">' + esc(chv) + '</td>';
      if (nat) ch += '<td class="num de-nat de-muted">' + esc(nat.values[r.Metric] || DASH) + '</td>';
      var name = isTotal ? U.t(apps, 'Total loans') : label(r.Metric);
      if (def.bands && !isTotal) {
        var paren = name.match(/\(([^)]+)\)/);
        if (paren) { bandDefs.push(name.replace(/\s*\([^)]*\)/g, '').trim() + ', ' + paren[1]); name = name.replace(/\s*\([^)]*\)/g, '').trim(); }
      }
      return '<tr' + (isTotal ? ' class="de-total"' : '') + '><th scope="row">' + esc(name) + '</th>' + cells + pop + ch + '</tr>';
    }).join('');
    var smallNote = hidden ? U.t(apps, ' A dash marks a year with fewer than ' + MIN_BASE + ' loans for this loan purpose, too few to report shares.') : '';
    return '<h4 class="app-table-title">Table ' + n + ': ' + esc(title) + '</h4>' +
      '<div class="app-table-wrap"><table class="app-table de-area-table"><thead>' + head + '</thead><tbody>' + body + '</tbody></table></div>' +
      '<p class="app-caption">' + (def.race ? esc(U.t(apps, raceText || RACE_RULE)) + ' ' : '') + '<strong>Source:</strong> HMDA, ' + esc(yearsLabel(years)) + '. ' + esc(U.t(apps, def.note)) + (bandDefs.length ? ' ' + esc(def.bands + ': ' + bandDefs.join('; ') + '.') : '') + esc(smallNote) + (def.income && incomeNote ? ' ' + esc(U.t(apps, incomeNote)) : '') +
      (def.costs ? esc(costNotes(apps, caution, nat)) : '') + (apps && def.costs ? ' ' + esc(COSTS_APPS_NOTE) : '') + '</p>';
  }

  /** Caption sentences for the loan costs table: the small-sample caution and the national reference. */
  function costNotes(apps, caution, nat) {
    var out = '';
    if (caution) out += ' † Based on fewer than ' + CAUTION_BASE + ' loans in at least one year. A few large loans can move these averages a lot, so treat the change with caution.';
    if (nat) out += ' The Nationally column is the same average for loans nationwide in ' + nat.year + ' with this report’s filters, for the same loan purpose as the table, as a reference for what is typical.';
    return U.t(apps, out);
  }

  // ---- Section 3 ------------------------------------------------------------

  var S3_TABLES = [
    { key: 'loans_by_race_ethnicity', title: 'Top lenders by borrower race and ethnicity', base: '_share_base',
      note: 'Shares are of each lender’s loans with race and ethnicity data.' },
    { key: 'loans_by_borrower_income', title: 'Top lenders by borrower income', income: true, incomeBase: '_income_base', bands: 'Borrower income bands',
      note: 'Shares are of each lender’s loans that reported an income above zero. Income not reported is the share of all the lender’s loans left out of those shares: income blank, zero or less, or not placed in an income group.' },
    { key: 'loans_by_neighborhood_income', title: 'Top lenders by neighborhood income', bands: 'Neighborhood income bands', note: 'Shares are of each lender’s loans in the area.' },
    { key: 'loans_by_neighborhood_demographics', title: 'Top lenders by neighborhood demographics', note: 'Shares are of each lender’s loans in the area.' }
  ];

  var FIRST_COLS = ['Lender', 'Lender Type', 'Total Loans'];

  function columnsFor(rows) {
    var keys = Object.keys(rows[0]).filter(function (k) { return k.charAt(0) !== '_'; });
    return FIRST_COLS.filter(function (k) { return keys.indexOf(k) !== -1; })
      .concat(keys.filter(function (k) { return FIRST_COLS.indexOf(k) === -1; }).sort(function (a, b) { return orderRank(a) - orderRank(b); }));
  }

  // The Show menu on the Section 3 lender tables: top 10 by default, then 25, 50 and all (up to the cap the report carries).
  var S3_SIZES = [10, 25, 50];

  function byRank(a, b) {
    var x = a._rank, y = b._rank;
    return (x === undefined || y === undefined) ? 0 : x - y;
  }

  /** "Top 250 of 412 lenders" when the report carries fewer rows than the area has, else "All lenders (37)". */
  function allLabel(rowsLen, lenderTotal, noun) {
    return function (total) {
      return lenderTotal && lenderTotal > total ? 'Top ' + total + ' of ' + lenderTotal.toLocaleString('en-US') + ' ' + noun : 'All ' + noun + ' (' + total + ')';
    };
  }

  /** "Low Income Borrowers (50% of AMFI or less)" -> "Low Income Borrowers". */
  function stripParen(s) { return String(s).replace(/\s*\([^)]*\)/g, '').trim(); }

  /** Key of the per-size notes the report holds: "all" when every row is in view, else the size. */
  function sizeKey(shown, total) { return shown >= total ? 'all' : String(shown); }

  /**
   * One sortable lender table with its Show menu. view: {rowsLen, lenderTotal, noun, onShown(shown, total, caption)}.
   * The caption is built by onShown each time the view changes.
   */
  function sortableBlock(apps, id, n, title, rows, cols, fmt, caption, view) {
    view = view || {};
    var wrap = document.createElement('div');
    wrap.className = 'de-s3-block';
    wrap.innerHTML = '<h4 class="app-table-title">Table ' + n + ': ' + esc(U.t(apps, title)) + '</h4>' +
      '<div class="de-s3-tools"><button type="button" class="btn btn-ghost btn-sm" aria-expanded="false" hidden>Show all lenders</button></div>' +
      '<div class="app-table-wrap"><table class="app-table de-area-table de-s3" id="' + id + '"><thead></thead><tbody></tbody></table></div>' +
      '<p class="app-caption">' + caption + '</p>';
    return { el: wrap, draw: function () {
      R.sortableTable(wrap.querySelector('table'), rows, cols.map(function (k, i) {
        return { key: k, label: k === 'Total Loans' ? U.t(apps, 'Loans') : k === 'Lender Type' ? 'Type' : view.bands ? stripParen(label(k)) : label(k), numeric: i >= 2 || k === 'Total Loans',
          format: function (v, row) { return fmt(k, v, row); },
          // A column of shares shows each lender's loan count on hover (app_peek.js; Jay, 2026-12-13): the
          // count sits in a hidden _n: field. No count for the lender, or a dashed share, shows nothing.
          peek: function (row) { return fmt(k, row[k], row) === DASH ? '' : C.peekText(apps, row['_n:' + k]) || ''; } };
      }), { topN: 10, sizes: S3_SIZES, expandButton: wrap.querySelector('.de-s3-tools button'), defaultSort: byRank,
        labels: { noun: view.noun || 'lenders' }, allLabel: allLabel(rows.length, view.lenderTotal, view.noun || 'lenders'),
        onView: function (shown, total) { if (view.onShown) view.onShown(shown, total, wrap.querySelector('.app-caption')); } });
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
        var own = def.income && k.indexOf('Income Not Reported') !== 0 ? def.incomeBase : def.base;
        var base = num(own && row[own] !== undefined ? row[own] : row['Total Loans']);
        if (base !== null && base < MIN_BASE) { hidden++; return DASH; }
        var x = num(v);
        return x === null ? DASH : x.toFixed(1) + '%';
      };
      var by = (purposeData || {});
      // The income bands' definitions leave the column headings and go in the source line (Jay, 2026-12-13).
      var bandDefs = def.bands ? columnsFor(rows).map(function (k) {
        var m = label(k).match(/\(([^)]+)\)/);
        return m ? stripParen(label(k)) + ', ' + m[1] : null;
      }).filter(Boolean) : [];
      var capHtml = function (shown, total) {
        var key = sizeKey(shown, total);
        var note = def.note;
        if (def.base) {
          var rd = (by.race_disclosure_by_size || {})[key] || by.race_disclosure;
          if (rd && rd.text) note = rd.text;
        }
        if (def.income) {
          var inc = ((by.income_exclusion_note_by_size || {})[key]);
          if (inc === undefined) inc = by.income_exclusion_note;
          if (inc) note += ' ' + inc;
        }
        var scope = 'The ' + shown + ' lenders with the most loans in ' + latest + ' for ' + purposeLabel + '.' +
          (by.lender_total && by.lender_total > total && shown >= total ? ' The report carries the ' + total + ' largest of ' + by.lender_total.toLocaleString('en-US') + ' lenders.' : '') +
          ' Loans and shares add up ' + yearsLabel(years) + '. ' + note + (bandDefs.length ? ' ' + def.bands + ': ' + bandDefs.join('; ') + '.' : '') + (hidden ? ' A dash marks a lender with fewer than ' + MIN_BASE + ' loans here, too few to report shares.' : '');
        return '<strong>Source:</strong> HMDA, ' + esc(yearsLabel(years)) + '. ' + esc(U.t(apps, scope));
      };
      var onShown = function (shown, total, cap) { cap.innerHTML = capHtml(shown, total); hidden = 0; };
      var b = sortableBlock(apps, 'deS3_' + def.key, n, def.title, rows, columnsFor(rows), fmt, capHtml(Math.min(10, rows.length), rows.length), { lenderTotal: by.lender_total, onShown: onShown, bands: bandDefs.length > 0 });
      container.appendChild(b.el);
      b.draw();
      blocks.push(b);
    });
    // Loan costs: latest year, with a lender-type choice.
    n++;
    var costs = (purposeData || {}).loans_by_loan_costs || {};
    var costTotals = (purposeData || {}).costs_lender_total;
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
      var capHtml = function (shown) {
        var scope = 'The ' + shown + ' ' + (captionNames[type] || names[type].toLowerCase()) + ' with the most loans in ' + latest + ' for ' + purposeLabel + '. Averages weighted by loans, counting only loans that report each value.' +
          (hidden ? ' A dash marks a lender with fewer than ' + MIN_BASE + ' loans in ' + latest + ', too few to report averages.' : '');
        return '<strong>Source:</strong> HMDA, ' + latest + '. ' + esc(U.t(apps, scope));
      };
      var onShown = function (shown, total, cap) { cap.innerHTML = capHtml(shown); hidden = 0; };
      var b = sortableBlock(apps, 'deS3_costs', '', '', rows, columnsFor(rows), fmt, capHtml(Math.min(10, rows.length)), { lenderTotal: (costTotals || {})[type], noun: captionNames[type], onShown: onShown });
      b.el.querySelector('.app-table-title').remove();
      body.appendChild(b.el);
      b.draw();
    }
    holder.querySelector('select').addEventListener('change', function (e) { drawCosts(e.target.value); });
    drawCosts(types[0]);
  }

  var PURPOSE_LABELS = { purchase: 'home purchase', refinance: 'refinance', equity: 'home equity' };

  /** Words for a view in captions: the purpose's name, such as "home purchase". A stored "all" view stands for the one chosen purpose. */
  function purposeText(key, pv) {
    var v = (pv.views || []).filter(function (x) { return x.key === key; })[0];
    return v ? v.word : PURPOSE_LABELS[key] || key;
  }

  /** The national loan cost reference for one purpose view, or null (older reports have none). */
  function nationalFor(nc, purpose) {
    var v = nc && nc.by_purpose && nc.by_purpose[purpose];
    return v && v.values ? { year: nc.year, loans: v.loans, values: v.values } : null;
  }

  /** onPurpose(key, pv) is called with the Section 2 view when it is first drawn and each time it changes (the page summary follows it). */
  function init(rd, md, apps, onPurpose) {
    var s2 = rd.section2 || {}, s3 = rd.section3 || {};
    var y2 = (s2.years || md.years || []).map(Number).sort();
    var y3 = (s3.years || md.years || []).map(Number).sort();
    // Tabs follow the purposes chosen (see DEUnits.purposeViews). One purpose: no tab bar.
    var pv = U.purposeViews(apps, (md.filters || {}).loanPurpose, Object.keys(s2.by_purpose || s3.by_purpose || {}));

    function drawS2(purpose) {
      if (onPurpose) onPurpose(purpose, pv);
      var p = (s2.by_purpose || {})[purpose] || {};
      var bases = basesFrom(p.loans_by_race_ethnicity, y2);
      document.getElementById('deSection2Tables').innerHTML = S2_TABLES.map(function (def, i) {
        // Borrower income shares rest on loans that reported income, so the 30-loan rule counts those.
        var b = def.income && p.income_base && Object.keys(p.income_base).length ? incomeBases(p.income_base, y2) : bases;
        return s2Table(def, p[def.key], y2, b, apps, i + 1, nationalFor(s2.national_costs, purpose), (p.race_disclosure || {}).text, p.income_exclusion_note, (p.loan_counts || {})[def.key]);
      }).join('');
    }
    function drawS3(purpose) {
      s3Tables(document.getElementById('deSection3Tables'), (s3.by_purpose || {})[purpose], y3, apps, purposeText(purpose, pv));
    }
    document.getElementById('deSection2Intro').textContent = pv.single
      ? 'The area’s lending for each year, compared with its population, for ' + pv.single + '.'
      : 'The area’s lending for each year, compared with its population. Choose a loan purpose to see each table for that purpose.';
    document.getElementById('deSection3Intro').textContent = U.t(apps,
      'The lenders with the most loans in the area in ' + (y3[y3.length - 1] || DASH) + ', chosen separately for each loan purpose. Select a column heading to sort, or use Show to see more lenders.');
    if (pv.single) {
      // One purpose: the section headings name it instead of a tab bar.
      ['deSection2', 'deSection3'].forEach(function (id) {
        var h = document.querySelector('#' + id + ' h3');
        if (h) h.textContent += ', ' + pv.single;
      });
      document.getElementById('deSection3Intro').textContent = U.t(apps,
        'The lenders with the most loans in the area in ' + (y3[y3.length - 1] || DASH) + ' for ' + pv.single + '. Select a column heading to sort, or use Show to see more lenders.');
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
    drawS2(pv.first);
    drawS3(pv.first);
  }

  root.DEAreaTables = { init: init, s2Table: s2Table, purposeText: purposeText, num: num, label: label, orderRank: orderRank, basesFrom: basesFrom, MIN_BASE: MIN_BASE, CAUTION_BASE: CAUTION_BASE, cautionChange: cautionChange, nationalFor: nationalFor, yearsLabel: yearsLabel };
})(window);
