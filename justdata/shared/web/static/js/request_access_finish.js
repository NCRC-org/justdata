/**
 * Finish page (/request-access/finish/<token>). The address holds a token, so this script never reads,
 * logs or sends the address anywhere except back to this same path (relative POSTs). No analytics.
 *
 * Organization choice: radio buttons for matches by email, then a name field with live "Did you mean"
 * suggestions. A suggestion fills the field and remembers the company id; typing again forgets it.
 * The server re-reads the company by id and ignores any other detail sent from here.
 */
(function () {
  'use strict';

  var card = document.getElementById('requestFinish');
  var form = document.getElementById('finishForm');
  if (!card || !form) return;

  var searchMin = parseInt(card.getAttribute('data-search-min'), 10) || 3;
  var hasSuggestions = card.getAttribute('data-has-suggestions') === 'yes';
  var base = window.location.pathname.replace(/\/+$/, '');
  var errorBox = document.getElementById('fnError');
  var submit = document.getElementById('fnSubmit');
  var orgInput = document.getElementById('fnOrg');
  var list = document.getElementById('fnOrgList');
  var status = document.getElementById('fnOrgStatus');
  var searchWrap = document.getElementById('fnSearchWrap');
  var chosenId = '';
  var timer = null;
  var searchSeq = 0;

  function el(id) { return document.getElementById(id); }

  function showError(text, focusId) {
    errorBox.textContent = text;
    errorBox.hidden = false;
    if (focusId && el(focusId)) el(focusId).focus();
  }

  function radios() { return form.querySelectorAll('input[name="org_choice"]'); }

  function selectedRadio() {
    var all = radios();
    for (var i = 0; i < all.length; i++) if (all[i].checked) return all[i].value;
    return '';
  }

  function clearList() {
    while (list.firstChild) list.removeChild(list.firstChild);
    list.hidden = true;
  }

  function placeText(c) {
    var bits = [];
    if (c.city) bits.push(c.city);
    if (c.state) bits.push(c.state);
    return bits.join(', ');
  }

  function renderSuggestions(companies) {
    clearList();
    if (!companies.length) { status.textContent = 'No match. We will use the name you typed.'; return; }
    status.textContent = 'Did you mean one of these?';
    companies.forEach(function (c) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'ra-option';
      var name = document.createElement('span');
      name.textContent = c.name;     // textContent: nothing from the server is read as HTML
      button.appendChild(name);
      var place = placeText(c);
      if (place) {
        var span = document.createElement('span');
        span.className = 'ra-place';
        span.textContent = place;
        button.appendChild(span);
      }
      button.addEventListener('click', function () {
        chosenId = c.id;
        orgInput.value = c.name;
        clearList();
        status.textContent = 'Selected: ' + c.name + (place ? ', ' + place : '') + '. Edit the name to choose again.';
        orgInput.focus();
      });
      list.appendChild(button);
    });
    list.hidden = false;
  }

  function search() {
    var q = orgInput.value.trim();
    if (q.length < searchMin) { clearList(); status.textContent = ''; return; }
    var seq = ++searchSeq;
    fetch(base + '/companies', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ q: q })
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        return { status: resp.status, data: data };
      });
    }).then(function (result) {
      if (seq !== searchSeq) return;       // a newer search is under way
      if (result.status === 200 && result.data.companies) { renderSuggestions(result.data.companies); return; }
      clearList();
      status.textContent = result.status === 410 ? '' : (result.data.error || '');
    }).catch(function () { /* the typed name still works */ });
  }

  if (orgInput) {
    orgInput.addEventListener('input', function () {
      chosenId = '';                       // typing again forgets the earlier choice
      clearTimeout(timer);
      timer = setTimeout(search, 300);
    });
  }

  // Radios: "None of these" opens the name field; a match closes it.
  Array.prototype.forEach.call(radios(), function (r) {
    r.addEventListener('change', function () {
      var none = selectedRadio() === 'none';
      searchWrap.hidden = !none;
      if (none && orgInput) orgInput.focus();
    });
  });

  // "Finish your request" no longer applies once it is sent or the link is dead.
  function closeForm() {
    form.hidden = true;
    el('fnHeader').hidden = true;
  }

  function gone() {
    closeForm();
    el('fnGone').hidden = false;
    el('fnGone').focus();
  }

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    errorBox.hidden = true;
    var name = el('fnName').value.trim();
    var title = el('fnTitle').value.trim();
    if (!name) { showError('Enter your name.', 'fnName'); return; }

    var organization;
    var pick = selectedRadio();
    if (hasSuggestions && pick && pick !== 'none') {
      organization = { kind: 'matched', company_id: pick };
    } else if (chosenId) {
      organization = { kind: 'matched', company_id: chosenId };
    } else {
      var typed = orgInput ? orgInput.value.trim() : '';
      if (hasSuggestions && !pick) { showError('Choose one of the organizations, or None of these.'); return; }
      if (!typed) { showError('Choose your organization or type its name.', 'fnOrg'); return; }
      organization = { kind: 'new', name: typed };
    }

    submit.disabled = true;
    fetch(base, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name: name,
        job_title: title,
        group: el('fnGroup').value,
        purpose: el('fnPurpose').value.trim(),
        wording_version: card.getAttribute('data-wording-version'),
        organization: organization,
        opt_in: el('fnUpdates').checked
      })
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        return { status: resp.status, data: data };
      });
    }).then(function (result) {
      if (result.status === 200 && result.data.ok) {
        closeForm();
        el('fnDone').hidden = false;
        el('fnDone').focus();
        return;
      }
      if (result.status === 410) { gone(); return; }
      showError(result.data.error || 'We could not send your request. Please try again.');
      submit.disabled = false;
    }).catch(function () {
      showError('We could not reach the site. Check your connection and try again.');
      submit.disabled = false;
    });
  });
})();
