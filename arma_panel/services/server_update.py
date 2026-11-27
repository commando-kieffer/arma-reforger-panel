"""Updating the dedicated server install with SteamCMD, from the panel's
Server menu.

Every server runs from the same install (SERVER_DIR), so there is one update
for all of them. It runs in the background and the page polls its progress.
It only runs while every server is stopped, since SteamCMD replaces the
files they run from, and starting a server is refused until it ends (see
no_update_running).

The update counts as done when SteamCMD prints its own success line for the
app ("Success! App '1874900' fully installed." or "... already up to date.").
The installed build is read from the app manifest Steam keeps in the server
directory (steamapps/appmanifest_1874900.acf), before and after the update.
"""

import collections
import os
import re
import signal
import subprocess
import threading
import time
from contextlib import contextmanager

from .. import config
from ..i18n import t
from ..log import logger
from .server_config import ChangeRejected

APP_ID = "1874900"
OUTPUT_LINES = 200
# A first install is about 10 GB; past this, SteamCMD is considered stuck.
TIMEOUT_SECONDS = 2 * 60 * 60

_SUCCESS_RE = re.compile(r"Success! App '%s' (fully installed|already up to date)" % APP_ID)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_MANIFEST_RE = re.compile(r'^\s*"(buildid|LastUpdated)"\s+"(\d+)"', re.MULTILINE)

_lock = threading.Lock()
# The update in progress or the last one.
_state = {
    "running": False,
    "validate": False,
    "started_at": None,
    "finished_at": None,
    # "success", "failed" or "timeout" once an update has ended
    "result": None,
    "exit_code": None,
    "build_before": None,
    "build_after": None,
}
_output = collections.deque(maxlen=OUTPUT_LINES)


def install_dir():
    """The folder every server runs from."""
    return config.SERVERS[0].server_dir


def installed_build():
    """{"build_id", "updated_at"} of the install, from its app manifest, or
    None when there is no manifest to read."""
    path = os.path.join(install_dir(), "steamapps", f"appmanifest_{APP_ID}.acf")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            values = dict(_MANIFEST_RE.findall(f.read()))
    except OSError:
        return None
    if "buildid" not in values:
        return None
    return {"build_id": values["buildid"], "updated_at": int(values.get("LastUpdated", 0)) or None}


def is_running():
    with _lock:
        return _state["running"]


def state():
    with _lock:
        return {**_state, "output": list(_output)}


def command(validate):
    """The SteamCMD command line. +force_install_dir has to come before
    +login, or SteamCMD refuses it."""
    cmd = [config.STEAMCMD, "+force_install_dir", install_dir(),
           "+login", "anonymous", "+app_update", APP_ID]
    if validate:
        cmd.append("validate")
    return cmd + ["+quit"]


def start(validate, running_servers):
    """Start an update in the background. `running_servers()` gives the
    names of the servers running; it's asked under the same lock that
    start() and no_update_running() share, so an update and a start can't
    overlap. Raises ChangeRejected with a message ready to show."""
    with _lock:
        if _state["running"]:
            raise ChangeRejected(t("api.update_running"))
        running = running_servers()
        if running:
            raise ChangeRejected(stop_first_message(running))
        if not os.path.isfile(config.STEAMCMD):
            raise ChangeRejected(t("api.steamcmd_missing", path=config.STEAMCMD))
        before = installed_build()
        _output.clear()
        _state.update(running=True, validate=bool(validate), started_at=time.time(), finished_at=None,
                      result=None, exit_code=None, build_before=before and before["build_id"],
                      build_after=None)
    logger.info("server update started%s", " (validate)" if validate else "")
    threading.Thread(target=_run, args=(command(validate),), daemon=True).start()


def stop_first_message(running):
    """Why an update can't start while the servers named in `running` run."""
    if len(config.SERVERS) == 1:
        return t("api.stop_before_update")
    return t("api.stop_servers_before_update", servers=", ".join(running))


@contextmanager
def no_update_running():
    """Hold off updates while a server is being started. Raises
    ChangeRejected when one is running."""
    with _lock:
        if _state["running"]:
            raise ChangeRejected(t("api.server_updating"))
        yield


def _run(cmd):
    result, exit_code = "failed", None
    try:
        proc = subprocess.Popen(cmd, cwd=os.path.dirname(config.STEAMCMD) or None,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", start_new_session=True)
    except OSError as e:
        _add_line(t("update.launch_failed", error=e))
        _finish("failed", None)
        return
    timed_out = threading.Event()
    timer = threading.Timer(TIMEOUT_SECONDS, lambda: (timed_out.set(), _kill(proc)))
    timer.start()
    succeeded = False
    try:
        # Text mode also splits on the carriage returns of progress lines.
        for line in proc.stdout:
            line = _ANSI_RE.sub("", line).rstrip()
            if line:
                _add_line(line)
                succeeded = succeeded or bool(_SUCCESS_RE.search(line))
        exit_code = proc.wait()
    finally:
        timer.cancel()
    if timed_out.is_set():
        result = "timeout"
    elif succeeded:
        result = "success"
    _finish(result, exit_code)


def _add_line(line):
    with _lock:
        _output.append(line)


def _finish(result, exit_code):
    after = installed_build()
    with _lock:
        _state.update(running=False, finished_at=time.time(), result=result, exit_code=exit_code,
                      build_after=after and after["build_id"])
        before = _state["build_before"]
    logger.info("server update ended: %s (SteamCMD exit code %s, build %s -> %s)",
                result, exit_code, before, after and after["build_id"])


def _kill(proc):
    """Kill SteamCMD and the processes it started (steamcmd.sh runs the
    actual binary as a child)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (AttributeError, OSError):
        proc.kill()
