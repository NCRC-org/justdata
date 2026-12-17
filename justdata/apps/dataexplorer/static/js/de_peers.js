/**
 * DataExplorer report panel: "Choose your own peers" (Lender Report).
 *
 * createModel(max) holds the chosen peers: 1 to 50 lenders, no repeats, never the
 * subject lender. It has no DOM, so tests run it in node.
 * mount(opts) wires the model to the panel's search box, count line and chips.
 * Nothing is saved between visits: the choice lives on the page until the report is run.
 * The server checks the list again (lender_analysis/custom_peers.py).
 */
(function (root) {
  'use strict';

  var MAX = 50;

  function key(lei) { return String(lei === null || lei === undefined ? '' : lei).trim().toUpperCase(); }

  /** A short plain line for the count under the search box. */
  function countText(n, max) {
    max = max || MAX;
    if (n >= max) return n + ' of ' + max + ' peers chosen. That is the most you can choose. Remove one to add another.';
    return n + ' of ' + max + ' peers chosen.' + (n < 1 ? ' Choose at least 1.' : '');
  }

  function createModel(max) {
    max = max || MAX;
    var chosen = [];       // [{lei, name, type}]
    var subject = '';
    function index(lei) { var k = key(lei); for (var i = 0; i < chosen.length; i++) if (key(chosen[i].lei) === k) return i; return -1; }
    return {
      max: max,
      /** {ok: true} or {ok: false, reason: 'invalid' | 'subject' | 'duplicate' | 'full'} */
      add: function (peer) {
        var lei = key(peer && (peer.lei || peer.lender_id));
        if (!lei) return { ok: false, reason: 'invalid' };
        if (lei === subject) return { ok: false, reason: 'subject' };
        if (index(lei) !== -1) return { ok: false, reason: 'duplicate' };
        if (chosen.length >= max) return { ok: false, reason: 'full' };
        chosen.push({ lei: lei, name: peer.name || peer.lender_name || lei, type: peer.type || peer.type_name || '' });
        return { ok: true };
      },
      remove: function (lei) { var i = index(lei); if (i === -1) return false; chosen.splice(i, 1); return true; },
      has: function (lei) { return index(lei) !== -1; },
      list: function () { return chosen.slice(); },
      leis: function () { return chosen.map(function (c) { return c.lei; }); },
      count: function () { return chosen.length; },
      full: function () { return chosen.length >= max; },
      clear: function () { chosen = []; },
      isSubject: function (lei) { return !!subject && key(lei) === subject; },
      /** Sets the subject lender. If it was already a chosen peer it is removed; returns true then. */
      setSubject: function (lei) { subject = key(lei); return subject ? this.remove(subject) : false; },
      /** Why the run cannot start, or null. */
      problem: function () { return chosen.length < 1 ? 'Choose at least 1 peer, or turn off "Choose your own peers".' : null; }
    };
  }

  var REASONS = {
    subject: 'The lender cannot be its own peer.',
    duplicate: 'That lender is already chosen.',
    full: 'You have chosen ' + MAX + ' peers, the most allowed. Remove one to add another.',
    invalid: 'That lender could not be added.'
  };

  function esc(s) {
    return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  /** Search the lender list the way the lender picker does: name, LEI and the server's aliases; abbreviations also written out. */
  function defaultRank(term, all) {
    var P = root.DEPicker, fields = function (l) { return [l.name, l.lei].concat(l.aliases || []); };
    var hits = P.rank(term, all, fields, undefined, true);
    if (!hits.length) { var spelled = P.spellOut(term); if (spelled !== term) hits = P.rank(spelled, all, fields, undefined, true); }
    return hits;
  }

  /**
   * opts: {ids: {on, body, search, results, count, chips, group, message}, getLenders: () => Promise<array>,
   *        rank: optional (term, lenders) => array, onChange: () => void, doc}
   * Returns {value, problem, setSubject, clear}. value() is the list of LEIs, or null when the option is off.
   */
  function mount(opts) {
    var doc = opts.doc || (typeof document !== 'undefined' ? document : root.document);
    var $ = function (name) { return doc.getElementById(opts.ids[name]); };
    var model = createModel(MAX);
    var shown = [], active = -1;

    function on() { return !!$('on').checked; }
    function announce(text) { var m = $('message'); if (m) m.textContent = text || ''; }
    function changed() { if (opts.onChange) opts.onChange(); }

    function drawChips() {
      var items = model.list();
      $('chips').innerHTML = items.map(function (c) {
        return '<li><button type="button" class="de-chip" data-lei="' + esc(c.lei) + '" aria-label="Remove ' + esc(c.name) + ', LEI ' + esc(c.lei) + '">' +
          '<span class="de-chip-name">' + esc(c.name) + '</span><span class="de-chip-x" aria-hidden="true">×</span></button></li>';
      }).join('');
      $('count').textContent = countText(model.count(), MAX);
      $('search').disabled = model.full();
      $('search').placeholder = model.full() ? 'Remove a peer to add another' : 'Search by name or LEI';
    }

    function closeResults() {
      $('results').hidden = true; $('search').setAttribute('aria-expanded', 'false'); $('search').removeAttribute('aria-activedescendant'); active = -1;
    }

    function showResults(list, note) {
      var ul = $('results');
      shown = list; active = -1;
      ul.innerHTML = note ? '<li class="de-p-results-note">' + esc(note) + '</li>' : list.map(function (l, i) {
        var meta = [l.type || l.type_name, [l.city, l.state].filter(Boolean).join(', ')].filter(Boolean).join(' · ');
        return '<li role="option" id="' + opts.ids.results + 'Opt' + i + '" data-i="' + i + '"><span class="de-p-opt-name">' + esc(l.name) + '</span>' +
          (meta ? '<span class="de-p-opt-meta">' + esc(meta) + '</span>' : '') + '</li>';
      }).join('');
      ul.hidden = !note && !list.length;
      $('search').setAttribute('aria-expanded', ul.hidden ? 'false' : 'true');
    }

    function search(term) {
      term = String(term || '').trim();
      if (term.length < 2) { showResults([]); return; }
      opts.getLenders().then(function (all) {
        if ($('search').value.trim() !== term) return;
        var hits = (opts.rank || defaultRank)(term, all).filter(function (l) { return !model.has(l.lei) && !model.isSubject(l.lei); }).slice(0, 12);
        showResults(hits, hits.length ? null : 'No lenders match that search.');
      }).catch(function () { showResults([], 'Lenders could not be loaded. Try again in a moment.'); });
    }

    function setActive(i) {
      var els = $('results').querySelectorAll('[role="option"]');
      if (!els.length) return;
      active = (i + els.length) % els.length;
      Array.prototype.forEach.call(els, function (el, k) { el.classList.toggle('is-active', k === active); });
      $('search').setAttribute('aria-activedescendant', opts.ids.results + 'Opt' + active);
      if (els[active].scrollIntoView) els[active].scrollIntoView({ block: 'nearest' });
    }

    function pick(l) {
      var r = model.add(l);
      closeResults();
      $('search').value = '';
      if (!r.ok) { announce(REASONS[r.reason]); return; }
      announce((l.name || l.lei) + ' added. ' + countText(model.count(), MAX));
      drawChips(); changed();
      if (!model.full()) $('search').focus();
    }

    function show() {
      var isOn = on();
      $('body').hidden = !isOn;
      if ($('group')) $('group').disabled = isOn;   // the comparison group is not used with chosen peers
      if (isOn) { drawChips(); if (opts.getLenders) opts.getLenders().catch(function () {}); } else { closeResults(); announce(''); }
    }

    $('on').addEventListener('change', function () { show(); changed(); });
    $('search').addEventListener('input', function () { search($('search').value); });
    $('search').addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); if ($('results').hidden) search($('search').value); setActive(active + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(active - 1); }
      else if (e.key === 'Enter') { e.preventDefault(); var l = shown[active >= 0 ? active : 0]; if (!$('results').hidden && l) pick(l); }
      else if (e.key === 'Escape' && !$('results').hidden) { e.preventDefault(); e.stopPropagation(); closeResults(); }
    });
    $('search').addEventListener('blur', function () { setTimeout(closeResults, 150); });
    $('results').addEventListener('mousedown', function (e) {
      var li = e.target.closest('[role="option"]');
      if (li) { e.preventDefault(); pick(shown[Number(li.dataset.i)]); }
    });
    $('chips').addEventListener('click', function (e) {
      var b = e.target.closest('.de-chip');
      if (!b) return;
      var items = $('chips').querySelectorAll('.de-chip'), at = Array.prototype.indexOf.call(items, b);
      var name = b.querySelector('.de-chip-name').textContent;
      model.remove(b.getAttribute('data-lei'));
      drawChips(); changed();
      announce(name + ' removed. ' + countText(model.count(), MAX));
      var rest = $('chips').querySelectorAll('.de-chip');
      (rest[Math.min(at, rest.length - 1)] || $('search')).focus();
    });

    drawChips();
    return {
      model: model,
      value: function () { return on() ? model.leis() : null; },
      problem: function () { return on() ? model.problem() : null; },
      setSubject: function (lei) {
        if (model.setSubject(lei)) { drawChips(); announce('The lender cannot be its own peer, so it was removed from your peers.'); changed(); }
      },
      clear: function () { model.clear(); $('on').checked = false; $('search').value = ''; drawChips(); show(); }
    };
  }

  var api = { createModel: createModel, mount: mount, countText: countText, MAX: MAX, REASONS: REASONS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.DEPeers = api;
})(typeof window !== 'undefined' ? window : globalThis);
