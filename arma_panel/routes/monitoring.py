"""Endpoints polled by the dashboard (status, metrics and players), and
kicking a player from the list."""

import time

from flask import Blueprint, jsonify, request

from ..capabilities import KICK_PLAYERS, READ_PLAYERS, READ_SERVER_CONFIG, READ_SERVER_STATUS
from ..i18n import t
from ..security import can, csrf_protected, ensure_csrf, requires
from ..services import server_update
from ..services.metrics import get_cpu_ram, get_system_ram
from ..services.players import get_players, kick
from ..services.process import format_uptime, get_process_uptime, get_server_pid
from ..services.scenarios import all_scenarios_cached, count_by_source, get_map_name
from ..services.server_config import ChangeRejected, ConfigError, load_config, read_config

bp = Blueprint("monitoring", __name__, url_prefix="/api/servers/<server:server>")


@bp.get("/status")
@requires(READ_SERVER_STATUS)
def status(server):
    pid = get_server_pid(server)
    try:
        cfg, config_error = load_config(server), None
    except ConfigError as e:
        cfg, config_error = {}, str(e)
    cpu, ram = get_cpu_ram(pid) if pid else (0.0, 0.0)
    ram_used, ram_total = get_system_ram()
    uptime_sec = get_process_uptime(pid) if pid else 0
    status = {
        "running":        pid is not None,
        "updating":       server_update.is_running(server),
        "pid":            pid,
        "map":            get_map_name(server, cfg) or t("status.unknown_mission"),
        "uptime":         format_uptime(uptime_sec) if pid else "—",
        "uptime_sec":     uptime_sec,
        "server_name":    cfg.get("game", {}).get("name", "—"),
        "ip":             cfg.get("publicAddress", "—"),
        "port":           cfg.get("publicPort", "—"),
        "cpu":            cpu,
        "ram_process":    ram,
        "ram_used":       ram_used,
        "ram_total":      ram_total,
        "csrf":           ensure_csrf(),
    }
    # What the configuration cards need, for the users who see them.
    if can(READ_SERVER_CONFIG):
        missions = all_scenarios_cached(server)
        status.update({
            "scenario_id":    cfg.get("game", {}).get("scenarioId", ""),
            "missions":       missions,
            "missions_count": count_by_source(missions),
            "config_error":   config_error,
        })
    return jsonify(status)


@bp.get("/metrics")
@requires(READ_SERVER_STATUS)
def metrics(server):
    pid = get_server_pid(server)
    cpu, ram = get_cpu_ram(pid) if pid else (0.0, 0.0)
    ram_used, ram_total = get_system_ram()
    return jsonify({
        "cpu": cpu, "ram_process": ram,
        "ram_used": ram_used, "ram_total": ram_total,
        "running": pid is not None, "ts": int(time.time()),
    })


@bp.get("/players")
@requires(READ_SERVER_STATUS)
def players(server):
    """The player count, shown in the status card, and the list of players
    (names and identity IDs) for the users allowed to read it."""
    result = get_players(server.id, get_server_pid(server) is not None, read_config(server))
    if not can(READ_PLAYERS):
        result = {key: value for key, value in result.items() if key in ("state", "count", "max")}
    return jsonify(result)


@bp.post("/players/kick")
@requires(KICK_PLAYERS)
@csrf_protected
def kick_player(server):
    """{"id": player number, "uid": identity ID}, both from the list shown.
    The player can join again (#kick isn't a ban)."""
    data = request.get_json(silent=True) or {}
    player_id, uid = data.get("id"), data.get("uid")
    if isinstance(player_id, bool) or not isinstance(player_id, int) or player_id < 0 or not isinstance(uid, str):
        return jsonify({"ok": False, "error": t("api.invalid_request")}), 400
    if get_server_pid(server) is None:
        return jsonify({"ok": False, "error": t("api.server_not_running")}), 409
    try:
        name = kick(server.id, load_config(server), player_id, uid)
    except ConfigError as e:
        return jsonify({"ok": False, "error": t("api.config_unreadable", error=e)}), 500
    except ChangeRejected as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    return jsonify({"ok": True, "name": name})
