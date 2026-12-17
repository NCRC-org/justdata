/**
 * The Access column on /admin/users: end date, level, source and reason from the person's access grant, and
 * Extend, End now and Change level. Each change posts JSON to /admin/access-grants/<action> with what this page
 * showed (the end date or the level); a change made by someone else in the meantime is refused and the page says
 * to reload. Text from the server goes into the page through escapeHtml.
 *
 * Expects the page to define allUsers, filterAndRenderUsers, GRANT_LEVELS and GRANT_LENGTHS.
 */

function grantText(text) {
    return escapeHtml(text == null ? '' : String(text));
}

function grantOptions(items, selected, label) {
    return items.map(item => {
        const value = item.key !== undefined ? item.key : item;
        const text = label(item);
        return `<option value="${grantText(value)}"${value === selected ? ' selected' : ''}>${grantText(text)}</option>`;
    }).join('');
}

function grantControls(user, grant) {
    const email = grantText(user.email);
    const ends = grant.ends_epoch === null || grant.ends_epoch === undefined ? '' : grant.ends_epoch;
    const history = grant.history.map(h =>
        `<li>${grantText(h.when)}: ${grantText(h.text)}${h.who ? ' (' + grantText(h.who) + ')' : ''}</li>`).join('');
    return `
    <details>
        <summary>Change access</summary>
        <div class="grant-controls" data-email="${email}" data-ends="${ends}" data-level="${grantText(grant.level)}">
            <div class="grant-row">
                <label class="visually-hidden" for="ext-${grantText(user.uid)}">Extend by</label>
                <select id="ext-${grantText(user.uid)}" data-grant-days>${grantOptions(GRANT_LENGTHS, 90, d => d + ' days')}</select>
                <button type="button" class="btn btn-secondary btn-sm" data-grant-act="extend">Extend</button>
            </div>
            <div class="grant-row">
                <label class="visually-hidden" for="lvl-${grantText(user.uid)}">Level</label>
                <select id="lvl-${grantText(user.uid)}" data-grant-level>${grantOptions(GRANT_LEVELS, grant.level, l => l.label)}</select>
                <button type="button" class="btn btn-secondary btn-sm" data-grant-act="level">Change level</button>
            </div>
            <div class="grant-row">
                <button type="button" class="btn btn-danger btn-sm" data-grant-act="end">End now</button>
            </div>
            <p class="grant-status" role="status" aria-live="polite" data-grant-status></p>
            <ul class="grant-history">${history}</ul>
        </div>
    </details>`;
}

function accessCell(user) {
    const grant = user.grant;
    if (!grant) {
        return `<div class="grant-cell"><p>${user.accessSource ? 'Source: ' + grantText(user.accessSource) : 'No access on record'}</p></div>`;
    }
    const when = grant.active ? `Active until ${grantText(grant.ends)}` : `${grantText(grant.state_label)} ${grantText(grant.ends)}`;
    return `
    <div class="grant-cell">
        <p class="${grant.active ? '' : 'grant-ended'}"><strong>${when}</strong></p>
        ${grant.box_pending ? '<p class="grant-ended"><strong>HubSpot was not updated. Uncheck JustData Authorized there.</strong></p>' : ''}
        <p>Level: ${grantText(grant.level_label)}</p>
        <p>Source: ${grantText(user.accessSource || 'Access grant')}</p>
        <p class="grant-reason">Reason: ${grantText(grant.reason)}</p>
        ${grantControls(user, grant)}
    </div>`;
}

function grantRequestBody(action, box) {
    const body = { email: box.getAttribute('data-email') };
    if (action === 'extend') {
        body.days = parseInt(box.querySelector('[data-grant-days]').value, 10);
        body.expect_ends_at = parseInt(box.getAttribute('data-ends'), 10);
    } else if (action === 'end') {
        body.expect_ends_at = parseInt(box.getAttribute('data-ends'), 10);
    } else {
        body.level = box.querySelector('[data-grant-level]').value;
        body.expect_level = box.getAttribute('data-level');
    }
    return body;
}

// The table is redrawn after a change, so the message goes on the person's new row.
function showGrantMessage(email, text) {
    const box = Array.from(document.querySelectorAll('.grant-controls')).find(b => b.getAttribute('data-email') === email);
    const status = box && box.querySelector('[data-grant-status]');
    if (status) { status.textContent = text; }
}

async function changeGrant(button) {
    const box = button.closest('.grant-controls');
    const status = box.querySelector('[data-grant-status]');
    const action = button.getAttribute('data-grant-act');
    if (action === 'end' && button.getAttribute('data-confirming') !== 'yes') {
        button.setAttribute('data-confirming', 'yes');
        button.textContent = 'Confirm end now';
        status.textContent = 'This ends their access within about five minutes and unchecks JustData Authorized in HubSpot. Select Confirm end now to continue.';
        return;
    }
    button.disabled = true;
    try {
        const resp = await fetch(`/admin/access-grants/${action}`, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
            body: JSON.stringify(grantRequestBody(action, box))
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.ok && data.ok) {
            const user = allUsers.find(u => u.email === box.getAttribute('data-email'));
            if (user) { user.grant = data.grant; }
            filterAndRenderUsers();
            if (data.hubspot) { showGrantMessage(box.getAttribute('data-email'), data.hubspot); }
            return;
        }
        status.textContent = data.error || 'Something went wrong. Try again in a moment.';
    } catch (e) {
        status.textContent = 'Something went wrong. Check your connection and try again.';
    }
    button.disabled = false;
}

document.addEventListener('click', function (event) {
    const button = event.target instanceof Element ? event.target.closest('[data-grant-act]') : null;
    if (button) { changeGrant(button); }
});
