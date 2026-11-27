"""The game servers config.env describes (arma_panel/servers.py)."""

import os
import unittest
from unittest import mock

from arma_panel import servers

BASE = os.path.abspath("/home/arma/panel")


def second(**keys):
    """config.env lines of a complete second server, with `keys` replaced."""
    env = {
        "SERVER_2_CONFIG": "/home/arma/server-2/config.json",
        "SERVER_2_PROFILE_ROOT": "/home/arma/.config/ArmaReforger-2",
    }
    env.update(keys)
    return {key: value for key, value in env.items() if value is not None}


class FirstServerTest(unittest.TestCase):
    def test_keys_of_a_single_server_install(self):
        (first,) = servers.from_env({"SERVER_DIR": "/srv/arma", "SERVER_CONFIG": "/srv/arma/config.json",
                                     "LOG_DIR": "/srv/profile/logs", "MAX_FPS": "60"}, BASE)
        self.assertEqual((first.id, first.server_dir, first.config_path), ("1", "/srv/arma", "/srv/arma/config.json"))
        self.assertEqual(first.profile_dir, os.path.join("/srv/profile", "profile"))
        self.assertEqual((first.profile_root, first.max_fps, first.systemd_unit), ("", "60", "arma-server.service"))
        # Where its panel data has always been.
        self.assertEqual(first.modsets_dir, os.path.join(BASE, "modsets"))
        self.assertEqual(first.config_backup_dir, os.path.join(BASE, "config-backups"))
        self.assertEqual(first.scan_cache_file, os.path.join(BASE, ".scenario-cache.json"))

    def test_defaults(self):
        (first,) = servers.from_env({}, BASE)
        self.assertEqual(first.config_path, "/home/arma/server/config.json")
        self.assertEqual(first.workshop_dir, "/home/arma/.config/ArmaReforger/addons")


class AddedServerTest(unittest.TestCase):
    def test_folders_under_its_profile(self):
        first, added = servers.from_env({"MAX_FPS": "60", **second()}, BASE)
        root = "/home/arma/.config/ArmaReforger-2"
        self.assertEqual((added.id, added.config_path), ("2", "/home/arma/server-2/config.json"))
        self.assertEqual(added.log_dir, os.path.join(root, "logs"))
        self.assertEqual(added.workshop_dir, os.path.join(root, "addons"))
        self.assertEqual(added.profile_dir, os.path.join(root, "profile"))
        self.assertEqual((added.profile_root, added.max_fps), (root, "60"))
        self.assertEqual(added.systemd_unit, "arma-server-2.service")
        self.assertEqual(added.modsets_dir, os.path.join(BASE, "servers", "2", "modsets"))

    def test_folders_can_be_set(self):
        (_, added) = servers.from_env(second(SERVER_2_LOG_DIR="/var/log/arma-2", SERVER_2_MAX_FPS="30"), BASE)
        self.assertEqual((added.log_dir, added.max_fps), ("/var/log/arma-2", "30"))

    def test_every_server_runs_from_the_first_ones_install(self):
        env = {"SERVER_DIR": "/srv/arma", **second()}
        self.assertEqual([s.server_dir for s in servers.from_env(env, BASE)], ["/srv/arma", "/srv/arma"])

    def test_the_install_of_older_added_servers_is_ignored(self):
        with mock.patch.object(servers.logger, "warning") as warning:
            first, added = servers.from_env(second(SERVER_2_DIR="/home/arma/server-2"), BASE)
        self.assertEqual(added.server_dir, first.server_dir)
        self.assertIn("SERVER_2_DIR", warning.call_args.args[1])

    def test_servers_are_sorted_by_number(self):
        env = {**second(), "SERVER_10_CONFIG": "/s10/config.json", "SERVER_10_PROFILE_ROOT": "/p10",
               "SERVER_3_CONFIG": "/s3/config.json", "SERVER_3_PROFILE_ROOT": "/p3"}
        self.assertEqual([s.id for s in servers.from_env(env, BASE)], ["1", "2", "3", "10"])

    def test_incomplete_or_overlapping_servers_are_left_out(self):
        cases = {
            "no profile": second(SERVER_2_PROFILE_ROOT=None),
            "no config": second(SERVER_2_CONFIG=None),
            "relative path": second(SERVER_2_CONFIG="server-2/config.json"),
            "first server's config": second(SERVER_2_CONFIG="/home/arma/server/config.json"),
            "first server's mods": second(SERVER_2_WORKSHOP_DIR="/home/arma/.config/ArmaReforger/addons/"),
            "first server's profile": second(SERVER_2_PROFILE_ROOT="/home/arma/.config/ArmaReforger"),
        }
        for case, env in cases.items():
            with self.subTest(case), mock.patch.object(servers.logger, "error") as error:
                self.assertEqual([s.id for s in servers.from_env(env, BASE)], ["1"])
                error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
