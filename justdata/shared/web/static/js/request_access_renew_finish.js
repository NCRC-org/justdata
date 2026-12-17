/**
 * Renewal questions (/request-access/finish/<token> for a renewal). The address holds a token, so this script
 * only posts back to the same path. Text from the server is only ever put in the page with textContent.
 */
(function () {
  'use strict';

  var form = document.getElementById('renewForm');
  if (!form) return;

  var errorBox = document.getElementById('rnError');
  var submit = document.getElementById('rnSubmit');
  var nowAtWrap = document.getElementById('rnNowAtWrap');
  var base = window.location.pathname.replace(/\/+$/, '');

  function showError(text, focusId) {
    errorBox.textContent = text;
    errorBox.hidden = false;
    var el = focusId && document.getElementById(focusId);
    if (el) el.focus();
  }

  function stillThere() {
    var chosen = form.querySelector('input[name="still_there"]:checked');
    return chosen ? chosen.value : '';
  }

  form.addEventListener('change', function (event) {
    if (event.target && event.target.name === 'still_there') nowAtWrap.hidden = stillThere() !== 'no';
  });

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    errorBox.hidden = true;
    var still = stillThere();
    var usedFor = document.getElementById('rnUsedFor').value.trim();
    var needs = document.getElementById('rnNeeds').value.trim();
    if (!still) { showError('Say whether you still work there.'); form.querySelector('input[name="still_there"]').focus(); return; }
    if (!usedFor) { showError('Tell us what you have used JustData for.', 'rnUsedFor'); return; }
    if (!needs) { showError('Tell us what you need next.', 'rnNeeds'); return; }
    submit.disabled = true;
    fetch(base, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        still_there: still === 'yes',
        now_at: document.getElementById('rnNowAt').value.trim(),
        used_for: usedFor,
        needs_next: needs
      })
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) { return { status: resp.status, data: data }; });
    }).then(function (result) {
      var gone = document.getElementById('rnGone');
      var done = document.getElementById('rnDone');
      if (result.status === 200 && result.data.ok) {
        form.hidden = true; done.hidden = false; done.focus(); return;
      }
      if (result.status === 410) {
        form.hidden = true; gone.hidden = false; gone.focus(); return;
      }
      showError(result.data.error || 'We could not send your request. Please try again.');
      submit.disabled = false;
    }).catch(function () {
      showError('We could not reach the site. Check your connection and try again.');
      submit.disabled = false;
    });
  });
})();
