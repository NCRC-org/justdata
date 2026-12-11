/* Support chat widget (partials/_support_chat.html, main/support/blueprint.py).
 * Polls GET /support/chat while the panel is open: every 3 seconds while the user is waiting for an answer (their
 * message is the last one), every 8 seconds otherwise, and every 2 minutes while the panel is closed or the tab is in
 * the background. A dot on the button marks a staff reply the user hasn't seen. No websockets. Text is set with
 * textContent, never HTML. */
(function () {
    'use strict';

    var WAITING_POLL_MS = 3000;   // panel open and the last message is the user's
    var OPEN_POLL_MS = 8000;      // panel open, nothing pending
    var CLOSED_POLL_MS = 120000;
    var SEEN_KEY = 'jdSupportChatSeen';
    // Staff answer 9 am to 5 pm Eastern, Monday through Friday. The check uses the visitor's clock converted to
    // Eastern time, so it is right wherever they are. Holidays are not tracked.
    var STAFFED_FROM = 9 * 60;
    var STAFFED_UNTIL = 17 * 60;

    var root = document.getElementById('supportChat');
    if (!root) { return; }
    var endpoint = root.getAttribute('data-endpoint');
    var toggle = document.getElementById('supportChatToggle');
    var panel = document.getElementById('supportChatPanel');
    var closeBtn = document.getElementById('supportChatClose');
    var log = document.getElementById('supportChatLog');
    var note = document.getElementById('supportChatNote');
    var form = document.getElementById('supportChatForm');
    var input = document.getElementById('supportChatInput');
    var sendBtn = document.getElementById('supportChatSend');
    var statusEl = document.getElementById('supportChatStatus');
    var dot = document.getElementById('supportChatDot');
    var hoursLine = document.getElementById('supportChatHours');
    var awayBox = document.getElementById('supportChatAway');
    var awayWhy = document.getElementById('supportChatAwayWhy');
    var feedbackBtn = document.getElementById('supportChatFeedback');

    var timer = null;
    var lastRendered = '';
    var latestStaffAt = '';
    var waitingForStaff = false;

    function isOpen() { return !panel.hidden; }

    // Closed days (holidays and temporary closures) come from the server as {"2026-12-25": "Staff are out for ..."}.
    var closures = {};
    try { closures = JSON.parse(root.getAttribute('data-closures') || '{}') || {}; } catch (e) { closures = {}; }
    var DEFAULT_AWAY = 'Staff are away right now.';

    // {staffed: true} from 9:00 to 16:59 Eastern, Monday through Friday except closed days; otherwise {staffed: false, why: sentence}.
    function hoursState(now) {
        try {
            var parts = new Intl.DateTimeFormat('en-US', {
                timeZone: 'America/New_York', weekday: 'short', year: 'numeric', month: '2-digit', day: '2-digit',
                hour: 'numeric', minute: 'numeric', hourCycle: 'h23'
            }).formatToParts(now || new Date());
            var got = {};
            parts.forEach(function (p) { got[p.type] = p.value; });
            var key = got.year + '-' + got.month + '-' + got.day;
            if (closures[key]) { return { staffed: false, why: closures[key] }; }
            if (got.weekday === 'Sat' || got.weekday === 'Sun') { return { staffed: false, why: DEFAULT_AWAY }; }
            var minutes = (parseInt(got.hour, 10) % 24) * 60 + parseInt(got.minute, 10);
            return { staffed: minutes >= STAFFED_FROM && minutes < STAFFED_UNTIL, why: DEFAULT_AWAY };
        } catch (e) {
            return { staffed: true };   // if the browser can't tell, show the ordinary hours line and do not claim staff are away
        }
    }

    function showHours() {
        var state = hoursState();
        var away = !state.staffed;
        if (awayWhy) { awayWhy.textContent = away ? state.why : DEFAULT_AWAY; }
        if (hoursLine) { hoursLine.hidden = away; }
        if (awayBox) { awayBox.hidden = !away; }
        if (feedbackBtn) { feedbackBtn.hidden = !(away && document.getElementById('eaFeedback')); }
    }

    if (feedbackBtn) {
        feedbackBtn.addEventListener('click', function () {
            var dlg = document.getElementById('eaFeedback');
            if (dlg && typeof dlg.showModal === 'function' && !dlg.open) { dlg.showModal(); }
        });
    }

    function setStatus(text, isError) {
        statusEl.textContent = text || '';
        statusEl.classList.toggle('is-error', !!isError);
    }

    function render(messages) {
        var key = JSON.stringify(messages);
        if (key === lastRendered) { return; }
        lastRendered = key;
        var nodes = log.querySelectorAll('.support-chat-msg');
        for (var i = 0; i < nodes.length; i++) { nodes[i].remove(); }
        latestStaffAt = '';
        waitingForStaff = messages.length > 0 && messages[messages.length - 1].sender !== 'staff';
        messages.forEach(function (m) {
            var div = document.createElement('div');
            div.className = 'support-chat-msg support-chat-msg--' + (m.sender === 'staff' ? 'staff' : 'user');
            var who = document.createElement('span');
            who.className = 'support-chat-who';
            who.textContent = m.sender === 'staff' ? (m.name || 'NCRC staff') : 'You';
            div.appendChild(who);
            div.appendChild(document.createTextNode(m.text));
            log.appendChild(div);
            if (m.sender === 'staff' && m.at && m.at > latestStaffAt) { latestStaffAt = m.at; }
        });
        log.scrollTop = log.scrollHeight;
    }

    function updateDot() {
        var seen = '';
        try { seen = window.localStorage.getItem(SEEN_KEY) || ''; } catch (e) { seen = ''; }
        if (isOpen() && latestStaffAt) {
            try { window.localStorage.setItem(SEEN_KEY, latestStaffAt); } catch (e) { /* private mode */ }
            seen = latestStaffAt;
        }
        dot.hidden = !(latestStaffAt && latestStaffAt > seen);
    }

    function schedule() {
        if (timer) { clearTimeout(timer); }
        var fast = isOpen() && !document.hidden;
        timer = setTimeout(poll, fast ? (waitingForStaff ? WAITING_POLL_MS : OPEN_POLL_MS) : CLOSED_POLL_MS);
    }

    function poll() {
        // ?v=1 tells the server this page is being looked at (tab visible), so it does not email about a reply.
        fetch(endpoint + (document.hidden ? '' : '?v=1'), { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
            .then(function (r) {
                if (r.status === 401 || r.status === 404) { root.hidden = true; return null; }
                return r.ok ? r.json() : null;
            })
            .then(function (data) {
                if (data && data.messages) { render(data.messages); updateDot(); }
                if (!root.hidden) { schedule(); }
            })
            .catch(function () { schedule(); });
    }

    function open() {
        panel.hidden = false;
        toggle.setAttribute('aria-expanded', 'true');
        showHours();
        updateDot();
        input.focus();
        poll();
    }

    function close() {
        panel.hidden = true;
        toggle.setAttribute('aria-expanded', 'false');
        schedule();
    }

    // Coming back to the tab: check right away instead of waiting out the slow interval.
    document.addEventListener('visibilitychange', function () { if (!document.hidden && isOpen()) { poll(); } });

    toggle.addEventListener('click', function () { if (isOpen()) { close(); } else { open(); } });
    closeBtn.addEventListener('click', close);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && isOpen()) { close(); } });

    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
    });

    form.addEventListener('submit', function (e) {
        e.preventDefault();
        var text = input.value.trim();
        if (!text) { return; }
        sendBtn.disabled = true;
        setStatus('Sending...');
        fetch(endpoint, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
            body: JSON.stringify({ text: text, page_url: window.location.href })
        })
            .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
            .then(function (res) {
                if (!res.ok) { setStatus(res.data.error || 'Your message did not go through.', true); return; }
                input.value = '';
                setStatus('Sent. We will reply here.');
                render(res.data.messages || []);
                schedule();
            })
            .catch(function () { setStatus('Your message did not go through. Check your connection.', true); })
            .then(function () { sendBtn.disabled = false; });
    });

    showHours();
    if (note) { note.hidden = false; }
    if (window.lucide && window.lucide.createIcons) { window.lucide.createIcons(); }
    poll();
})();
