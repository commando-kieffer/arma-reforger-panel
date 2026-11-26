"""Panel users and the capabilities they hold.

The root user logs in with the panel password of config.env and holds every
capability on every server. The others log in through a login system of
login-providers.json (services/login_providers.py). The first time they do,
they're recorded with the default capabilities on each server, and the root
user grants them more from the Users menu.

users.json, in the panel directory:

    {"users": {"ck-forum:42": {
        "provider": "ck-forum", "subject": "42", "name": "Kieffer",
        "capabilities": ["CAN_MANAGE_PANEL_SETTINGS"],
        "servers": {"1": ["CAN_READ_SERVER_STATUS", "CAN_READ_LOGS"], "2": []},
        "created_at": 1730000000, "last_login_at": 1730000000}}}

"capabilities" holds the panel-wide capabilities and "servers" those of each
server, by server id. A server missing from "servers" (one added to
config.env after the root user last saved the user) gives the default
capabilities. Records written before the panel had several servers have no
"servers": their "capabilities" then also hold those of the first server.

A session only holds the user's key: the record is read at each request, so
a change of capabilities applies at once, and a session whose user was
removed, or whose login system is no longer set up, is logged out.
"""

import json
import os
import threading
import time
from dataclasses import dataclass, field

from .. import capabilities, config
from ..i18n import t
from ..log import logger
from ..servers import FIRST_ID
from . import login_providers
from .files import write_atomic
from .server_config import ChangeRejected

ROOT_KEY = "root"

_lock = threading.Lock()


class UsersUnreadable(Exception):
    """users.json exists but can't be read: nobody but root can log in."""


@dataclass(frozen=True, eq=False)
class User:
    key: str
    name: str
    # Panel-wide capabilities.
    panel: frozenset = frozenset()
    # Capabilities on each server, by server id.
    servers: dict = field(default_factory=dict)
    is_root: bool = False

    def on_server(self, server_id):
        """The capabilities the user holds on the server `server_id`."""
        if self.is_root:
            return capabilities.SERVER_CAPABILITIES
        return self.servers.get(server_id, capabilities.DEFAULT)

    def held(self, server_id=None):
        """Every capability the user holds, panel-wide and on the server
        `server_id` when one is given."""
        if self.is_root:
            return capabilities.ALL if server_id else capabilities.PANEL_CAPABILITIES
        return self.panel | (self.on_server(server_id) if server_id else frozenset())

    def can(self, *names, server=None):
        """Whether the user holds all of `names`: the panel-wide ones, and
        the others on the server whose id is `server`. A capability held per
        server is refused without a server."""
        held = self.held(server)
        return all(name in held for name in names)


ROOT = User(ROOT_KEY, "root", is_root=True)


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
    seen for the first time gets the default capabilities on every server.
    Raises UsersUnreadable or OSError."""
    key = f"{provider_id}:{subject}"
    now = int(time.time())
    with _lock:
        data = _read()
        record = data["users"].get(key)
        if not isinstance(record, dict):
            record = {"provider": provider_id, "subject": subject, "capabilities": [],
                      "servers": {server.id: sorted(capabilities.DEFAULT) for server in config.SERVERS},
                      "created_at": now}
            logger.info("new panel user %s (%s), with %s on every server", key, name,
                        ", ".join(sorted(capabilities.DEFAULT)))
        record.update(name=name, last_login_at=now)
        data["users"][key] = record
        _write(data)
    return _user(key, record)


def all_users():
    """Every recorded user, most recent login first, as plain dicts, with
    their capabilities on each server of config.env."""
    users = []
    for key, record in _read()["users"].items():
        if not isinstance(record, dict):
            continue
        provider = login_providers.get(record.get("provider"))
        user = _user(key, record)
        users.append({
            "key": key,
            "name": record.get("name") or key,
            "provider": record.get("provider"),
            "provider_label": provider.label if provider else None,
            "subject": record.get("subject"),
            "panel": sorted(user.panel),
            "servers": {server.id: sorted(user.on_server(server.id)) for server in config.SERVERS},
            "created_at": record.get("created_at"),
            "last_login_at": record.get("last_login_at"),
        })
    return sorted(users, key=lambda u: u["last_login_at"] or 0, reverse=True)


def set_capabilities(key, panel, servers):
    """Replace a user's panel-wide capabilities with `panel`, and their
    capabilities on each server of `servers` ({server id: names}); the
    servers left out keep theirs. Raises ChangeRejected."""
    panel = _checked(panel, capabilities.PANEL)
    if not isinstance(servers, dict):
        raise ChangeRejected(t("api.invalid_request"))
    checked = {}
    for server_id, names in servers.items():
        if config.server_by_id(server_id) is None:
            raise ChangeRejected(t("api.unknown_server"))
        checked[server_id] = _checked(names, capabilities.SERVER)
    with _lock:
        data = _read()
        record = data["users"].get(key)
        if not isinstance(record, dict):
            raise ChangeRejected(t("api.unknown_user"))
        stored = _stored_servers(record)
        stored.update({server_id: sorted(names) for server_id, names in checked.items()})
        record.update(capabilities=sorted(panel), servers=stored)
        _write(data)
    logger.info("capabilities of panel user %s set to: panel %s; %s", key, ", ".join(sorted(panel)) or "none",
                "; ".join(f"server {sid} {', '.join(sorted(names)) or 'none'}" for sid, names in sorted(checked.items())))


def delete(key):
    """Forget a user. They can log in again, with the default capabilities.
    Raises ChangeRejected."""
    with _lock:
        data = _read()
        if data["users"].pop(key, None) is None:
            raise ChangeRejected(t("api.unknown_user"))
        _write(data)
    logger.info("panel user %s removed", key)


def _checked(names, scope):
    """`names` as a set, once they're known capabilities of `scope`, each
    with the ones it requires. Raises ChangeRejected."""
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ChangeRejected(t("api.invalid_request"))
    unknown = sorted(n for n in names if capabilities.scope_of(n) != scope)
    if unknown:
        raise ChangeRejected(t("api.unknown_capability", name=unknown[0]))
    missing = capabilities.missing_requirements(names)
    if missing:
        raise ChangeRejected(t("api.capability_requires", name=missing[0][0], required=missing[0][1]))
    return set(names)


def _names(stored):
    return {n for n in stored if isinstance(n, str)} if isinstance(stored, list) else set()


def _stored_servers(record):
    """{server id: [names]} of a record, the older single-server records
    included: their list held the first server's capabilities too."""
    stored = record.get("servers")
    if isinstance(stored, dict):
        return {sid: sorted(_names(names)) for sid, names in stored.items() if isinstance(sid, str)}
    return {FIRST_ID: sorted(_names(record.get("capabilities")) & capabilities.SERVER_CAPABILITIES)}


def _user(key, record):
    panel = capabilities.effective(_names(record.get("capabilities")) & capabilities.PANEL_CAPABILITIES)
    servers = {sid: capabilities.effective(set(names) & capabilities.SERVER_CAPABILITIES)
               for sid, names in _stored_servers(record).items()}
    return User(key, str(record.get("name") or key), panel, servers)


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
