import contextlib
import os
import signal
import subprocess
import unittest
from unittest import mock

from arma_panel.services import process
from support import make_server, temp_dir, use_servers


def cmdline(*argv):
    return b"".join(arg.encode() + b"\0" for arg in argv)


class FakeProc:
    """A /proc tree holding fake processes, and an os.kill that ends them:
    `stubborn` pids ignore SIGINT, `immortal` ones ignore SIGKILL too."""

    def __init__(self, test):
        self.root = temp_dir(test)
        self.signals = []
        self.stubborn = set()
        self.immortal = set()
        self.denied = set()
        self.cwds = {}
        for name, value in (("PROC_DIR", self.root), ("INTERRUPT_WAIT", 0.2), ("KILL_WAIT", 0.2),
                            ("POLL_INTERVAL", 0.01)):
            patcher = mock.patch.object(process, name, value)
            patcher.start()
            test.addCleanup(patcher.stop)
        patcher = mock.patch.object(process.os, "kill", self.kill)
        patcher.start()
        test.addCleanup(patcher.stop)
        # /proc/<pid>/cwd is a symlink, which Windows test machines can't make.
        patcher = mock.patch.object(process.os, "readlink", self.readlink)
        patcher.start()
        test.addCleanup(patcher.stop)
        # The panel runs on Linux; Windows has no SIGKILL.
        patcher = mock.patch.object(signal, "SIGKILL", getattr(signal, "SIGKILL", 9), create=True)
        patcher.start()
        test.addCleanup(patcher.stop)

    def add(self, pid, data, cgroup="0::/user.slice\n", cwd=None):
        folder = os.path.join(self.root, str(pid))
        os.makedirs(folder)
        with open(os.path.join(folder, "cmdline"), "wb") as f:
            f.write(data)
        with open(os.path.join(folder, "cgroup"), "w") as f:
            f.write(cgroup)
        if cwd:
            self.cwds[os.path.join(folder, "cwd")] = cwd

    def readlink(self, path):
        if path not in self.cwds:
            raise OSError("not a link")
        return self.cwds[path]

    def end(self, pid):
        # An exited process waiting to be reaped keeps its pid but no command line.
        with open(os.path.join(self.root, str(pid), "cmdline"), "wb"):
            pass

    def kill(self, pid, sig):
        if not os.path.isdir(os.path.join(self.root, str(pid))):
            raise ProcessLookupError()
        if pid in self.denied:
            raise PermissionError()
        self.signals.append((pid, sig))
        if pid in self.immortal or (sig == signal.SIGINT and pid in self.stubborn):
            return
        self.end(pid)


class ProcTestCase(unittest.TestCase):
    def setUp(self):
        root = temp_dir(self)
        self.first = make_server(root)
        self.second = make_server(root, "2")
        self.proc = FakeProc(self)

    def run_of(self, server):
        return cmdline(os.path.join(server.server_dir, "ArmaReforgerServer"), "-config", server.config_path,
                       "-loadSessionSave")


class FindServerTest(ProcTestCase):
    def test_only_the_server_binary_counts(self):
        use_servers(self, self.first)
        self.proc.add(120, self.run_of(self.first))
        self.proc.add(130, cmdline("./ArmaReforgerServer", "-maxFPS=60"))
        self.proc.add(140, cmdline("tail", "-f", "/home/arma/server/ArmaReforgerServer.log"))
        self.proc.add(150, cmdline("nano", "ArmaReforgerServer"))
        self.proc.add(160, cmdline("/usr/bin/python3", "/home/arma/panel/app.py"))
        self.proc.add(170, b"")
        os.makedirs(os.path.join(self.proc.root, "self"))
        self.assertEqual(process.find_server_pids(self.first), [120, 130])
        self.assertEqual(process.get_server_pid(self.first), 120)

    def test_each_server_has_its_own_processes(self):
        use_servers(self, self.first, self.second)
        self.proc.add(120, self.run_of(self.first))
        self.proc.add(130, self.run_of(self.second))
        # Without -config, a process can't be told apart: it counts for none.
        self.proc.add(140, cmdline("./ArmaReforgerServer"))
        self.assertEqual(process.find_server_pids(self.first), [120])
        self.assertEqual(process.find_server_pids(self.second), [130])

    def test_relative_config_is_read_from_the_working_directory(self):
        use_servers(self, self.first, self.second)
        self.proc.add(120, cmdline("./ArmaReforgerServer", "-config", "config.json"),
                      cwd=os.path.dirname(self.second.config_path))
        self.proc.add(130, cmdline("./ArmaReforgerServer", "-config", "config.json"))
        self.assertEqual(process.find_server_pids(self.second), [120])
        self.assertEqual(process.find_server_pids(self.first), [])

    def test_no_proc(self):
        use_servers(self, self.first)
        with mock.patch.object(process, "PROC_DIR", os.path.join(self.proc.root, "no-such-proc")):
            self.assertEqual(process.find_server_pids(self.first), [])
            self.assertIsNone(process.get_server_pid(self.first))


class LaunchArgumentsTest(ProcTestCase):
    def test_first_server_uses_the_default_profile(self):
        args = process.build_server_args(self.first)
        self.assertEqual(args[:3], ["-config", self.first.config_path, "-loadSessionSave"])
        self.assertNotIn("-profile", args)

    def test_added_server_has_its_own_profile(self):
        args = process.build_server_args(self.second)
        self.assertEqual(args[args.index("-profile") + 1], self.second.profile_root)


class ForceStopTest(ProcTestCase):
    def setUp(self):
        super().setUp()
        use_servers(self, self.first, self.second)

    def test_nothing_to_stop(self):
        self.assertEqual(process.force_stop(self.first)["found"], [])
        self.assertEqual(self.proc.signals, [])

    def test_sigint_is_enough(self):
        self.proc.add(120, self.run_of(self.first))
        result = process.force_stop(self.first)
        self.assertEqual((result["found"], result["killed"], result["remaining"]), ([120], [], []))
        self.assertEqual(self.proc.signals, [(120, signal.SIGINT)])

    def test_every_instance_then_sigkill_for_the_stubborn(self):
        self.proc.add(120, self.run_of(self.first))
        self.proc.add(121, self.run_of(self.first))
        self.proc.stubborn.add(121)
        result = process.force_stop(self.first)
        self.assertEqual((result["found"], result["killed"], result["remaining"]), ([120, 121], [121], []))
        self.assertEqual(self.proc.signals, [(120, signal.SIGINT), (121, signal.SIGINT), (121, signal.SIGKILL)])

    def test_other_servers_are_left_alone(self):
        self.proc.add(120, self.run_of(self.first))
        self.proc.add(130, self.run_of(self.second))
        self.assertEqual(process.force_stop(self.second)["found"], [130])
        self.assertEqual(self.proc.signals, [(130, signal.SIGINT)])
        self.assertEqual(process.find_server_pids(self.first), [120])

    def test_still_running_is_reported(self):
        self.proc.add(120, self.run_of(self.first))
        self.proc.immortal.add(120)
        self.assertEqual(process.force_stop(self.first)["remaining"], [120])

    def test_process_of_another_user(self):
        self.proc.add(120, self.run_of(self.first))
        self.proc.denied.add(120)
        result = process.force_stop(self.first)
        self.assertEqual((result["denied"], result["remaining"]), ([120], [120]))

    def test_the_unit_running_the_server_is_stopped_first(self):
        self.proc.add(120, self.run_of(self.second), cgroup="0::/system.slice/arma-server-2.service\n")
        with mock.patch.object(process, "_systemctl") as systemctl:
            self.assertFalse(process.force_stop(self.second)["systemd"])
        systemctl.assert_called_once_with(self.second, "stop", "--no-block")
        self.assertEqual(self.proc.signals, [(120, signal.SIGINT)])

    def test_a_unit_the_panel_cant_stop_is_reported(self):
        # It may start the server again.
        self.proc.add(120, self.run_of(self.second), cgroup="0::/system.slice/arma-server-2.service\n")
        with mock.patch.object(process, "_systemctl", side_effect=process.ServiceError("no")):
            self.assertTrue(process.force_stop(self.second)["systemd"])

    def test_the_unit_of_another_server_isnt_touched(self):
        self.proc.add(121, self.run_of(self.second), cgroup="0::/system.slice/arma-server.service\n")
        with mock.patch.object(process, "_systemctl") as systemctl:
            self.assertFalse(process.force_stop(self.second)["systemd"])
        systemctl.assert_not_called()


class ServiceTest(ProcTestCase):
    """Starting and stopping through the systemd unit, with sudo and
    systemctl faked."""

    UNIT_CGROUP = "0::/system.slice/arma-server-2.service\n"

    def setUp(self):
        super().setUp()
        use_servers(self, self.first, self.second)
        self.commands = []
        self.loaded = True
        self.sudo_error = ""
        self.popen = self.patch(process.subprocess, "Popen")
        self.patch(process.subprocess, "run", self.systemctl)
        self.patch(process, "STOP_WAIT", 0.2)
        self.patch(process.time, "sleep", lambda seconds: None)

    def patch(self, target, name, value=mock.DEFAULT):
        patcher = mock.patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def systemctl(self, args, **kwargs):
        self.commands.append(args[3:] if args[0] == "sudo" else args[1:])
        if args[0] == process.SYSTEMCTL:
            return subprocess.CompletedProcess(args, 0, "loaded\n" if self.loaded else "not-found\n", "")
        if self.sudo_error:
            return subprocess.CompletedProcess(args, 1, "", self.sudo_error)
        if args[3] == "stop":
            # systemd stops what the unit runs.
            for pid in process.find_server_pids(self.second):
                if process._in_systemd_unit(pid, self.second.systemd_unit) and pid not in self.proc.immortal:
                    self.proc.end(pid)
        return subprocess.CompletedProcess(args, 0, "", "")

    def test_start_through_the_unit(self):
        process.start_server(self.second)
        self.assertEqual(self.commands[-1], ["start", "arma-server-2.service"])
        self.popen.assert_not_called()

    def test_start_without_a_unit_launches_the_server(self):
        self.loaded = False
        process.start_server(self.second)
        self.assertEqual(self.popen.call_args.kwargs["cwd"], self.second.server_dir)
        self.assertIn(self.second.profile_root, self.popen.call_args.args[0])

    def test_without_the_sudo_rule(self):
        self.sudo_error = "sudo: a password is required"
        with self.assertRaises(process.ServiceError) as refused:
            process.start_server(self.second)
        self.assertIn("install.sh --update", str(refused.exception))

    def test_stop_through_the_unit_and_sigterm_for_a_server_started_by_hand(self):
        self.proc.add(130, self.run_of(self.second), cgroup=self.UNIT_CGROUP)
        self.proc.add(131, self.run_of(self.second))
        process.stop_server(self.second)
        self.assertEqual(self.commands, [["stop", "--no-block", "arma-server-2.service"]])
        self.assertEqual(self.proc.signals, [(131, signal.SIGTERM)])

    def test_restart_waits_for_the_server_to_quit(self):
        self.proc.add(130, self.run_of(self.second), cgroup=self.UNIT_CGROUP)
        guarded = []

        @contextlib.contextmanager
        def guard():
            guarded.append(self.commands[-1])
            yield

        process.restart_server(self.second, guard)
        self.assertEqual(self.commands[0], ["stop", "--no-block", "arma-server-2.service"])
        self.assertEqual(self.commands[-1], ["start", "arma-server-2.service"])
        self.assertEqual(guarded, [["stop", "--no-block", "arma-server-2.service"]])

    def test_restart_gives_up_when_the_server_doesnt_quit(self):
        self.proc.add(130, self.run_of(self.second), cgroup=self.UNIT_CGROUP)
        self.proc.immortal.add(130)
        with self.assertRaises(process.ServiceError):
            process.restart_server(self.second)
        self.assertNotIn(["start", "arma-server-2.service"], self.commands)


if __name__ == "__main__":
    unittest.main()
