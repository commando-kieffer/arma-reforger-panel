"""The panel pages, one per server, and the PWA files that have to live at
the site root."""

from flask import Blueprint, current_app, redirect, render_template, send_from_directory, session, url_for

from ..capabilities import READ_SERVER_STATUS
from ..i18n import t
from ..security import can, current_user, ensure_csrf, public, requires, visible_servers
from ..services.server_config import server_name

bp = Blueprint("pages", __name__)


@bp.get("/manifest.json")
@public
def manifest():
    return send_from_directory(current_app.static_folder, "manifest.json",
                               mimetype="application/manifest+json")


@bp.get("/service-worker.js")
@public
def service_worker():
    # Served from the root rather than /static/ so the worker's scope is the whole panel.
    return send_from_directory(current_app.static_folder, "service-worker.js",
                               mimetype="application/javascript")


def server_label(server):
    """The server's name in config.json, or "Server <id>" without one."""
    return server_name(server) or t("servers.fallback_name", id=server.id)


@bp.app_context_processor
def inject_user():
    """The logged-in user, and can(capability) for the templates to show or
    lock what depends on it, on the server of the page."""
    return {"user": current_user(), "can": can}


@bp.get("/")
@requires()
def index():
    """The page of the server viewed last, or of the first one the user can
    see. Without any, the page only has the panel-wide menus."""
    servers = visible_servers()
    if servers:
        last = next((s for s in servers if s.id == session.get("server")), servers[0])
        return redirect(url_for("pages.server_page", server=last))
    ensure_csrf()
    return render_template("index.html", server=None, servers=[], capabilities=sorted(current_user().held()))


@bp.get("/servers/<server:server>")
@requires()
def server_page(server):
    if not can(READ_SERVER_STATUS):
        return redirect(url_for("pages.index"))
    ensure_csrf()
    session["server"] = server.id
    servers = [{"id": s.id, "label": server_label(s)} for s in visible_servers()]
    return render_template("index.html", server=server, server_label=server_label(server), servers=servers,
                           capabilities=sorted(current_user().held(server.id)))
