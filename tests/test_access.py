"""Access rules: every route declares one, and the capabilities each route
needs are checked before it runs."""

import json
import os
import re
import unittest
from unittest import mock

from arma_panel import capabilities, create_app
from arma_panel.routes import monitoring
from arma_panel.routes import server_config as config_route
from arma_panel.security import PUBLIC
from arma_panel.services import process, users
from support import make_server, temp_dir, use_servers

CSRF = "token"
SCENARIO = "{ECC61978EDCC2B5A}Missions/23_Campaign.conf"


def user_with(*names, servers=("1", "2")):
    """A user holding `names`: the panel-wide ones, and the others on each of
    `servers`. They hold nothing on the other servers of the tests."""
    names = frozenset(names)
    return users.User("test:1", "Tester", names & capabilities.PANEL_CAPABILITIES,
                      {server_id: names & capabilities.SERVER_CAPABILITIES if server_id in servers else frozenset()
                       for server_id in ("1", "2")})


class AccessTestCase(unittest.TestCase):
    """A test client whose session belongs to `self.user`."""

    def setUp(self):
        self.root = temp_dir(self)
        self.server = use_servers(self, make_server(self.root), make_server(self.root, "2"))
        # Calling every route mustn't start or stop a real server's unit.
        patcher = mock.patch.object(process, "SYSTEMCTL", os.path.join(self.root, "no-systemctl"))
        patcher.start()
        self.addCleanup(patcher.stop)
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
    """(method, url, access) of every route, with placeholders filled in:
    the first server for a server, x for the rest."""
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        access = getattr(app.view_functions[rule.endpoint], "panel_access", None)
        url = re.sub(r"<server:server>", "1", rule.rule)
        url = re.sub(r"<[^>]+>", "x", url)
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
        self.assertEqual(self.client.get("/api/servers/1/status").status_code, 401)
        response = self.client.get("/")
        self.assertEqual((response.status_code, response.headers["Location"]), (302, "/login"))
        self.assertEqual(self.client.get("/login").status_code, 200)

    def test_a_session_of_an_unknown_user_is_logged_out(self):
        with self.client.session_transaction() as session:
            session["user"] = "gone:7"
        self.assertEqual(self.client.get("/api/servers/1/status").status_code, 401)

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

    def test_unknown_server(self):
        self.log_in(user_with(*capabilities.ALL))
        for url in ("/api/servers/9/status", "/api/servers/x/status", "/servers/9"):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.get("/api/servers/2/status").status_code, 200)

    def test_users_menu_is_root_only(self):
        self.log_in(user_with(*capabilities.ALL))
        self.assertEqual(self.client.get("/api/users").status_code, 403)
        self.assertEqual(self.call("POST", "/api/users/delete", {"user": "test:1"}).status_code, 403)

    def test_root_holds_every_capability(self):
        self.assertTrue(users.ROOT.can(*capabilities.ALL, server="1"))
        self.assertTrue(users.ROOT.can(capabilities.MANAGE_PANEL_SETTINGS))

    def test_a_user_holding_everything_can_use_every_route(self):
        # Also catches a route needing a per-server capability without a server.
        self.log_in(user_with(*capabilities.ALL))
        refused = [f"{method} {url}" for method, url, access in protected_routes(self.app)
                   if isinstance(access, frozenset) and self.call(method, url).status_code == 403]
        self.assertEqual(refused, [])


class ServerCapabilitiesTest(AccessTestCase):
    """Capabilities held on one server give nothing on another."""

    def test_capabilities_apply_to_their_server_only(self):
        self.log_in(user_with(capabilities.READ_SERVER_STATUS, capabilities.READ_LOGS, servers=("2",)))
        self.assertEqual(self.client.get("/api/servers/2/logs/sessions").status_code, 200)
        self.assertEqual(self.client.get("/api/servers/1/logs/sessions").status_code, 403)

    def test_a_server_not_set_for_the_user_gives_the_default(self):
        user = users.User("test:1", "Tester", frozenset(), {"1": frozenset()})
        self.assertFalse(user.can(capabilities.READ_SERVER_STATUS, server="1"))
        self.assertTrue(user.can(capabilities.READ_SERVER_STATUS, server="2"))
        self.assertFalse(user.can(capabilities.READ_LOGS, server="2"))

    def test_per_server_capabilities_need_a_server(self):
        user = user_with(*capabilities.ALL)
        self.assertFalse(user.can(capabilities.READ_SERVER_STATUS))
        self.assertTrue(user.can(capabilities.MANAGE_PANEL_SETTINGS))

    def test_the_update_needs_the_server_menu_on_every_server(self):
        # Every server runs from the install it replaces.
        self.log_in(user_with(*capabilities.ALL, servers=("1",)))
        self.assertEqual(self.call("POST", "/api/servers/1/update").status_code, 403)
        state = self.client.get("/api/servers/1/update").get_json()
        self.assertIn("CAN_MAINTAIN_SERVER", state["blocked"])
        self.assertEqual(state["servers"], ["Server 1"])

        self.log_in(user_with(*capabilities.ALL))
        state = self.client.get("/api/servers/1/update").get_json()
        self.assertEqual((state["blocked"], state["servers"]), ("", ["Server 1", "Server 2"]))

    def test_only_the_servers_the_user_sees(self):
        self.log_in(user_with(capabilities.READ_SERVER_STATUS, servers=("2",)))
        self.assertEqual(self.client.get("/").headers["Location"], "/servers/2")
        self.assertEqual(self.client.get("/servers/1").headers["Location"], "/")
        self.assertEqual([s["id"] for s in self.client.get("/api/servers").get_json()["servers"]], ["2"])
        self.assertNotIn("server-tabs", self.client.get("/servers/2").get_data(as_text=True))


class PageTest(AccessTestCase):
    def test_home_opens_the_server_viewed_last(self):
        self.log_in(user_with(capabilities.READ_SERVER_STATUS))
        response = self.client.get("/")
        self.assertEqual((response.status_code, response.headers["Location"]), (302, "/servers/1"))
        self.assertEqual(self.client.get("/servers/2").status_code, 200)
        self.assertEqual(self.client.get("/").headers["Location"], "/servers/2")

    def test_a_server_page_lists_the_servers(self):
        self.log_in(user_with(capabilities.READ_SERVER_STATUS))
        page = self.client.get("/servers/2").get_data(as_text=True)
        self.assertIn('href="/servers/1"', page)
        self.assertIn('href="/servers/2" data-server-tab="2" title="Server 2" aria-current="page"', page)

    def test_without_any_server(self):
        self.log_in(user_with(capabilities.MANAGE_PANEL_SETTINGS, servers=()))
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("server-tabs", response.get_data(as_text=True))
        self.assertEqual(self.client.get("/servers/1").headers["Location"], "/")

    def test_server_list(self):
        self.log_in(user_with(capabilities.READ_SERVER_STATUS))
        with mock.patch("arma_panel.routes.servers.is_running", lambda server: server.id == "2"):
            listed = self.client.get("/api/servers").get_json()["servers"]
        self.assertEqual([(s["id"], s["name"], s["running"]) for s in listed],
                         [("1", "Server 1", False), ("2", "Server 2", True)])


class CapabilityListTest(unittest.TestCase):
    def test_requirements_are_known_and_listed_first(self):
        seen = set()
        for capability in capabilities.CAPABILITIES:
            for required in capability.requires:
                self.assertIn(required, seen, capability.name)
            seen.add(capability.name)

    def test_requirements_have_the_same_scope(self):
        for capability in capabilities.CAPABILITIES:
            for required in capability.requires:
                self.assertEqual(capabilities.scope_of(required), capability.scope, capability.name)

    def test_missing_requirements(self):
        self.assertEqual(capabilities.missing_requirements([capabilities.KICK_PLAYERS]),
                         [(capabilities.KICK_PLAYERS, capabilities.READ_PLAYERS)])
        self.assertEqual(capabilities.missing_requirements(capabilities.ALL), [])
        self.assertEqual(capabilities.missing_requirements(capabilities.DEFAULT), [])


class PlayersAccessTest(AccessTestCase):
    def test_the_list_needs_its_capability(self):
        result = {"state": "ok", "count": 1, "max": 64, "list_state": "ok", "can_kick": True,
                  "players": [{"id": 0, "uid": "b6955d91-4749-4cdb-9a51-e69f630ec435", "name": "Jerry"}]}
        for name, value in (("get_players", lambda server_id, running, cfg: result),
                            ("read_config", lambda server: {}), ("get_server_pid", lambda server: 4242)):
            patcher = mock.patch.object(monitoring, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.log_in(user_with(capabilities.READ_SERVER_STATUS))
        self.assertEqual(self.client.get("/api/servers/1/players").get_json(), {"state": "ok", "count": 1, "max": 64})
        self.log_in(user_with(capabilities.READ_SERVER_STATUS, capabilities.READ_PLAYERS))
        self.assertEqual(self.client.get("/api/servers/1/players").get_json()["players"][0]["name"], "Jerry")


class ConfigAccessTest(AccessTestCase):
    """What the config routes show and accept depends on more than the
    capability of the route."""

    def setUp(self):
        super().setUp()
        self.path = self.server.config_path
        os.makedirs(os.path.dirname(self.path))
        for name, value in (("get_server_pid", lambda server: None), ("_scenario_ids", lambda server: {SCENARIO})):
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
        d = self.client.get("/api/servers/1/config").get_json()
        self.assertEqual(d["server_name"], "Old")
        self.assertNotIn("password", d)
        self.assertNotIn("password_admin", d)
        self.log_in(user_with(*reader, capabilities.READ_SERVER_CONFIG_PASSWORDS))
        d = self.client.get("/api/servers/1/config").get_json()
        self.assertEqual((d["password"], d["password_admin"]), ("join", "admin"))

    def test_saving_passwords_needs_their_capability(self):
        editor = [capabilities.READ_SERVER_STATUS, capabilities.READ_SERVER_CONFIG, capabilities.EDIT_SERVER_CONFIG]
        self.log_in(user_with(*editor))
        response = self.call("POST", "/api/servers/1/config/save", {"server": {"server_name": "New", "password_admin": "x"}})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.stored()["game"]["passwordAdmin"], "admin")
        response = self.call("POST", "/api/servers/1/config/save", {"server": {"server_name": "New"}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.stored()["game"]["name"], "New")

    def test_the_file_editor_needs_its_capability(self):
        self.log_in(user_with(*(capabilities.ALL - {capabilities.EDIT_CONFIG_FILE})))
        response = self.call("POST", "/api/servers/1/config/save", {"raw": {"text": "{}", "sha256": "x"}})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.stored()["game"]["name"], "Old")

    def test_status_leaves_out_the_config_without_its_capability(self):
        self.log_in(user_with(capabilities.READ_SERVER_STATUS))
        d = self.client.get("/api/servers/1/status").get_json()
        self.assertIn("running", d)
        self.assertNotIn("missions", d)
        self.assertNotIn("config_error", d)


if __name__ == "__main__":
    unittest.main()
