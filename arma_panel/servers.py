"""The game servers the panel manages, read from config.env.

The first server uses the keys the panel has always had (SERVER_DIR,
SERVER_CONFIG, LOG_DIR, WORKSHOP_DIR, PROFILE_DIR, MAX_FPS). install.sh
--add-server adds the others with numbered keys:

    SERVER_2_CONFIG=/home/arma/server-2/config.json
    SERVER_2_PROFILE_ROOT=/home/arma/.config/ArmaReforger-2
    SERVER_2_LOG_DIR=...       (default: <PROFILE_ROOT>/logs)
    SERVER_2_WORKSHOP_DIR=...  (default: <PROFILE_ROOT>/addons)
    SERVER_2_PROFILE_DIR=...   (default: <PROFILE_ROOT>/profile)
    SERVER_2_MAX_FPS=60        (default: MAX_FPS)

Every server runs from the same install, SERVER_DIR. Two servers running as
the same user would also share their logs, saves and downloaded mods, so
every added server is started with -profile <PROFILE_ROOT>, and none of
those folders can be shared with another server. A server whose keys are
incomplete or overlap another one is left out and logged.

Each server also has its own panel data (mod sets, config.json backups,
scenario cache): the first one in the panel directory, where it has always
been, the others in servers/<id>/.
"""

import os
import re
from dataclasses import dataclass

from .log import logger

FIRST_ID = "1"
FIRST_UNIT = "arma-server.service"

_NUMBERED_RE = re.compile(r"^SERVER_([1-9][0-9]?)_(CONFIG|PROFILE_ROOT|LOG_DIR|WORKSHOP_DIR|PROFILE_DIR|MAX_FPS)$")
# Servers added before they shared the install had their own.
_OLD_DIR_RE = re.compile(r"^SERVER_[1-9][0-9]?_DIR$")


@dataclass(frozen=True)
class Server:
    id: str
    server_dir: str
    config_path: str
    log_dir: str
    workshop_dir: str
    # Holds the .save folder of the session saves.
    profile_dir: str
    # Passed to the server with -profile; empty for the default profile.
    profile_root: str
    max_fps: str
    systemd_unit: str
    data_dir: str

    @property
    def modsets_dir(self):
        return os.path.join(self.data_dir, "modsets")

    @property
    def config_backup_dir(self):
        return os.path.join(self.data_dir, "config-backups")

    @property
    def scan_cache_file(self):
        return os.path.join(self.data_dir, ".scenario-cache.json")


def from_env(env, base_dir):
    """The servers config.env describes, the first one first."""
    first = _first(env, base_dir)
    servers = [first]
    old_dirs = sorted(key for key in env if _OLD_DIR_RE.match(key))
    if old_dirs:
        logger.warning("%s in config.env no longer used: every server runs from SERVER_DIR %s",
                       ", ".join(old_dirs), first.server_dir)
    numbers = sorted({int(m.group(1)) for key in env if (m := _NUMBERED_RE.match(key))} - {1})
    for number in numbers:
        try:
            server = _numbered(env, base_dir, number, first.server_dir)
            _check_separate(server, servers)
        except ValueError as e:
            logger.error("server %d of config.env left out: %s", number, e)
            continue
        servers.append(server)
    return tuple(servers)


def _value(env, key, default=""):
    return env.get(key, "").strip() or default


def _first(env, base_dir):
    log_dir = _value(env, "LOG_DIR", "/home/arma/.config/ArmaReforger/logs")
    return Server(
        id=FIRST_ID,
        server_dir=_value(env, "SERVER_DIR", "/home/arma/server"),
        config_path=_value(env, "SERVER_CONFIG", "/home/arma/server/config.json"),
        log_dir=log_dir,
        workshop_dir=_value(env, "WORKSHOP_DIR", "/home/arma/.config/ArmaReforger/addons"),
        # The server writes its saves next to its logs folder.
        profile_dir=_value(env, "PROFILE_DIR", os.path.join(
            os.path.dirname(log_dir.rstrip("/")) or "/home/arma/.config/ArmaReforger", "profile")),
        profile_root="",
        max_fps=_value(env, "MAX_FPS"),
        systemd_unit=FIRST_UNIT,
        data_dir=base_dir,
    )


def _numbered(env, base_dir, number, server_dir):
    prefix = f"SERVER_{number}_"

    def path(name, default=None):
        value = _value(env, prefix + name, default or "")
        if not value:
            raise ValueError(f"{prefix}{name} is missing")
        if not os.path.isabs(value):
            raise ValueError(f"{prefix}{name} must be an absolute path")
        return value

    root = path("PROFILE_ROOT")
    return Server(
        id=str(number),
        server_dir=server_dir,
        config_path=path("CONFIG"),
        log_dir=path("LOG_DIR", os.path.join(root, "logs")),
        workshop_dir=path("WORKSHOP_DIR", os.path.join(root, "addons")),
        profile_dir=path("PROFILE_DIR", os.path.join(root, "profile")),
        profile_root=root,
        max_fps=_value(env, prefix + "MAX_FPS", _value(env, "MAX_FPS")),
        systemd_unit=f"arma-server-{number}.service",
        data_dir=os.path.join(base_dir, "servers", str(number)),
    )


# What two servers can't share: the config the panel edits, and the folders
# the server writes to.
_SEPARATE = ("config_path", "log_dir", "workshop_dir", "profile_dir")


def _check_separate(server, others):
    for other in others:
        for name in _SEPARATE:
            if _same(getattr(server, name), getattr(other, name)):
                raise ValueError(f"{name} {getattr(server, name)} is also used by server {other.id}")


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))
