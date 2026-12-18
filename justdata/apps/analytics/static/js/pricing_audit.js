/* Pricing tab, cost audit panel: loads /analytics/api/pricing/audit and fills #pricing-audit.
   Follows the environment radios the page already has. */
(function () {
  'use strict';
  if (typeof document === 'undefined') return;
  var host = document.getElementById('pricing-audit');
  if (!host) return;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function usd(v) {
    if (v == null || isNaN(v)) return 'n/a';
    var n = Number(v);
    return '$' + n.toFixed(Math.abs(n) < 1 ? 4 : 2);
  }
  function pct(v) { return v == null ? 'n/a' : (Number(v) * 100).toFixed(1) + '%'; }
  function badge(kind, text) { return '<span class="pricing-badge is-' + kind + '">' + esc(text) + '</span>'; }
  function table(head, rows) {
    return '<table class="pricing-table"><thead><tr>' + head.map(function (h) {
      return '<th scope="col"' + (h[1] ? ' class="num"' : '') + '>' + esc(h[0]) + '</th>';
    }).join('') + '</tr></thead><tbody>' + rows.join('') + '</tbody></table>';
  }
  function row(cells) {
    return '<tr>' + cells.map(function (c, i) {
      return i === 0 ? '<th scope="row">' + esc(c) + '</th>' : '<td class="num">' + c + '</td>';
    }).join('') + '</tr>';
  }

  function renderRuns(r) {
    var apps = Object.keys(r.by_app || {}).sort();
    var html = '<h3 class="pricing-h3">BigQuery: logged against billed, run by run</h3>';
    if (!apps.length) return html + '<p class="pricing-small">No runs old enough to check yet (' + esc(r.runs_not_yet_judged) + ' too new, ' + esc(r.unmetered_runs) + ' logged before metering, ' + esc(r.runs_with_no_queries || 0) + ' with no labelled query).</p>';
    html += table([['App'], ['Runs', 1], ['Matched', 1], ['Logged, not billed', 1], ['Billed, not logged', 1], ['No queries seen', 1], ['Unfinished at log', 1], ['Billed to logged', 1], ['Gap $', 1], ['Result', 1]],
      apps.map(function (k) {
        var a = r.by_app[k];
        return row([k, esc(a.runs), esc(a.matched) + ' (' + pct(a.match_share) + ')', esc(a.over_logged + a.no_jobs_found), esc(a.under_logged), esc(a.no_queries || 0), esc(a.unsettled || 0),
          a.billed_to_logged == null ? 'n/a' : esc(a.billed_to_logged) + 'x', usd(a.gap_usd),
          a.flag ? badge('warn', 'Metering gap') : badge('ok', 'Matches')]);
      }));
    html += '<p class="pricing-small">' + esc(r.message) + ' A run matches within ' + pct(r.tolerance) + '. Runs under ' + esc(r.settle_minutes) + ' minutes old are not judged.</p>';
    if ((r.worst || []).length) {
      html += '<h3 class="pricing-h3">Largest gaps</h3>' + table([['App'], ['When'], ['Result'], ['Logged queries', 1], ['Billed queries', 1], ['Unfinished at log', 1], ['Gap $', 1]],
        r.worst.slice(0, 10).map(function (w) {
          return '<tr><th scope="row">' + esc(w.app) + '</th><td>' + esc(String(w.timestamp).slice(0, 16).replace('T', ' ')) + ' UTC</td><td class="num">' + esc(w.status.replace(/_/g, ' ')) +
            (w.failed ? ' (failed run)' : '') + '</td><td class="num">' + esc(w.logged_jobs) + '</td><td class="num">' + esc(w.billed_jobs) + '</td><td class="num">' + esc(w.unsettled_jobs) + '</td><td class="num">' + usd(w.gap_usd) + '</td></tr>';
        }));
    }
    return html;
  }
  function renderDark(d) {
    var html = '<h3 class="pricing-h3">BigQuery spend no app label claims</h3><p class="pricing-small">' + esc(d.message) + '</p>';
    html += '<p>' + badge(d.unlabeled_usd > 0 ? 'warn' : 'ok', usd(d.unlabeled_usd) + ' in this window') + '</p>';
    if ((d.by_account || []).length) html += table([['Account'], ['$', 1]], d.by_account.slice(0, 8).map(function (a) { return row([a.account, usd(a.usd)]); }));
    return html;
  }
  function renderAi(a) {
    var html = '<h3 class="pricing-h3">AI: logged against Anthropic</h3>';
    if (a.status !== 'connected') return html + '<p>' + badge('off', 'Not checked') + '</p><p class="pricing-small">' + esc(a.message || '') + '</p>';
    var scope = a.dollars_judged === false
      ? '<p>' + badge('warn', 'Dollars not judged') + '</p><p class="pricing-small">' + esc(a.message || '') + '</p>' : '';
    if (!(a.flags || []).length) {
      return html + '<p>' + badge('ok', (a.dollars_judged === false ? 'Tokens within ' : 'Within ') + pct(a.tolerance)) + ' for ' + esc(a.models_checked) + ' models.</p>' + scope;
    }
    return html + '<p>' + badge('warn', 'Outside ' + pct(a.tolerance)) + '</p>' + table([['Model'], ['$ difference', 1], ['$ share', 1], ['Token share', 1]],
      a.flags.map(function (f) { return row([f.model, usd(f.usd_difference), pct(f.usd_difference_share), pct(f.token_difference_share)]); })) + scope;
  }
  function renderBudget(b) {
    var apps = Object.keys(b || {});
    var html = '<h3 class="pricing-h3">Per-run cost against budget</h3>';
    if (!apps.length) return html + '<p class="pricing-small">No completed runs in this window.</p>';
    html += table([['App'], ['Runs', 1], ['Failed', 1], ['Mean', 1], ['95th percentile', 1], ['Highest', 1], ['Budget', 1], ['Status', 1]],
      apps.map(function (k) {
        var a = b[k], st = a.status === 'over_budget' ? badge('warn', a.runs_over_budget + ' over') : a.status === 'within_budget' ? badge('ok', 'Within') : badge('off', 'No budget set');
        return row([k, esc(a.runs), esc(a.failed_runs), usd(a.mean_usd), usd(a.p95_usd), usd(a.highest_usd), a.budget_usd == null ? 'not set' : usd(a.budget_usd), st]);
      }));
    return html;
  }

  function load() {
    var checked = document.querySelector('input[name="pricing-env"]:checked');
    var env = checked ? checked.value : 'all';
    host.innerHTML = '<p class="pricing-small">Loading the audit.</p>';
    fetch(host.getAttribute('data-api') + '?env=' + encodeURIComponent(env), { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error('status ' + r.status); return r.json(); })
      .then(function (j) {
        if (!j || !j.success || !j.data) throw new Error('no data');
        var d = j.data;
        host.innerHTML = renderRuns(d.runs) + renderDark(d.dark_spend) + renderAi(d.ai) + renderBudget(d.budget) +
          '<p class="pricing-small">Last ' + esc(d.days) + ' days, as of ' + esc(String(d.generated_at).slice(0, 16).replace('T', ' ')) + ' UTC.</p>';
      })
      .catch(function () { host.innerHTML = '<p class="pricing-small">The cost audit could not be loaded. Refresh in a minute.</p>'; });
  }
  Array.prototype.forEach.call(document.querySelectorAll('input[name="pricing-env"]'), function (r) {
    r.addEventListener('change', function () { if (r.checked) load(); });
  });
  var refresh = document.getElementById('pricing-refresh');
  if (refresh) refresh.addEventListener('click', load);
  load();
})();
