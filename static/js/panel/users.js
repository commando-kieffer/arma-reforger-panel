// Users menu (root only): the people who logged in with a login system, and
// the capabilities each one holds, panel-wide and on each server: a grid
// with a row per capability and a column per server. A capability comes
// with the ones it requires on the same server: ticking it ticks them, and
// unticking one unticks what needs it.

import { locale, t, tn } from '../i18n.js';
import { postJson } from './api.js';
import { escHtml } from './format.js';

const $ = id => document.getElementById(id);

let catalog = [];  // [{ name, requires, sensitive, scope }], in the server's order
let servers = [];  // [{ id, name }]
let pending = false;

function fmtDate(epochSeconds) {
  return epochSeconds ? new Date(epochSeconds * 1000).toLocaleString(locale) : '—';
}

function showError(message) {
  $('users-error').textContent = message;
  $('users-error').hidden = !message;
}

function describe(capability) {
  const requires = capability.requires.length
    ? ' ' + t('users.requires', { names: capability.requires.join(', ') }) : '';
  const sensitive = capability.sensitive
    ? ` <span class="badge badge--sensitive">${t('users.sensitive')}</span>` : '';
  return `
    <span class="capability-text">
      <code>${escHtml(capability.name)}</code>${sensitive}
      <span class="capability-desc">${escHtml(t('capabilities.' + capability.name) + requires)}</span>
    </span>`;
}

function renderPanel(user) {
  const rows = catalog.filter(c => c.scope === 'panel').map(c => `
    <label class="capability">
      <input type="checkbox" data-scope="panel" value="${escHtml(c.name)}"${user.panel.includes(c.name) ? ' checked' : ''} />
      ${describe(c)}
    </label>`);
  return `
    <h4 class="capability-group">${t('users.panel')}</h4>
    <div class="capability-list">${rows.join('')}</div>`;
}

function renderServers(user) {
  const head = servers.map(s =>
    `<th scope="col" class="capability-server" title="${escHtml(s.name)}"><span>${escHtml(s.name)}</span></th>`).join('');
  const rows = catalog.filter(c => c.scope === 'server').map(c => {
    const cells = servers.map(s => {
      const held = (user.servers[s.id] || []).includes(c.name);
      const label = `${c.name} — ${s.name}`;
      return `<td><input type="checkbox" data-server="${escHtml(s.id)}" value="${escHtml(c.name)}"
        aria-label="${escHtml(label)}" title="${escHtml(label)}"${held ? ' checked' : ''} /></td>`;
    }).join('');
    return `<tr><th scope="row">${describe(c)}</th>${cells}</tr>`;
  });
  return `
    <h4 class="capability-group">${t('users.servers')}</h4>
    <div class="capability-table-wrap">
      <table class="capability-table">
        <thead><tr><th scope="col">${t('users.capability')}</th>${head}</tr></thead>
        <tbody>${rows.join('')}</tbody>
      </table>
    </div>`;
}

function meta(user) {
  const provider = user.provider_label || t('users.provider_missing');
  const counts = servers.length > 1
    ? servers.map(s => `${s.name}: ${tn('users.count', (user.servers[s.id] || []).length)}`)
    : [tn('users.count', (user.servers[servers[0]?.id] || []).length)];
  return [t('users.meta', { provider, date: fmtDate(user.last_login_at) }), ...counts].join(' · ');
}

function renderUser(user, open) {
  return `
    <details class="user-entry" data-user="${escHtml(user.key)}" data-name="${escHtml(user.name)}"${open ? ' open' : ''}>
      <summary>
        <span class="user-name">${escHtml(user.name)}</span>
        <span class="user-meta">${escHtml(meta(user))}</span>
      </summary>
      <div class="user-capabilities">
        ${renderPanel(user)}
        ${renderServers(user)}
      </div>
      <div class="card-actions">
        <button type="button" class="btn btn-solid btn-sm" data-user-save>${t('users.save')}</button>
        <button type="button" class="btn btn-danger btn-sm" data-user-remove>${t('users.remove')}</button>
      </div>
    </details>`;
}

async function load(openKey) {
  showError('');
  const r = await fetch('/api/users');
  if (r.status === 401) { window.location.href = '/login'; return; }
  const d = await r.json();
  if (!d.ok) { showError(t('users.load_failed', { error: d.error || t('common.unknown') })); return; }
  catalog = d.capabilities;
  servers = d.servers;
  $('users-no-providers').hidden = d.providers.length > 0;
  $('users-list').innerHTML = d.users.length
    ? d.users.map(user => renderUser(user, user.key === openKey)).join('')
    : `<div class="mods-placeholder is-empty">${t('users.empty')}</div>`;
}

// The checkboxes `box` is ticked or unticked with: those of the same server,
// or the panel-wide ones.
function groupOf(entry, box) {
  const selector = box.dataset.server !== undefined
    ? `input[data-server="${CSS.escape(box.dataset.server)}"]`
    : 'input[data-scope="panel"]';
  return new Map([...entry.querySelectorAll(selector)].map(b => [b.value, b]));
}

// Keeps each ticked capability with what it requires.
function followRequirements(entry, box) {
  const boxes = groupOf(entry, box);
  if (box.checked) {
    const todo = [box.value];
    while (todo.length) {
      const next = todo.pop();
      const capability = catalog.find(c => c.name === next);
      (capability ? capability.requires : []).forEach(name => {
        const required = boxes.get(name);
        if (required && !required.checked) { required.checked = true; todo.push(name); }
      });
    }
    return;
  }
  // Requirements come first in the catalog: one pass unticks the whole chain.
  catalog.forEach(capability => {
    const dependent = boxes.get(capability.name);
    if (dependent && dependent.checked && capability.requires.some(name => !boxes.get(name)?.checked)) {
      dependent.checked = false;
    }
  });
}

// Ignores clicks while a request is running, so an action can't be sent twice.
async function run(action) {
  if (pending) return;
  pending = true;
  try {
    await action();
  } catch (e) {
    showError(t('common.connection_error'));
  } finally {
    pending = false;
  }
}

function ticked(entry, selector) {
  return [...entry.querySelectorAll(`${selector}:checked`)].map(b => b.value);
}

async function save(entry) {
  const body = {
    user: entry.dataset.user,
    panel: ticked(entry, 'input[data-scope="panel"]'),
    servers: Object.fromEntries(servers.map(s => [s.id, ticked(entry, `input[data-server="${CSS.escape(s.id)}"]`)])),
  };
  const d = await (await postJson('/api/users/capabilities', body)).json();
  if (!d.ok) { showError(t('common.error', { error: d.error || t('common.unknown') })); return; }
  await load(entry.dataset.user);
}

async function remove(entry) {
  if (!confirm(t('users.confirm_remove', { name: entry.dataset.name }))) return;
  const d = await (await postJson('/api/users/delete', { user: entry.dataset.user })).json();
  if (!d.ok) { showError(t('common.error', { error: d.error || t('common.unknown') })); return; }
  await load();
}

export function initUsers() {
  const dialog = $('users-dialog');

  $('btn-users').addEventListener('click', () => {
    dialog.showModal();
    run(() => load());
  });
  dialog.querySelectorAll('[data-dialog-close]').forEach(btn => {
    btn.addEventListener('click', () => dialog.close());
  });
  // A click on the dialog itself, outside its content, is on the backdrop.
  dialog.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
  });

  const list = $('users-list');
  list.addEventListener('change', event => {
    if (event.target.matches('input[type="checkbox"]')) {
      followRequirements(event.target.closest('.user-entry'), event.target);
    }
  });
  list.addEventListener('click', event => {
    const entry = event.target.closest('.user-entry');
    if (event.target.closest('[data-user-save]')) run(() => save(entry));
    else if (event.target.closest('[data-user-remove]')) run(() => remove(entry));
  });
}
