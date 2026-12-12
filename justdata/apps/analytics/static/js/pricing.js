/* Analytics > Pricing tab. Renders the /analytics/api/pricing payload into
   tables. Pure render functions return HTML strings so they can be tested in
   node; the browser wiring at the bottom only runs when there is a document. */
(function (root) {
  'use strict';

  var DASH = '–';
  var APP_ORDER = ['lendsight', 'bizsight', 'branchsight', 'dataexplorer', 'mergermeter', 'branchmapper'];
  var DEFAULT_LABELS = {
    lendsight: 'LendSight', bizsight: 'BizSight', branchsight: 'BranchSight',
    dataexplorer: 'DataExplorer', mergermeter: 'MergerMeter', branchmapper: 'BranchMapper',
    combined: 'Combined'
  };
  var MONTHS = ['Jan.', 'Feb.', 'March', 'April', 'May', 'June', 'July', 'Aug.', 'Sept.', 'Oct.', 'Nov.', 'Dec.'];
  var PREVIEW_ROWS = 10;

  function esc(v) {
    return String(v === null || v === undefined ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function num(v) {
    var n = Number(v);
    return isFinite(n) ? n : 0;
  }
  function has(v) { return v !== null && v !== undefined && v !== '' && isFinite(Number(v)); }

  /* Dollars: $0 for nothing, four decimals under 10 cents, cents above. */
  function fmtUsd(v) {
    if (!has(v)) return DASH;
    var n = Number(v), a = Math.abs(n), sign = n < 0 ? '-' : '';
    if (a < 0.00005) return '$0';
    if (a < 0.10) return sign + '$' + a.toFixed(4);
    return sign + '$' + a.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function fmtPrice(v) {
    if (!has(v)) return DASH;
    return '$' + Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 });
  }
  function fmtInt(v) {
    if (!has(v)) return DASH;
    return Math.round(Number(v)).toLocaleString('en-US');
  }
  function fmtAvg(v) {
    if (!has(v)) return DASH;
    var n = Number(v);
    return n.toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: n >= 100 ? 0 : 1 });
  }
  function fmtTib(v) {
    if (!has(v)) return DASH;
    var n = Number(v);
    if (n === 0) return '0';
    return n < 1 ? n.toFixed(4) : n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function fmtSeconds(v) {
    if (!has(v)) return DASH;
    var s = Math.round(Number(v));
    if (s < 60) return s + ' s';
    return Math.floor(s / 60) + ' min ' + (s % 60) + ' s';
  }
  function fmtPct(share) {
    if (!has(share)) return DASH;
    var n = Number(share);
    return (n <= 1 ? n * 100 : n).toFixed(1) + '%';
  }

  /* Eastern time, AP style: "Dec. 11, 9:05 am" or "Dec. 11, 9 am". */
  function etParts(iso) {
    var d = new Date(iso);
    if (isNaN(d.getTime())) return null;
    var parts = {};
    new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/New_York', year: 'numeric', month: 'numeric', day: 'numeric',
      hour: 'numeric', minute: 'numeric', hour12: false
    }).formatToParts(d).forEach(function (p) { parts[p.type] = p.value; });
    var h = parseInt(parts.hour, 10) % 24, m = parseInt(parts.minute, 10);
    var h12 = h % 12 === 0 ? 12 : h % 12;
    return {
      year: parts.year, month: MONTHS[parseInt(parts.month, 10) - 1], day: parseInt(parts.day, 10),
      clock: h12 + (m ? ':' + (m < 10 ? '0' : '') + m : '') + ' ' + (h < 12 ? 'am' : 'pm')
    };
  }
  function fmtWhen(iso) {
    var p = etParts(iso);
    return p ? p.month + ' ' + p.day + ', ' + p.clock : DASH;
  }
  function fmtGenerated(iso) {
    var p = etParts(iso);
    return p ? p.month + ' ' + p.day + ', ' + p.year + ', ' + p.clock + ' ET' : '';
  }

  function labelOf(data, key) {
    var l = (data && data.labels) || {};
    return l[key] || DEFAULT_LABELS[key] || key;
  }
  function appKeys(data) {
    var keys = (data && data.apps && data.apps.length) ? data.apps.slice() : APP_ORDER.slice();
    var ordered = APP_ORDER.filter(function (k) { return keys.indexOf(k) >= 0; });
    keys.forEach(function (k) { if (ordered.indexOf(k) < 0 && k !== 'combined') ordered.push(k); });
    return ordered;
  }

  /* ---------- table helpers ---------- */
  function th(label, cls, extra) {
    return '<th scope="col"' + (cls ? ' class="' + cls + '"' : '') + (extra || '') + '>' + esc(label) + '</th>';
  }
  function td(html, cls) {
    return '<td' + (cls ? ' class="' + cls + '"' : '') + '>' + html + '</td>';
  }
  function wrap(label, tableHtml, id) {
    return '<div class="pricing-table-wrap" role="region" tabindex="0" aria-label="' + esc(label) + '"' +
      (id ? ' id="' + id + '"' : '') + '>' + tableHtml + '</div>';
  }
  function empty(msg) { return '<p class="pricing-empty">' + esc(msg) + '</p>'; }

  /* ---------- 2. average and total tables ---------- */
  function windowsOf(data) {
    return (data && data.windows && data.windows.length) ? data.windows : [30, 60, 90];
  }
  function cell(summaryRow, w) {
    return (summaryRow && (summaryRow[String(w)] || summaryRow[w])) || null;
  }

  function renderSummaryTable(data, kind) {
    var wins = windowsOf(data);
    var summary = (data && data.summary) || {};
    var avg = kind === 'average';
    var caption = avg ? 'Average cost per original run' : 'Total cost';
    var head1 = '<tr>' + th('App', 'pricing-corner', ' rowspan="2"');
    var head2 = '<tr>';
    wins.forEach(function (w) {
      head1 += '<th scope="colgroup" colspan="4" class="pricing-group">Last ' + esc(w) + ' days</th>';
      head2 += th('Runs', 'num') + th('BigQuery', 'num') + th('AI', 'num') + th('Total', 'num');
    });
    head1 += '</tr>'; head2 += '</tr>';
    var keys = appKeys(data).concat(['combined']);
    var body = '';
    keys.forEach(function (k) {
      var row = summary[k] || {};
      var isTotal = k === 'combined';
      var line = '<tr' + (isTotal ? ' class="pricing-total"' : '') + '><th scope="row">' + esc(labelOf(data, k)) + '</th>';
      wins.forEach(function (w) {
        var c = cell(row, w);
        var runs = c ? num(c.runs) : 0;
        if (!c || runs === 0) {
          line += td(fmtInt(0), 'num') + td(DASH, 'num') + td(DASH, 'num') + td(DASH, 'num');
        } else {
          line += td(fmtInt(runs), 'num') +
            td(fmtUsd(avg ? c.avg_bq_usd : c.bq_usd), 'num') +
            td(fmtUsd(avg ? c.avg_ai_usd : c.ai_usd), 'num') +
            td(fmtUsd(avg ? c.avg_total_usd : c.total_usd), 'num');
        }
      });
      body += line + '</tr>';
    });
    var t = '<table class="pricing-table"><caption class="pricing-sr">' + esc(caption) +
      (avg ? ', dollars per run' : ', dollars summed') + '</caption><thead>' + head1 + head2 +
      '</thead><tbody>' + body + '</tbody></table>';
    return wrap(caption, t);
  }

  function estimatedCounts(data) {
    var wins = windowsOf(data);
    var w = wins[wins.length - 1];
    var c = cell(((data && data.summary) || {}).combined, w);
    return c ? { est: num(c.estimated_runs), runs: num(c.runs), days: w } : { est: 0, runs: 0, days: w };
  }
  function renderRunsNote(data) {
    var e = estimatedCounts(data);
    var s = 'Original runs only. Reports served from storage are not counted.';
    if (e.runs > 0) {
      s += e.est > 0
        ? ' ' + e.est + ' of ' + e.runs + ' runs use older flat estimates.'
        : ' All ' + e.runs + ' runs have measured costs.';
    }
    return esc(s);
  }

  /* ---------- 3. what one report costs ---------- */
  function sumModels(models, f) {
    return (models || []).reduce(function (a, m) { return a + num(m[f]); }, 0);
  }
  function maxRun(data, key) {
    var best = null;
    var lists = [data.top_runs || [], data.runs || []];
    lists.forEach(function (list) {
      list.forEach(function (r) {
        if ((key === 'combined' || r.app === key) && has(r.total_usd)) {
          if (best === null || num(r.total_usd) > best) best = num(r.total_usd);
        }
      });
    });
    return best;
  }
  function perReportRow(data, key) {
    var detail = data.detail || {};
    var keys = key === 'combined' ? appKeys(data) : [key];
    var runs = 0, queries = 0, tib = 0, bq = 0, calls = 0, inTok = 0, outTok = 0, ai = 0;
    keys.forEach(function (k) {
      var d = detail[k];
      if (!d) return;
      var b = d.bq || {};
      var n = num(b.avg_queries_per_run) > 0 ? num(b.queries) / num(b.avg_queries_per_run) : 0;
      if (!(n > 0) && num(b.avg_tib_per_run) > 0) n = num(b.tib_billed) / num(b.avg_tib_per_run);
      if (!(n > 0)) {
        var wins = windowsOf(data);
        var c = cell((data.summary || {})[k], wins[wins.length - 1]);
        n = c ? num(c.runs) : 0;
      }
      n = Math.round(n);
      runs += n; queries += num(b.queries); tib += num(b.tib_billed); bq += num(b.usd);
      calls += sumModels(d.models, 'calls'); inTok += sumModels(d.models, 'input_tokens');
      outTok += sumModels(d.models, 'output_tokens'); ai += sumModels(d.models, 'cost_usd');
    });
    if (!(runs > 0)) return null;
    return {
      queries: queries / runs, tib: tib / runs, bq: bq / runs, calls: calls / runs,
      inTok: inTok / runs, outTok: outTok / runs, ai: ai / runs, total: (bq + ai) / runs,
      max: maxRun(data, key)
    };
  }
  function renderPerReport(data) {
    var heads = ['App', 'BigQuery queries', 'TiB billed', 'BigQuery $', 'AI calls', 'Input tokens', 'Output tokens', 'AI $', 'Total $', 'Most expensive run $'];
    var thead = '<tr>' + heads.map(function (h, i) { return th(h, i ? 'num' : ''); }).join('') + '</tr>';
    var body = '';
    var any = false;
    appKeys(data).concat(['combined']).forEach(function (k) {
      var r = perReportRow(data, k);
      var isTotal = k === 'combined';
      var line = '<tr' + (isTotal ? ' class="pricing-total"' : '') + '><th scope="row">' + esc(labelOf(data, k)) + '</th>';
      if (!r) {
        line += new Array(10).join(td(DASH, 'num'));
      } else {
        any = true;
        line += td(fmtAvg(r.queries), 'num') + td(fmtTib(r.tib), 'num') + td(fmtUsd(r.bq), 'num') +
          td(fmtAvg(r.calls), 'num') + td(fmtInt(r.inTok), 'num') + td(fmtInt(r.outTok), 'num') +
          td(fmtUsd(r.ai), 'num') + td(fmtUsd(r.total), 'num') + td(fmtUsd(r.max), 'num');
      }
      body += line + '</tr>';
    });
    if (!any) return empty('No original runs yet.');
    return wrap('What one report costs', '<table class="pricing-table"><caption class="pricing-sr">What one report costs, averages per original run</caption><thead>' +
      thead + '</thead><tbody>' + body + '</tbody></table>');
  }

  /* ---------- 4. AI by model and by narrative section ---------- */
  function detailFor(data, key) {
    var detail = data.detail || {};
    if (detail[key]) return detail[key];
    if (key !== 'combined') return null;
    var models = {}, types = {};
    appKeys(data).forEach(function (k) {
      var d = detail[k];
      if (!d) return;
      (d.models || []).forEach(function (m) {
        var x = models[m.model] || (models[m.model] = {
          model: m.model, calls: 0, input_tokens: 0, output_tokens: 0, cost_usd: 0,
          price_input_per_m: m.price_input_per_m, price_output_per_m: m.price_output_per_m
        });
        x.calls += num(m.calls); x.input_tokens += num(m.input_tokens);
        x.output_tokens += num(m.output_tokens); x.cost_usd += num(m.cost_usd);
      });
      (d.report_types || []).forEach(function (t) {
        var x = types[t.report_type] || (types[t.report_type] = { report_type: t.report_type, calls: 0, cost_usd: 0, avg_per_run_usd: null });
        x.calls += num(t.calls); x.cost_usd += num(t.cost_usd);
      });
    });
    return {
      models: Object.keys(models).map(function (k) { return models[k]; }),
      report_types: Object.keys(types).map(function (k) { return types[k]; })
    };
  }
  function renderModels(data, key) {
    var d = detailFor(data, key);
    var models = d && d.models ? d.models.slice() : [];
    if (!models.length) return empty('No AI calls logged for ' + labelOf(data, key) + '.');
    models.sort(function (a, b) { return num(b.cost_usd) - num(a.cost_usd); });
    var thead = '<tr>' + th('Model') + th('Calls', 'num') + th('Input tokens', 'num') + th('Output tokens', 'num') +
      th('AI $', 'num') + th('Input $ per 1M tokens', 'num') + th('Output $ per 1M tokens', 'num') + '</tr>';
    var body = models.map(function (m) {
      return '<tr><th scope="row">' + esc(m.model) + '</th>' + td(fmtInt(m.calls), 'num') + td(fmtInt(m.input_tokens), 'num') +
        td(fmtInt(m.output_tokens), 'num') + td(fmtUsd(m.cost_usd), 'num') +
        td(fmtPrice(m.price_input_per_m), 'num') + td(fmtPrice(m.price_output_per_m), 'num') + '</tr>';
    }).join('');
    return wrap('AI cost by model', '<table class="pricing-table"><caption class="pricing-sr">AI cost by model</caption><thead>' + thead + '</thead><tbody>' + body + '</tbody></table>');
  }
  function renderReportTypes(data, key) {
    var d = detailFor(data, key);
    var rows = d && d.report_types ? d.report_types.slice() : [];
    if (!rows.length) return empty('No narrative sections logged for ' + labelOf(data, key) + '.');
    rows.sort(function (a, b) { return num(b.cost_usd) - num(a.cost_usd); });
    var thead = '<tr>' + th('Narrative section') + th('Calls', 'num') + th('AI $', 'num') + th('Average $ per run', 'num') + '</tr>';
    var body = rows.map(function (t) {
      return '<tr><th scope="row">' + esc(t.report_type) + '</th>' + td(fmtInt(t.calls), 'num') +
        td(fmtUsd(t.cost_usd), 'num') + td(fmtUsd(t.avg_per_run_usd), 'num') + '</tr>';
    }).join('');
    return wrap('AI cost by narrative section', '<table class="pricing-table"><caption class="pricing-sr">AI cost by narrative section</caption><thead>' + thead + '</thead><tbody>' + body + '</tbody></table>');
  }

  /* ---------- 5. runs ---------- */
  function runRowHtml(data, r, extra) {
    return '<tr' + (extra ? ' class="' + extra + '"' : '') + '>' +
      td(esc(fmtWhen(r.timestamp)), 'pricing-nowrap') +
      td(esc(labelOf(data, r.app))) + td(esc(r.env || DASH)) + td(esc(r.area || DASH)) + td(esc(r.years || DASH)) +
      td(esc(r.user_group || DASH)) + td(fmtInt(r.queries), 'num') + td(fmtTib(r.tib_billed), 'num') +
      td(fmtUsd(r.bq_usd), 'num') + td(fmtInt(r.ai_calls), 'num') + td(fmtInt(r.input_tokens), 'num') +
      td(fmtInt(r.output_tokens), 'num') + td(fmtUsd(r.ai_usd), 'num') +
      td('<strong>' + fmtUsd(r.total_usd) + '</strong>', 'num') + td(esc(fmtSeconds(r.seconds)), 'num') + '</tr>';
  }
  var RUN_HEADS = [['When (ET)', ''], ['App', ''], ['Env', ''], ['Area', ''], ['Years', ''], ['Who', ''],
    ['Queries', 'num'], ['TiB', 'num'], ['BigQuery $', 'num'], ['AI calls', 'num'], ['Tokens in', 'num'],
    ['Tokens out', 'num'], ['AI $', 'num'], ['Total $', 'num'], ['Load time', 'num']];
  function runsTable(data, rows, caption, previewOnly) {
    var thead = '<tr>' + RUN_HEADS.map(function (h) { return th(h[0], h[1]); }).join('') + '</tr>';
    var body = rows.map(function (r, i) {
      return runRowHtml(data, r, previewOnly && i >= PREVIEW_ROWS ? 'pricing-extra' : '');
    }).join('');
    return '<table class="pricing-table"><caption class="pricing-sr">' + esc(caption) + '</caption><thead>' + thead + '</thead><tbody>' + body + '</tbody></table>';
  }
  function renderTopRuns(data) {
    var rows = (data.top_runs || []).slice();
    if (!rows.length) return empty('No original runs yet.');
    return wrap('Most expensive runs', runsTable(data, rows, 'Most expensive runs', false));
  }
  function sortedRuns(data) {
    return (data.runs || []).slice().sort(function (a, b) {
      return new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime();
    });
  }
  function renderRuns(data) {
    var rows = sortedRuns(data);
    if (!rows.length) return empty('No original runs yet.');
    return wrap('All original runs', runsTable(data, rows, 'All original runs, newest first', true), 'pricing-runs-wrap');
  }
  function runsToggleText(data, expanded) {
    var n = (data.runs || []).length;
    if (n <= PREVIEW_ROWS) return '';
    return expanded ? 'Show 10 newest' : 'Show all ' + n + ' runs';
  }

  /* ---------- 6. reconciliation ---------- */
  function kv(rows) {
    return '<table class="pricing-table pricing-kv"><tbody>' + rows.map(function (r) {
      return '<tr><th scope="row">' + esc(r[0]) + '</th>' + td(r[1], 'num') + '</tr>';
    }).join('') + '</tbody></table>';
  }
  function listRows(x, nameKeys, usdKeys) {
    // by_service / by_model may arrive as an object or a list.
    var out = [];
    function pick(o, keys) { for (var i = 0; i < keys.length; i++) if (o[keys[i]] !== undefined) return o[keys[i]]; return undefined; }
    if (Array.isArray(x)) {
      x.forEach(function (o) { out.push({ name: pick(o, nameKeys), usd: pick(o, usdKeys), raw: o }); });
    } else if (x && typeof x === 'object') {
      Object.keys(x).forEach(function (k) {
        var v = x[k];
        out.push(typeof v === 'object' && v ? { name: k, usd: pick(v, usdKeys), raw: v } : { name: k, usd: v, raw: {} });
      });
    }
    return out;
  }
  function renderReconBigQuery(data) {
    var bq = ((data.reconciliation || {}).bigquery) || null;
    if (!bq) return empty('No BigQuery check available.');
    var rows = [
      ['Logged by JustData' + (bq.window_days ? ' (last ' + bq.window_days + ' days)' : ''), fmtUsd(bq.logged_usd)],
      ['BigQuery job history, whole project', fmtUsd(bq.jobs_list_usd)],
      ['Not tied to a report', fmtUsd(bq.unattributed_usd) + ' (' + fmtPct(bq.unattributed_share) + ')']
    ];
    var html = kv(rows);
    var be = bq.billing_export || {};
    var connected = String(be.status || '').toLowerCase() === 'connected';
    html += '<h3 class="pricing-h3">Billing export</h3>';
    if (connected) {
      html += '<p class="pricing-state"><span class="pricing-badge is-ok">Connected</span></p>';
      var extra = [];
      if (has(be.bigquery_analysis_usd)) extra.push(['BigQuery analysis, billed', fmtUsd(be.bigquery_analysis_usd)]);
      if (has(be.credits_usd)) extra.push(['Credits', fmtUsd(be.credits_usd)]);
      if (extra.length) html += kv(extra);
      var svc = listRows(be.by_service, ['service', 'name'], ['usd', 'cost_usd', 'cost']);
      if (svc.length) {
        html += wrap('Billing export by service', '<table class="pricing-table"><thead><tr>' + th('Service') + th('$', 'num') + '</tr></thead><tbody>' +
          svc.map(function (s) { return '<tr><th scope="row">' + esc(s.name) + '</th>' + td(fmtUsd(s.usd), 'num') + '</tr>'; }).join('') + '</tbody></table>');
      }
    } else {
      html += '<p class="pricing-state"><span class="pricing-badge is-off">Not connected</span></p>';
      if (be.message) html += '<p class="pricing-small">' + esc(be.message) + '</p>';
      html += '<p class="pricing-small">A billing export to BigQuery, set up once by someone with billing access, makes this exact.</p>';
    }
    return html;
  }
  function renderReconAnthropic(data) {
    var an = ((data.reconciliation || {}).anthropic) || null;
    if (!an) return empty('No Anthropic check available.');
    var lg = an.logged || {};
    var html = kv([
      ['Logged input tokens', fmtInt(lg.input_tokens)],
      ['Logged output tokens', fmtInt(lg.output_tokens)],
      ['Logged cost', fmtUsd(lg.usd)]
    ]);
    var ad = an.admin_api || {};
    var connected = String(ad.status || '').toLowerCase() === 'connected';
    html += '<h3 class="pricing-h3">Anthropic Admin API</h3>';
    if (connected) {
      html += '<p class="pricing-state"><span class="pricing-badge is-ok">Connected</span></p>';
      html += kv([
        ['Billed input tokens', fmtInt(ad.input_tokens)],
        ['Billed output tokens', fmtInt(ad.output_tokens)],
        ['Billed cost', fmtUsd(ad.usd)],
        ['Difference from logged cost', fmtUsd(num(ad.usd) - num(lg.usd))]
      ]);
      var models = listRows(ad.by_model, ['model', 'name'], ['usd', 'cost_usd', 'cost']);
      if (models.length) {
        html += wrap('Anthropic billed usage by model', '<table class="pricing-table"><thead><tr>' + th('Model') + th('Input tokens', 'num') + th('Output tokens', 'num') + th('$', 'num') + '</tr></thead><tbody>' +
          models.map(function (m) {
            return '<tr><th scope="row">' + esc(m.name) + '</th>' + td(fmtInt(m.raw.input_tokens), 'num') + td(fmtInt(m.raw.output_tokens), 'num') + td(fmtUsd(m.usd), 'num') + '</tr>';
          }).join('') + '</tbody></table>');
      }
    } else {
      html += '<p class="pricing-state"><span class="pricing-badge is-off">Not connected</span></p>';
      if (ad.message) html += '<p class="pricing-small">' + esc(ad.message) + '</p>';
    }
    return html;
  }
  function renderNotes(data) {
    var notes = data.notes || [];
    if (!notes.length) return '';
    return '<ul class="pricing-notes">' + notes.map(function (n) { return '<li>' + esc(n) + '</li>'; }).join('') + '</ul>';
  }

  /* ---------- 7. assumptions ---------- */
  function priceOf(p) {
    if (Array.isArray(p)) return { i: p[0], o: p[1] };
    if (p && typeof p === 'object') {
      var i = p.input !== undefined ? p.input : (p.input_per_m !== undefined ? p.input_per_m : p.price_input_per_m);
      var o = p.output !== undefined ? p.output : (p.output_per_m !== undefined ? p.output_per_m : p.price_output_per_m);
      return { i: i, o: o };
    }
    return { i: undefined, o: undefined };
  }
  function renderAssumptions(data) {
    var a = data.assumptions || {};
    var html = '<div class="pricing-assume">';
    html += '<h3 class="pricing-h3">BigQuery</h3>' + kv([
      ['List price per TiB scanned', fmtPrice(a.bq_usd_per_tib)],
      ['Prices as of', a.pricing_as_of ? esc(a.pricing_as_of) : DASH]
    ]);
    if (a.bq_note) html += '<p class="pricing-small">' + esc(a.bq_note) + '</p>';
    html += '<h3 class="pricing-h3">AI price table</h3>';
    var verify = (a.verify || []).map(String);
    var table = a.ai_pricing;
    var rows = [];
    if (Array.isArray(table)) {
      table.forEach(function (p) { rows.push({ model: p.model, p: priceOf(p) }); });
    } else if (table && typeof table === 'object') {
      Object.keys(table).forEach(function (k) { rows.push({ model: k, p: priceOf(table[k]) }); });
    }
    if (rows.length) {
      html += wrap('AI price table', '<table class="pricing-table"><thead><tr>' + th('Model') + th('Input $ per 1M tokens', 'num') + th('Output $ per 1M tokens', 'num') + th('Status') + '</tr></thead><tbody>' +
        rows.map(function (r) {
          var unverified = verify.indexOf(String(r.model)) >= 0;
          return '<tr><th scope="row">' + esc(r.model) + '</th>' + td(fmtPrice(r.p.i), 'num') + td(fmtPrice(r.p.o), 'num') +
            td(unverified ? '<span class="pricing-badge is-warn">Unverified</span>' : '<span class="pricing-badge is-ok">Verified</span>') + '</tr>';
        }).join('') + '</tbody></table>');
      if (verify.length) html += '<p class="pricing-small">Unverified means the price has not been checked against the published rate card. Treat those dollars as estimates.</p>';
    } else {
      html += empty('No AI price table returned.');
    }
    if (a.estimated_note) html += '<h3 class="pricing-h3">Estimated runs</h3><p class="pricing-small">' + esc(a.estimated_note) + '</p>';
    return html + '</div>';
  }

  var api = {
    fmtUsd: fmtUsd, fmtPrice: fmtPrice, fmtInt: fmtInt, fmtTib: fmtTib, fmtSeconds: fmtSeconds, fmtWhen: fmtWhen,
    fmtGenerated: fmtGenerated, fmtPct: fmtPct, renderSummaryTable: renderSummaryTable, renderRunsNote: renderRunsNote,
    renderPerReport: renderPerReport, renderModels: renderModels, renderReportTypes: renderReportTypes,
    renderTopRuns: renderTopRuns, renderRuns: renderRuns, runsToggleText: runsToggleText,
    renderReconBigQuery: renderReconBigQuery, renderReconAnthropic: renderReconAnthropic, renderNotes: renderNotes,
    renderAssumptions: renderAssumptions, appKeys: appKeys, labelOf: labelOf, PREVIEW_ROWS: PREVIEW_ROWS
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.PricingPage = api;

  /* ---------- browser wiring ---------- */
  if (typeof document === 'undefined') return;
  var state = { data: null, env: 'all', app: 'combined', expanded: false };

  function $(id) { return document.getElementById(id); }
  function setHtml(id, html) { var el = $(id); if (el) el.innerHTML = html; }

  function renderSelectors() {
    var sel = $('pricing-model-app');
    if (!sel || !state.data) return;
    var keys = ['combined'].concat(appKeys(state.data));
    sel.innerHTML = keys.map(function (k) {
      return '<option value="' + esc(k) + '"' + (k === state.app ? ' selected' : '') + '>' + esc(labelOf(state.data, k)) + '</option>';
    }).join('');
  }
  function renderAiPanels() {
    setHtml('pricing-models', renderModels(state.data, state.app));
    setHtml('pricing-sections', renderReportTypes(state.data, state.app));
  }
  function renderRunsPanel() {
    setHtml('pricing-runs', renderRuns(state.data));
    var wrapEl = $('pricing-runs-wrap');
    if (wrapEl) wrapEl.classList.toggle('is-expanded', state.expanded);
    var btn = $('pricing-runs-toggle');
    if (btn) {
      var t = runsToggleText(state.data, state.expanded);
      btn.hidden = !t;
      btn.textContent = t;
      btn.setAttribute('aria-expanded', state.expanded ? 'true' : 'false');
    }
  }
  function renderAll() {
    var d = state.data;
    setHtml('pricing-avg-table', renderSummaryTable(d, 'average'));
    setHtml('pricing-total-table', renderSummaryTable(d, 'total'));
    setHtml('pricing-runs-note', renderRunsNote(d));
    setHtml('pricing-per-report', renderPerReport(d));
    renderSelectors();
    renderAiPanels();
    setHtml('pricing-top-runs', renderTopRuns(d));
    renderRunsPanel();
    setHtml('pricing-recon-bq', renderReconBigQuery(d));
    setHtml('pricing-recon-ai', renderReconAnthropic(d));
    setHtml('pricing-recon-notes', renderNotes(d));
    setHtml('pricing-assumptions', renderAssumptions(d));
    var g = $('pricing-generated');
    if (g) g.textContent = d.generated_at ? 'Numbers as of ' + fmtGenerated(d.generated_at) + '.' : '';
  }
  function setStatus(kind, msg) {
    var s = $('pricing-status'), content = $('pricing-content');
    if (!s) return;
    s.className = 'pricing-status' + (kind ? ' is-' + kind : '');
    s.hidden = !kind;
    s.innerHTML = kind === 'error'
      ? '<span>' + esc(msg) + '</span> <button type="button" class="tm-btn" id="pricing-retry">Refresh</button>'
      : esc(msg || '');
    if (content) content.hidden = kind === 'error' || (kind === 'loading' && !state.data);
    var retry = $('pricing-retry');
    if (retry) retry.addEventListener('click', function () { load(true); });
  }
  function load(skipCache) {
    var page = $('pricing-page');
    var base = (page && page.getAttribute('data-api')) || '/analytics/api/pricing';
    var url = base + '?env=' + encodeURIComponent(state.env) + (skipCache ? '&skip_cache=1' : '');
    setStatus('loading', 'Loading prices.');
    var btn = $('pricing-refresh');
    if (btn) btn.disabled = true;
    fetch(url, { credentials: 'same-origin' })
      .then(function (r) {
        if (!r.ok) throw new Error('status ' + r.status);
        return r.json();
      })
      .then(function (j) {
        if (!j || !j.success || !j.data) throw new Error('no data');
        state.data = j.data;
        renderAll();
        setStatus('', '');
      })
      .catch(function () {
        setStatus('error', 'The pricing numbers could not be loaded. Try Refresh in a minute.');
      })
      .then(function () { if (btn) btn.disabled = false; });
  }

  function init() {
    if (!$('pricing-page')) return;
    var btn = $('pricing-refresh');
    if (btn) btn.addEventListener('click', function () { load(true); });
    Array.prototype.forEach.call(document.querySelectorAll('input[name="pricing-env"]'), function (r) {
      r.addEventListener('change', function () { if (r.checked) { state.env = r.value; load(false); } });
    });
    var sel = $('pricing-model-app');
    if (sel) sel.addEventListener('change', function () {
      state.app = sel.value;
      if (state.data) renderAiPanels();
    });
    var tog = $('pricing-runs-toggle');
    if (tog) tog.addEventListener('click', function () { state.expanded = !state.expanded; renderRunsPanel(); });
    load(false);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})(typeof window !== 'undefined' ? window : this);
