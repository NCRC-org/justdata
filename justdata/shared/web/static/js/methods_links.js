/* Back button for the "Methods:" links under report tables (Jay, 2026-12-11).
 *
 * Clicking one of those links jumps down to a heading in the methods. This remembers exactly where the reader was and
 * shows a small "Back to <the table they were reading>" button that returns them there. It works for any link that
 * points at a #methods- heading from outside the methods, so it follows whatever table the reader clicked from.
 * The button hides itself when they scroll back to that spot, when they use it, or when they press Esc.
 * No dependencies; text is set with textContent. */
(function () {
    'use strict';

    var FAR = 300;      // pixels away from the saved spot that count as "left it"
    var NEAR = 120;     // pixels from the saved spot that count as "back"
    var saved = null;   // {y, top, link, away}
    var button = null, text = null, ticking = false;

    function build() {
        button = document.createElement('button');
        button.type = 'button';
        button.className = 'app-methods-back';
        button.hidden = true;
        var arrow = document.createElement('span');
        arrow.setAttribute('aria-hidden', 'true');
        arrow.textContent = '← ';
        text = document.createElement('span');
        button.appendChild(arrow);
        button.appendChild(text);
        button.addEventListener('click', goBack);
        document.body.appendChild(button);
    }

    // The nearest heading above the link, in document order, outside the methods: the table the reader was looking at.
    function labelFor(link) {
        var headings = document.querySelectorAll('h3, h4');
        var found = '';
        for (var i = 0; i < headings.length; i++) {
            var h = headings[i];
            if (h.closest('.app-methods-body')) { continue; }
            if (h.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING) { found = (h.textContent || '').replace(/\s+/g, ' ').trim(); }
            else { break; }
        }
        return found.length > 70 ? found.slice(0, 67) + '...' : found;
    }

    // Where the reader is, read before anything else reacts to the click: the page scroll and how far below the top of
    // the screen the link sits. The link's place is what the return uses, because a page whose layout moves while the
    // reader is in the methods (lazy charts, tables that finish rendering) makes a saved pixel count land elsewhere.
    function spot(link) {
        var rect = link.getBoundingClientRect ? link.getBoundingClientRect() : { top: 0 };
        return { y: window.pageYOffset, top: rect.top };
    }

    function show(link, where) {
        if (!button) { build(); }
        saved = { y: where.y, top: where.top, link: link, away: false };
        var label = labelFor(link);
        text.textContent = label ? 'Back to ' + label : 'Back to where you were';
        button.hidden = false;
    }

    function hide() {
        if (button) { button.hidden = true; }
        saved = null;
    }

    function goBack() {
        if (!saved) { return; }
        var s = saved;
        hide();
        var y = s.y;
        if (s.link && s.link.isConnected !== false && s.link.getBoundingClientRect && typeof s.top === 'number') {
            y = Math.max(0, Math.round(s.link.getBoundingClientRect().top + window.pageYOffset - s.top));
        }
        window.scrollTo({ top: y, left: 0, behavior: 'instant' });
        if (window.history && history.replaceState) { history.replaceState(null, '', location.pathname + location.search); }
        if (s.link && s.link.focus) { s.link.focus({ preventScroll: true }); }
    }

    // Capture phase: the spot is read before any other handler on the page can move it.
    document.addEventListener('click', function (e) {
        var a = e.target.closest ? e.target.closest('a[href^="#methods-"]') : null;
        if (!a || a.closest('.app-methods-body')) { return; }   // jumps within the methods do not need a way back
        show(a, spot(a));
    }, true);

    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && saved) { hide(); }
    });

    window.addEventListener('scroll', function () {
        if (!saved || ticking) { return; }
        ticking = true;
        window.requestAnimationFrame(function () {
            ticking = false;
            if (!saved) { return; }
            var d = Math.abs(window.pageYOffset - saved.y);
            if (d > FAR) { saved.away = true; }
            else if (saved.away && d < NEAR) { hide(); }
        });
    }, { passive: true });
})();
