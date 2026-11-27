"""Finding, starting and stopping the dedicated server processes.

Several servers run from the same binary, so a process belongs to a server
when its -config argument is that server's config.json. A process started
without -config can't be told apart: it only counts when the panel has a
single server.

The panel starts and stops a server through its systemd unit (install.sh
lets it run exactly those systemctl commands with sudo). The server then
gets the unit's settings, such as its CPU priority, and a panel restart
leaves it running. A server without a unit, on a panel-only install, is
launched directly.
"""

import contextlib
import os
import signal
import subprocess
import time

from .. import config
from ..i18n import t

SERVER_BINARY = "./ArmaReforgerServer"
SERVER_NAME = "ArmaReforgerServer"

PROC_DIR = "/proc"
# The path the sudoers rule of install.sh names.
SYSTEMCTL = "/usr/bin/systemctl"
SYSTEMCTL_TIMEOUT = 30

# Force stop: how long the server gets to quit after SIGINT, then how long to
# wait for SIGKILL to take effect.
INTERRUPT_WAIT = 10.0
KILL_WAIT = 5.0
POLL_INTERVAL = 0.25
# Restart: how long the server gets to quit before it's started again. Kept
# under the 60 seconds nginx waits for the panel's answer.
STOP_WAIT = 40.0


class ServiceError(Exception):
    """A systemctl command failed; the message is ready to show."""


def build_server_args(server):
    """Build the launch arguments, the ones install.sh puts in the server's
    systemd unit. `-loadSessionSave` is always passed: with no save files
    it's a no-op. Whether new saves are made is set in config.json by the
    Persistence card (services/persistence.py)."""
    args = ["-config", server.config_path, "-loadSessionSave"]
    if server.max_fps:
        args.append(f"-maxFPS={server.max_fps}")
    if server.profile_root:
        args += ["-profile", server.profile_root]
    return args


def find_server_pids(server):
    """Pids of the processes running `server`, oldest first.

    A process counts when the program it runs (argv[0]) is the server binary,
    so an editor or a `tail` with the binary's name in its arguments doesn't.
    Exited processes waiting to be reaped have no command line and don't
    count either.
    """
    try:
        names = os.listdir(PROC_DIR)
    except OSError:
        return []
    target = os.path.realpath(server.config_path)
    alone = len(config.SERVERS) == 1
    pids = []
    for name in names:
        if not name.isdigit() or int(name) == os.getpid():
            continue
        argv = _argv(int(name))
        if not argv or os.path.basename(argv[0]) != SERVER_NAME:
            continue
        config_path = _config_argument(int(name), argv)
        if (config_path is None and alone) or (config_path is not None and os.path.realpath(config_path) == target):
            pids.append(int(name))
    return sorted(pids)


def get_server_pid(server):
    pids = find_server_pids(server)
    return pids[0] if pids else None


def is_running(server):
    return get_server_pid(server) is not None


def get_process_uptime(pid):
    try:
        r = subprocess.run(["ps", "-o", "etimes=", "-p", str(pid)], capture_output=True, text=True)
        return int(r.stdout.strip())
    except Exception:
        return 0


def format_uptime(seconds):
    if seconds < 60:    return f"{seconds}s"
    if seconds < 3600:  return f"{seconds // 60}m {seconds % 60}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def unit_loaded(server):
    """Whether the server has a systemd unit."""
    try:
        r = subprocess.run([SYSTEMCTL, "show", "--property=LoadState", "--value", server.systemd_unit],
                           capture_output=True, text=True, timeout=SYSTEMCTL_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.stdout.strip() == "loaded"


def _systemctl(server, *args):
    """Run `systemctl <args> <unit>` as root. Raises ServiceError."""
    unit = server.systemd_unit
    try:
        r = subprocess.run(["sudo", "-n", SYSTEMCTL, *args, unit], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=SYSTEMCTL_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ServiceError(t("api.service_failed", unit=unit, error=e)) from e
    if r.returncode != 0:
        error = r.stderr.strip()
        # Without the rule, sudo -n answers "sudo: a password is required".
        if any(line.startswith("sudo:") and "password" in line for line in error.splitlines()):
            raise ServiceError(t("api.service_not_allowed", unit=unit.removesuffix(".service")))
        raise ServiceError(t("api.service_failed", unit=unit, error=error or r.returncode))


def start_server(server):
    """Start the server through its systemd unit, or, without one, launch it
    in a session of its own, so the panel's signals don't reach it. It then
    belongs to the panel's systemd service, which stops it when the panel is
    restarted."""
    if unit_loaded(server):
        _systemctl(server, "start")
    else:
        subprocess.Popen([SERVER_BINARY] + build_server_args(server), cwd=server.server_dir,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    time.sleep(1)


def stop_server(server):
    """Ask every process of the server to stop, without waiting: through its
    systemd unit for the ones the unit runs, so it doesn't start them again,
    with SIGTERM for the others (started by hand, or by an older panel)."""
    pids = find_server_pids(server)
    in_unit = [pid for pid in pids if _in_systemd_unit(pid, server.systemd_unit)]
    if in_unit:
        _systemctl(server, "stop", "--no-block")
    for pid in pids:
        if pid not in in_unit:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


def restart_server(server, guard=contextlib.nullcontext):
    """Stop the server, wait up to STOP_WAIT for it to quit, and start it
    again within `guard()`. Raises ServiceError."""
    pids = find_server_pids(server)
    if pids:
        stop_server(server)
        if _wait_for_exit(pids, STOP_WAIT):
            raise ServiceError(t("api.still_running_after_stop", seconds=int(STOP_WAIT)))
    with guard():
        start_server(server)


def force_stop(server):
    """Stop every process of `server`, even one that ignores a normal stop:
    SIGINT first, then SIGKILL for the processes still there after
    INTERRUPT_WAIT.

    A process of the server's systemd unit is first stopped through the
    unit, so that the unit doesn't start it again.

    Returns {"found": pids, "killed": pids that needed SIGKILL, "remaining":
    pids still running at the end, "denied": pids the panel may not signal,
    "systemd": whether the unit runs a process and couldn't be stopped, so
    it may start the server again}.
    """
    found = find_server_pids(server)
    in_unit = any(_in_systemd_unit(pid, server.systemd_unit) for pid in found)
    result = {"found": found, "killed": [], "remaining": [], "denied": [], "systemd": False}
    if in_unit:
        try:
            _systemctl(server, "stop", "--no-block")
        except ServiceError:
            result["systemd"] = True
    alive = _signal(found, signal.SIGINT, result["denied"])
    alive = _wait_for_exit(alive, INTERRUPT_WAIT)
    if alive:
        result["killed"] = alive
        alive = _wait_for_exit(_signal(alive, signal.SIGKILL, result["denied"]), KILL_WAIT)
    result["remaining"] = sorted(set(alive) | set(result["denied"]))
    return result


def _signal(pids, sig, denied):
    """Send `sig` to `pids`; return the ones that got it."""
    sent = []
    for pid in pids:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            continue
        except PermissionError:
            if pid not in denied:
                denied.append(pid)
            continue
        sent.append(pid)
    return sent


def _wait_for_exit(pids, timeout):
    """The pids still running server processes after up to `timeout` seconds."""
    deadline = time.monotonic() + timeout
    alive = [pid for pid in pids if _is_server(pid)]
    while alive and time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL)
        alive = [pid for pid in alive if _is_server(pid)]
    return alive


def _argv(pid):
    # The command line is read again each time, so a pid reused by another
    # program after the server exited isn't mistaken for it.
    try:
        with open(os.path.join(PROC_DIR, str(pid), "cmdline"), "rb") as f:
            data = f.read()
    except OSError:
        return []
    return [arg.decode("utf-8", "replace") for arg in data.split(b"\0")[:-1]] if data else []


def _is_server(pid):
    argv = _argv(pid)
    return bool(argv) and os.path.basename(argv[0]) == SERVER_NAME


def _config_argument(pid, argv):
    """The config.json the process was started with, made absolute with its
    working directory, or None when it has no -config argument (or a
    relative one whose directory can't be read)."""
    try:
        path = argv[argv.index("-config") + 1]
    except (ValueError, IndexError):
        return None
    if os.path.isabs(path):
        return path
    try:
        return os.path.join(os.readlink(os.path.join(PROC_DIR, str(pid), "cwd")), path)
    except OSError:
        return None


def _in_systemd_unit(pid, unit):
    try:
        with open(os.path.join(PROC_DIR, str(pid), "cgroup"), encoding="utf-8") as f:
            return any(line.rstrip("\n").endswith("/" + unit) for line in f)
    except OSError:
        return False
