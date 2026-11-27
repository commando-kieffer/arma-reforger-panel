"""Updating the server install with SteamCMD, run here as a fake SteamCMD
script."""

import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

from arma_panel import config
from arma_panel.services import server_update
from arma_panel.services.server_config import ChangeRejected
from support import make_server, use_servers

MANIFEST = textwrap.dedent('''\
    "AppState"
    {{
    \t"appid"\t\t"1874900"
    \t"StateFlags"\t\t"4"
    \t"LastUpdated"\t\t"1730000000"
    \t"buildid"\t\t"{build}"
    }}
''')

# Prints `lines`, writes the manifest of `build` when given, exits with `code`.
FAKE_STEAMCMD = textwrap.dedent('''\
    import json, os, sys
    lines, build, code, server_dir = json.loads(sys.argv[1])
    for line in lines:
        print(line, flush=True)
    if build:
        os.makedirs(os.path.join(server_dir, "steamapps"), exist_ok=True)
        with open(os.path.join(server_dir, "steamapps", "appmanifest_1874900.acf"), "w") as f:
            f.write(sys.argv[2].format(build=build))
    sys.exit(code)
''')


class ServerUpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.server_dir = os.path.join(tmp.name, "server")
        os.makedirs(self.server_dir)
        self.steamcmd = os.path.join(tmp.name, "steamcmd.sh")
        with open(self.steamcmd, "w") as f:
            f.write(FAKE_STEAMCMD)
        self.server = use_servers(self, make_server(tmp.name, server_dir=self.server_dir))
        patcher = mock.patch.object(config, "STEAMCMD", self.steamcmd)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.wait)

    def write_manifest(self, build):
        os.makedirs(os.path.join(self.server_dir, "steamapps"), exist_ok=True)
        with open(os.path.join(self.server_dir, "steamapps", "appmanifest_1874900.acf"), "w") as f:
            f.write(MANIFEST.format(build=build))

    def run_update(self, lines, build=None, code=0, validate=False):
        args = json.dumps([lines, build, code, self.server_dir])
        with mock.patch.object(server_update, "command",
                               lambda v: [sys.executable, self.steamcmd, args, MANIFEST]):
            server_update.start(validate, lambda: [])
        return self.wait()

    def wait(self):
        deadline = time.monotonic() + 10
        while server_update.is_running() and time.monotonic() < deadline:
            time.sleep(0.05)
        return server_update.state()

    def test_command_line(self):
        self.assertEqual(server_update.command(True),
                         [self.steamcmd, "+force_install_dir", self.server_dir, "+login", "anonymous",
                          "+app_update", "1874900", "validate", "+quit"])
        self.assertNotIn("validate", server_update.command(False))

    def test_update_to_a_new_build(self):
        self.write_manifest("100")
        state = self.run_update(["Update state (0x61) downloading, progress: 50.00",
                                 "\x1b[0mSuccess! App '1874900' fully installed."], build="200")
        self.assertEqual(state["result"], "success")
        self.assertEqual((state["build_before"], state["build_after"]), ("100", "200"))
        self.assertEqual(state["output"][-1], "Success! App '1874900' fully installed.")
        self.assertEqual(server_update.installed_build(), {"build_id": "200", "updated_at": 1730000000})

    def test_already_up_to_date(self):
        self.write_manifest("100")
        state = self.run_update(["Success! App '1874900' already up to date."])
        self.assertEqual(state["result"], "success")
        self.assertEqual((state["build_before"], state["build_after"]), ("100", "100"))

    def test_error_exit_code_fails(self):
        state = self.run_update(["Error! App '1874900' state is 0x202 after update job."], code=8)
        self.assertEqual((state["result"], state["exit_code"]), ("failed", 8))

    def test_no_success_line_fails_even_with_exit_code_0(self):
        state = self.run_update(["Connecting anonymously to Steam Public...", "Waiting for user info...OK"])
        self.assertEqual((state["result"], state["exit_code"]), ("failed", 0))

    def test_success_line_of_another_app_doesnt_count(self):
        state = self.run_update(["Success! App '228980' fully installed."])
        self.assertEqual(state["result"], "failed")

    def test_refused_while_a_server_runs(self):
        with self.assertRaises(ChangeRejected) as refused:
            server_update.start(False, lambda: ["Main"])
        self.assertEqual(str(refused.exception), "Stop the server before updating it")
        self.assertFalse(server_update.is_running())

    def test_names_the_servers_to_stop_when_there_are_several(self):
        use_servers(self, self.server, make_server(os.path.dirname(self.server_dir), "2"))
        with self.assertRaises(ChangeRejected) as refused:
            server_update.start(False, lambda: ["Main", "Training"])
        self.assertEqual(str(refused.exception), "Stop Main, Training before updating")

    def test_refused_without_steamcmd(self):
        with mock.patch.object(config, "STEAMCMD", os.path.join(self.server_dir, "missing.sh")):
            with self.assertRaises(ChangeRejected):
                server_update.start(False, lambda: [])

    def test_one_update_at_a_time_and_no_server_start_meanwhile(self):
        slow = [sys.executable, "-c", "import time; time.sleep(1)"]
        with mock.patch.object(server_update, "command", lambda v: slow):
            server_update.start(False, lambda: [])
            with self.assertRaises(ChangeRejected):
                server_update.start(False, lambda: [])
            with self.assertRaises(ChangeRejected):
                with server_update.no_update_running():
                    pass
        self.wait()
        with server_update.no_update_running():
            pass

    def test_every_server_shares_the_install(self):
        other = make_server(os.path.dirname(self.server_dir), "2", server_dir=self.server_dir)
        use_servers(self, self.server, other)
        self.write_manifest("100")
        self.assertEqual(server_update.install_dir(), self.server_dir)
        self.assertEqual(server_update.installed_build()["build_id"], "100")

    def test_no_manifest(self):
        self.assertIsNone(server_update.installed_build())


if __name__ == "__main__":
    unittest.main()
