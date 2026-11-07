"""Panel users and the capabilities they hold.

The root user logs in with the panel password of config.env and holds every
capability. The others log in through a login system of login-providers.json
(services/login_providers.py). The first time they do, they're recorded with
the default capabilities, and the root user grants them more from the Users
menu.

users.json, in the panel directory:

    {"users": {"ck-forum:42": {"provider": "ck-forum", "subject": "42", "name": "Kieffer",
                               "capabilities": ["CAN_READ_SERVER_STATUS"],
                               "created_at": 1730000000, "last_login_at": 1730000000}}}

A session only holds the user's key: the record is read at each request, so
a change of capabilities applies at once, and a session whose user was
removed, or whose login system is no longer set up, is logged out.
"""

import json
import os
import threading
import time
from dataclasses import dataclass

from .. import capabilities, config
from ..i18n import t
from ..log import logger
from . import login_providers
from .files import write_atomic
from .server_config import ChangeRejected

ROOT_KEY = "root"

_lock = threading.Lock()


class UsersUnreadable(Exception):
    """users.json exists but can't be read: nobody but root can log in."""


@dataclass(frozen=True)
class User:
    key: str
    name: str
    capabilities: frozenset
    is_root: bool = False

    def can(self, *names):
        return set(names) <= self.capabilities


ROOT = User(ROOT_KEY, "root", capabilities.ALL, is_root=True)


def from_session(key):
    """The user a session belongs to, or None when it belongs to nobody
    the panel knows."""
    if key == ROOT_KEY:
        return ROOT
    if not isinstance(key, str):
        return None
    try:
        record = _read()["users"].get(key)
    except UsersUnreadable:
        return None
    if not isinstance(record, dict) or login_providers.get(record.get("provider")) is None:
        return None
    return _user(key, record)


def record_login(provider_id, subject, name):
    """Record a login through a login system and return the user. A user
    seen for the first time gets the default capabilities. Raises
    UsersUnreadable or OSError."""
    key = f"{provider_id}:{subject}"
    now = int(time.time())
    with _lock:
        data = _read()
        record = data["users"].get(key)
        if not isinstance(record, dict):
            record = {"provider": provider_id, "subject": subject,
                      "capabilities": sorted(capabilities.DEFAULT), "created_at": now}
            logger.info("new panel user %s (%s), with %s", key, name, ", ".join(record["capabilities"]))
        record.update(name=name, last_login_at=now)
        data["users"][key] = record
        _write(data)
    return _user(key, record)


def all_users():
    """Every recorded user, most recent login first, as plain dicts."""
    users = []
    for key, record in _read()["users"].items():
        if not isinstance(record, dict):
            continue
        provider = login_providers.get(record.get("provider"))
        users.append({
            "key": key,
            "name": record.get("name") or key,
            "provider": record.get("provider"),
            "provider_label": provider.label if provider else None,
            "subject": record.get("subject"),
            "capabilities": sorted(_user(key, record).capabilities),
            "created_at": record.get("created_at"),
            "last_login_at": record.get("last_login_at"),
        })
    return sorted(users, key=lambda u: u["last_login_at"] or 0, reverse=True)


def set_capabilities(key, names):
    """Replace a user's capabilities. Raises ChangeRejected."""
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ChangeRejected(t("api.invalid_request"))
    unknown = sorted(set(names) - capabilities.ALL)
    if unknown:
        raise ChangeRejected(t("api.unknown_capability", name=unknown[0]))
    missing = capabilities.missing_requirements(names)
    if missing:
        raise ChangeRejected(t("api.capability_requires", name=missing[0][0], required=missing[0][1]))
    with _lock:
        data = _read()
        record = data["users"].get(key)
        if not isinstance(record, dict):
            raise ChangeRejected(t("api.unknown_user"))
        record["capabilities"] = sorted(set(names))
        _write(data)
    logger.info("capabilities of panel user %s set to: %s", key, ", ".join(sorted(set(names))) or "none")


def delete(key):
    """Forget a user. They can log in again, with the default capabilities.
    Raises ChangeRejected."""
    with _lock:
        data = _read()
        if data["users"].pop(key, None) is None:
            raise ChangeRejected(t("api.unknown_user"))
        _write(data)
    logger.info("panel user %s removed", key)


def _user(key, record):
    stored = record.get("capabilities")
    names = {n for n in stored if isinstance(n, str)} if isinstance(stored, list) else set()
    return User(key, str(record.get("name") or key), capabilities.effective(names))


def _read():
    try:
        with open(config.USERS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"users": {}}
    except (OSError, ValueError) as e:
        logger.error("%s can't be read (%s): only root can log in until it's fixed", config.USERS_FILE, e)
        raise UsersUnreadable(str(e)) from None
    if not isinstance(data, dict) or not isinstance(data.get("users"), dict):
        logger.error('%s has no "users" object: only root can log in until it\'s fixed', config.USERS_FILE)
        raise UsersUnreadable("no users object")
    return data


def _write(data):
    created = not os.path.exists(config.USERS_FILE)
    write_atomic(config.USERS_FILE, json.dumps(data, indent="\t", ensure_ascii=False) + "\n")
    if created:
        os.chmod(config.USERS_FILE, 0o600)
