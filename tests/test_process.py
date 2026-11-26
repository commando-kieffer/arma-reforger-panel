import os
import signal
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

    def test_systemd_unit_of_the_server_is_detected(self):
        self.proc.add(120, self.run_of(self.second), cgroup="0::/system.slice/arma-server-2.service\n")
        self.assertTrue(process.force_stop(self.second)["systemd"])
        self.proc.add(121, self.run_of(self.second), cgroup="0::/system.slice/arma-server.service\n")
        self.assertFalse(process.force_stop(self.second)["systemd"])


if __name__ == "__main__":
    unittest.main()
