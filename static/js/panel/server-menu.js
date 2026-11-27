// Server menu, opened from the header: updating the server install with
// SteamCMD, and force stop for a server that a normal stop doesn't reach.
// Both can leave the server unavailable for a while, so they're kept off the
// page.

import { locale, t } from '../i18n.js';
import { postJson, serverApi } from './api.js';
import { setBusy, setLog } from './activity.js';
import { fetchStatus, onStatus } from './status.js';
import { server } from './user.js';

const POLL_MS = 2000;

const $ = id => document.getElementById(id);

let timer = null;
// Whether the last state seen had an update running, to report its end once.
let wasRunning = false;
// The servers the update is for: every server runs from the same install.
let updatedServers = [];

function fmtDate(epochSeconds) {
  return new Date(epochSeconds * 1000).toLocaleString(locale);
}

function resultMessage(d) {
  if (d.result === 'success') {
    if (!d.build_after) return t('update.done');
    if (d.build_before && d.build_before !== d.build_after) {
      return t('update.done_updated', { before: d.build_before, after: d.build_after });
    }
    return t('update.done_current', { build: d.build_after });
  }
  if (d.result === 'timeout') return t('update.timeout');
  return d.exit_code == null ? t('update.failed_to_run') : t('update.failed', { code: d.exit_code });
}

function showResult(id, message, type) {
  const box = $(id);
  box.textContent = message;
  box.className = 'update-result' + (type ? ' ' + type : '');
  box.hidden = !message;
}

function render(d) {
  $('update-installed').textContent = d.installed
    ? t('update.installed', {
      build: d.installed.build_id,
      date: d.installed.updated_at ? fmtDate(d.installed.updated_at) : '—',
    })
    : t('update.not_installed');

  updatedServers = d.servers;
  const blocked = d.running ? '' : d.blocked;
  $('btn-update').disabled = d.running || Boolean(d.blocked);
  $('update-validate').disabled = d.running;
  $('update-blocked').textContent = blocked;
  $('update-blocked').hidden = !blocked;

  if (d.running) {
    showResult('update-result', t('update.running_since', { time: fmtDate(d.started_at) }), '');
  } else if (d.result) {
    showResult('update-result', resultMessage(d), d.result === 'success' ? 'ok' : 'error');
  }

  // Follow the last line, unless the output was scrolled up to read it.
  const output = $('update-output');
  const follow = output.hidden || output.scrollTop + output.clientHeight >= output.scrollHeight - 4;
  output.textContent = d.output.join('\n');
  output.hidden = d.output.length === 0;
  if (follow) output.scrollTop = output.scrollHeight;
}

// Polls while an update runs, whether this page started it or not.
async function refresh() {
  clearTimeout(timer);
  timer = null;
  let d;
  try {
    const r = await fetch(serverApi('/update'));
    if (r.status === 401) { window.location.href = '/login'; return; }
    d = await r.json();
  } catch (e) {
    return;
  }
  render(d);
  if (wasRunning && !d.running) {
    setLog(resultMessage(d), d.result === 'success' ? 'ok' : 'error');
    fetchStatus();
  }
  wasRunning = d.running;
  if (d.running) timer = setTimeout(refresh, POLL_MS);
}

async function startUpdate() {
  const question = updatedServers.length > 1
    ? t('update.confirm_shared', { servers: updatedServers.join(', ') })
    : t('update.confirm', { server: server.name });
  if (!confirm(question)) return;
  $('btn-update').disabled = true;
  try {
    const d = await (await postJson(serverApi('/update'), { validate: $('update-validate').checked })).json();
    if (d.ok) {
      setLog(t('update.started'), 'info');
    } else {
      showResult('update-result', t('common.error', { error: d.error || t('common.unknown') }), 'error');
    }
  } catch (e) {
    showResult('update-result', t('common.connection_error'), 'error');
  }
  await refresh();
  fetchStatus();
}

async function forceStop() {
  if (!confirm(t('controls.confirm_force_stop', { server: server.name }))) return;
  setBusy(true);
  setLog(t('controls.force_stopping'), 'info');
  showResult('force-stop-result', t('controls.force_stopping'), '');
  try {
    const d = await (await postJson(serverApi('/force-stop'), {})).json();
    const message = d.ok ? d.message : t('common.error', { error: d.error || t('common.unknown') });
    setLog(message, d.ok ? 'ok' : 'error');
    showResult('force-stop-result', message, d.ok ? 'ok' : 'error');
    await fetchStatus();
  } catch (e) {
    setLog(t('common.connection_error'), 'error');
    showResult('force-stop-result', t('common.connection_error'), 'error');
  }
  setBusy(false);
}

export function initServerMenu() {
  const dialog = $('server-dialog');

  $('btn-server-menu').addEventListener('click', () => {
    showResult('force-stop-result', '', '');
    dialog.showModal();
    refresh();
  });
  dialog.querySelectorAll('[data-dialog-close]').forEach(btn => {
    btn.addEventListener('click', () => dialog.close());
  });
  // A click on the dialog itself, outside its content, is on the backdrop.
  dialog.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
  });

  $('btn-update').addEventListener('click', startUpdate);
  $('btn-force-stop').addEventListener('click', forceStop);

  onStatus(d => {
    if (d.updating && !timer) refresh();
  });
}
