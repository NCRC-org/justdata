/**
 * Request access form (/request-access). The page is readable without this script; this sends the
 * form as JSON and shows the one answer, "Check your email". Nothing typed here is put in an address
 * or sent anywhere except POST to the form's endpoint (/request-access, or /request-access/renew for a renewal).
 */
(function () {
  'use strict';

  var card = document.getElementById('requestAccess');
  var form = document.getElementById('requestForm');
  if (!card || !form) return;

  var endpoint = card.getAttribute('data-endpoint') || '/request-access';
  var errorBox = document.getElementById('raError');
  var submit = document.getElementById('raSubmit');
  var done = document.getElementById('raDone');
  var widgetId = null;

  function showError(text) {
    errorBox.textContent = text;
    errorBox.hidden = false;
  }

  function resetWidget() {
    if (window.turnstile && widgetId !== null) {
      try { window.turnstile.reset(widgetId); } catch (e) { /* the widget reloads on its own */ }
    }
  }

  function startWidget() {
    var key = card.getAttribute('data-sitekey');
    if (!key || !window.turnstile) return false;
    widgetId = window.turnstile.render('#raTurnstile', { sitekey: key });
    return true;
  }

  // The Turnstile script loads deferred; wait for it without blocking the form.
  var tries = 0;
  (function waitForWidget() {
    if (startWidget() || tries++ > 50) return;
    setTimeout(waitForWidget, 200);
  })();

  function value(id) {
    var el = document.getElementById(id);
    return el ? el.value.trim() : '';
  }

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    errorBox.hidden = true;
    if (document.getElementById('raName') && !value('raName')) { showError('Enter your name.'); document.getElementById('raName').focus(); return; }
    if (!value('raEmail')) { showError(document.getElementById('raName') ? 'Enter your work email.' : 'Enter your email.'); document.getElementById('raEmail').focus(); return; }
    var tokenField = form.querySelector('[name="cf-turnstile-response"]');
    var payload = {
      name: value('raName'),
      email: value('raEmail'),
      group: value('raGroup'),
      purpose: value('raPurpose'),
      website: value('raWebsite'),
      turnstile: tokenField ? tokenField.value : ''
    };
    submit.disabled = true;
    fetch(endpoint, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        return { status: resp.status, data: data };
      });
    }).then(function (result) {
      if (result.status === 200 && result.data.ok) {
        form.hidden = true;
        done.hidden = false;
        done.focus();
        return;
      }
      showError(result.data.error || 'We could not send your request. Please try again.');
      resetWidget();
      submit.disabled = false;
    }).catch(function () {
      showError('We could not reach the site. Check your connection and try again.');
      resetWidget();
      submit.disabled = false;
    });
  });
})();
