"""Start, stop, restart and force stop the dedicated server, and update it
with SteamCMD."""

import time

from flask import Blueprint, jsonify, request

from ..capabilities import CONTROL_SERVER, MAINTAIN_SERVER
from ..i18n import t, tn
from ..log import logger
from ..security import csrf_protected, requires
from ..services import server_update
from ..services.process import force_stop, get_server_pid, start_server, stop_server
from ..services.server_config import ChangeRejected

bp = Blueprint("server", __name__, url_prefix="/api")


@bp.post("/start")
@requires(CONTROL_SERVER)
@csrf_protected
def start():
    if get_server_pid():
        return jsonify({"ok": False, "error": t("api.server_running")})
    return _start()


@bp.post("/stop")
@requires(CONTROL_SERVER)
@csrf_protected
def stop():
    pid = get_server_pid()
    if not pid:
        return jsonify({"ok": False, "error": t("api.server_not_running")})
    try:
        stop_server(pid)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@bp.post("/restart")
@requires(CONTROL_SERVER)
@csrf_protected
def restart():
    pid = get_server_pid()
    if pid:
        try:
            stop_server(pid)
            time.sleep(3)
        except Exception as e:
            return jsonify({"ok": False, "error": t("api.stop_failed", error=e)})
    return _start()


def _start():
    """Start the server, unless SteamCMD is replacing its files."""
    try:
        with server_update.no_update_running():
            start_server()
        return jsonify({"ok": True})
    except ChangeRejected as e:
        return jsonify({"ok": False, "error": str(e)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@bp.post("/force-stop")
@requires(MAINTAIN_SERVER)
@csrf_protected
def force_stop_server():
    """For a server that a normal stop doesn't reach: every server process
    gets SIGINT, then SIGKILL if it's still there (services/process.py)."""
    result = force_stop()
    if not result["found"]:
        return jsonify({"ok": False, "error": t("api.force_stop_none")})
    logger.warning("force stop: processes %s, killed %s, still running %s, not allowed %s",
                   result["found"], result["killed"], result["remaining"], result["denied"])
    if result["remaining"]:
        message = tn("api.force_stop_remaining", len(result["remaining"]), pids=_pids(result["remaining"]))
        if result["denied"]:
            message += tn("api.force_stop_denied", len(result["denied"]), pids=_pids(result["denied"]))
        return jsonify({"ok": False, "error": message})
    message = tn("api.force_stopped", len(result["found"]))
    if result["killed"]:
        message += tn("api.force_stop_killed", len(result["killed"]), pids=_pids(result["killed"]))
    if result["systemd"]:
        message += t("api.force_stop_systemd")
    return jsonify({"ok": True, "message": message})


@bp.get("/server/update")
@requires(MAINTAIN_SERVER)
def update_state():
    """The update in progress or the last one, and the installed build."""
    return jsonify({"ok": True, **server_update.state(), "installed": server_update.installed_build(),
                    "server_running": get_server_pid() is not None})


@bp.post("/server/update")
@requires(MAINTAIN_SERVER)
@csrf_protected
def update():
    """{"validate": bool}: also check every installed file (slower)."""
    validate = (request.get_json(silent=True) or {}).get("validate") is True
    try:
        server_update.start(validate, lambda: get_server_pid() is not None)
    except ChangeRejected as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    return jsonify({"ok": True})


def _pids(pids):
    return ", ".join(str(pid) for pid in pids)
