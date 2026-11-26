"""What a panel user is allowed to do.

Every route declares the capabilities it needs (security.requires), and each
user holds a list of them, set by the root user (services/users.py). The root
user holds them all.

Most capabilities are held per server: a user can edit the config of one
server and only see the status of another. The panel's own settings, the
same for every server, are panel-wide.

A capability can require others: editing a card is of no use without seeing
it, and the config.json editor gives the powers of the form cards anyway. A
user is only granted a capability together with the ones it requires, so the
list given to someone always tells what they can do. The sensitive ones
reveal secrets, delete data or affect everyone using the panel.
"""

from dataclasses import dataclass

READ_SERVER_STATUS = "CAN_READ_SERVER_STATUS"
CONTROL_SERVER = "CAN_CONTROL_SERVER"
MAINTAIN_SERVER = "CAN_MAINTAIN_SERVER"
READ_PLAYERS = "CAN_READ_PLAYERS"
KICK_PLAYERS = "CAN_KICK_PLAYERS"
READ_LOGS = "CAN_READ_LOGS"
READ_SERVER_CONFIG = "CAN_READ_SERVER_CONFIG"
EDIT_SERVER_CONFIG = "CAN_EDIT_SERVER_CONFIG"
EDIT_MODS = "CAN_EDIT_MODS"
FLUSH_SAVES = "CAN_FLUSH_SAVES"
READ_SERVER_CONFIG_PASSWORDS = "CAN_READ_SERVER_CONFIG_PASSWORDS"
EDIT_SERVER_CONFIG_PASSWORDS = "CAN_EDIT_SERVER_CONFIG_PASSWORDS"
EDIT_CONFIG_FILE = "CAN_EDIT_CONFIG_FILE"
MANAGE_PANEL_SETTINGS = "CAN_MANAGE_PANEL_SETTINGS"

# Held for one server, or for the whole panel.
SERVER = "server"
PANEL = "panel"


@dataclass(frozen=True)
class Capability:
    name: str
    requires: tuple = ()
    sensitive: bool = False
    scope: str = SERVER


# In the order the user management lists them.
CAPABILITIES = (
    # Status card, CPU and memory charts, player count.
    Capability(READ_SERVER_STATUS),
    # Start, stop and restart.
    Capability(CONTROL_SERVER, (READ_SERVER_STATUS,)),
    # Server menu: SteamCMD update and force stop.
    Capability(MAINTAIN_SERVER, (READ_SERVER_STATUS,), sensitive=True),
    # Names and identity IDs of the connected players.
    Capability(READ_PLAYERS, (READ_SERVER_STATUS,)),
    Capability(KICK_PLAYERS, (READ_PLAYERS,)),
    # Live console log and past sessions.
    Capability(READ_LOGS, (READ_SERVER_STATUS,)),
    # Server, gameplay, mods and persistence cards, without the passwords.
    Capability(READ_SERVER_CONFIG, (READ_SERVER_STATUS,)),
    # Server, gameplay and persistence settings, passwords excepted.
    Capability(EDIT_SERVER_CONFIG, (READ_SERVER_CONFIG,)),
    # Mod sets, the set in use, and removing downloaded mods.
    Capability(EDIT_MODS, (READ_SERVER_CONFIG,)),
    Capability(FLUSH_SAVES, (READ_SERVER_CONFIG,), sensitive=True),
    # Game and admin passwords.
    Capability(READ_SERVER_CONFIG_PASSWORDS, (READ_SERVER_CONFIG,), sensitive=True),
    Capability(EDIT_SERVER_CONFIG_PASSWORDS, (EDIT_SERVER_CONFIG, READ_SERVER_CONFIG_PASSWORDS), sensitive=True),
    # The whole config.json, RCON password included.
    Capability(EDIT_CONFIG_FILE, (EDIT_SERVER_CONFIG_PASSWORDS, EDIT_MODS), sensitive=True),
    # Style, uploaded styles, logo and icons, the same for everyone.
    Capability(MANAGE_PANEL_SETTINGS, sensitive=True, scope=PANEL),
)

BY_NAME = {capability.name: capability for capability in CAPABILITIES}
ALL = frozenset(BY_NAME)
SERVER_CAPABILITIES = frozenset(c.name for c in CAPABILITIES if c.scope == SERVER)
PANEL_CAPABILITIES = frozenset(c.name for c in CAPABILITIES if c.scope == PANEL)
# What a user holds on a server the root user hasn't set for them.
DEFAULT = frozenset({READ_SERVER_STATUS})


def scope_of(name):
    """SERVER or PANEL, or None for an unknown capability."""
    capability = BY_NAME.get(name)
    return capability.scope if capability else None


def effective(names):
    """The capabilities of `names` that are known and whose requirements are
    held too, for lists read from a file someone may have edited by hand."""
    held = set()
    # Requirements come first in CAPABILITIES, so one pass is enough.
    for capability in CAPABILITIES:
        if capability.name in names and all(required in held for required in capability.requires):
            held.add(capability.name)
    return frozenset(held)


def missing_requirements(names):
    """[(capability, required capability)] for each requirement `names`
    doesn't include. Requirements are checked one level deep: when every
    capability has its own, the whole chain is there."""
    names = set(names)
    return [(name, required) for name in sorted(names) if name in BY_NAME
            for required in BY_NAME[name].requires if required not in names]
