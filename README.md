# Arma Reforger Server Management Panel

A lightweight, self-hosted web panel for managing your **Arma Reforger dedicated servers** on Linux. The all-in-one installer sets up everything from scratch — SteamCMD, the game server, and the panel — on a clean Ubuntu machine, and can add further servers to the same panel.

---

## Features

- **One-command install** — sets up SteamCMD, downloads the Arma Reforger server and installs the panel automatically
- **Server control** — Start, stop and restart your server from the browser; update it with SteamCMD and force stop a server that doesn't answer a normal stop, from the Server menu
- **Real-time monitoring** — Live CPU and RAM charts updated every 3 seconds
- **Live log streaming** — Server console logs with aligned columns and colour-coded output (errors, warnings, network events)
- **Log history** — Every past server session, each downloadable as a zip of its console, error and script logs
- **Players** — Player count read from the server's A2S (Steam query) port, and the player number, name and identity ID of each connected player read over RCON when it is enabled in `config.json`, with a button to kick a player; shown as unavailable rather than guessed when the server doesn't answer
- **Mission selector** — 41 built-in missions including all vanilla and RHS — Status Quo scenarios
- **Gameplay settings** — View distances, third-person view, voice chat UI, BattlEye, join queue size and AI limit
- **Persistence** — Keep the server's save defaults, set custom autosave settings or turn saving off, and flush the session saves
- **Mod sets** — Keep several named mod lists and pick the one the server loads at its next start; add, remove or import Workshop mods in each, and delete downloaded mods from the server's disk
- **Config editor** — Edit server name, scenario, passwords, max players, server browser visibility and crossplay without touching the filesystem; changes in any card are saved together from a bar at the bottom of the page
- **config.json editor** — Edit the whole `config.json` for the settings the cards don't cover (ACE settings, for example), checked as you type before it can be saved
- **Several servers** — Run more than one server on the machine from the same install, each in its own tab of the panel; `install.sh --add-server` adds the next one
- **Users** — Log in with your own login system (OAuth2, e.g. a XenForo forum) besides the root password, with capabilities set by root for each user and each server
- **PWA support** — Installable as a native app on Android and iOS
- **English and French** — Switch the interface language from the panel header or the login screen
- **Single config file** — All settings in one `config.env`, no code editing required

---

## Requirements

| Component | Requirement |
|-----------|-------------|
| OS | Ubuntu 20.04 / 22.04 / 24.04 |
| Architecture | x86_64 |
| RAM | 4 GB minimum, 8 GB recommended |
| Disk | 20 GB free (Arma server is ~15 GB) |
| Python | 3.10+ (installed automatically) |

---

## Installation

### Option A — Full install (recommended for a fresh machine)

Sets up everything: SteamCMD, Arma Reforger Dedicated Server, and the management panel.

```bash
git clone git@github.com:commando-kieffer/arma-reforger-panel.git
cd arma-reforger-panel
sudo bash install.sh
```

The installer will ask you for:
- System username (default: `arma`)
- Server name, game password, admin password
- Max players, game port, public IP
- Panel web password and port
- Optionally, a domain name for the panel (see [HTTPS / Domain](#https--domain-optional))
- Optionally, whether to set up the UFW firewall (see [Firewall](#firewall-optional))

After ~15 minutes your server is running and the panel is accessible at:
```
http://YOUR_SERVER_IP:8888
```
or at `https://your.domain` if you gave one.

The generated `config.json` enables RCON on `127.0.0.1` with a random password, so the panel can show the connected players and kick them (see [Player names](#player-names-rcon)).

---

### Option B — Panel only (server already installed)

If you already have Arma Reforger server running and only want the web panel:

```bash
git clone git@github.com:commando-kieffer/arma-reforger-panel.git
cd arma-reforger-panel
sudo bash install.sh --panel-only
```

The installer will ask for your existing server paths (`SERVER_DIR`, `config.json`, log directory).

---

### Option C — Update panel files only

After pulling a new version from GitHub:

```bash
git pull
sudo bash install.sh --update
```

This copies updated panel files and restarts the service. Your `config.env`, `login-providers.json` and `users.json` are preserved.

Servers added with an earlier `--add-server` had their own copy of the game. The update makes them run from the first server's install from their next start, and offers to delete that copy (keeping their `config.json`) once no server runs from it.

The panel starts and stops each server through its systemd service (`arma-server`, `arma-server-<n>`), so restarting the panel leaves the servers running. `install.sh` lets the panel's user run exactly those commands as root, and nothing else, in `/etc/sudoers.d/arma-panel`. A server without a service (on a panel-only install), or started by a panel older than that, belongs to the panel's own service instead, and a panel restart stops it: when one is running, the update lists it and asks before changing anything.

---

### Option D — Add another server

With the first server and the panel installed (option A or B):

```bash
sudo bash install.sh --add-server
```

The installer asks for the new server's name, passwords, max players, ports (the next free ones are suggested, and the ones the other servers use are refused), public IP and FPS cap. Nothing is downloaded: the new server runs from the first server's install. The first server keeps priority over it (see [Several servers](#several-servers)), and on a machine with a single CPU core, where it can't keep a core of its own, the installer refuses to add a server. The installer writes its `config.json` in `/home/arma/server-<n>` and an `arma-server-<n>` systemd service, adds it to `config.env` and restarts the panel, which shows it in a tab of its own. If UFW is on, it offers to allow the new game and A2S ports. Run it again for a third server. See [Several servers](#several-servers).

---

## Configuration

All settings live in `config.env` (created automatically by the installer):

```env
# Password for the panel web UI
PANEL_PASSWORD=changeme

# Port the panel listens on
PANEL_PORT=8888

# Address the panel listens on (127.0.0.1 when nginx serves it)
PANEL_HOST=0.0.0.0

# true when every request comes through nginx on this machine
PANEL_BEHIND_PROXY=false

# Path to your Arma Reforger server binary directory
SERVER_DIR=/home/arma/server

# Full path to your server config.json
SERVER_CONFIG=/home/arma/server/config.json

# Arma Reforger log directory
LOG_DIR=/home/arma/.config/ArmaReforger/logs

# Server FPS cap (passed as -maxFPS on startup)
MAX_FPS=60

# SteamCMD script, used to update the server from the panel
STEAMCMD=/home/arma/steamcmd/steamcmd.sh
```

These keys describe the first server. The servers added with `install.sh --add-server` have numbered keys (`SERVER_2_CONFIG`, ...), see [Several servers](#several-servers).

After editing, restart the panel:
```bash
sudo systemctl restart arma-panel
```

### Player names (RCON)

The player count comes from the server's A2S port. The names and identity IDs of the connected players are read over RCON, which the server only starts when `config.json` has an `rcon` block with a password:

```json
"rcon": {
    "address": "127.0.0.1",
    "port": 19999,
    "password": "a-random-password",
    "permission": "admin"
}
```

The full install writes this block with a random password. On an existing server, add it at the top level, next to `a2s` (the config.json editor at the bottom of the panel does it), and restart the server. The password needs at least 3 characters and no spaces. With `127.0.0.1` the port is only reachable from the server itself. The panel reads the address, port and password from `config.json`, so nothing has to be added to `config.env`.

The names are only shown when the server's answer is complete and lists as many players as the A2S count. Otherwise the Players card keeps the count and says why, and `journalctl -u arma-panel` has the details.

Each row starts with the player's number in the server's `#players` list, which is what `#kick` takes. The Kick button needs `"permission": "admin"`: with `monitor` (what installs before this version wrote), RCON can only read, and the Players card says so. Before kicking, the panel checks that the number still belongs to the same identity ID, since numbers are reused when players leave and join. The kick only counts as done once the player has left the list; a kicked player can join again (it isn't a ban).

### Server menu: update and force stop

The server icon in the header opens the **Server maintenance** menu of the server shown, which holds the actions that can leave it unavailable for a while. Each one asks for confirmation, naming the server.

**Update the server** runs SteamCMD as the installer does (`+force_install_dir <SERVER_DIR> +login anonymous +app_update 1874900 +quit`), with its output shown live. Every server runs from this install, so they all have to be stopped first, none can be started until the update has ended, and starting it needs `CAN_MAINTAIN_SERVER` on every server. The update counts as done only when SteamCMD prints its success line for the app (`Success! App '1874900' fully installed.` or `... already up to date.`); the installed build before and after is read from `steamapps/appmanifest_1874900.acf` in the server directory. **Verify every installed file** adds `validate`, which also downloads again any damaged file but takes longer. SteamCMD is looked for at `STEAMCMD` in `config.env` (default `/home/arma/steamcmd/steamcmd.sh`, where the installer puts it). An update still running after 2 hours is stopped. Mods aren't updated here: the server downloads their updates when it starts.

When the server stops responding, **Force stop** sends SIGINT to every process of this server, then SIGKILL to the ones still there after 10 seconds. The game may not get to save, so it's only for when Stop doesn't work. When the server's systemd service runs it, the service is stopped first, so that it doesn't start the server again.

### Several servers

Each server added with `install.sh --add-server` gets a number, from 2, and its keys in `config.env`:

```env
SERVER_2_CONFIG=/home/arma/server-2/config.json
SERVER_2_PROFILE_ROOT=/home/arma/.config/ArmaReforger-2
SERVER_2_LOG_DIR=/home/arma/.config/ArmaReforger-2/logs
SERVER_2_WORKSHOP_DIR=/home/arma/.config/ArmaReforger-2/addons
SERVER_2_PROFILE_DIR=/home/arma/.config/ArmaReforger-2/profile
SERVER_2_MAX_FPS=60
```

- **The same install.** Every server runs from `SERVER_DIR`, with its own `config.json`. A game update is for all of them at once (see the Server menu above).
- **Its own folders.** Two servers running as the same user would write their logs, saves and downloaded mods to the same `~/.config/ArmaReforger`. An added server is started with `-profile <SERVER_n_PROFILE_ROOT>`, by its systemd unit and by the panel alike, so they go to their own folder. `LOG_DIR`, `WORKSHOP_DIR` and `PROFILE_DIR` default to its `logs`, `addons` and `profile` folders. The panel leaves out (and logs) a server whose keys are missing or that shares its `config.json` or any of these folders with another one.
- **Its own panel data.** Its mod sets, `config.json` backups and scenario list are in `servers/<n>/` in the panel directory; the first server's stay where they've always been.
- **Priority to the first server.** `install.sh` writes a drop-in, `priority.conf`, next to each server's systemd service, which applies from the server's next start:
  - When the CPU is short, the first server gets ten times the share of an added one (`CPUWeight`).
  - The added servers never run on one CPU core, kept for the first server (`AllowedCPUs`). It's the fastest core, as the kernel rates them: by AMD's preferred-core ranking, the firmware's performance rating (CPPC), then the top frequency, the first one that tells cores apart. When they're all equal, as on most virtual machines, it's a core other than CPU 0, which handles more of the kernel's own work. Its hyperthreads are kept with it. The first server isn't pinned to it: Linux decides where its threads run, and it can use every core.
  - When memory runs out, the kernel kills an added server first (`OOMScoreAdjust`).

  To keep another core, set `RESERVED_CPU` in `config.env` to one of its CPU numbers (`auto` for the fastest), and run `sudo bash install.sh --update`, which also picks the core again after a change of CPU or of virtual machine size.
- **Its own ports.** The game, A2S and RCON ports of every server must differ. The config.json editor refuses a port another server of the machine uses.
- **Its own tab.** The panel shows a tab per server the user can see, with a dot for its state (online, offline, updating). `/` opens the server viewed last. Each server has its own page, `/servers/<n>`, and its own API under `/api/servers/<n>/`.
- **Its own processes.** The panel tells servers apart by the `-config` argument of their processes. A server process started without `-config` only counts when the panel has a single server.

The panel never creates or removes a server. To remove one, stop and disable its service (`sudo systemctl disable --now arma-server-<n>`), delete its `SERVER_<n>_` lines from `config.env` and restart the panel; its folders are left for you to delete.

### Users, login systems and capabilities

The panel password of `config.env` logs in the **root** user, which can do everything and is the only one to open the **Users** menu (the people icon in the header). Other people log in through a login system set up by the system administrator, and only get what root grants them.

**Login systems.** They're listed in `login-providers.json` in the panel directory (`/home/arma/panel/login-providers.json` with the installer's defaults): copy `login-providers.example.json` from the repository (the installer doesn't put it there), fill it in, `chmod 600` it (it holds the client secret) and restart the panel. Each one adds a "Log in with ..." button to the login page; the root password stays available below them. For now the panel supports OAuth2 login systems (authorization code flow, with PKCE):

| Key | |
|---|---|
| `id` | Short name used in the URLs and to identify users: lowercase letters, digits and dashes |
| `type` | `"oauth2"` |
| `label` | Shown on the login button |
| `client_id`, `client_secret` | Given by the login system; leave the secret out for a public client |
| `authorize_url`, `token_url`, `userinfo_url` | The login system's endpoints |
| `scope` | The scopes asked for, separated by spaces |
| `user_id_field`, `user_name_field` | Where the userinfo answer holds a unique, stable user ID and the name to show, as a dotted path (`me.user_id`) |
| `redirect_uri` | `https://<panel address>/login/oauth/<id>/callback`, registered the same way in the login system |
| `pkce` | Optional, `true` by default |

An entry with a mistake is left out, and `journalctl -u arma-panel` says why. The panel only uses the login system to learn who logs in: the access token is used once to read the user ID and name, and isn't kept.

**XenForo** (2.3 and later) is an OAuth2 provider. In its admin control panel, add an OAuth2 client with:

- **Client type**: Confidential (the panel keeps the secret on the server).
- **Redirect URIs**: the `redirect_uri` of `login-providers.json`, exactly, e.g. `https://panel.example.com/login/oauth/forum/callback`. XenForo compares the whole URI.
- **Homepage URL** and **Image URL**: optional.
- **Scopes**: only `user:read`. The panel only calls `index.php?api/me`, which gives the user ID and name.
- **Client is active**: ticked.

Then copy the client ID and secret into `login-providers.json`; `login-providers.example.json` already has XenForo's endpoints (`index.php?oauth2/authorize`, `index.php?api/oauth2/token` and `index.php?api/me`). A user logging in for the first time is asked by the forum to authorize the panel.

The panel sends the token to `api/me` in an `Authorization: Bearer` header. When the forum runs on Apache with PHP as (Fast)CGI, Apache doesn't pass that header to PHP: uncomment the line `RewriteRule .* - [E=HTTP_AUTHORIZATION:%{HTTP:Authorization}]` in XenForo's `.htaccess`. Apache only reads `.htaccess` where its site configuration allows it (`AllowOverride`, `None` by default under `/var/www` on Ubuntu): otherwise add `AllowOverride All` for the forum's folder in its `<VirtualHost>`, or put `CGIPassAuth On` there. To check, `curl -i -H "Authorization: Bearer test" "https://forum.example.com/index.php?api/me"` must answer HTTP 401 (the token is refused). HTTP 400 with `no_api_key_in_request` means the header doesn't reach XenForo, and logins fail.

**Users.** The first time someone logs in, the panel records them in `users.json` (by login system and user ID) with `CAN_READ_SERVER_STATUS` only, on each server. Root ticks what each user may do in the Users menu: the panel-wide capability, then a grid with a row per capability and a column per server, so a user can edit the config of one server and only see the status of another. A server added later gives existing users `CAN_READ_SERVER_STATUS` until root sets theirs. A change applies to the user's next request, and a reload shows it. A user only sees the tabs of the servers whose status they can read. What a user can't see is replaced by a lock, and the actions they can't take are disabled; the server checks every request anyway. Removing a user logs them out at once, but they can log in again and start over with the default capability. Removing a login system from `login-providers.json` logs out its users.

**Capabilities.** All are held per server, except `CAN_MANAGE_PANEL_SETTINGS`, which is panel-wide. Each one comes with the ones it requires, on the same server: ticking it ticks them. The sensitive ones reveal secrets, delete data or affect everyone.

In `users.json`, `"capabilities"` holds a user's panel-wide capabilities and `"servers"` those of each server, by number (`{"1": [...], "2": [...]}`). Users recorded before the panel had several servers keep their list for the first server.

| Capability | Allows | Requires |
|---|---|---|
| `CAN_READ_SERVER_STATUS` | Status card, CPU and RAM charts, player count | — |
| `CAN_CONTROL_SERVER` | Start, stop, restart | `CAN_READ_SERVER_STATUS` |
| `CAN_MAINTAIN_SERVER` (sensitive) | Server menu: SteamCMD update, force stop | `CAN_READ_SERVER_STATUS` |
| `CAN_READ_PLAYERS` | Names and identity IDs of the players | `CAN_READ_SERVER_STATUS` |
| `CAN_KICK_PLAYERS` | Kick | `CAN_READ_PLAYERS` |
| `CAN_READ_LOGS` | Live log, past sessions | `CAN_READ_SERVER_STATUS` |
| `CAN_READ_SERVER_CONFIG` | Server, gameplay, mods and persistence cards, without the passwords | `CAN_READ_SERVER_STATUS` |
| `CAN_EDIT_SERVER_CONFIG` | Change the server, gameplay and persistence settings, passwords excepted | `CAN_READ_SERVER_CONFIG` |
| `CAN_EDIT_MODS` | Mod sets, the set in use, removing downloaded mods | `CAN_READ_SERVER_CONFIG` |
| `CAN_FLUSH_SAVES` (sensitive) | Flush the session saves | `CAN_READ_SERVER_CONFIG` |
| `CAN_READ_SERVER_CONFIG_PASSWORDS` (sensitive) | See the game and admin passwords | `CAN_READ_SERVER_CONFIG` |
| `CAN_EDIT_SERVER_CONFIG_PASSWORDS` (sensitive) | Change them | `CAN_EDIT_SERVER_CONFIG`, `CAN_READ_SERVER_CONFIG_PASSWORDS` |
| `CAN_EDIT_CONFIG_FILE` (sensitive) | The config.json editor: every setting, RCON password included | `CAN_EDIT_SERVER_CONFIG_PASSWORDS`, `CAN_EDIT_MODS` |
| `CAN_MANAGE_PANEL_SETTINGS` (sensitive, panel-wide) | Panel settings: style, uploaded styles, logo and icons, for everyone | — |

### Saving changes

The configuration cards (server, gameplay, persistence) have no save button of their own: as soon as something differs from the stored file, a bar at the bottom of the page lists the cards with changes, and **Save changes** writes them all in one go. Every card is checked first and nothing is written if one of them is refused. The browser asks for confirmation before leaving the page with unsaved changes.

### config.json editor

The **config.json** card at the bottom of the panel edits the whole file, for the settings the cards don't cover, such as the [ACE settings](https://anvil.acemod.org/components/medical/) in `game.gameProperties.missionHeader`. The text is checked as you type, against the keys documented on the [Bohemia wiki](https://community.bistudio.com/wiki/Arma_Reforger:Server_Config):

- **Errors** block the save: invalid JSON, a key given twice, a documented key with the wrong type or out of its range, a missing `game.scenarioId`, an RCON password that is too short or has spaces, two sockets on the same port, an invalid mod entry.
- **Warnings** don't: keys the wiki doesn't document (a newer server version or a mod may use them, so they can't be told from a typo), a scenario the panel doesn't know.

The server has the final word when it starts: its console log reports what it refuses. The editor can't be used while a card has unsaved changes, and the other way round, since both write the same file. If the file changed since the editor loaded it (from another tab or a mod set), the save is refused rather than overwriting that change. The editor also opens a `config.json` that doesn't parse, so it can repair one.

### config.json backups

Before each change it makes to the server's `config.json`, from the cards or the editor, the panel copies the current file to `config-backups/` in the panel directory (`servers/<n>/config-backups/` for an added server) and keeps the 20 most recent copies. To roll back, copy one of them over `config.json`. If `config.json` can't be parsed (e.g. after a manual edit), the panel shows a warning and the cards refuse to save until the file is fixed, in the editor for example.

### Mod sets

Each server has its own mod sets, stored in `modsets/` in the panel directory (`servers/<n>/modsets/` for an added server): one `<id>.json` file per set (`{"name": ..., "mods": [...]}`) and an `active` file holding the id of the set in use. The server itself only reads `game.mods` in `config.json`: choosing a set copies its mods there, and changes to the set in use are written to both. On first start the panel creates a "Default" set from the mods already in `config.json`. If `game.mods` is later edited by hand, the Mods card shows that it no longer matches the set in use.

Export downloads the selected set as a JSON file in the import format. Mods that don't name a version get the version the server has downloaded, read from the addon's `meta` file in `WORKSHOP_DIR`. Mods the server hasn't downloaded yet are exported without a version, and the panel lists them.

**Downloaded on the server**, a collapsed section at the end of the Mods card, lists the mods in `WORKSHOP_DIR` with their size and the sets that hold them. **Remove** deletes a mod's folder to free disk space. It is refused while the server runs, and for a mod in `config.json`'s list (the set in use), which the server would download again at its next start. It downloads a removed mod again too when another mod in use depends on it.

---

## Useful Commands

```bash
# ── Panel ──────────────────────────────────────────────────
sudo systemctl status arma-panel      # check panel status
sudo systemctl restart arma-panel     # restart panel
sudo journalctl -u arma-panel -f      # live panel logs

# ── Arma Server ────────────────────────────────────────────
sudo systemctl start arma-server      # start server
sudo systemctl stop arma-server       # stop server
sudo systemctl status arma-server     # check server status
sudo journalctl -u arma-server -f     # live server logs
# Servers added with --add-server: arma-server-2, arma-server-3, ...
sudo systemctl status arma-server-2

# ── Update ─────────────────────────────────────────────────
git pull && sudo bash install.sh --update
```

---

## HTTPS / Domain (optional)

The full and panel-only installs ask whether to serve the panel on a domain. Before answering yes, point the domain's DNS `A` record to the server and make sure ports 80 and 443 can be reached. The installer then:

- installs nginx and certbot, and writes `/etc/nginx/sites-available/<domain>`, which forwards to the panel;
- disables nginx's default welcome page;
- allows 80/tcp and 443/tcp in UFW if UFW is active or the installer sets it up (an inactive firewall is otherwise left alone);
- gets a Let's Encrypt certificate, redirects HTTP to HTTPS and sends an HSTS header, so browsers only use HTTPS for the domain from then on. `certbot.timer` renews the certificate;
- makes the panel listen on `127.0.0.1` only (`PANEL_HOST`), so it can't be reached around nginx, and sets `PANEL_BEHIND_PROXY=true`.

If the certificate can't be obtained (usually because DNS doesn't point to the server yet), the panel stays on plain HTTP through nginx and the installer prints the `certbot` command to run once DNS is fixed.

To put an existing install behind nginx by hand, use the same site as the installer:

```nginx
server {
    listen 80;
    listen [::]:80;
    server_name panel.example.com;

    client_max_body_size 2m;

    location / {
        proxy_pass http://127.0.0.1:8888;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
        proxy_send_timeout 60s;
    }
}
```

Then get the certificate with `sudo certbot --nginx -d panel.example.com --redirect --hsts`, add `PANEL_HOST=127.0.0.1` and `PANEL_BEHIND_PROXY=true` to `config.env`, and restart the panel. Without `PANEL_BEHIND_PROXY`, the panel sees every visitor as nginx itself, so one person's failed logins would lock everyone out. `install.sh --update` reminds you of this when it finds such a site.

If you use **HestiaCP**, add a subdomain through its web interface — it handles SSL automatically. The two `config.env` settings above apply there too.

---

## Firewall (optional)

The full and panel-only installs ask whether to set up the firewall. Only UFW is supported. If you answer yes, the installer installs UFW if it's missing, then:

- allows SSH on the ports sshd listens on. It asks you to confirm them, since a wrong port locks you out of the server;
- allows the game port and the A2S query port (UDP). For an existing server (`--panel-only`), they are read from its `config.json`, and if that fails the firewall is left alone;
- allows the panel port (TCP), or 80/tcp and 443/tcp when the panel is served on a domain;
- sets the default policies to `deny incoming` and `allow outgoing`, and turns UFW on.

`--add-server` offers to allow the new server's game and A2S ports when UFW is on, and prints them otherwise.

Every other incoming port is blocked, so on a machine that runs other services, answer no or add their rules first. Rules already in UFW are kept. RCON listens on `127.0.0.1` only and needs no rule.

If you answer no, the firewall isn't touched and the installer prints the `ufw` commands to run yourself, including the SSH rule and the default policies.

---

## Project Structure

```
arma-reforger-panel/
├── app.py                   # Entry point started by systemd
├── arma_panel/              # Flask application
│   ├── __init__.py              # App factory
│   ├── config.py                # Settings loaded from config.env
│   ├── servers.py               # The game servers of config.env
│   ├── i18n.py                  # Translation helpers
│   ├── translations/            # en.json, fr.json
│   ├── capabilities.py          # What a user can be allowed to do
│   ├── security.py              # Auth, access rules, CSRF, rate limiting, headers
│   ├── routes/                  # Blueprints: pages, auth, status, server, config, mods, persistence, scenarios
│   └── services/                # Server process, config.json, metrics, logs, mods and mod sets, saves, scenario discovery
├── templates/
│   ├── index.html               # Main panel UI
│   ├── login.html               # Login screen
│   └── partials/                # Language switch, embedded translations
├── static/
│   ├── css/                     # Stylesheets
│   ├── js/                      # Front-end scripts (ES modules)
│   ├── fonts/                   # Marianne web fonts
│   ├── img/                     # Default banner logo
│   ├── manifest.json            # PWA manifest
│   ├── service-worker.js        # PWA service worker
│   ├── icon-192.png             # App icon
│   └── icon-512.png             # App icon (large)
├── tests/                   # Unit tests (standard library unittest)
├── config.env               # Your local config (excluded from git)
├── config.env.example       # Config template
├── login-providers.example.json  # Login system template (OAuth2, XenForo)
├── install.sh               # All-in-one installer
├── tools/cpu_layout.py      # Picks the CPU core kept for the first server (install.sh)
└── README.md
```

## Tests

The tests need Flask and bcrypt, which the installer already provides on the server:

```bash
python3 -m unittest discover tests
```

---

## RHS — Status Quo

The panel includes mission IDs for all RHS — Status Quo scenarios. They appear automatically in the mission dropdown once you add the [RHS mod](https://reforger.armaplatform.com/workshop/595F2BF2F44836FB-RHS-Status-Quo) to your server.

---

## Contributing

Pull requests and issues are welcome on [commando-kieffer/arma-reforger-panel](https://github.com/commando-kieffer/arma-reforger-panel). Open an issue if you run into problems or want to suggest a feature.

---

## License

MIT — free to use, modify and distribute.

---

*Maintained by [Commando Kieffer](https://github.com/commando-kieffer). Originally based on the panel by [Mateusz Gołębiewski](https://mateuszgolebiewski.pl).*
