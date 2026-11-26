"""Helpers shared by the tests: game servers whose folders are in a
temporary directory."""

import os
import tempfile
from unittest import mock

from arma_panel import config
from arma_panel.servers import FIRST_ID, FIRST_UNIT, Server


def temp_dir(test):
    """A temporary directory removed after `test`."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    return tmp.name


def make_server(root, server_id=FIRST_ID, **fields):
    """A Server with every folder under root/<server_id>/; `fields` replace
    the defaults. Nothing is created on disk."""
    base = os.path.join(root, server_id)
    values = {
        "id": server_id,
        "server_dir": os.path.join(base, "server"),
        "config_path": os.path.join(base, "server", "config.json"),
        "log_dir": os.path.join(base, "profile", "logs"),
        "workshop_dir": os.path.join(base, "profile", "addons"),
        "profile_dir": os.path.join(base, "profile", "profile"),
        "profile_root": "" if server_id == FIRST_ID else os.path.join(base, "profile"),
        "max_fps": "",
        "systemd_unit": FIRST_UNIT if server_id == FIRST_ID else f"arma-server-{server_id}.service",
        "data_dir": os.path.join(base, "panel"),
    }
    values.update(fields)
    return Server(**values)


def use_servers(test, *servers):
    """Make `servers` the panel's servers until the end of `test`."""
    patcher = mock.patch.object(config, "SERVERS", tuple(servers))
    patcher.start()
    test.addCleanup(patcher.stop)
    return servers[0]
