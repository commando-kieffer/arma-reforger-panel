#!/bin/bash
# ============================================================
# Arma Reforger — All-in-One Installer v4.0
# https://github.com/mateuszgolebiewski-code/arma-reforger-panel
#
# Modes:
#   sudo bash install.sh              — full install (SteamCMD + server + panel)
#   sudo bash install.sh --panel-only — install panel only (server already exists)
#   sudo bash install.sh --update     — update panel files only
#   sudo bash install.sh --add-server — add another game server to an install
#                                       made with one of the first two modes,
#                                       running from the same server files
#
# The full and panel-only installs can also serve the panel on a custom
# domain, through nginx with a Let's Encrypt certificate, and set up the UFW
# firewall.
# ============================================================

set -e

# ── Colors ────────────────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; DIM='\033[2m'; NC='\033[0m'

# ── Defaults ──────────────────────────────────────────────────────────────────
ARMA_USER="arma"
ARMA_HOME="/home/arma"
STEAM_DIR="/home/arma/steamcmd"
SERVER_DIR="/home/arma/server"
SERVER_CONFIG="/home/arma/server/config.json"
LOG_DIR="/home/arma/.config/ArmaReforger/logs"
PANEL_DIR="/home/arma/panel"
PANEL_PORT="8888"
ARMA_APP_ID="1874900"
ARMA_BINARY="ArmaReforgerServer"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RCON_PORT="19999"
A2S_PORT="17777"
DOMAIN=""
LE_EMAIL=""
USE_UFW=""

# ── Input checks ──────────────────────────────────────────────────────────────
# The domain ends up in the nginx config and in file names, so only plain
# host names are accepted.
valid_domain() {
    local re='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'
    [[ ${#1} -le 253 && $1 =~ $re ]]
}

valid_email() {
    local re='^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'
    [[ $1 =~ $re ]]
}

# One or more port numbers, separated by spaces.
valid_ports() {
    local -a ports
    local port
    read -ra ports <<< "$1"
    [ ${#ports[@]} -gt 0 ] || return 1
    for port in "${ports[@]}"; do
        [[ $port =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 )) || return 1
    done
}

# Ports sshd listens on, from its effective configuration. A ListenAddress
# with its own port overrides Port, so both are read. Falls back to 22 when
# sshd isn't installed or its configuration can't be read.
ssh_ports() {
    local ports
    ports=$(sshd -T 2>/dev/null \
        | awk '$1 == "port" { print $2 }
               $1 == "listenaddress" { for (i = 2; i <= NF; i++) { sub(/.*:/, "", $i); print $i } }' \
        | sort -un | paste -sd ' ' -)
    echo "${ports:-22}"
}

# Reads a setting from config.env the way the panel does (load_env in
# arma_panel/config.py): the last line for the key wins, and spaces, a Windows
# line ending or quotes around the value are dropped.
env_value() {
    sed -n "s/^[[:space:]]*$1[[:space:]]*=//p" "$2" 2>/dev/null | tail -n 1 \
        | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"*//' -e 's/"*$//' -e "s/^'*//" -e "s/'*\$//"
}

valid_count() {
    [[ $1 =~ ^[1-9][0-9]{0,2}$ ]] && (( $1 <= 128 ))
}

# A path the systemd units and config.env can hold as is.
valid_path() {
    [[ $1 == /* && $1 != *[[:space:]\"\'\\]* ]]
}

# Ports used by the servers whose config.json files are given, with the
# server's default ports, on one line.
config_ports() {
    python3 - "$@" << 'PYEOF'
import json, sys
ports = []
for path in sys.argv[1:]:
    try:
        with open(path) as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        continue
    ports += [cfg.get("bindPort", 2001), cfg.get("publicPort", 2001)]
    for key, default in (("a2s", 17777), ("rcon", 19999)):
        if isinstance(cfg.get(key), dict):
            ports.append(cfg[key].get("port", default))
print(*sorted({p for p in ports if isinstance(p, int)}))
PYEOF
}

# The first port from $1 up that isn't in USED_PORTS.
next_free_port() {
    local port=$1
    while [[ " $USED_PORTS " == *" $port "* ]]; do
        port=$((port + 1))
    done
    echo "$port"
}

# Asks for a port, $2 by default, until it's one that isn't in USED_PORTS.
# The answer is added to USED_PORTS and stored in the variable named $3.
read_port() {
    local prompt=$1 default=$2 answer
    read -p "  ${prompt} [${default}]: " answer
    answer="${answer:-$default}"
    while ! valid_ports "$answer" || [[ $answer == *" "* || " $USED_PORTS " == *" $answer "* ]]; do
        echo -e "  ${RED}Enter one port from 1 to 65535 that no other server uses.${NC}"
        read -p "  ${prompt} [${default}]: " answer
        answer="${answer:-$default}"
    done
    USED_PORTS="$USED_PORTS $answer"
    printf -v "$3" '%s' "$answer"
}

# Server processes started with the panel's Start button belong to the
# panel's systemd service, which stops them when the panel restarts. Prints
# one "pid: command line" per process.
panel_started_servers() {
    local proc argv0
    for proc in /proc/[0-9]*; do
        # A process can exit while it's being read: its files are gone then.
        argv0=$(tr '\0' '\n' 2>/dev/null < "$proc/cmdline" | head -n 1)
        [ "$(basename -- "${argv0:-none}")" = "$ARMA_BINARY" ] || continue
        grep -qs '/arma-panel\.service$' "$proc/cgroup" || continue
        echo "${proc#/proc/}: $(tr '\0' ' ' 2>/dev/null < "$proc/cmdline")"
    done
}

# Lists the servers a panel restart would stop, then asks $1. Returns 0 when
# there are none or the answer is yes.
confirm_panel_restart() {
    local running answer line
    running=$(panel_started_servers)
    [ -z "$running" ] && return 0
    echo -e "  ${YELLOW}Restarting the panel stops these servers, started from the panel:${NC}"
    while IFS= read -r line; do
        echo -e "    ${DIM}${line}${NC}"
    done <<< "$running"
    echo -e "  ${DIM}Players are disconnected. Servers started with systemctl aren't affected.${NC}"
    read -p "  $1 [y/N]: " answer
    [[ "$answer" =~ ^[Yy]$ ]]
}

# Downloads or updates the dedicated server in $1 with SteamCMD ($STEAMCMD).
download_server() {
    mkdir -p "$1"
    chown -R "$ARMA_USER:$ARMA_USER" "$1"
    # NOTE: +force_install_dir MUST come before +login, otherwise SteamCMD
    # fails with "Please use force_install_dir before logon!"
    sudo -u "$ARMA_USER" "$STEAMCMD" \
        +force_install_dir "$1" \
        +login anonymous \
        +app_update "$ARMA_APP_ID" validate \
        +quit
}

# Writes a server's config.json at $1 from the answers to the questions.
# RCON is how the panel lists the connected players' names and identity IDs,
# and kicks them ("admin"). It listens on the loopback interface only, so it
# needs no firewall rule. Hex keeps its password free of spaces, which RCON
# rejects. The file holds the game, admin and RCON passwords: it's created
# readable by the Arma user only, and the panel keeps the mode when it saves.
write_server_config() {
    mkdir -p "$(dirname "$1")"
    SERVER_NAME="$SERVER_NAME" GAME_PASSWORD="$GAME_PASSWORD" ADMIN_PASSWORD="$ADMIN_PASSWORD" \
    python3 - "$1" "$PUBLIC_IP" "$GAME_PORT" "$A2S_PORT" "$RCON_PORT" "$MAX_PLAYERS" << 'PYEOF'
import json, os, secrets, sys
path, public_ip, game_port, a2s_port, rcon_port, max_players = sys.argv[1:]
cfg = {
    "bindAddress": "0.0.0.0",
    "bindPort": int(game_port),
    "publicAddress": public_ip,
    "publicPort": int(game_port),
    "a2s": {"address": public_ip, "port": int(a2s_port)},
    "rcon": {"address": "127.0.0.1", "port": int(rcon_port), "password": secrets.token_hex(16),
             "permission": "admin"},
    "game": {
        "name": os.environ["SERVER_NAME"],
        "password": os.environ["GAME_PASSWORD"],
        "passwordAdmin": os.environ["ADMIN_PASSWORD"],
        "scenarioId": "{ECC61978EDCC2B5A}Missions/23_Campaign.conf",
        "maxPlayers": int(max_players),
        "visible": True,
        "crossPlatform": True,
        "gameProperties": {
            "serverMaxViewDistance": 2500,
            "serverMinGrassDistance": 50,
            "networkViewDistance": 1000,
            "disableThirdPerson": False,
            "fastValidation": True,
            "battlEye": True,
        },
        "mods": [],
    },
}
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with open(fd, "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent="\t", ensure_ascii=False)
    f.write("\n")
PYEOF
    chown "$ARMA_USER:$ARMA_USER" "$1"
    chmod 600 "$1"
}

# Writes the systemd unit $1 that starts a server at boot and restarts it
# after a crash: $2 description, $3 server directory, $4 config.json, $5
# profile folder (-profile), empty for the default one, $6 FPS cap. The
# arguments are the ones the panel starts the server with
# (services/process.py).
write_server_unit() {
    local profile_arg=""
    if [ -n "$5" ]; then
        profile_arg=" -profile $5"
    fi
    cat > "/etc/systemd/system/$1.service" << EOF
[Unit]
Description=$2
After=network.target

[Service]
Type=simple
User=${ARMA_USER}
WorkingDirectory=$3
ExecStart=$3/${ARMA_BINARY} -config $4 -loadSessionSave -maxFPS=$6${profile_arg}
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
}

# Numbers of the servers added to the config.env $1, in order.
added_servers() {
    sed -n 's/^[[:space:]]*SERVER_\([0-9][0-9]*\)_CONFIG[[:space:]]*=.*/\1/p' "$1" | sort -nu
}

# Writes the systemd units of the servers added to the config.env $1, all
# running from the install $2.
write_added_units() {
    local n config profile fps default_fps
    default_fps=$(env_value MAX_FPS "$1")
    for n in $(added_servers "$1"); do
        config=$(env_value "SERVER_${n}_CONFIG" "$1")
        profile=$(env_value "SERVER_${n}_PROFILE_ROOT" "$1")
        fps=$(env_value "SERVER_${n}_MAX_FPS" "$1")
        if ! valid_path "$config" || ! valid_path "$profile"; then
            echo -e "      ${RED}Server ${n}: SERVER_${n}_CONFIG or SERVER_${n}_PROFILE_ROOT is missing in $1; its service is left as it is.${NC}"
            continue
        fi
        write_server_unit "arma-server-${n}" "Arma Reforger Dedicated Server ${n}" "$2" "$config" "$profile" \
            "${fps:-${default_fps:-60}}"
    done
}

# Lets the panel's user start and stop the servers' systemd units, and run
# nothing else as root: a server started through its unit gets the unit's
# settings, and outlives a panel restart. The commands are the ones of
# arma_panel/services/process.py, for the first server and the ones added to
# the config.env $1.
write_panel_sudoers() {
    local file=/etc/sudoers.d/arma-panel tmp unit
    local -a units=(arma-server.service)
    for n in $(added_servers "$1"); do
        units+=("arma-server-${n}.service")
    done
    tmp=$(mktemp)
    {
        echo "# Written by install.sh: the Arma panel may start and stop the game servers."
        for unit in "${units[@]}"; do
            echo "${ARMA_USER} ALL=(root) NOPASSWD: /usr/bin/systemctl start ${unit}, /usr/bin/systemctl stop --no-block ${unit}"
        done
    } > "$tmp"
    if visudo -cqf "$tmp"; then
        install -m 0440 -o root -g root "$tmp" "$file"
    else
        echo -e "      ${RED}The sudoers rule didn't pass visudo's check; the panel starts servers without their service.${NC}"
    fi
    rm -f "$tmp"
}

# The CPU core kept for the first server, for the config.env $1: the fastest
# one, or the core of RESERVED_CPU when it's a CPU number
# (tools/cpu_layout.py). Sets CPU_KEPT, CPU_LEFT (the CPUs of the added
# servers) and CPU_SOURCE, or CPU_ERROR when no core can be kept, and
# returns the script's status then: 3 for a machine with a single core, 2
# for a RESERVED_CPU that isn't one of its CPUs.
cpu_layout() {
    local wanted output status=0
    local -a args=()
    wanted=$(env_value RESERVED_CPU "$1")
    if [ -n "$wanted" ] && [ "$wanted" != "auto" ]; then
        args=("$wanted")
    fi
    CPU_KEPT="" CPU_LEFT="" CPU_SOURCE="" CPU_ERROR=""
    output=$(python3 "$SCRIPT_DIR/tools/cpu_layout.py" "${args[@]}" 2>&1) || status=$?
    if [ "$status" -eq 0 ]; then
        read -r CPU_KEPT CPU_LEFT CPU_SOURCE <<< "$output"
    else
        CPU_ERROR="$output"
    fi
    return "$status"
}

cpu_source_text() {
    case "$1" in
        prefcore)     echo "the fastest, by AMD's preferred-core ranking" ;;
        highest_perf) echo "the fastest, by the firmware's rating" ;;
        max_freq)     echo "the fastest, by top frequency" ;;
        given)        echo "RESERVED_CPU in config.env" ;;
        *)            echo "all cores are equal" ;;
    esac
}

# Writes the drop-in /etc/systemd/system/$1.service.d/priority.conf, with the
# [Service] settings given after $1.
write_dropin() {
    local unit=$1
    shift
    mkdir -p "/etc/systemd/system/${unit}.service.d"
    {
        echo "# Written by install.sh: CPU and memory priority of the servers (README: Several servers)."
        echo "[Service]"
        printf '%s\n' "$@"
    } > "/etc/systemd/system/${unit}.service.d/priority.conf"
}

# Priority of the first server over the ones added to the config.env $1, in
# drop-ins next to their systemd units, which apply from a server's next
# start. When the CPU is short, the first server gets ten times the share of
# an added one, which never runs on its core (cpu_layout). When memory runs
# out, the kernel kills an added server first.
write_priority() {
    local n numbers
    numbers=$(added_servers "$1")
    if systemctl cat arma-server.service >/dev/null 2>&1; then
        write_dropin arma-server "CPUWeight=1000"
    fi
    [ -n "$numbers" ] || return 0
    cpu_layout "$1" || true
    for n in $numbers; do
        if [ -n "$CPU_KEPT" ]; then
            write_dropin "arma-server-${n}" "CPUWeight=100" "OOMScoreAdjust=500" "AllowedCPUs=${CPU_LEFT}"
        else
            write_dropin "arma-server-${n}" "CPUWeight=100" "OOMScoreAdjust=500"
        fi
    done
    if [ -n "$CPU_KEPT" ]; then
        echo -e "      ${GREEN}✓ CPU ${CPU_KEPT} kept for the first server ($(cpu_source_text "$CPU_SOURCE")); the added servers run on ${CPU_LEFT} from their next start.${NC}"
    else
        echo -e "      ${YELLOW}No CPU core kept for the first server: ${CPU_ERROR}${NC}"
    fi
}

# Whether a server process runs from the folder $1.
servers_running_from() {
    local proc argv0
    for proc in /proc/[0-9]*; do
        argv0=$(tr '\0' '\n' 2>/dev/null < "$proc/cmdline" | head -n 1)
        [ "$(basename -- "${argv0:-none}")" = "$ARMA_BINARY" ] || continue
        [ "$(readlink "$proc/cwd" 2>/dev/null)" = "$1" ] && return 0
    done
    return 1
}

# Servers added before they shared the first server's install had their own
# copy of the game, in the folder $1 that also holds the config.json $3 of
# server $2. Offers to delete the copy, keeping the config.json. Only a
# folder SteamCMD installed the game in qualifies, and only once no server
# runs from it.
remove_old_install() {
    local dir=$1 number=$2 config=$3 size answer
    [[ $dir == /?* && $dir != "$ARMA_HOME" ]] || return 0
    [ -f "$dir/steamapps/appmanifest_${ARMA_APP_ID}.acf" ] || return 0
    if [ "$config" != "$dir/config.json" ] && [[ $config == "$dir"/* ]]; then
        echo -e "  ${DIM}Server ${number} no longer uses the copy of the game in ${dir}, which you can delete${NC}"
        echo -e "  ${DIM}(except its config, ${config}).${NC}"
        return 0
    fi
    if servers_running_from "$dir"; then
        echo -e "  ${YELLOW}Server ${number} still runs from its own copy of the game in ${dir}.${NC}"
        echo -e "  Once it's restarted, it runs from the first server's install: run ${YELLOW}sudo bash install.sh --update${NC}"
        echo -e "  again then to delete that copy."
        return 0
    fi
    size=$(du -sh "$dir" 2>/dev/null | cut -f1)
    read -p "  Server ${number} no longer uses its copy of the game in ${dir} (${size:-?}). Delete it? Its config.json is kept. [y/N]: " answer
    [[ "$answer" =~ ^[Yy]$ ]] || return 0
    find "$dir" -mindepth 1 -maxdepth 1 ! -name config.json -exec rm -rf -- {} +
    echo -e "  ${GREEN}✓ Deleted; ${dir} only holds config.json now.${NC}"
}

case "${1:-}" in
    "")           MODE="full" ;;
    --panel-only) MODE="panel" ;;
    --update)     MODE="update" ;;
    --add-server) MODE="add-server" ;;
    *)
        echo -e "${RED}Unknown option: $1${NC}"
        echo "Usage: sudo bash install.sh [--panel-only | --update | --add-server]"
        exit 1
        ;;
esac

# ── Header ────────────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}${CYAN}╔══════════════════════════════════════════════════╗${NC}"
echo -e "${BOLD}${CYAN}║   Arma Reforger — All-in-One Installer v4.0     ║${NC}"
echo -e "${BOLD}${CYAN}║   github.com/mateuszgolebiewski-code             ║${NC}"
echo -e "${BOLD}${CYAN}╚══════════════════════════════════════════════════╝${NC}"
echo ""

if [[ "$MODE" == "full" ]];   then echo -e "  Mode: ${GREEN}Full install${NC} (SteamCMD + Arma server + Panel)"; fi
if [[ "$MODE" == "panel" ]];  then echo -e "  Mode: ${YELLOW}Panel only${NC} (skip SteamCMD and server download)"; fi
if [[ "$MODE" == "update" ]]; then echo -e "  Mode: ${CYAN}Update${NC} (panel files only)"; fi
if [[ "$MODE" == "add-server" ]]; then echo -e "  Mode: ${GREEN}Add a server${NC} (another Arma server, managed by the same panel)"; fi
echo ""

# ── Root check ────────────────────────────────────────────────────────────────
if [ "$EUID" -ne 0 ]; then
    echo -e "${RED}ERROR: Please run as root: sudo bash install.sh${NC}"
    exit 1
fi

# ── OS check ──────────────────────────────────────────────────────────────────
if ! grep -qi "ubuntu" /etc/os-release 2>/dev/null; then
    echo -e "${YELLOW}WARNING: This installer is tested on Ubuntu 20.04/22.04/24.04.${NC}"
    read -p "  Continue anyway? [y/N]: " CONTINUE
    [[ "$CONTINUE" =~ ^[Yy]$ ]] || exit 1
fi

# ── Disk space check ──────────────────────────────────────────────────────────
if [[ "$MODE" == "full" ]]; then
    FREE_GB=$(df / | awk 'NR==2 {printf "%d", $4/1024/1024}')
    if [ "$FREE_GB" -lt 20 ]; then
        echo -e "${RED}ERROR: Not enough disk space.${NC}"
        echo -e "  Available: ${FREE_GB} GB — Required: at least 20 GB"
        echo -e "  (Arma Reforger server is ~15 GB)"
        exit 1
    fi
    echo -e "  ${GREEN}✓${NC} Disk space: ${FREE_GB} GB available"
fi

# ── UPDATE mode ───────────────────────────────────────────────────────────────
if [[ "$MODE" == "update" ]]; then
    echo -e "${YELLOW}Updating panel files...${NC}"
    if [ ! -d "$PANEL_DIR" ]; then
        echo -e "${RED}ERROR: Panel not found at ${PANEL_DIR}${NC}"
        echo -e "  Run the full installer first: sudo bash install.sh"
        exit 1
    fi
    # Read existing user from panel service
    EXISTING_USER=$(grep "^User=" /etc/systemd/system/arma-panel.service 2>/dev/null | cut -d= -f2 || echo "arma")
    PANEL_DIR_EXISTING=$(grep "^WorkingDirectory=" /etc/systemd/system/arma-panel.service 2>/dev/null | cut -d= -f2 || echo "$PANEL_DIR")
    # The new files only work with the new panel code, so nothing is copied
    # unless the panel can be restarted now.
    if ! confirm_panel_restart "Update and restart the panel anyway?"; then
        echo -e "  Nothing was changed. Stop those servers, or run them with their systemd"
        echo -e "  service (sudo systemctl start arma-server), then update again."
        exit 0
    fi
    cp    "$SCRIPT_DIR/app.py"     "$PANEL_DIR_EXISTING/"
    cp -r "$SCRIPT_DIR/arma_panel" "$PANEL_DIR_EXISTING/"
    cp -r "$SCRIPT_DIR/templates"  "$PANEL_DIR_EXISTING/"
    cp -r "$SCRIPT_DIR/static/"*   "$PANEL_DIR_EXISTING/static/"
    chown -R "$EXISTING_USER:$EXISTING_USER" "$PANEL_DIR_EXISTING"
    PANEL_ENV="$PANEL_DIR_EXISTING/config.env"
    ARMA_USER="$EXISTING_USER"
    ARMA_HOME=$(getent passwd "$ARMA_USER" | cut -d: -f6)
    ARMA_HOME="${ARMA_HOME:-/home/$ARMA_USER}"
    FIRST_DIR=$(env_value SERVER_DIR "$PANEL_ENV")
    FIRST_DIR="${FIRST_DIR:-/home/arma/server}"
    # Every added server runs from the first server's install. The ones added
    # before that had their own, in SERVER_<n>_DIR, which also held their
    # config.json (the key is gone after the first update).
    OLD_INSTALLS=()
    for n in $(added_servers "$PANEL_ENV"); do
        OLD_CONFIG=$(env_value "SERVER_${n}_CONFIG" "$PANEL_ENV")
        for OLD_DIR in "$(env_value "SERVER_${n}_DIR" "$PANEL_ENV")" "$(dirname -- "$OLD_CONFIG")"; do
            OLD_DIR="${OLD_DIR%/}"
            if [ -n "$OLD_DIR" ] && [ "$OLD_DIR" != "${FIRST_DIR%/}" ] \
                && [[ " ${OLD_INSTALLS[*]} " != *"|$OLD_DIR|"* ]]; then
                OLD_INSTALLS+=("$n|$OLD_DIR|$OLD_CONFIG")
            fi
        done
    done
    sed -i -E '/^[[:space:]]*SERVER_[0-9]+_DIR[[:space:]]*=/d' "$PANEL_ENV"
    write_added_units "$PANEL_ENV" "$FIRST_DIR"
    write_panel_sudoers "$PANEL_ENV"
    write_priority "$PANEL_ENV"
    systemctl daemon-reload
    systemctl restart arma-panel
    echo -e "${GREEN}✓ Panel updated and restarted.${NC}"
    echo ""
    for old in "${OLD_INSTALLS[@]}"; do
        IFS='|' read -r n OLD_DIR OLD_CONFIG <<< "$old"
        remove_old_install "$OLD_DIR" "$n" "$OLD_CONFIG"
        echo ""
    done
    # Panels put behind nginx by hand predate PANEL_BEHIND_PROXY. config.env
    # is the user's file, so point the change out rather than making it.
    EXISTING_PORT=$(env_value PANEL_PORT "$PANEL_ENV")
    if ! grep -q "^PANEL_BEHIND_PROXY=" "$PANEL_ENV" 2>/dev/null \
        && grep -qs "proxy_pass http://127.0.0.1:${EXISTING_PORT:-8888}" /etc/nginx/sites-enabled/*; then
        echo -e "${YELLOW}nginx forwards requests to this panel, but config.env doesn't say so.${NC}"
        echo -e "  Add these lines to ${PANEL_ENV}, then run ${YELLOW}sudo systemctl restart arma-panel${NC}:"
        echo -e "    ${CYAN}PANEL_HOST=127.0.0.1${NC}"
        echo -e "    ${CYAN}PANEL_BEHIND_PROXY=true${NC}"
        echo -e "  ${DIM}Without them the login rate limit sees every visitor as nginx itself, and${NC}"
        echo -e "  ${DIM}the panel can still be reached on port ${EXISTING_PORT:-8888} without going through nginx.${NC}"
        echo ""
    fi
    # Older installs set WORKSHOP_DIR to a folder the server doesn't use.
    EXISTING_WORKSHOP=$(env_value WORKSHOP_DIR "$PANEL_ENV")
    ADDONS_DIR="/home/${EXISTING_USER:-arma}/.config/ArmaReforger/addons"
    if [ -n "$EXISTING_WORKSHOP" ] && [ ! -d "$EXISTING_WORKSHOP" ] && [ -d "$ADDONS_DIR" ]; then
        echo -e "${YELLOW}WORKSHOP_DIR in config.env points to a folder that doesn't exist:${NC}"
        echo -e "    ${EXISTING_WORKSHOP}"
        echo -e "  The server downloads mods to ${ADDONS_DIR}. In ${PANEL_ENV},"
        echo -e "  change the WORKSHOP_DIR line to this, then run ${YELLOW}sudo systemctl restart arma-panel${NC}:"
        echo -e "    ${CYAN}WORKSHOP_DIR=${ADDONS_DIR}${NC}"
        echo -e "  ${DIM}Without it, mod set exports can't include the downloaded version of each mod.${NC}"
        echo ""
    fi
    exit 0
fi

# ── ADD-SERVER mode ───────────────────────────────────────────────────────────
# Another dedicated server next to the first one, running from the same
# install, with its own config.json, profile folder and systemd unit
# (arma-server-<n>), managed by the same panel. config.env gets its numbered
# SERVER_<n>_* keys (arma_panel/servers.py).
if [[ "$MODE" == "add-server" ]]; then
    PANEL_UNIT="/etc/systemd/system/arma-panel.service"
    if [ ! -f "$PANEL_UNIT" ]; then
        echo -e "${RED}ERROR: The panel isn't installed.${NC}"
        echo -e "  Install the first server and the panel first: sudo bash install.sh"
        exit 1
    fi
    ARMA_USER=$(sed -n 's/^User=//p' "$PANEL_UNIT" | head -n 1)
    ARMA_USER="${ARMA_USER:-arma}"
    PANEL_DIR=$(sed -n 's/^WorkingDirectory=//p' "$PANEL_UNIT" | head -n 1)
    PANEL_DIR="${PANEL_DIR:-/home/$ARMA_USER/panel}"
    PANEL_ENV="$PANEL_DIR/config.env"
    ARMA_HOME=$(getent passwd "$ARMA_USER" | cut -d: -f6)
    ARMA_HOME="${ARMA_HOME:-/home/$ARMA_USER}"
    if [ ! -f "$PANEL_ENV" ]; then
        echo -e "${RED}ERROR: ${PANEL_ENV} not found.${NC}"
        exit 1
    fi

    # The first server, as the panel sees it.
    FIRST_DIR=$(env_value SERVER_DIR "$PANEL_ENV")
    FIRST_DIR="${FIRST_DIR:-/home/arma/server}"
    FIRST_CONFIG=$(env_value SERVER_CONFIG "$PANEL_ENV")
    FIRST_CONFIG="${FIRST_CONFIG:-/home/arma/server/config.json}"
    if [ ! -x "$FIRST_DIR/$ARMA_BINARY" ] || [ ! -f "$FIRST_CONFIG" ]; then
        echo -e "${RED}ERROR: The first server isn't set up:${NC} the panel expects it in ${FIRST_DIR},"
        echo -e "  with its config at ${FIRST_CONFIG} (SERVER_DIR and SERVER_CONFIG in ${PANEL_ENV})."
        echo -e "  Install it first: sudo bash install.sh"
        exit 1
    fi

    # The servers already added, and the number of the new one.
    CONFIGS=("$FIRST_CONFIG")
    LAST=1
    for n in $(added_servers "$PANEL_ENV"); do
        CONFIGS+=("$(env_value "SERVER_${n}_CONFIG" "$PANEL_ENV")")
        LAST=$n
    done
    NUMBER=$((LAST + 1))
    UNIT="arma-server-${NUMBER}"
    if [ -e "/etc/systemd/system/${UNIT}.service" ]; then
        echo -e "${RED}ERROR: /etc/systemd/system/${UNIT}.service already exists, but config.env has no server ${NUMBER}.${NC}"
        echo -e "  Remove that unit if it's left over from an earlier try, then run this again."
        exit 1
    fi
    USED_PORTS=" $(config_ports "${CONFIGS[@]}") "
    # The first server keeps a CPU core the added ones never run on.
    if ! cpu_layout "$PANEL_ENV"; then
        echo -e "${RED}ERROR: ${CPU_ERROR}${NC}"
        if [ -n "$(env_value RESERVED_CPU "$PANEL_ENV")" ]; then
            echo -e "  Set RESERVED_CPU in ${PANEL_ENV} to auto, or to one of its CPU numbers."
        fi
        exit 1
    fi

    echo -e "${BOLD}━━━ Server ${NUMBER} ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo ""
    read -p "  Server name [My Arma Reforger Server ${NUMBER}]: " SERVER_NAME
    SERVER_NAME="${SERVER_NAME:-My Arma Reforger Server ${NUMBER}}"
    read -p "  Game password (leave empty for public): " GAME_PASSWORD
    read -p "  Admin password: " ADMIN_PASSWORD
    while [ -z "$ADMIN_PASSWORD" ] || [[ $ADMIN_PASSWORD == *[[:space:]]* ]]; do
        echo -e "  ${RED}Admin password cannot be empty or contain spaces.${NC}"
        read -p "  Admin password: " ADMIN_PASSWORD
    done
    read -p "  Max players [32]: " MAX_PLAYERS
    MAX_PLAYERS="${MAX_PLAYERS:-32}"
    while ! valid_count "$MAX_PLAYERS"; do
        echo -e "  ${RED}Enter a number from 1 to 128.${NC}"
        read -p "  Max players [32]: " MAX_PLAYERS
        MAX_PLAYERS="${MAX_PLAYERS:-32}"
    done
    echo -e "  ${DIM}Ports already used by the other servers: $(xargs <<< "$USED_PORTS")${NC}"
    read_port "Game port" "$(next_free_port 2001)" GAME_PORT
    read_port "A2S query port" "$(next_free_port 17777)" A2S_PORT
    read_port "RCON port (local only)" "$(next_free_port 19999)" RCON_PORT
    FIRST_IP=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("publicAddress", ""))' \
        "$FIRST_CONFIG" 2>/dev/null || true)
    read -p "  Public IP [${FIRST_IP:-auto-detect}]: " PUBLIC_IP
    PUBLIC_IP="${PUBLIC_IP:-$FIRST_IP}"
    if [ -z "$PUBLIC_IP" ]; then
        PUBLIC_IP=$(curl -s ifconfig.me 2>/dev/null || curl -s api.ipify.org 2>/dev/null || echo "YOUR_SERVER_IP")
        echo -e "  ${DIM}Auto-detected: $PUBLIC_IP${NC}"
    fi
    FIRST_FPS=$(env_value MAX_FPS "$PANEL_ENV")
    read -p "  Max FPS cap [${FIRST_FPS:-60}]: " MAX_FPS
    MAX_FPS="${MAX_FPS:-${FIRST_FPS:-60}}"
    while ! [[ $MAX_FPS =~ ^[1-9][0-9]{0,3}$ ]]; do
        echo -e "  ${RED}Enter a number of frames per second, such as 60.${NC}"
        read -p "  Max FPS cap [60]: " MAX_FPS
        MAX_FPS="${MAX_FPS:-60}"
    done
    read -p "  Folder of its config.json [${ARMA_HOME}/server-${NUMBER}]: " NEW_DIR
    NEW_DIR="${NEW_DIR:-$ARMA_HOME/server-${NUMBER}}"
    while ! valid_path "$NEW_DIR" || [ -e "$NEW_DIR/config.json" ]; do
        echo -e "  ${RED}Enter an absolute path without spaces or quotes, of a folder with no config.json yet.${NC}"
        read -p "  Folder of its config.json [${ARMA_HOME}/server-${NUMBER}]: " NEW_DIR
        NEW_DIR="${NEW_DIR:-$ARMA_HOME/server-${NUMBER}}"
    done
    NEW_DIR="${NEW_DIR%/}"
    NEW_CONFIG="$NEW_DIR/config.json"
    # Its own logs, saves and downloaded mods: two servers sharing them would
    # overwrite each other's.
    NEW_PROFILE="$ARMA_HOME/.config/ArmaReforger-${NUMBER}"

    UFW_ACTIVE=""
    USE_UFW=""
    if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "^Status: active"; then
        UFW_ACTIVE="yes"
        echo ""
        read -p "  UFW is on. Allow ${GAME_PORT}/udp and ${A2S_PORT}/udp for this server? [Y/n]: " INPUT_USE_UFW
        if ! [[ "$INPUT_USE_UFW" =~ ^[Nn]$ ]]; then
            USE_UFW="yes"
        fi
    fi

    echo ""
    echo -e "${BOLD}━━━ Summary ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "  Server        : ${CYAN}${NUMBER}${NC} (systemd unit ${CYAN}${UNIT}${NC})"
    echo -e "  Server name   : ${CYAN}$SERVER_NAME${NC}"
    echo -e "  Public IP     : ${CYAN}$PUBLIC_IP:$GAME_PORT${NC}"
    echo -e "  Ports         : ${CYAN}game ${GAME_PORT}, A2S ${A2S_PORT}, RCON ${RCON_PORT}${NC}"
    echo -e "  Max players   : ${CYAN}$MAX_PLAYERS${NC}"
    echo -e "  Config        : ${CYAN}$NEW_CONFIG${NC}"
    echo -e "  Runs from     : ${CYAN}$FIRST_DIR${NC} ${DIM}(the first server's install)${NC}"
    echo -e "  Profile dir   : ${CYAN}$NEW_PROFILE${NC} ${DIM}(logs, saves and mods)${NC}"
    echo -e "  CPUs          : ${CYAN}${CPU_LEFT}${NC} ${DIM}(CPU ${CPU_KEPT} kept for the first server: $(cpu_source_text "$CPU_SOURCE"))${NC}"
    if [ -n "$USE_UFW" ]; then
        echo -e "  Firewall      : ${CYAN}UFW${NC}, allow ${GAME_PORT}/udp and ${A2S_PORT}/udp"
    fi
    echo ""
    read -p "  Proceed? [Y/n]: " CONFIRM
    [[ "$CONFIRM" =~ ^[Nn]$ ]] && exit 0
    echo ""

    echo -e "${YELLOW}[1/3] Generating config.json and the ${UNIT} service...${NC}"
    # The panel saves config.json through a file next to it.
    sudo -u "$ARMA_USER" mkdir -p "$NEW_DIR" "$NEW_PROFILE"
    write_server_config "$NEW_CONFIG"
    write_server_unit "$UNIT" "Arma Reforger Dedicated Server ${NUMBER}" "$FIRST_DIR" "$NEW_CONFIG" "$NEW_PROFILE" \
        "$MAX_FPS"
    echo -e "      ${GREEN}✓ Done.${NC}"

    echo -e "${YELLOW}[2/3] Adding server ${NUMBER} to the panel's config.env...${NC}"
    if ! grep -q '^[[:space:]]*RESERVED_CPU[[:space:]]*=' "$PANEL_ENV"; then
        printf '\n# CPU core only the first server runs on: auto for the fastest, or a CPU number.\nRESERVED_CPU=auto\n' \
            >> "$PANEL_ENV"
    fi
    cat >> "$PANEL_ENV" << EOF

# Server ${NUMBER}, added by install.sh --add-server
SERVER_${NUMBER}_CONFIG=${NEW_CONFIG}
SERVER_${NUMBER}_PROFILE_ROOT=${NEW_PROFILE}
SERVER_${NUMBER}_LOG_DIR=${NEW_PROFILE}/logs
SERVER_${NUMBER}_WORKSHOP_DIR=${NEW_PROFILE}/addons
SERVER_${NUMBER}_PROFILE_DIR=${NEW_PROFILE}/profile
SERVER_${NUMBER}_MAX_FPS=${MAX_FPS}
EOF
    write_panel_sudoers "$PANEL_ENV"
    write_priority "$PANEL_ENV"
    systemctl daemon-reload
    systemctl enable "$UNIT"
    echo -e "      ${GREEN}✓ Done.${NC}"
    if [ -n "$USE_UFW" ]; then
        ufw allow "${GAME_PORT}/udp" comment "Reforger game port, server ${NUMBER}" >/dev/null
        ufw allow "${A2S_PORT}/udp" comment "A2S server-browser query, server ${NUMBER}" >/dev/null
        echo -e "      ${GREEN}✓ UFW allows ${GAME_PORT}/udp and ${A2S_PORT}/udp.${NC}"
    fi

    echo -e "${YELLOW}[3/3] Restarting the panel, which reads config.env when it starts...${NC}"
    PANEL_RESTARTED=""
    if confirm_panel_restart "Restart the panel now?"; then
        systemctl restart arma-panel
        PANEL_RESTARTED="yes"
        echo -e "      ${GREEN}✓ Panel restarted.${NC}"
    fi

    echo ""
    echo -e "${BOLD}${GREEN}╔══════════════════════════════════════════════════╗${NC}"
    echo -e "${BOLD}${GREEN}║           Server ${NUMBER} added!                         ║${NC}"
    echo -e "${BOLD}${GREEN}╚══════════════════════════════════════════════════╝${NC}"
    echo ""
    echo -e "  ${BOLD}Arma Reforger Server ${NUMBER}:${NC}"
    echo -e "    Address : ${CYAN}${PUBLIC_IP}:${GAME_PORT}${NC}"
    echo -e "    Start   : ${YELLOW}sudo systemctl start ${UNIT}${NC} ${DIM}(or from its tab in the panel)${NC}"
    echo -e "    Status  : ${YELLOW}sudo systemctl status ${UNIT}${NC}"
    echo ""
    if [ -z "$PANEL_RESTARTED" ]; then
        echo -e "  ${YELLOW}The panel shows server ${NUMBER} once restarted:${NC} ${YELLOW}sudo systemctl restart arma-panel${NC}"
        echo ""
    fi
    echo -e "  ${DIM}Panel users get the server status of server ${NUMBER}; the root user grants them more${NC}"
    echo -e "  ${DIM}in the Users menu.${NC}"
    echo ""
    if [ -z "$USE_UFW" ]; then
        if [ -n "$UFW_ACTIVE" ]; then
            echo -e "${BOLD}${YELLOW}⚠  Firewall — action required${NC}"
        else
            echo -e "${BOLD}${YELLOW}⚠  Firewall${NC}"
            echo -e "  If a firewall filters incoming connections, open:"
        fi
        printf "    ${CYAN}%-28s${NC} ${DIM}# %s${NC}\n" "sudo ufw allow ${GAME_PORT}/udp" "Reforger game port"
        printf "    ${CYAN}%-28s${NC} ${DIM}# %s${NC}\n" "sudo ufw allow ${A2S_PORT}/udp" "A2S server-browser query"
        echo ""
    fi
    exit 0
fi

# ── Collect configuration ─────────────────────────────────────────────────────
echo -e "${BOLD}━━━ Configuration ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""

if [[ "$MODE" == "full" ]]; then
    read -p "  System user for Arma [arma]: " INPUT_USER
    ARMA_USER="${INPUT_USER:-arma}"
    ARMA_HOME="/home/$ARMA_USER"
    STEAM_DIR="$ARMA_HOME/steamcmd"
    SERVER_DIR="$ARMA_HOME/server"
    SERVER_CONFIG="$SERVER_DIR/config.json"
    LOG_DIR="$ARMA_HOME/.config/ArmaReforger/logs"
    PANEL_DIR="$ARMA_HOME/panel"
    echo ""
    echo -e "  ${CYAN}Game server settings:${NC}"
    read -p "  Server name [My Arma Reforger Server]: " SERVER_NAME
    SERVER_NAME="${SERVER_NAME:-My Arma Reforger Server}"
    read -p "  Game password (leave empty for public): " GAME_PASSWORD
    read -p "  Admin password: " ADMIN_PASSWORD
    while [ -z "$ADMIN_PASSWORD" ]; do
        echo -e "  ${RED}Admin password cannot be empty.${NC}"
        read -p "  Admin password: " ADMIN_PASSWORD
    done
    read -p "  Max players [32]: " MAX_PLAYERS
    MAX_PLAYERS="${MAX_PLAYERS:-32}"
    while ! valid_count "$MAX_PLAYERS"; do
        echo -e "  ${RED}Enter a number from 1 to 128.${NC}"
        read -p "  Max players [32]: " MAX_PLAYERS
        MAX_PLAYERS="${MAX_PLAYERS:-32}"
    done
    read -p "  Game port [2001]: " GAME_PORT
    GAME_PORT="${GAME_PORT:-2001}"
    while ! valid_ports "$GAME_PORT" || [[ $GAME_PORT == *" "* ]]; do
        echo -e "  ${RED}Enter a port from 1 to 65535.${NC}"
        read -p "  Game port [2001]: " GAME_PORT
        GAME_PORT="${GAME_PORT:-2001}"
    done
    read -p "  Public IP (leave empty to auto-detect): " PUBLIC_IP
    if [ -z "$PUBLIC_IP" ]; then
        PUBLIC_IP=$(curl -s ifconfig.me 2>/dev/null || curl -s api.ipify.org 2>/dev/null || echo "YOUR_SERVER_IP")
        echo -e "  ${DIM}Auto-detected: $PUBLIC_IP${NC}"
    fi
fi

echo ""
echo -e "  ${CYAN}Panel settings:${NC}"
read -p "  Panel web password: " PANEL_PASSWORD
while [ -z "$PANEL_PASSWORD" ]; do
    echo -e "  ${RED}Panel password cannot be empty.${NC}"
    read -p "  Panel web password: " PANEL_PASSWORD
done
read -p "  Panel port [8888]: " INPUT_PORT
PANEL_PORT="${INPUT_PORT:-8888}"
read -p "  Max FPS cap [60]: " MAX_FPS
MAX_FPS="${MAX_FPS:-60}"

if [[ "$MODE" == "panel" ]]; then
    echo ""
    read -p "  Arma server directory [$SERVER_DIR]: " INPUT_SERVER_DIR
    SERVER_DIR="${INPUT_SERVER_DIR:-$SERVER_DIR}"
    read -p "  config.json path [$SERVER_CONFIG]: " INPUT_CONFIG
    SERVER_CONFIG="${INPUT_CONFIG:-$SERVER_CONFIG}"
    read -p "  Log directory [$LOG_DIR]: " INPUT_LOG
    LOG_DIR="${INPUT_LOG:-$LOG_DIR}"
    read -p "  Arma system user [$ARMA_USER]: " INPUT_ARMA_USER
    ARMA_USER="${INPUT_ARMA_USER:-$ARMA_USER}"
    PANEL_DIR="/home/$ARMA_USER/panel"
    STEAM_DIR="/home/$ARMA_USER/steamcmd"
fi

echo ""
echo -e "  ${CYAN}Custom domain (optional):${NC}"
echo -e "  ${DIM}Serves the panel at https://<domain> through nginx, with a Let's Encrypt${NC}"
echo -e "  ${DIM}certificate. The domain's DNS record must already point to this server and${NC}"
echo -e "  ${DIM}ports 80 and 443 must be reachable from the Internet.${NC}"
read -p "  Configure a custom domain for the panel? [y/N]: " INPUT_USE_DOMAIN
if [[ "$INPUT_USE_DOMAIN" =~ ^[Yy]$ ]]; then
    read -p "  Domain name (e.g. panel.example.com): " DOMAIN
    DOMAIN="${DOMAIN,,}"
    while ! valid_domain "$DOMAIN"; do
        echo -e "  ${RED}Enter a domain name such as panel.example.com (no http://, no path).${NC}"
        read -p "  Domain name: " DOMAIN
        DOMAIN="${DOMAIN,,}"
    done
    read -p "  Email for Let's Encrypt notices (optional): " LE_EMAIL
    while [ -n "$LE_EMAIL" ] && ! valid_email "$LE_EMAIL"; do
        echo -e "  ${RED}Enter a valid email address, or leave it empty.${NC}"
        read -p "  Email for Let's Encrypt notices (optional): " LE_EMAIL
    done
    echo -e "  ${DIM}Requesting the certificate accepts the Let's Encrypt terms of service:${NC}"
    echo -e "  ${DIM}https://letsencrypt.org/repository/${NC}"
fi

echo ""
echo -e "  ${CYAN}Firewall (optional, UFW only):${NC}"
echo -e "  ${DIM}Turns UFW on (installing it if needed) and blocks every incoming connection${NC}"
echo -e "  ${DIM}except SSH and the ports the server and panel use. Rules already in UFW are${NC}"
echo -e "  ${DIM}kept. Answer no to get the rules to add yourself at the end instead.${NC}"
read -p "  Configure the firewall with UFW? [y/N]: " INPUT_USE_UFW
if [[ "$INPUT_USE_UFW" =~ ^[Yy]$ ]]; then
    USE_UFW="yes"
fi
if [ -n "$USE_UFW" ] && [[ "$MODE" == "panel" ]]; then
    # The server already exists, so its ports come from its config.json, with
    # the server's own defaults. Without an "a2s" block there is no A2S port.
    read -r GAME_PORT A2S_PORT <<< "$(python3 -c '
import json, sys
cfg = json.load(open(sys.argv[1]))
ports = [cfg.get("bindPort", 2001)]
if isinstance(cfg.get("a2s"), dict):
    ports.append(cfg["a2s"].get("port", 17777))
print(*(int(p) for p in ports))
' "$SERVER_CONFIG" 2>/dev/null || true)"
    if ! valid_ports "$GAME_PORT $A2S_PORT"; then
        echo -e "  ${RED}Couldn't read the game port from ${SERVER_CONFIG}; the firewall will be left alone.${NC}"
        USE_UFW=""
    fi
fi
if [ -n "$USE_UFW" ]; then
    DETECTED_SSH_PORTS=$(ssh_ports)
    echo -e "  ${DIM}Check the SSH port: with the wrong one, you lose access to this server.${NC}"
    read -p "  SSH port(s) [$DETECTED_SSH_PORTS]: " SSH_PORTS
    SSH_PORTS="${SSH_PORTS:-$DETECTED_SSH_PORTS}"
    while ! valid_ports "$SSH_PORTS"; do
        echo -e "  ${RED}Enter port numbers from 1 to 65535, separated by spaces.${NC}"
        read -p "  SSH port(s) [$DETECTED_SSH_PORTS]: " SSH_PORTS
        SSH_PORTS="${SSH_PORTS:-$DETECTED_SSH_PORTS}"
    done
fi

# Rules UFW gets, as "port|purpose". SSH comes first so it is never cut off.
# RCON listens on 127.0.0.1 only and with a domain the panel does too, so
# neither is listed.
UFW_RULES=()
if [ -n "$USE_UFW" ]; then
    for port in $SSH_PORTS; do
        UFW_RULES+=("${port}/tcp|SSH")
    done
    UFW_RULES+=("${GAME_PORT}/udp|Reforger game port")
    if [ -n "$A2S_PORT" ]; then
        UFW_RULES+=("${A2S_PORT}/udp|A2S server-browser query")
    fi
    if [ -z "$DOMAIN" ]; then
        UFW_RULES+=("${PANEL_PORT}/tcp|Panel web UI")
    else
        UFW_RULES+=("80/tcp|HTTP, redirected to HTTPS" "443/tcp|Panel over HTTPS")
    fi
fi

# ── Confirm ───────────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}━━━ Summary ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
if [[ "$MODE" == "full" ]]; then
    echo -e "  System user   : ${CYAN}$ARMA_USER${NC}"
    echo -e "  Server dir    : ${CYAN}$SERVER_DIR${NC}"
    echo -e "  Server name   : ${CYAN}$SERVER_NAME${NC}"
    echo -e "  Public IP     : ${CYAN}$PUBLIC_IP:$GAME_PORT${NC}"
    echo -e "  Max players   : ${CYAN}$MAX_PLAYERS${NC}"
fi
echo -e "  Panel dir     : ${CYAN}$PANEL_DIR${NC}"
echo -e "  Panel port    : ${CYAN}$PANEL_PORT${NC}"
if [ -n "$DOMAIN" ]; then
    echo -e "  Panel URL     : ${CYAN}https://$DOMAIN${NC}"
fi
if [ -n "$USE_UFW" ]; then
    echo -e "  Firewall      : ${CYAN}UFW${NC}, incoming connections allowed only on:"
    for rule in "${UFW_RULES[@]}"; do
        printf "                  ${CYAN}%-10s${NC} ${DIM}%s${NC}\n" "${rule%%|*}" "${rule#*|}"
    done
fi
echo ""
read -p "  Proceed? [Y/n]: " CONFIRM
[[ "$CONFIRM" =~ ^[Nn]$ ]] && exit 0
echo ""

# Step numbers: the full install has 6 steps, the panel-only install 1, and
# the firewall and the custom domain add one each at the end.
if [[ "$MODE" == "full" ]]; then TOTAL_STEPS=6; else TOTAL_STEPS=1; fi
PANEL_STEP=$TOTAL_STEPS
if [ -n "$USE_UFW" ]; then
    TOTAL_STEPS=$((TOTAL_STEPS + 1))
    FIREWALL_STEP=$TOTAL_STEPS
fi
if [ -n "$DOMAIN" ]; then
    TOTAL_STEPS=$((TOTAL_STEPS + 1))
    DOMAIN_STEP=$TOTAL_STEPS
fi

# ── FULL MODE: steps 1-5 ──────────────────────────────────────────────────────
if [[ "$MODE" == "full" ]]; then

    # Step 1: System user
    echo -e "${YELLOW}[1/${TOTAL_STEPS}] Creating system user '${ARMA_USER}'...${NC}"
    if id "$ARMA_USER" &>/dev/null; then
        echo -e "      ${DIM}User already exists — skipping.${NC}"
    else
        useradd -m -s /bin/bash "$ARMA_USER"
        echo -e "      ${GREEN}✓ Done.${NC}"
    fi

    # Step 2: Dependencies
    echo -e "${YELLOW}[2/${TOTAL_STEPS}] Installing system dependencies...${NC}"
    dpkg --add-architecture i386
    apt-get update -qq
    # Install Flask and bcrypt via apt rather than pip — avoids the "Cannot
    # uninstall blinker, RECORD file not found" error caused by pip trying
    # to replace apt-managed dependencies on Ubuntu 24.04.
    apt-get install -y -qq python3 curl lib32gcc-s1 binutils python3-flask python3-bcrypt
    echo -e "      ${GREEN}✓ Done.${NC}"

    # Step 3: SteamCMD
    echo -e "${YELLOW}[3/${TOTAL_STEPS}] Installing SteamCMD...${NC}"
    mkdir -p "$STEAM_DIR"
    if [ ! -f "$STEAM_DIR/steamcmd.sh" ]; then
        curl -sqL "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz" \
            | tar xz -C "$STEAM_DIR"
    fi
    chown -R "$ARMA_USER:$ARMA_USER" "$STEAM_DIR"
    echo -e "      ${GREEN}✓ Done.${NC}"

    # Step 4: Download Arma server
    echo -e "${YELLOW}[4/${TOTAL_STEPS}] Downloading Arma Reforger Dedicated Server (~15 GB)...${NC}"
    echo -e "      ${DIM}This may take 10–30 minutes depending on your connection.${NC}"
    STEAMCMD="$STEAM_DIR/steamcmd.sh"
    download_server "$SERVER_DIR"
    echo -e "      ${GREEN}✓ Arma Reforger Server downloaded.${NC}"

    # Step 5: config.json
    echo -e "${YELLOW}[5/${TOTAL_STEPS}] Generating server config.json...${NC}"
    write_server_config "$SERVER_CONFIG"
    echo -e "      ${GREEN}✓ config.json generated.${NC}"

    # Arma server systemd service
    write_server_unit arma-server "Arma Reforger Dedicated Server" "$SERVER_DIR" "$SERVER_CONFIG" "" "$MAX_FPS"
    systemctl daemon-reload
    systemctl enable arma-server
    echo -e "      ${GREEN}✓ Arma server service created.${NC}"

fi  # end full mode

# ── PANEL install (both full and panel-only modes) ────────────────────────────
echo -e "${YELLOW}[${PANEL_STEP}/${TOTAL_STEPS}] Installing management panel...${NC}"

# Dependencies (panel-only mode)
if [[ "$MODE" == "panel" ]]; then
    apt-get update -qq
    apt-get install -y -qq python3 binutils python3-flask python3-bcrypt
fi

mkdir -p "$PANEL_DIR/static"

# Copy files from script directory
for f in app.py arma_panel templates; do
    if [ -e "$SCRIPT_DIR/$f" ]; then
        cp -r "$SCRIPT_DIR/$f" "$PANEL_DIR/"
    else
        echo -e "      ${RED}WARNING: $f not found in script directory.${NC}"
    fi
done
for f in manifest.json service-worker.js icon-192.png icon-512.png css js fonts img; do
    if [ -e "$SCRIPT_DIR/static/$f" ]; then
        cp -r "$SCRIPT_DIR/static/$f" "$PANEL_DIR/static/"
    fi
done

# Hash the panel password with bcrypt so it isn't stored in plaintext.
# Falls back to plaintext only if bcrypt isn't available (shouldn't happen).
PANEL_PASSWORD_HASH=$(python3 -c "
import bcrypt, sys
print(bcrypt.hashpw(sys.argv[1].encode(), bcrypt.gensalt()).decode())
" "$PANEL_PASSWORD" 2>/dev/null || true)

# Default workshop dir for the addons that the Reforger server downloads.
WORKSHOP_DIR="${ARMA_HOME}/.config/ArmaReforger/addons"
# Default profile dir: where Reforger writes session saves. Linux dedicated
# layout puts them under `{ARMA_HOME}/.config/ArmaReforger/profile/.save/`.
PROFILE_DIR="${ARMA_HOME}/.config/ArmaReforger/profile"

# With a custom domain, nginx is the only way in: the panel listens on the
# loopback interface and trusts the client address and scheme nginx forwards.
if [ -n "$DOMAIN" ]; then
    PANEL_HOST="127.0.0.1"
    PANEL_BEHIND_PROXY="true"
else
    PANEL_HOST="0.0.0.0"
    PANEL_BEHIND_PROXY="false"
fi

# The servers added with --add-server stay in the new config.env, without the
# install folder of their own they had before they shared this one.
ADDED_SERVERS=$(grep -E '^[[:space:]]*SERVER_[0-9]+_[A-Z_]+[[:space:]]*=' "$PANEL_DIR/config.env" 2>/dev/null \
    | grep -vE '^[[:space:]]*SERVER_[0-9]+_DIR[[:space:]]*=' || true)
RESERVED_CPU=$(env_value RESERVED_CPU "$PANEL_DIR/config.env")
cat > "$PANEL_DIR/config.env" << EOF
# bcrypt-hashed admin password. Generated at install time.
PANEL_PASSWORD_HASH=${PANEL_PASSWORD_HASH}
PANEL_PORT=${PANEL_PORT}
PANEL_HOST=${PANEL_HOST}
PANEL_BEHIND_PROXY=${PANEL_BEHIND_PROXY}
SERVER_DIR=${SERVER_DIR}
SERVER_CONFIG=${SERVER_CONFIG}
LOG_DIR=${LOG_DIR}
WORKSHOP_DIR=${WORKSHOP_DIR}
PROFILE_DIR=${PROFILE_DIR}
MAX_FPS=${MAX_FPS}
STEAMCMD=${STEAM_DIR}/steamcmd.sh
# CPU core only the first server runs on: auto for the fastest, or a CPU number.
RESERVED_CPU=${RESERVED_CPU:-auto}
EOF
if [ -n "$ADDED_SERVERS" ]; then
    printf '\n# Servers added by install.sh --add-server\n%s\n' "$ADDED_SERVERS" >> "$PANEL_DIR/config.env"
fi
chmod 600 "$PANEL_DIR/config.env"
chown -R "$ARMA_USER:$ARMA_USER" "$PANEL_DIR"
if [ -n "$ADDED_SERVERS" ]; then
    write_added_units "$PANEL_DIR/config.env" "$SERVER_DIR"
fi
write_panel_sudoers "$PANEL_DIR/config.env"
write_priority "$PANEL_DIR/config.env"

cat > /etc/systemd/system/arma-panel.service << EOF
[Unit]
Description=Arma Reforger Management Panel
After=network.target

[Service]
Type=simple
User=${ARMA_USER}
WorkingDirectory=${PANEL_DIR}
ExecStart=/usr/bin/python3 ${PANEL_DIR}/app.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable arma-panel
systemctl restart arma-panel

echo -e "      ${GREEN}✓ Panel installed and started.${NC}"

if [ -z "$PUBLIC_IP" ]; then
    PUBLIC_IP=$(curl -4 -s ifconfig.me 2>/dev/null || echo "YOUR_SERVER_IP")
fi

# ── Firewall: UFW ─────────────────────────────────────────────────────────────
# Runs before the domain step so that Let's Encrypt can reach port 80.
if [ -n "$USE_UFW" ]; then
    echo -e "${YELLOW}[${FIREWALL_STEP}/${TOTAL_STEPS}] Configuring the UFW firewall...${NC}"
    if ! command -v ufw >/dev/null 2>&1; then
        apt-get install -y -qq ufw
    fi
    # Rules go in before the default policy changes: if UFW is already on,
    # the new policy applies at once.
    for rule in "${UFW_RULES[@]}"; do
        ufw allow "${rule%%|*}" comment "${rule#*|}" >/dev/null
    done
    ufw default deny incoming >/dev/null
    ufw default allow outgoing >/dev/null
    ufw --force enable >/dev/null
    echo -e "      ${GREEN}✓ UFW active; incoming connections allowed only on ${UFW_RULES[*]%%|*}.${NC}"
fi

# ── Custom domain: nginx reverse proxy and Let's Encrypt certificate ─────────
HTTPS_READY=""
UFW_OPENED=""
if [ -n "$DOMAIN" ]; then
    echo -e "${YELLOW}[${DOMAIN_STEP}/${TOTAL_STEPS}] Serving the panel on ${DOMAIN} with nginx and HTTPS...${NC}"
    apt-get install -y -qq nginx certbot python3-certbot-nginx
    systemctl enable --now nginx

    # Plain HTTP site; certbot adds the HTTPS server and the redirect to it.
    # The panel doesn't use WebSockets, so no Upgrade/Connection headers.
    NGINX_SITE="/etc/nginx/sites-available/${DOMAIN}"
    cat > "$NGINX_SITE" << EOF
# Arma Reforger panel, written by install.sh.
server {
    listen 80;
    listen [::]:80;
    server_name ${DOMAIN};

    # Same limit as the panel's own upload cap (mod list imports).
    client_max_body_size 2m;

    location / {
        proxy_pass http://127.0.0.1:${PANEL_PORT};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 60s;
        proxy_send_timeout 60s;
    }
}
EOF
    ln -sf "$NGINX_SITE" "/etc/nginx/sites-enabled/${DOMAIN}"
    # The stock welcome page would answer every other name pointing at this
    # server. Only the link is removed; sites-available/default is kept.
    rm -f /etc/nginx/sites-enabled/default
    nginx -t
    systemctl reload nginx
    echo -e "      ${GREEN}✓ nginx forwards http://${DOMAIN} to the panel.${NC}"

    # Port 80 is needed for the certificate check and the redirect, 443 for
    # the panel itself. A firewall left inactive is left alone, and one set up
    # by the firewall step already allows both.
    if [ -z "$USE_UFW" ] && command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "^Status: active"; then
        ufw allow 80/tcp >/dev/null
        ufw allow 443/tcp >/dev/null
        UFW_OPENED="yes"
        echo -e "      ${GREEN}✓ Ports 80/tcp and 443/tcp allowed in UFW.${NC}"
    fi

    # Let's Encrypt checks the domain from the Internet; a wrong DNS record is
    # the usual reason for a failure, so say so before trying.
    DOMAIN_IPS=$(getent ahostsv4 "$DOMAIN" | awk '{print $1}' | sort -u | tr '\n' ' ')
    if [[ $PUBLIC_IP =~ ^[0-9.]+$ && " $DOMAIN_IPS " != *" $PUBLIC_IP "* ]]; then
        echo -e "      ${YELLOW}${DOMAIN} resolves to: ${DOMAIN_IPS:-nothing}; this server is ${PUBLIC_IP}.${NC}"
        echo -e "      ${YELLOW}The certificate request will fail unless the DNS record points here.${NC}"
    fi

    # --redirect sends every HTTP request to HTTPS, --hsts tells browsers to
    # never use HTTP for this domain again. Renewal runs from certbot.timer.
    CERTBOT_ARGS=(--nginx -d "$DOMAIN" --non-interactive --agree-tos --redirect --hsts)
    if [ -n "$LE_EMAIL" ]; then
        CERTBOT_ARGS+=(-m "$LE_EMAIL")
    else
        CERTBOT_ARGS+=(--register-unsafely-without-email)
    fi
    if certbot "${CERTBOT_ARGS[@]}"; then
        HTTPS_READY="yes"
        echo -e "      ${GREEN}✓ Certificate installed; HTTP now redirects to HTTPS.${NC}"
    else
        echo -e "      ${RED}The certificate could not be obtained; the panel is served over HTTP for now.${NC}"
    fi
fi

# ── Final summary ─────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}${GREEN}╔══════════════════════════════════════════════════╗${NC}"
echo -e "${BOLD}${GREEN}║           Installation complete!                 ║${NC}"
echo -e "${BOLD}${GREEN}╚══════════════════════════════════════════════════╝${NC}"
echo ""
if [[ "$MODE" == "full" ]]; then
echo -e "  ${BOLD}Arma Reforger Server:${NC}"
echo -e "    Address : ${CYAN}${PUBLIC_IP}:${GAME_PORT}${NC}"
echo -e "    Start   : ${YELLOW}sudo systemctl start arma-server${NC}"
echo -e "    Status  : ${YELLOW}sudo systemctl status arma-server${NC}"
echo ""
fi
if [ -n "$HTTPS_READY" ]; then
    PANEL_URL="https://${DOMAIN}"
elif [ -n "$DOMAIN" ]; then
    PANEL_URL="http://${DOMAIN}"
else
    PANEL_URL="http://${PUBLIC_IP}:${PANEL_PORT}"
fi
echo -e "  ${BOLD}Management Panel:${NC}"
echo -e "    URL      : ${CYAN}${PANEL_URL}${NC}"
if [ -n "$HTTPS_READY" ]; then
echo -e "    HTTPS    : ${DIM}HTTP redirects to HTTPS; the certificate renews automatically (certbot.timer)${NC}"
elif [ -n "$DOMAIN" ]; then
echo -e "    HTTPS    : ${YELLOW}not set up yet.${NC} Once ${DOMAIN} points to ${PUBLIC_IP} and port 80 is open, run:"
echo -e "               ${YELLOW}sudo certbot ${CERTBOT_ARGS[*]}${NC}"
fi
echo -e "    Password : ${DIM}(the one you entered — it has been bcrypt-hashed in config.env)${NC}"
echo -e "    Restart  : ${YELLOW}sudo systemctl restart arma-panel${NC}"
echo -e "    Logs     : ${YELLOW}sudo journalctl -u arma-panel -f${NC}"
echo ""
echo -e "  ${BOLD}Update panel in the future:${NC}"
echo -e "    ${YELLOW}git pull && sudo bash install.sh --update${NC}"
echo ""
echo -e "  ${BOLD}Add another server, managed by the same panel:${NC}"
echo -e "    ${YELLOW}sudo bash install.sh --add-server${NC}"
echo ""

if [ -n "$USE_UFW" ]; then
    echo -e "  ${BOLD}Firewall (UFW):${NC}"
    echo -e "    Incoming connections are blocked, except on:"
    for rule in "${UFW_RULES[@]}"; do
        printf "      ${CYAN}%-10s${NC} ${DIM}%s${NC}\n" "${rule%%|*}" "${rule#*|}"
    done
    echo -e "    Rules    : ${YELLOW}sudo ufw status verbose${NC}"
    echo ""
fi

# Ports still to open, as "port|purpose". RCON listens on 127.0.0.1 only and
# with a domain the panel does too, so neither is listed.
FIREWALL_RULES=()
if [ -z "$USE_UFW" ]; then
    if [[ "$MODE" == "full" ]]; then
        FIREWALL_RULES+=("${GAME_PORT}/udp|Reforger game port" "${A2S_PORT}/udp|A2S server-browser query")
    fi
    if [ -z "$DOMAIN" ]; then
        FIREWALL_RULES+=("${PANEL_PORT}/tcp|Panel web UI")
    elif [ -z "$UFW_OPENED" ]; then
        FIREWALL_RULES+=("80/tcp|HTTP, redirected to HTTPS" "443/tcp|Panel over HTTPS")
    fi
fi
if [ ${#FIREWALL_RULES[@]} -gt 0 ]; then
    echo -e "${BOLD}${YELLOW}⚠  Firewall — action required${NC}"
    echo -e "  Open the following ports yourself so players (and you) can reach the"
    echo -e "  server and panel:"
    echo ""
    for rule in "${FIREWALL_RULES[@]}"; do
        printf "    ${CYAN}%-28s${NC} ${DIM}# %s${NC}\n" "sudo ufw allow ${rule%%|*}" "${rule#*|}"
    done
    echo ""
    echo -e "  Don't forget to allow SSH too, or you will lose access to this server once"
    echo -e "  UFW blocks incoming connections. Then set the default policies and turn"
    echo -e "  UFW on:"
    echo ""
    for port in $(ssh_ports); do
        printf "    ${CYAN}%-28s${NC} ${DIM}# %s${NC}\n" "sudo ufw allow ${port}/tcp" "SSH"
    done
    echo -e "    ${CYAN}sudo ufw default deny incoming${NC}"
    echo -e "    ${CYAN}sudo ufw default allow outgoing${NC}"
    echo -e "    ${CYAN}sudo ufw enable${NC}"
    echo ""
fi
if [ -z "$DOMAIN" ]; then
    echo -e "  ${DIM}Tip: bind the panel to 127.0.0.1 and SSH-tunnel instead of opening${NC}"
    echo -e "  ${DIM}${PANEL_PORT}/tcp publicly — even with the hashed password, HTTP is sniffable.${NC}"
    echo ""
fi
if [[ "$MODE" == "panel" ]] && ! python3 -c 'import json, sys; sys.exit(not isinstance(json.load(open(sys.argv[1])).get("rcon"), dict))' "$SERVER_CONFIG" 2>/dev/null; then
    echo -e "  ${DIM}Tip: to see the connected players' names in the panel and kick them, add an${NC}"
    echo -e "  ${DIM}\"rcon\" block to ${SERVER_CONFIG} and restart the server (README: Player names).${NC}"
    echo ""
fi
if [[ "$MODE" == "full" ]]; then
echo -e "  ${DIM}Tip: Connect in-game via Multiplayer → Direct Connect → ${PUBLIC_IP}:${GAME_PORT}${NC}"
echo ""
fi
