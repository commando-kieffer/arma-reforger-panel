"""Panel users and the capabilities they hold.

The root user logs in with the panel password of config.env and holds every
capability.
"""

from dataclasses import dataclass

from .. import capabilities

ROOT_KEY = "root"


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
    return None
