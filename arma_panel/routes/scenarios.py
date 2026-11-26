"""Rescanning a server's installed addons for scenarios."""

from flask import Blueprint, jsonify

from ..capabilities import EDIT_SERVER_CONFIG
from ..security import csrf_protected, requires
from ..services.scenarios import all_scenarios, count_by_source

bp = Blueprint("scenarios", __name__, url_prefix="/api/servers/<server:server>/scenarios")


@bp.post("/rescan")
@requires(EDIT_SERVER_CONFIG)
@csrf_protected
def rescan(server):
    missions, diag = all_scenarios(server, force_rescan=True)
    return jsonify({
        "ok": True,
        "missions": missions,
        "missions_count": count_by_source(missions),
        "diag": diag,
    })
