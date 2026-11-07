"""The panel page and the PWA files that have to live at the site root."""

from flask import Blueprint, current_app, render_template, send_from_directory

from ..security import can, current_user, ensure_csrf, public, requires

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


@bp.app_context_processor
def inject_user():
    """The logged-in user, and can(capability) for the templates to show or
    lock what depends on it."""
    return {"user": current_user(), "can": can}


@bp.get("/")
@requires()
def index():
    ensure_csrf()
    return render_template("index.html")
