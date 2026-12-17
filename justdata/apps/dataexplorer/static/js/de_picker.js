/* DataExplorer type-to-search picker (report panel).

   DEPicker.rank(term, items, fields, limit): case-insensitive search. Every
   word typed must match. Best first: the name starts with the term, then a
   word in it starts with the term ("phil" finds Philadelphia-Camden-Wilmington,
   "camden" finds it too), then the term appears anywhere. Ties keep the list's
   own order (lenders by volume, metros alphabetically). With anyWord, a word
   start counts the same as the name's start, so volume decides: "chase" puts
   JPMorgan Chase ahead of a small lender whose name begins with Chase.

   DEPicker.attach(select, opts): puts a search box in front of a <select> and
   hides the select. The select stays the value store, so code that reads
   select.value, sets it, or listens for its change event keeps working; call
   picker.refresh() after setting the value or replacing the options in code.
   Option text "Name · detail" shows Name, with the detail on a second line. */
(function (root) {
  'use strict';

  /* Lowercase with accents removed, so "bayamon" finds "Bayamón" and "dona ana" finds "Doña Ana". */
  function norm(s) {
    return String(s === null || s === undefined ? '' : s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  }

  /** 0 starts the text, 1 starts a word in it, 2 inside a word, -1 no match. */
  function wordScore(word, text) {
    var at = text.indexOf(word);
    if (at === -1) return -1;
    if (at === 0) return 0;
    var re = new RegExp('(^|[^a-z0-9])' + word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
    return re.test(text) ? 1 : 2;
  }

  function score(words, texts, anyWord) {
    var total = 0;
    for (var w = 0; w < words.length; w++) {
      var best = -1;
      for (var t = 0; t < texts.length; t++) {
        var s = wordScore(words[w], texts[t]);
        if (anyWord && s === 0) s = 1;
        if (s !== -1 && (best === -1 || s < best)) best = s;
      }
      if (best === -1) return -1;
      total += w === 0 ? best * 10 : best;  // the first word typed decides the order
    }
    return total;
  }

  function rank(term, items, fields, limit, anyWord) {
    var words = norm(term).trim().split(/\s+/).filter(Boolean);
    var hits = [];
    items.forEach(function (item, i) {
      var texts = fields(item).map(norm);
      var s = words.length ? score(words, texts, anyWord) : 0;
      if (s !== -1) hits.push({ item: item, s: s, i: i });
    });
    hits.sort(function (a, b) { return a.s - b.s || a.i - b.i; });
    return hits.slice(0, limit || hits.length).map(function (h) { return h.item; });
  }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function attach(select, opts) {
    opts = opts || {};
    var limit = opts.limit || 50;
    var id = select.id + 'Search';
    var wrap = document.createElement('div');
    wrap.className = 'de-p-search';
    var input = document.createElement('input');
    input.type = 'text';
    input.id = id;
    input.autocomplete = 'off';
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-controls', id + 'List');
    var ul = document.createElement('ul');
    ul.className = 'de-p-results';
    ul.id = id + 'List';
    ul.setAttribute('role', 'listbox');
    ul.hidden = true;
    wrap.appendChild(input);
    wrap.appendChild(ul);
    select.parentNode.insertBefore(wrap, select);
    select.hidden = true;
    select.tabIndex = -1;
    var label = document.querySelector('label[for="' + select.id + '"]');
    if (label) label.htmlFor = id;

    var shown = [];
    var active = -1;

    function options() {
      return Array.prototype.filter.call(select.options, function (o) { return o.value; }).map(function (o) {
        var parts = String(o.textContent).split(' · ');
        return { value: o.value, name: parts[0], detail: parts.slice(1).filter(Boolean).join(' · ') };
      });
    }

    function selectedName() {
      var o = select.options[select.selectedIndex];
      return o && o.value ? String(o.textContent).split(' · ')[0] : '';
    }

    function close() { ul.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); }

    function render(term) {
      var all = options();
      shown = rank(term, all, function (m) { return [m.name, m.value]; }, limit);
      active = -1;
      if (!all.length) { close(); return; }
      ul.innerHTML = shown.length ? shown.map(function (m, i) {
        return '<li role="option" id="' + id + 'Opt' + i + '" data-i="' + i + '"><span class="de-p-opt-name">' + esc(m.name) + '</span>' +
          (m.detail ? '<span class="de-p-opt-meta">' + esc(m.detail) + '</span>' : '') + '</li>';
      }).join('') : '<li class="de-p-results-note">' + esc(opts.noMatch || 'No metros match that search.') + '</li>';
      ul.hidden = false;
      input.setAttribute('aria-expanded', 'true');
    }

    function setActive(i) {
      var els = ul.querySelectorAll('[role="option"]');
      if (!els.length) return;
      active = (i + els.length) % els.length;
      Array.prototype.forEach.call(els, function (el, k) { el.classList.toggle('is-active', k === active); });
      input.setAttribute('aria-activedescendant', id + 'Opt' + active);
      els[active].scrollIntoView({ block: 'nearest' });
    }

    function pick(m) {
      close();
      if (select.value !== m.value) {
        select.value = m.value;
        select.dispatchEvent(new Event('change', { bubbles: true }));
      }
      refresh();
    }

    function refresh() {
      var first = select.options[0];
      var ready = options().length > 0;
      input.value = selectedName();
      input.placeholder = ready ? (opts.placeholder || 'Type to search') : (first ? first.textContent : '');
      input.disabled = !ready;
    }

    var timer = null;
    input.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(function () { render(input.value); }, 100); });
    // Focus or click shows the whole list (the lender's own metros come first), like the old dropdown.
    input.addEventListener('focus', function () { input.select(); render(''); });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); if (ul.hidden) render(input.value); setActive(active + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(active - 1); }
      else if (e.key === 'Enter') {
        e.preventDefault();  // never submits the form
        var m = shown[active >= 0 ? active : 0];
        if (!ul.hidden && m) pick(m);
      } else if (e.key === 'Escape' && !ul.hidden) { e.preventDefault(); e.stopPropagation(); close(); refresh(); }
    });
    ul.addEventListener('mousedown', function (e) {
      var li = e.target.closest('[role="option"]');
      if (li) { e.preventDefault(); pick(shown[Number(li.dataset.i)]); }
    });
    // Leaving the box without a pick puts the current metro's name back.
    input.addEventListener('blur', function () { setTimeout(function () { close(); refresh(); }, 150); });
    select.addEventListener('change', refresh);
    refresh();
    return { refresh: refresh, input: input };
  }

  // Abbreviations a person may type in a lender name, written out. Whole words only, so
  // "customers" is not changed. Matches the server's aliases (lender_search.EXPANSIONS).
  var SPELL_OUT = { fcu: 'federal credit union', cu: 'credit union', fsb: 'federal savings bank', ssb: 'state savings bank' };
  function spellOut(term) {
    return String(term).replace(/[a-z0-9]+/gi, function (w) { return SPELL_OUT[w.toLowerCase()] || w; });
  }

  var api = { rank: rank, attach: attach, spellOut: spellOut };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.DEPicker = api;
})(typeof window !== 'undefined' ? window : this);
