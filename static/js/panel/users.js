// Users menu (root only): the people who logged in with a login system, and
// the capabilities each one holds. A capability comes with the ones it
// requires: ticking it ticks them, and unticking one unticks what needs it.

import { locale, t, tn } from '../i18n.js';
import { postJson } from './api.js';
import { escHtml } from './format.js';

const $ = id => document.getElementById(id);

let catalog = [];  // [{ name, requires, sensitive }], in the server's order
let pending = false;

function fmtDate(epochSeconds) {
  return epochSeconds ? new Date(epochSeconds * 1000).toLocaleString(locale) : '—';
}

function showError(message) {
  $('users-error').textContent = message;
  $('users-error').hidden = !message;
}

function renderCapability(capability, held) {
  const requires = capability.requires.length
    ? ' ' + t('users.requires', { names: capability.requires.join(', ') }) : '';
  const sensitive = capability.sensitive
    ? ` <span class="badge badge--sensitive">${t('users.sensitive')}</span>` : '';
  return `
    <label class="capability">
      <input type="checkbox" value="${escHtml(capability.name)}"${held ? ' checked' : ''} />
      <span class="capability-text">
        <code>${escHtml(capability.name)}</code>${sensitive}
        <span class="capability-desc">${escHtml(t('capabilities.' + capability.name) + requires)}</span>
      </span>
    </label>`;
}

function renderUser(user, open) {
  const provider = user.provider_label || t('users.provider_missing');
  const meta = t('users.meta', { provider, date: fmtDate(user.last_login_at) })
    + ' · ' + tn('users.count', user.capabilities.length);
  return `
    <details class="user-entry" data-user="${escHtml(user.key)}" data-name="${escHtml(user.name)}"${open ? ' open' : ''}>
      <summary>
        <span class="user-name">${escHtml(user.name)}</span>
        <span class="user-meta">${escHtml(meta)}</span>
      </summary>
      <div class="user-capabilities">
        ${catalog.map(c => renderCapability(c, user.capabilities.includes(c.name))).join('')}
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
  $('users-no-providers').hidden = d.providers.length > 0;
  $('users-list').innerHTML = d.users.length
    ? d.users.map(user => renderUser(user, user.key === openKey)).join('')
    : `<div class="mods-placeholder is-empty">${t('users.empty')}</div>`;
}

// Keeps each ticked capability with what it requires.
function followRequirements(entry, box) {
  const boxes = new Map([...entry.querySelectorAll('input[type="checkbox"]')].map(b => [b.value, b]));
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

async function save(entry) {
  const names = [...entry.querySelectorAll('input[type="checkbox"]:checked')].map(b => b.value);
  const d = await (await postJson('/api/users/capabilities', { user: entry.dataset.user, capabilities: names })).json();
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
