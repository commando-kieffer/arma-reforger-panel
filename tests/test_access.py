"""Access rules: every route declares one, and the capabilities each route
needs are checked before it runs."""

import json
import os
import tempfile
import unittest
from unittest import mock

from arma_panel import capabilities, config, create_app
from arma_panel.routes import monitoring
from arma_panel.routes import server_config as config_route
from arma_panel.security import PUBLIC
from arma_panel.services import users

CSRF = "token"
SCENARIO = "{ECC61978EDCC2B5A}Missions/23_Campaign.conf"


def user_with(*names):
    return users.User("test:1", "Tester", frozenset(names))


class AccessTestCase(unittest.TestCase):
    """A test client whose session belongs to `self.user`."""

    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.user = None
        patcher = mock.patch.object(users, "from_session",
                                    lambda key: self.user if key == "test:1" else None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def log_in(self, user):
        self.user = user
        with self.client.session_transaction() as session:
            session["user"] = user.key
            session["csrf"] = CSRF

    def call(self, method, url, body=None):
        if method == "GET":
            return self.client.get(url)
        return self.client.post(url, json=body or {}, headers={"X-CSRF-Token": CSRF})


def protected_routes(app):
    """(method, url, access) of every route, with placeholders filled in."""
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        access = getattr(app.view_functions[rule.endpoint], "panel_access", None)
        url = rule.rule
        for arg in rule.arguments:
            url = url.replace(f"<{arg}>", "x")
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            yield method, url, access


class AccessRuleTest(AccessTestCase):
    def test_every_route_declares_a_rule(self):
        undeclared = [url for _, url, access in protected_routes(self.app) if access is None]
        self.assertEqual(undeclared, [])

    def test_a_route_without_a_rule_is_refused(self):
        @self.app.get("/api/_undeclared")
        def undeclared():
            return {"ok": True}

        self.log_in(users.User("test:1", "Tester", capabilities.ALL))
        self.assertEqual(self.client.get("/api/_undeclared").status_code, 403)

    def test_logged_out(self):
        self.assertEqual(self.client.get("/api/status").status_code, 401)
        response = self.client.get("/")
        self.assertEqual((response.status_code, response.headers["Location"]), (302, "/login"))
        self.assertEqual(self.client.get("/login").status_code, 200)

    def test_a_session_of_an_unknown_user_is_logged_out(self):
        with self.client.session_transaction() as session:
            session["user"] = "gone:7"
        self.assertEqual(self.client.get("/api/status").status_code, 401)

    def test_each_route_refuses_users_missing_its_capabilities(self):
        checked = 0
        for method, url, access in protected_routes(self.app):
            if not isinstance(access, frozenset) or not access:
                continue
            for name in access:
                # Everything except one of the capabilities the route needs.
                self.log_in(user_with(*(capabilities.ALL - {name})))
                response = self.call(method, url)
                self.assertEqual(response.status_code, 403, f"{method} {url} without {name}")
                checked += 1
        self.assertGreater(checked, 30)

    def test_public_routes(self):
        public = {url for _, url, access in protected_routes(self.app) if access == PUBLIC}
        self.assertEqual(public, {"/login", "/logout", "/manifest.json", "/service-worker.js",
                                  "/themes/x/x", "/branding/x", "/login/oauth/x", "/login/oauth/x/callback"})

    def test_users_menu_is_root_only(self):
        self.log_in(user_with(*capabilities.ALL))
        self.assertEqual(self.client.get("/api/users").status_code, 403)
        self.assertEqual(self.call("POST", "/api/users/delete", {"user": "test:1"}).status_code, 403)

    def test_root_holds_every_capability(self):
        self.assertEqual(users.ROOT.capabilities, capabilities.ALL)


class CapabilityListTest(unittest.TestCase):
    def test_requirements_are_known_and_listed_first(self):
        seen = set()
        for capability in capabilities.CAPABILITIES:
            for required in capability.requires:
                self.assertIn(required, seen, capability.name)
            seen.add(capability.name)

    def test_missing_requirements(self):
        self.assertEqual(capabilities.missing_requirements([capabilities.KICK_PLAYERS]),
                         [(capabilities.KICK_PLAYERS, capabilities.READ_PLAYERS)])
        self.assertEqual(capabilities.missing_requirements(capabilities.ALL), [])
        self.assertEqual(capabilities.missing_requirements(capabilities.DEFAULT), [])


class PlayersAccessTest(AccessTestCase):
    def test_the_list_needs_its_capability(self):
        result = {"state": "ok", "count": 1, "max": 64, "list_state": "ok", "can_kick": True,
                  "players": [{"id": 0, "uid": "b6955d91-4749-4cdb-9a51-e69f630ec435", "name": "Jerry"}]}
        for name, value in (("get_players", lambda running, cfg: result), ("read_config", dict),
                            ("get_server_pid", lambda: 4242)):
            patcher = mock.patch.object(monitoring, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.log_in(user_with(capabilities.READ_SERVER_STATUS))
        self.assertEqual(self.client.get("/api/players").get_json(), {"state": "ok", "count": 1, "max": 64})
        self.log_in(user_with(capabilities.READ_SERVER_STATUS, capabilities.READ_PLAYERS))
        self.assertEqual(self.client.get("/api/players").get_json()["players"][0]["name"], "Jerry")


class ConfigAccessTest(AccessTestCase):
    """What the config routes show and accept depends on more than the
    capability of the route."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "config.json")
        for name, value in (("SERVER_CONFIG", self.path), ("CONFIG_BACKUP_DIR", os.path.join(tmp.name, "backups"))):
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (("get_server_pid", lambda: None), ("_scenario_ids", lambda: {SCENARIO})):
            patcher = mock.patch.object(config_route, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"game": {"name": "Old", "scenarioId": SCENARIO, "password": "join",
                                "passwordAdmin": "admin", "mods": []}}, f)

    def stored(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_passwords_need_their_capability(self):
        reader = [capabilities.READ_SERVER_STATUS, capabilities.READ_SERVER_CONFIG]
        self.log_in(user_with(*reader))
        d = self.client.get("/api/config").get_json()
        self.assertEqual(d["server_name"], "Old")
        self.assertNotIn("password", d)
        self.assertNotIn("password_admin", d)
        self.log_in(user_with(*reader, capabilities.READ_SERVER_CONFIG_PASSWORDS))
        d = self.client.get("/api/config").get_json()
        self.assertEqual((d["password"], d["password_admin"]), ("join", "admin"))

    def test_saving_passwords_needs_their_capability(self):
        editor = [capabilities.READ_SERVER_STATUS, capabilities.READ_SERVER_CONFIG, capabilities.EDIT_SERVER_CONFIG]
        self.log_in(user_with(*editor))
        response = self.call("POST", "/api/config/save", {"server": {"server_name": "New", "password_admin": "x"}})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.stored()["game"]["passwordAdmin"], "admin")
        response = self.call("POST", "/api/config/save", {"server": {"server_name": "New"}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.stored()["game"]["name"], "New")

    def test_the_file_editor_needs_its_capability(self):
        self.log_in(user_with(*(capabilities.ALL - {capabilities.EDIT_CONFIG_FILE})))
        response = self.call("POST", "/api/config/save", {"raw": {"text": "{}", "sha256": "x"}})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.stored()["game"]["name"], "Old")

    def test_status_leaves_out_the_config_without_its_capability(self):
        self.log_in(user_with(capabilities.READ_SERVER_STATUS))
        d = self.client.get("/api/status").get_json()
        self.assertIn("running", d)
        self.assertNotIn("missions", d)
        self.assertNotIn("config_error", d)


if __name__ == "__main__":
    unittest.main()
