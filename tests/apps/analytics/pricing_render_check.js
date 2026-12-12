// Run by test_pricing_page.py. Renders the pricing tables from the fixture
// and prints one JSON object of results, so Python can assert on them.
'use strict';
const fs = require('fs');
const P = require(process.argv[2]);
const data = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));

function rows(html) {
  // [[cell text, ...], ...] for each body row
  const out = [];
  const body = html.split('<tbody>')[1] || '';
  body.split('</tr>').forEach(function (tr) {
    const cells = [];
    const re = /<t[hd][^>]*>(.*?)<\/t[hd]>/g;
    let m;
    while ((m = re.exec(tr))) cells.push(m[1].replace(/<[^>]+>/g, ''));
    if (cells.length) out.push(cells);
  });
  return out;
}
const empty = { windows: [30, 60, 90], apps: [], summary: {}, detail: {}, runs: [], top_runs: [], assumptions: {}, reconciliation: {} };
const res = {
  fmt: {
    zero: P.fmtUsd(0), tiny: P.fmtUsd(0.00001), cents4: P.fmtUsd(0.0309), nineCents: P.fmtUsd(0.09),
    tenCents: P.fmtUsd(0.1), over1: P.fmtUsd(13.5618), thousands: P.fmtUsd(1234.5), none: P.fmtUsd(null),
    when: P.fmtWhen('2026-12-11T14:05:00Z'), whenHour: P.fmtWhen('2026-12-10T14:00:00Z'),
    summer: P.fmtWhen('2026-07-01T16:00:00Z'), secs: P.fmtSeconds(75), pct: P.fmtPct(0.1645)
  },
  avg: rows(P.renderSummaryTable(data, 'average')),
  total: rows(P.renderSummaryTable(data, 'total')),
  note: P.renderRunsNote(data),
  perReport: rows(P.renderPerReport(data)),
  modelsCombined: rows(P.renderModels(data, 'combined')),
  models: rows(P.renderModels(data, 'lendsight')),
  types: rows(P.renderReportTypes(data, 'lendsight')),
  runsHtml: P.renderRuns(data),
  toggleCollapsed: P.runsToggleText(data, false),
  toggleExpanded: P.runsToggleText(data, true),
  topRuns: rows(P.renderTopRuns(data)),
  reconBq: P.renderReconBigQuery(data),
  reconAi: P.renderReconAnthropic(data),
  assume: P.renderAssumptions(data),
  emptyOk: [
    P.renderSummaryTable(empty, 'average'), P.renderSummaryTable(empty, 'total'), P.renderRunsNote(empty),
    P.renderPerReport(empty), P.renderModels(empty, 'combined'), P.renderReportTypes(empty, 'combined'),
    P.renderTopRuns(empty), P.renderRuns(empty), P.renderReconBigQuery(empty), P.renderReconAnthropic(empty),
    P.renderNotes(empty), P.renderAssumptions(empty)
  ].every(function (s) { return typeof s === 'string'; })
};
process.stdout.write(JSON.stringify(res));
