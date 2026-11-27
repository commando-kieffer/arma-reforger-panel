"""Start, stop, restart and force stop a dedicated server, and update the
install every server runs from with SteamCMD."""

from flask import Blueprint, jsonify, request

from .. import config
from ..capabilities import CONTROL_SERVER, MAINTAIN_SERVER
from ..i18n import t, tn
from ..log import logger
from ..security import csrf_protected, current_user, requires
from ..services import server_update
from ..services.process import (ServiceError, force_stop, get_server_pid, is_running, restart_server,
                                start_server, stop_server)
from ..services.server_config import ChangeRejected
from .pages import server_label

bp = Blueprint("server", __name__, url_prefix="/api/servers/<server:server>")


@bp.post("/start")
@requires(CONTROL_SERVER)
@csrf_protected
def start(server):
    if get_server_pid(server):
        return jsonify({"ok": False, "error": t("api.server_running")})
    return _answer(lambda: _start(server))


@bp.post("/stop")
@requires(CONTROL_SERVER)
@csrf_protected
def stop(server):
    if not get_server_pid(server):
        return jsonify({"ok": False, "error": t("api.server_not_running")})
    try:
        stop_server(server)
        return jsonify({"ok": True})
    except ServiceError as e:
        return jsonify({"ok": False, "error": str(e)})
    except OSError as e:
        return jsonify({"ok": False, "error": t("api.stop_failed", error=e)})


@bp.post("/restart")
@requires(CONTROL_SERVER)
@csrf_protected
def restart(server):
    # The wait for the server to quit happens outside the update lock, which
    # the status polls of every page take.
    return _answer(lambda: restart_server(server, server_update.no_update_running))


def _start(server):
    """Start the server, unless SteamCMD is replacing its files."""
    with server_update.no_update_running():
        start_server(server)


def _answer(action):
    """Run `action`; answer with its error message if it fails."""
    try:
        action()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@bp.post("/force-stop")
@requires(MAINTAIN_SERVER)
@csrf_protected
def force_stop_server(server):
    """For a server that a normal stop doesn't reach: every process of this
    server gets SIGINT, then SIGKILL if it's still there (services/process.py)."""
    result = force_stop(server)
    if not result["found"]:
        return jsonify({"ok": False, "error": t("api.force_stop_none")})
    logger.warning("force stop of server %s: processes %s, killed %s, still running %s, not allowed %s",
                   server.id, result["found"], result["killed"], result["remaining"], result["denied"])
    if result["remaining"]:
        message = tn("api.force_stop_remaining", len(result["remaining"]), pids=_pids(result["remaining"]))
        if result["denied"]:
            message += tn("api.force_stop_denied", len(result["denied"]), pids=_pids(result["denied"]))
        return jsonify({"ok": False, "error": message})
    message = tn("api.force_stopped", len(result["found"]))
    if result["killed"]:
        message += tn("api.force_stop_killed", len(result["killed"]), pids=_pids(result["killed"]))
    if result["systemd"]:
        message += t("api.force_stop_systemd", unit=server.systemd_unit.removesuffix(".service"))
    return jsonify({"ok": True, "message": message})


# The update replaces the files of every server, and none of them can start
# until it ends: it needs the capability on every server, not only on the
# one whose menu it's started from.

def _may_update():
    user = current_user()
    return all(user.can(MAINTAIN_SERVER, server=server.id) for server in config.SERVERS)


def _running_servers():
    return [server_label(server) for server in config.SERVERS if is_running(server)]


@bp.get("/update")
@requires(MAINTAIN_SERVER)
def update_state(server):
    """The update in progress or the last one, the installed build, and why
    an update can't be started now ("blocked", empty when it can). "servers"
    names every server the update is for."""
    allowed = _may_update()
    running = _running_servers() if allowed else []
    if not allowed:
        blocked = t("update.needs_every_server")
    elif running:
        blocked = (t("update.stop_first") if len(config.SERVERS) == 1
                   else t("update.stop_servers", servers=", ".join(running)))
    else:
        blocked = ""
    return jsonify({"ok": True, **server_update.state(), "installed": server_update.installed_build(),
                    "blocked": blocked,
                    "servers": [server_label(s) for s in config.SERVERS] if allowed else [server_label(server)]})


@bp.post("/update")
@requires(MAINTAIN_SERVER)
@csrf_protected
def update(server):
    """{"validate": bool}: also check every installed file (slower)."""
    if not _may_update():
        return jsonify({"ok": False, "error": t("update.needs_every_server")}), 403
    validate = (request.get_json(silent=True) or {}).get("validate") is True
    try:
        server_update.start(validate, _running_servers)
    except ChangeRejected as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    return jsonify({"ok": True})


def _pids(pids):
    return ", ".join(str(pid) for pid in pids)
