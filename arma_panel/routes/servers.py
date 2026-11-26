"""The servers a user can see, for the server tabs of the page."""

from flask import Blueprint, jsonify

from ..security import requires, visible_servers
from ..services import server_update
from ..services.process import is_running
from .pages import server_label

bp = Blueprint("servers", __name__, url_prefix="/api/servers")


@bp.get("")
@requires()
def list_servers():
    """[{"id", "name", "running", "updating"}] of the servers whose status
    the user can read, the first one first."""
    return jsonify({"ok": True, "servers": [
        {"id": server.id, "name": server_label(server), "running": is_running(server),
         "updating": server_update.is_running(server)}
        for server in visible_servers()
    ]})
