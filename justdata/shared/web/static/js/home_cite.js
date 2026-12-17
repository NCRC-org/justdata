/* Home page: the Copy citation button. Copies the citation text, or says to select it when the browser refuses. */
(function () {
  'use strict';
  var button = document.querySelector('[data-copy-citation]');
  var source = document.getElementById('homeCitation');
  if (!button || !source) return;
  var status = button.parentNode.querySelector('.home-copy-status');
  var timer = null;

  function say(text) {
    if (!status) return;
    status.textContent = text;
    window.clearTimeout(timer);
    timer = window.setTimeout(function () { status.textContent = ''; }, 2500);
  }
  function selectText() {
    var range = document.createRange();
    range.selectNodeContents(source);
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  button.addEventListener('click', function () {
    var text = source.textContent.trim();
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { say('Copied'); }, function () {
        selectText();
        say('Select the text to copy it.');
      });
    } else {
      selectText();
      say('Select the text to copy it.');
    }
  });
}());
