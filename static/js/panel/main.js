// Entry point of the panel page. Only the cards the user can see are on the
// page (templates/index.html), and only their scripts are started. Without
// a server to show, the page only has the panel-wide menus.

import { initLanguageSwitch } from '../i18n.js';
import { initChanges } from './changes.js';
import { initConfigEditor } from './config-editor.js';
import { initGameplay } from './gameplay.js';
import { initLogHistory } from './log-history.js';
import { initLogViewer } from './logs.js';
import { initMetrics } from './metrics.js';
import { initMods } from './mods.js';
import { initPasswordToggles } from './password-toggle.js';
import { fetchPersistence, initPersistence } from './persistence.js';
import { initPlayers } from './players.js';
import { initServerConfig } from './server-config.js';
import { initServerControl } from './server-control.js';
import { initServerMenu } from './server-menu.js';
import { initServerTabs } from './server-tabs.js';
import { initSettings } from './settings.js';
import { fetchStatus, startCountdown } from './status.js';
import { can, server, user } from './user.js';
import { initUsers } from './users.js';

async function doLogout() {
  await fetch('/logout', { method: 'POST' });
  window.location.href = '/login';
}

function initServer() {
  const readsStatus = can('CAN_READ_SERVER_STATUS');
  const readsConfig = can('CAN_READ_SERVER_CONFIG');

  if (readsStatus) initMetrics();
  if (can('CAN_READ_LOGS')) initLogViewer();

  // Status listeners run in registration order, top of the page first.
  if (readsStatus) initServerControl();
  if (readsConfig) {
    initServerConfig();
    initGameplay();
    initMods();
    initPersistence();
  }
  if (can('CAN_EDIT_CONFIG_FILE')) initConfigEditor();
  if (can('CAN_READ_LOGS')) initLogHistory();
  // Also fills the player count of the status card.
  if (readsStatus) initPlayers();
  initServerTabs();

  initChanges();
  if (can('CAN_MAINTAIN_SERVER')) initServerMenu();

  if (readsStatus) {
    fetchStatus().then(() => {
      if (readsConfig) fetchPersistence();
      startCountdown();
    });
  }
}

if (server) initServer();
document.getElementById('btn-logout').addEventListener('click', doLogout);
if (user.root) initUsers();
if (can('CAN_MANAGE_PANEL_SETTINGS')) initSettings();
initLanguageSwitch();
initPasswordToggles();

// PWA — service worker registration
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/service-worker.js')
      .catch(err => console.log('SW error:', err));
  });
}
