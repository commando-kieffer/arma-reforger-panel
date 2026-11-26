"""Reading and writing the dedicated server's config.json.

Every change goes through update_config(): the file is read strictly, so a
config that can't be parsed is never overwritten with a partial one; the
previous version is copied to the backup folder; and the new content replaces
the file in a single rename, so the server never reads a half-written file.

The config.json editor replaces the whole text instead (replace_config_text),
with the same lock, backup and rename. It works on a file that doesn't parse,
so it can be used to repair one.
"""

import copy
import hashlib
import json
import os
import shutil
import threading
from datetime import datetime

from ..log import logger
from .files import write_atomic, write_atomic_bytes

BACKUP_KEEP = 20

# Flask serves requests on several threads: two saves must not interleave
# their read-modify-write sequences.
_write_lock = threading.Lock()


class ConfigError(Exception):
    """config.json is missing, unreadable or not a JSON object."""


class ChangeRejected(Exception):
    """Raised by an update callback to cancel the change; nothing is written."""


class ConfigChanged(Exception):
    """config.json changed since the editor loaded it; nothing is written."""


def load_config(server):
    """Parse the server's config.json, raising ConfigError instead of guessing."""
    try:
        with open(server.config_path, encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        raise ConfigError(f"{server.config_path} not found") from None
    except json.JSONDecodeError as e:
        raise ConfigError(f"invalid JSON at line {e.lineno}, column {e.colno}: {e.msg}") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(str(e)) from None
    if not isinstance(cfg, dict):
        raise ConfigError("the top-level value is not a JSON object")
    return cfg


def read_config(server):
    """Lenient read for display only. Never use the result to write the file."""
    try:
        return load_config(server)
    except ConfigError:
        return {}


def update_config(server, mutate):
    """Apply `mutate(cfg)` to the server's config.json and save the result.

    Returns whatever `mutate` returns. Raises ConfigError if the current file
    can't be read, ChangeRejected if `mutate` refused the change, and OSError
    if writing failed; config.json is left untouched in all three cases. The
    file isn't rewritten when `mutate` changed nothing.
    """
    with _write_lock:
        cfg = load_config(server)
        before = copy.deepcopy(cfg)
        result = mutate(cfg)
        if cfg != before:
            _backup(server)
            _write_atomic(server, cfg)
        return result


def read_config_text(server):
    """(text, SHA-256 of the file) as stored, valid JSON or not. Raises
    ConfigError when the file can't be read."""
    try:
        with open(server.config_path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        raise ConfigError(f"{server.config_path} not found") from None
    except OSError as e:
        raise ConfigError(str(e)) from None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ConfigError(str(e)) from None
    return text, hashlib.sha256(data).hexdigest()


def replace_config_text(server, text, expected_sha256):
    """Replace config.json with `text`, unless the file changed since the
    version whose SHA-256 is `expected_sha256` was read: ConfigChanged is
    raised then. The text is written as is; checking it is up to the caller."""
    if not text.endswith("\n"):
        text += "\n"
    with _write_lock:
        _, current = read_config_text(server)
        if current != expected_sha256:
            raise ConfigChanged()
        _backup(server)
        data = text.encode("utf-8")
        write_atomic_bytes(os.path.realpath(server.config_path), data)
        return hashlib.sha256(data).hexdigest()


def list_backups(server):
    try:
        names = os.listdir(server.config_backup_dir)
    except OSError:
        return []
    return sorted(n for n in names if n.startswith("config-") and n.endswith(".json"))


def _backup(server):
    # A failed backup is logged but doesn't block the save: the atomic write
    # below is what protects the file itself.
    try:
        os.makedirs(server.config_backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shutil.copy2(server.config_path, os.path.join(server.config_backup_dir, f"config-{stamp}.json"))
        for name in list_backups(server)[:-BACKUP_KEEP]:
            os.remove(os.path.join(server.config_backup_dir, name))
    except OSError as e:
        logger.warning("could not back up config.json: %s", e)


def _write_atomic(server, cfg):
    # Resolve a symlinked config.json so the link keeps pointing at the new file.
    path = os.path.realpath(server.config_path)
    write_atomic(path, json.dumps(cfg, indent="\t", ensure_ascii=False) + "\n")


def server_name(server):
    """The name players see in the server browser (game.name), or None."""
    game = read_config(server).get("game")
    name = game.get("name") if isinstance(game, dict) else None
    return name.strip() if isinstance(name, str) and name.strip() else None
