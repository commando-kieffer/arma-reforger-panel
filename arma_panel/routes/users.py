"""The Users menu: the people who logged in through a login system, and the
capabilities the root user grants them, panel-wide and on each server. Root
only."""

from flask import Blueprint, jsonify, request

from .. import capabilities, config
from ..i18n import t
from ..security import csrf_protected, root_only
from ..services import login_providers, users
from .common import attempt
from .pages import server_label

bp = Blueprint("users", __name__, url_prefix="/api/users")


def _attempt(action):
    try:
        return attempt(action, write_failed="api.users_write_failed")
    except users.UsersUnreadable:
        return None, (jsonify({"ok": False, "error": t("api.users_unreadable")}), 500)


@bp.get("")
@root_only
def list_users():
    found, error = _attempt(users.all_users)
    if error:
        return error
    return jsonify({
        "ok": True,
        "users": found,
        "providers": [{"id": p.id, "label": p.label} for p in login_providers.all_providers()],
        "servers": [{"id": s.id, "name": server_label(s)} for s in config.SERVERS],
        "capabilities": [{"name": c.name, "requires": list(c.requires), "sensitive": c.sensitive, "scope": c.scope}
                         for c in capabilities.CAPABILITIES],
        "default": sorted(capabilities.DEFAULT),
    })


@bp.post("/capabilities")
@root_only
@csrf_protected
def set_capabilities():
    """{"user": key, "panel": [names], "servers": {server id: [names]}}: the
    lists replace the user's, for the servers given. Each capability needs
    the ones it requires."""
    data = request.get_json(silent=True) or {}
    _, error = _attempt(lambda: users.set_capabilities(str(data.get("user", "")), data.get("panel"),
                                                       data.get("servers")))
    if error:
        return error
    return jsonify({"ok": True})


@bp.post("/delete")
@root_only
@csrf_protected
def delete_user():
    """{"user": key}. The user is logged out, and starts again with the
    default capabilities if they log in later."""
    data = request.get_json(silent=True) or {}
    _, error = _attempt(lambda: users.delete(str(data.get("user", ""))))
    if error:
        return error
    return jsonify({"ok": True})
