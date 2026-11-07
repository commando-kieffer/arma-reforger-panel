"""Flask blueprints, one per area of the panel."""

from . import (auth, branding, logs, monitoring, mods, pages, persistence, scenarios, server,
               server_config, settings, themes, users, workshop)

BLUEPRINTS = (
    pages.bp,
    auth.bp,
    settings.bp,
    themes.bp,
    branding.bp,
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


def register_blueprints(app):
    for bp in BLUEPRINTS:
        app.register_blueprint(bp)
