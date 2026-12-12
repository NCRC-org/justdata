// Loads pricing.js and pricing_page.js into a stand-in page and prints what the page ends up showing.
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const [jsDir, demoFile] = process.argv.slice(2);

function el(id, attrs) {
  const e = { id, innerHTML: '', textContent: '', hidden: false, className: '', disabled: false, attrs: attrs || {}, l: {},
    classList: { toggle() {} },
    setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k] === undefined ? null : this.attrs[k]; },
    addEventListener(ev, fn) { (this.l[ev] = this.l[ev] || []).push(fn); } };
  return e;
}
const ids = ['pricing-avg-table', 'pricing-total-table', 'pricing-runs-note', 'pricing-per-report', 'pricing-model-app',
  'pricing-models', 'pricing-sections', 'pricing-top-runs', 'pricing-runs', 'pricing-runs-wrap', 'pricing-runs-toggle',
  'pricing-recon-bq', 'pricing-recon-ai', 'pricing-recon-notes', 'pricing-assumptions', 'pricing-generated',
  'pricing-status', 'pricing-content', 'pricing-refresh'];
const els = { 'pricing-page': el('pricing-page', { 'data-api': '/analytics/api/pricing' }) };
ids.forEach(i => { els[i] = el(i); });
const demo = JSON.parse(fs.readFileSync(demoFile, 'utf8'));
const calls = [];
const sandbox = {
  document: { readyState: 'complete', getElementById: id => els[id] || null, querySelectorAll: () => [], addEventListener() {} },
  fetch: url => { calls.push(url); return Promise.resolve({ ok: true, json: () => Promise.resolve({ success: true, data: demo }) }); },
  console, setTimeout
};
sandbox.window = sandbox;
vm.createContext(sandbox);
['pricing.js', 'pricing_page.js'].forEach(f => vm.runInContext(fs.readFileSync(path.join(jsDir, f), 'utf8'), sandbox, { filename: f }));
setTimeout(() => {
  console.log(JSON.stringify({
    calls,
    avgTable: els['pricing-avg-table'].innerHTML.indexOf('<table') !== -1,
    totalTable: els['pricing-total-table'].innerHTML.indexOf('<table') !== -1,
    perReport: els['pricing-per-report'].innerHTML.length > 100,
    runs: els['pricing-runs'].innerHTML.length > 100,
    reconBq: els['pricing-recon-bq'].innerHTML.length > 50,
    assumptions: els['pricing-assumptions'].innerHTML.length > 50,
    selectorOptions: (els['pricing-model-app'].innerHTML.match(/<option/g) || []).length,
    statusHidden: els['pricing-status'].hidden === true,
    generated: els['pricing-generated'].textContent
  }));
}, 50);
