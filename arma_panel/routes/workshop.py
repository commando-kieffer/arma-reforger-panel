"""Mods a server has downloaded, and removing them from disk."""

from flask import Blueprint, jsonify

from ..capabilities import EDIT_MODS, READ_SERVER_CONFIG
from ..i18n import t
from ..log import logger
from ..security import csrf_protected, requires
from ..services import modsets, workshop
from ..services.process import get_server_pid
from ..services.scenarios import refresh_scenarios
from ..services.server_config import ChangeRejected, ConfigError, load_config, read_config
from .common import attempt

bp = Blueprint("workshop", __name__, url_prefix="/api/servers/<server:server>/workshop")


def _config_mod_ids(cfg):
    """Ids of the mods in config.json's game.mods: the ones the server loads."""
    game = cfg.get("game")
    mods = game.get("mods") if isinstance(game, dict) else None
    if not isinstance(mods, list):
        return set()
    return {str(m.get("modId", "")).strip().upper() for m in mods if isinstance(m, dict)}


def _sets_by_mod(server):
    """{mod id: [names of the server's mod sets holding it]}, empty when the
    sets can't be read."""
    try:
        sets = modsets.overview(server)["sets"]
    except (ConfigError, OSError):
        return {}
    found = {}
    for mod_set in sets:
        for mod in mod_set["mods"]:
            found.setdefault(str(mod.get("modId", "")).strip().upper(), []).append(mod_set["name"])
    return found


@bp.get("")
@requires(READ_SERVER_CONFIG)
def installed(server):
    in_config = _config_mod_ids(read_config(server))
    sets = _sets_by_mod(server)
    return jsonify({
        "ok": True,
        "dir": server.workshop_dir,
        "running": get_server_pid(server) is not None,
        "mods": [{**mod, "in_use": mod["id"] in in_config, "sets": sets.get(mod["id"], [])}
                 for mod in workshop.installed_mods(server)],
    })


@bp.post("/<mod_id>/uninstall")
@requires(EDIT_MODS)
@csrf_protected
def uninstall(server, mod_id):
    """Delete a downloaded mod. Refused while the server runs, since it may
    have the files loaded (dependencies included), and for a mod listed in
    config.json, which the server would download again at the next start."""
    if get_server_pid(server) is not None:
        return jsonify({"ok": False, "error": t("api.stop_before_uninstall")}), 409

    def remove():
        if mod_id.strip().upper() in _config_mod_ids(load_config(server)):
            raise ChangeRejected(t("api.workshop_mod_in_use"))
        return workshop.uninstall(server, mod_id)

    removed, error = attempt(remove, write_failed="api.workshop_remove_failed")
    if error:
        return error
    logger.info("removed mod %s from the workshop folder of server %s (%d folder(s))", mod_id, server.id, removed)
    # Its scenarios leave the scenario list.
    refresh_scenarios(server)
    return jsonify({"ok": True, "removed": removed})
