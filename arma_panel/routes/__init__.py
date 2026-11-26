"""Flask blueprints, one per area of the panel."""

from werkzeug.routing import BaseConverter, ValidationError

from .. import config
from ..servers import Server
from . import (auth, branding, logs, monitoring, mods, pages, persistence, scenarios, server,
               server_config, servers, settings, themes, users, workshop)

BLUEPRINTS = (
    pages.bp,
    auth.bp,
    settings.bp,
    themes.bp,
    branding.bp,
    servers.bp,
    monitoring.bp,
    logs.bp,
    server.bp,
    server_config.bp,
    mods.bp,
    workshop.bp,
    persistence.bp,
    scenarios.bp,
    users.bp,
)


class ServerConverter(BaseConverter):
    """<server:server> in a route: the id of a server of config.env, given
    to the view as its Server. Any other id doesn't match the route (404)."""

    regex = r"[0-9]+"

    def to_python(self, value):
        found = config.server_by_id(value)
        if found is None:
            raise ValidationError()
        return found

    def to_url(self, value):
        return value.id if isinstance(value, Server) else str(value)


def register_blueprints(app):
    # Before the routes using it are added.
    app.url_map.converters["server"] = ServerConverter
    for bp in BLUEPRINTS:
        app.register_blueprint(bp)
