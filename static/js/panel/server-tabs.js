// The server tabs at the top of the page, shown when the user can see
// several servers. Each tab's dot follows its server's state, refreshed with
// the status of the server shown.

import { t } from '../i18n.js';
import { onStatus } from './status.js';

const STATES = { online: 'status.online', offline: 'status.offline', updating: 'status.updating' };

function stateOf(server) {
  return server.running ? 'online' : server.updating ? 'updating' : 'offline';
}

function render(servers) {
  servers.forEach(server => {
    const tab = document.querySelector(`[data-server-tab="${CSS.escape(server.id)}"]`);
    if (!tab) return;
    const state = stateOf(server);
    tab.dataset.state = state;
    tab.title = `${server.name} — ${t(STATES[state])}`;
    tab.querySelector('.server-tab-name').textContent = server.name;
    tab.querySelector('[data-server-tab-state]').textContent = t(STATES[state]);
  });
}

async function refresh() {
  try {
    const r = await fetch('/api/servers');
    if (!r.ok) return;
    render((await r.json()).servers);
  } catch (e) {
    // The status card already reports connection errors.
  }
}

export function initServerTabs() {
  if (!document.querySelector('.server-tabs')) return;
  onStatus(refresh);
}
