"""Session persistence settings and save file management. The settings
are saved with the other config.json sections (routes/server_config.py)."""

from flask import Blueprint, jsonify

from ..capabilities import FLUSH_SAVES, READ_SERVER_CONFIG
from ..i18n import t
from ..security import csrf_protected, requires
from ..services import config_fields
from ..services.config_fields import PERSISTENCE_FIELDS
from ..services.persistence import flush_saves, persistence_mode, scan_saves
from ..services.process import get_server_pid
from ..services.server_config import read_config

bp = Blueprint("persistence", __name__, url_prefix="/api/servers/<server:server>/persistence")


@bp.get("")
@requires(READ_SERVER_CONFIG)
def get_persistence(server):
    cfg = read_config(server)
    return jsonify({
        "mode":        persistence_mode(cfg),
        **config_fields.form_values(cfg, PERSISTENCE_FIELDS),
        "saves":       scan_saves(server),
        "profile_dir": server.profile_dir,
    })


@bp.post("/flush")
@requires(FLUSH_SAVES)
@csrf_protected
def flush(server):
    # Refuse to delete saves while the server is running — the game holds file
    # handles and may rewrite them mid-flush, which leaves us with partials.
    if get_server_pid(server):
        return jsonify({"ok": False, "error": t("api.stop_before_flush")})
    try:
        removed = flush_saves(server)
        return jsonify({"ok": True, "removed": removed, "saves": scan_saves(server)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})
