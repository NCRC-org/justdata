"""The setup panel waits for its scripts and keeps Run disabled until the URL is applied.

Under load the page once showed Lender defaults and a TypeError at window.DEPicker.attach
because de_picker.js had not loaded. de_panel.js now checks its dependencies, retries a
missing script once, shows a plain message if it is still missing, and enables Run only
after the URL's lender, metro and counties are in place. These tests run de_panel.js in
node against a small DOM stand-in."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

DE = Path(__file__).resolve().parents[3] / 'justdata' / 'apps' / 'dataexplorer'
JS = DE / 'static' / 'js'

HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const JSDIR = process.argv[1];
const read = (n) => fs.readFileSync(JSDIR + '/' + n, 'utf8');

function makeEnv(opts) {
  const els = {};
  const radios = {};
  const fetched = [];
  const gates = {};          // url fragment -> release function
  const handlers = {};
  function el(id) {
    if (els[id]) return els[id];
    const o = {
      id, hidden: id === 'dePLoadError', disabled: false, textContent: '', innerHTML: '', checked: false, dataset: {},
      options: [], selectedIndex: 0, open: false, _v: '',
      classList: { toggle() {}, add() {}, remove() {} }, style: {},
      addEventListener() {}, setAttribute() {}, removeAttribute() {}, appendChild(c) { this.options.push(c); },
      replaceChildren(...c) { this.options = c; }, querySelector() { return el(id + '?'); },
      querySelectorAll() { return []; }, closest() { return null; }, focus() {}, scrollIntoView() {}
    };
    Object.defineProperty(o, 'value', {
      get() { return this._v; },
      set(v) { this._v = this.options.some((x) => x.value === v) ? v : ''; }
    });
    els[id] = o;
    return o;
  }
  const form = {
    addEventListener(t, f) { handlers[t] = f; },
    // The filter groups (purpose, occupancy, construction, loan type) have a box ticked, as on the default panel.
    querySelectorAll(sel) { return /:checked/.test(sel || '') ? [{ value: 'x', checked: true }] : []; },
    querySelector(sel) {
      const m = /name="(\w+)"/.exec(sel);
      const name = m ? m[1] : '';
      if (sel.indexOf(':checked') !== -1) return radios[name] === undefined ? null : { value: radios[name] };
      const v = /value="([^"]+)"/.exec(sel);
      if (v) return { set checked(x) { if (x) radios[name] = v[1]; }, get checked() { return radios[name] === v[1]; } };
      return { checked: true };
    }
  };
  const bodies = opts.bodies || {};
  function fetchStub(url, init) {
    fetched.push({ url, method: (init && init.method) || 'GET' });
    const key = Object.keys(bodies).filter((k) => url.indexOf(k) !== -1).sort((a, b) => b.length - a.length)[0];
    const respond = () => ({ ok: true, status: 200, json: () => Promise.resolve(key ? bodies[key] : {}) });
    const gate = Object.keys(gates).filter((k) => url.indexOf(k) !== -1)[0];
    if (gate === undefined && opts.gated && opts.gated.some((g) => url.indexOf(g) !== -1)) {
      return new Promise((res) => { gates[opts.gated.filter((g) => url.indexOf(g) !== -1)[0]] = () => res(respond()); });
    }
    return Promise.resolve(respond());
  }
  const win = {
    DE_PANEL: { baseUrl: '/dataexplorer', scripts: { picker: '/dataexplorer/static/js/de_picker.js', payload: '/dataexplorer/static/js/de_panel_payload.js', peers: '/dataexplorer/static/js/de_peers.js' } },
    addEventListener() {}, fetch: fetchStub
  };
  const scriptsAdded = [];
  const doc = {
    readyState: 'complete', head: { appendChild(s) { scriptsAdded.push(s.src); setTimeout(() => s.onerror && s.onerror(), 0); } },
    getElementById(id) { return id === 'dePanelForm' ? form : el(id); },
    createElement(t) { return t === 'script' ? {} : { value: '', textContent: '' }; },
    addEventListener() {}
  };
  const ctx = {
    window: win, document: doc, location: { pathname: '/dataexplorer/', search: opts.search || '', assign() {} },
    history: { replaceState() {} }, fetch: fetchStub, URLSearchParams, Promise, setTimeout, clearTimeout,
    console, JSON, Date, Array, Object, String, Number, RegExp, encodeURIComponent, globalThis: null
  };
  win.window = win; ctx.globalThis = win;
  vm.createContext(ctx);
  if (opts.payload !== false) vm.runInContext(read('de_panel_payload.js'), ctx);
  vm.runInContext(read('de_peers.js'), ctx);
  if (opts.util !== false) vm.runInContext(read('de_panel_util.js'), ctx);
  if (opts.picker !== false) win.DEPicker = { attach() { return { refresh() {}, input: {} }; }, rank() { return []; }, spellOut(t) { return t; } };
  return { ctx, win, el, radios, fetched, gates, handlers, scriptsAdded, run: () => vm.runInContext(read('de_panel.js'), ctx) };
}
const tick = async () => { for (let i = 0; i < 4; i++) { await new Promise((r) => setTimeout(r, 5)); await new Promise((r) => setImmediate(r)); } };
module.exports = { makeEnv, tick };
"""


def _node(scenario):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    script = HARNESS + '\n(async () => {\n' + scenario + '\n})().then(() => {}, (e) => { console.error(e); process.exit(1); });'
    res = subprocess.run([node, '-e', script, str(JS).replace('\\', '/')], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_missing_picker_shows_message_and_keeps_run_disabled():
    out = _node("""
      const e = makeEnv({ search: '?type=area&metro=12060', picker: false });
      let threw = null;
      try { e.run(); } catch (x) { threw = String(x); }
      await tick();
      console.log(JSON.stringify({ threw, runDisabled: e.el('runBtn').disabled, errorHidden: e.el('dePLoadError').hidden,
        retried: e.scriptsAdded.map((s) => s.split('?')[0]), fetchedMetros: e.fetched.length }));
    """)
    assert out['threw'] is None
    assert out['runDisabled'] is True and out['errorHidden'] is False
    assert out['retried'] == ['/dataexplorer/static/js/de_picker.js']  # one retry, payload was present
    assert out['fetchedMetros'] == 0   # init never ran, so nothing was reset or fetched


def test_missing_script_that_loads_on_retry_lets_the_panel_start():
    out = _node("""
      const e = makeEnv({ search: '', picker: false, bodies: { '/metros': { metros: [] } } });
      e.win.document = e.ctx.document;
      const doc = e.ctx.document;
      doc.head.appendChild = (s) => {  // the retry succeeds and defines the global
        e.win.DEPicker = { attach() { return { refresh() {}, input: {} }; }, rank() { return []; }, spellOut(t) { return t; } };
        setTimeout(() => s.onload && s.onload(), 0);
      };
      e.run();
      await tick();
      console.log(JSON.stringify({ errorHidden: e.el('dePLoadError').hidden, runDisabled: e.el('runBtn').disabled,
        runText: e.el('runBtn').textContent }));
    """)
    assert out['errorHidden'] is True
    assert out['runDisabled'] is False and out['runText'] == 'Run report'


def test_missing_util_script_shows_message_without_retry_or_throwing():
    out = _node("""
      const e = makeEnv({ search: '?type=area&metro=12060', util: false });
      let threw = null;
      try { e.run(); } catch (x) { threw = String(x); }
      await tick();
      console.log(JSON.stringify({ threw, runDisabled: e.el('runBtn').disabled, errorHidden: e.el('dePLoadError').hidden,
        retried: e.scriptsAdded.length, fetched: e.fetched.length }));
    """)
    assert out['threw'] is None
    assert out['runDisabled'] is True and out['errorHidden'] is False
    assert out['retried'] == 0 and out['fetched'] == 0


def test_run_stays_disabled_until_area_metro_and_counties_are_applied():
    out = _node("""
      const e = makeEnv({ search: '?type=area&metro=12060',
        bodies: { '/metros': { metros: [{ code: '12060', name: 'Atlanta' }] },
                  '/metros/12060/counties': { counties: [{ geoid: '13121', name: 'Fulton County', state_name: 'Georgia' }] } },
        gated: ['/metros/12060/counties'] });
      e.run();
      const seen = [];
      await tick();
      seen.push(e.el('runBtn').disabled);                      // metro list loaded, counties still pending
      let posted = 0;
      e.handlers.submit({ preventDefault() {} });              // Enter in the form before it is ready
      posted = e.fetched.filter((f) => f.method === 'POST').length;
      e.gates['/metros/12060/counties']();
      await tick();
      seen.push(e.el('runBtn').disabled);
      console.log(JSON.stringify({ seen, posted, metro: e.el('dePAMetro').value }));
    """)
    assert out['seen'] == [True, False]
    assert out['posted'] == 0
    assert out['metro'] == '12060'


def test_run_stays_disabled_until_the_lender_from_the_url_is_picked():
    out = _node("""
      const e = makeEnv({ search: '?lei=ABC123',
        bodies: { '/lenders': { lenders: [{ lei: 'ABC123', name: 'Example Bank', type: 'Bank' }] },
                  '/lender/lookup-by-lei': {}, '/lender-markets': { year: 2025, total_loans: 10, markets: [] },
                  '/metros': { metros: [] } },
        gated: ['/lender-markets'] });
      e.run();
      await tick();
      const before = e.el('runBtn').disabled;
      e.gates['/lender-markets']();
      await tick();
      console.log(JSON.stringify({ before, after: e.el('runBtn').disabled, card: e.el('dePCardName').textContent }));
    """)
    assert out == {'before': True, 'after': False, 'card': 'Example Bank'}


def test_unknown_lender_in_the_link_still_enables_run_with_a_hint():
    out = _node("""
      const e = makeEnv({ search: '?lei=NOPE', bodies: { '/lenders': { lenders: [] } } });
      e.run();
      await tick();
      console.log(JSON.stringify({ disabled: e.el('runBtn').disabled }));
    """)
    assert out == {'disabled': False}


def test_template_loads_scripts_in_order_and_has_the_message():
    html = (DE / 'templates' / 'report_panel.html').read_text(encoding='utf-8')
    tags = [t for t in html.split('<script src=')[1:]]
    order = [t.split('filename=', 1)[1].split(')', 1)[0] for t in tags]
    assert order == ["'js/de_picker.js'", "'js/de_panel_util.js'", "'js/de_panel_payload.js'", "'js/de_peers.js'", "'js/de_panel.js'"]
    assert 'id="dePLoadError"' in html and 'Part of this page did not load. Please reload.' in html
    assert 'scripts: {' in html
