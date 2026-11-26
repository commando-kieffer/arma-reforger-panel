"""Logging in through a login system (OAuth2), against a fake provider that
answers like XenForo 2.3: the client secret in the token request body, the
redirect URI compared exactly, PKCE with S256, and index.php?api/me behind a
Bearer token."""

import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from arma_panel import capabilities, config, create_app
from arma_panel.routes import monitoring
from arma_panel.services import login_providers, users
from support import make_server, use_servers

CSRF = "token"


class FakeXenForo:
    CLIENT_ID = "1234567890123456"
    SECRET = "s3cret"

    def __init__(self):
        self.codes = {}  # code -> PKCE challenge, as the user approving the login would create
        self.redirect_uri = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def route(self):
                return urllib.parse.urlsplit(self.path).query.split("&")[0]

            def answer(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.route() != "api/oauth2/token":
                    return self.answer(404, {"errors": [{"code": "not_found"}]})
                length = int(self.headers.get("Content-Length", 0))
                form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode()))
                if form.get("client_id") != fake.CLIENT_ID or form.get("client_secret") != fake.SECRET:
                    return self.answer(400, {"errors": [{"code": "invalid_client"}]})
                if form.get("redirect_uri") != fake.redirect_uri or form.get("grant_type") != "authorization_code":
                    return self.answer(400, {"errors": [{"code": "invalid_grant"}]})
                challenge = fake.codes.pop(form.get("code"), None)
                verifier = form.get("code_verifier", "")
                digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
                if challenge is None or digest != challenge:
                    return self.answer(400, {"errors": [{"code": "invalid_grant"}]})
                self.answer(200, {"access_token": "token-42", "refresh_token": "r", "token_type": "bearer",
                                  "expires_in": 3600})

            def do_GET(self):
                if self.route() != "api/me":
                    return self.answer(404, {"errors": [{"code": "not_found"}]})
                if self.headers.get("Authorization") != "Bearer token-42":
                    return self.answer(401, {"errors": [{"code": "unauthorized"}]})
                self.answer(200, {"me": {"user_id": 42, "username": "Kieffer", "is_staff": False}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/index.php"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def provider_entry(fake, **changes):
    entry = {
        "id": "ck", "type": "oauth2", "label": "CK forum",
        "client_id": fake.CLIENT_ID, "client_secret": fake.SECRET,
        "authorize_url": fake.base + "?oauth2/authorize",
        "token_url": fake.base + "?api/oauth2/token",
        "userinfo_url": fake.base + "?api/me",
        "scope": "user:read", "user_id_field": "me.user_id", "user_name_field": "me.username",
        "redirect_uri": "https://panel.example.com/login/oauth/ck/callback",
    }
    entry.update(changes)
    return entry


class LoginTestCase(unittest.TestCase):
    def setUp(self):
        self.fake = FakeXenForo()
        self.addCleanup(self.fake.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.providers_file = os.path.join(tmp.name, "login-providers.json")
        self.users_file = os.path.join(tmp.name, "users.json")
        use_servers(self, make_server(tmp.name))
        # Registered first so it runs last, once the paths are restored.
        self.addCleanup(login_providers.reload)
        for name, value in (("LOGIN_PROVIDERS_FILE", self.providers_file), ("USERS_FILE", self.users_file)):
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.write_providers([provider_entry(self.fake)])
        self.fake.redirect_uri = "https://panel.example.com/login/oauth/ck/callback"
        self.client = create_app().test_client()

    def write_providers(self, entries):
        with open(self.providers_file, "w", encoding="utf-8") as f:
            json.dump({"providers": entries}, f)
        return login_providers.reload()

    def stored_users(self):
        with open(self.users_file, encoding="utf-8") as f:
            return json.load(f)["users"]

    def start_login(self):
        """Follow the login button; returns the query of the authorize URL."""
        response = self.client.get("/login/oauth/ck")
        self.assertEqual(response.status_code, 302)
        location = response.headers["Location"]
        self.assertTrue(location.startswith(self.fake.base + "?oauth2/authorize&"), location)
        return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query))

    def approve(self, query, code="code-1"):
        """What the forum does once the user approves: a code tied to the
        PKCE challenge, sent back to the redirect URI with the state."""
        self.fake.codes[code] = query["code_challenge"]
        return self.client.get(f"/login/oauth/ck/callback?code={code}&state={query['state']}")

    def session_user(self):
        with self.client.session_transaction() as session:
            return session.get("user")


class OAuthLoginTest(LoginTestCase):
    def test_login_page_offers_the_provider(self):
        page = self.client.get("/login").get_data(as_text=True)
        self.assertIn('href="/login/oauth/ck"', page)
        self.assertIn("CK forum", page)

    def test_authorize_request(self):
        query = self.start_login()
        self.assertEqual(query["response_type"], "code")
        self.assertEqual(query["client_id"], self.fake.CLIENT_ID)
        self.assertEqual(query["redirect_uri"], "https://panel.example.com/login/oauth/ck/callback")
        self.assertEqual(query["scope"], "user:read")
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertNotIn("client_secret", query)

    def test_first_login_records_the_user_with_the_default_capabilities(self):
        response = self.approve(self.start_login())
        self.assertEqual((response.status_code, response.headers["Location"]), (302, "/"))
        self.assertEqual(self.session_user(), "ck:42")
        record = self.stored_users()["ck:42"]
        self.assertEqual((record["name"], record["provider"], record["subject"]), ("Kieffer", "ck", "42"))
        self.assertEqual(record["capabilities"], [])
        self.assertEqual(record["servers"], {"1": sorted(capabilities.DEFAULT)})

        with mock.patch.object(monitoring, "get_server_pid", lambda server: None):
            self.assertEqual(self.client.get("/api/servers/1/status").status_code, 200)
        self.assertEqual(self.client.get("/api/servers/1/config").status_code, 403)
        self.assertEqual(self.client.get("/api/users").status_code, 403)
        page = self.client.get("/servers/1").get_data(as_text=True)
        self.assertIn('class="card-lock"', page)

    def test_a_later_login_keeps_the_capabilities_granted(self):
        self.approve(self.start_login())
        granted = [capabilities.READ_SERVER_STATUS, capabilities.READ_LOGS]
        users.set_capabilities("ck:42", [capabilities.MANAGE_PANEL_SETTINGS], {"1": granted})
        self.client.post("/logout")
        self.approve(self.start_login(), code="code-2")
        record = self.stored_users()["ck:42"]
        self.assertEqual((record["capabilities"], record["servers"]), ([capabilities.MANAGE_PANEL_SETTINGS], {"1": sorted(granted)}))

    def test_wrong_state_is_refused(self):
        query = self.start_login()
        self.fake.codes["code-1"] = query["code_challenge"]
        response = self.client.get("/login/oauth/ck/callback?code=code-1&state=forged")
        self.assertEqual(response.headers["Location"], "/login?error=oauth_expired&provider=ck")
        self.assertIsNone(self.session_user())
        self.assertFalse(os.path.exists(self.users_file))

    def test_callback_without_a_started_login_is_refused(self):
        response = self.client.get("/login/oauth/ck/callback?code=x&state=y")
        self.assertEqual(response.headers["Location"], "/login?error=oauth_expired&provider=ck")

    def test_user_refused_on_the_forum(self):
        query = self.start_login()
        response = self.client.get(f"/login/oauth/ck/callback?error=access_denied&state={query['state']}")
        self.assertEqual(response.headers["Location"], "/login?error=oauth_denied&provider=ck")
        self.assertIsNone(self.session_user())

    def test_wrong_client_secret_fails(self):
        self.write_providers([provider_entry(self.fake, client_secret="wrong")])
        response = self.approve(self.start_login())
        self.assertEqual(response.headers["Location"], "/login?error=oauth_failed&provider=ck")
        self.assertIsNone(self.session_user())

    def test_wrong_pkce_verifier_fails(self):
        query = self.start_login()
        self.fake.codes["code-1"] = "another-challenge"
        response = self.client.get(f"/login/oauth/ck/callback?code=code-1&state={query['state']}")
        self.assertEqual(response.headers["Location"], "/login?error=oauth_failed&provider=ck")

    def test_unreachable_provider_fails(self):
        self.fake.close()
        query = self.start_login()
        response = self.client.get(f"/login/oauth/ck/callback?code=code-1&state={query['state']}")
        self.assertEqual(response.headers["Location"], "/login?error=oauth_failed&provider=ck")

    def test_error_message_on_the_login_page(self):
        page = self.client.get("/login?error=oauth_failed&provider=ck").get_data(as_text=True)
        self.assertIn("CK forum", page)
        self.assertIn('id="err"', page)

    def test_session_ends_when_the_provider_is_removed(self):
        self.approve(self.start_login())
        self.write_providers([])
        self.assertEqual(self.client.get("/api/csrf").status_code, 401)

    def test_unreadable_users_file_blocks_logins_but_not_root(self):
        with open(self.users_file, "w") as f:
            f.write("{broken")
        response = self.approve(self.start_login())
        self.assertEqual(response.headers["Location"], "/login?error=users_unreadable&provider=ck")
        with mock.patch("arma_panel.routes.auth.verify_password", lambda password: True):
            response = self.client.post("/login", json={"password": "x"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.session_user(), "root")

    def test_unknown_provider(self):
        self.assertEqual(self.client.get("/login/oauth/nope").status_code, 404)


class UsersApiTest(LoginTestCase):
    def setUp(self):
        super().setUp()
        self.approve(self.start_login())
        self.user_client = self.client
        self.client = create_app().test_client()
        with self.client.session_transaction() as session:
            session["user"] = "root"
            session["csrf"] = CSRF

    def post(self, url, body):
        return self.client.post(url, json=body, headers={"X-CSRF-Token": CSRF})

    def test_root_lists_users(self):
        d = self.client.get("/api/users").get_json()
        self.assertEqual([u["key"] for u in d["users"]], ["ck:42"])
        self.assertEqual(d["users"][0]["provider_label"], "CK forum")
        self.assertEqual(len(d["capabilities"]), len(capabilities.CAPABILITIES))
        self.assertEqual(d["servers"], [{"id": "1", "name": "Server 1"}])
        self.assertEqual((d["users"][0]["panel"], d["users"][0]["servers"]), ([], {"1": sorted(capabilities.DEFAULT)}))

    def test_set_capabilities(self):
        self.assertEqual(self.user_client.get("/api/servers/1/logs/sessions").status_code, 403)
        granted = [capabilities.READ_SERVER_STATUS, capabilities.READ_LOGS]
        response = self.post("/api/users/capabilities", {"user": "ck:42", "panel": [], "servers": {"1": granted}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.stored_users()["ck:42"]["servers"], {"1": sorted(granted)})
        # Applies to the user's next request.
        self.assertEqual(self.user_client.get("/api/servers/1/logs/sessions").status_code, 200)

    def test_a_capability_needs_its_requirements(self):
        response = self.post("/api/users/capabilities", {
            "user": "ck:42", "panel": [],
            "servers": {"1": [capabilities.READ_SERVER_STATUS, capabilities.KICK_PLAYERS]}})
        self.assertEqual(response.status_code, 400)
        self.assertIn(capabilities.READ_PLAYERS, response.get_json()["error"])
        self.assertEqual(self.stored_users()["ck:42"]["servers"], {"1": sorted(capabilities.DEFAULT)})

    def test_unknown_capability_server_or_user(self):
        for body in ({"user": "ck:42", "panel": [], "servers": {"1": ["CAN_FLY"]}},
                     # Each capability in its own scope.
                     {"user": "ck:42", "panel": [capabilities.READ_SERVER_STATUS], "servers": {}},
                     {"user": "ck:42", "panel": [], "servers": {"1": [capabilities.MANAGE_PANEL_SETTINGS]}},
                     {"user": "ck:42", "panel": [], "servers": {"9": []}},
                     {"user": "ck:42", "panel": [], "servers": ["1"]},
                     {"user": "ck:7", "panel": [], "servers": {}}):
            with self.subTest(body=body):
                self.assertEqual(self.post("/api/users/capabilities", body).status_code, 400)

    def test_delete_logs_the_user_out(self):
        self.assertEqual(self.post("/api/users/delete", {"user": "ck:42"}).status_code, 200)
        self.assertEqual(self.stored_users(), {})
        self.assertEqual(self.user_client.get("/api/csrf").status_code, 401)

    def test_only_root(self):
        users.set_capabilities("ck:42", sorted(capabilities.PANEL_CAPABILITIES),
                               {"1": sorted(capabilities.SERVER_CAPABILITIES)})
        self.assertEqual(self.user_client.get("/api/users").status_code, 403)

    def test_capabilities_edited_by_hand_are_checked(self):
        data = {"users": {"ck:42": {**self.stored_users()["ck:42"],
                                    "servers": {"1": [capabilities.KICK_PLAYERS, "CAN_FLY",
                                                      capabilities.READ_SERVER_STATUS, capabilities.MANAGE_PANEL_SETTINGS]}}}}
        with open(self.users_file, "w", encoding="utf-8") as f:
            json.dump(data, f)
        user = users.from_session("ck:42")
        self.assertEqual(user.on_server("1"), frozenset({capabilities.READ_SERVER_STATUS}))
        self.assertEqual(user.panel, frozenset())

    def test_records_of_a_single_server_panel_apply_to_the_first_server(self):
        legacy = [capabilities.READ_SERVER_STATUS, capabilities.READ_LOGS, capabilities.MANAGE_PANEL_SETTINGS]
        record = {key: value for key, value in self.stored_users()["ck:42"].items() if key != "servers"}
        with open(self.users_file, "w", encoding="utf-8") as f:
            json.dump({"users": {"ck:42": {**record, "capabilities": legacy}}}, f)
        user = users.from_session("ck:42")
        self.assertEqual(user.on_server("1"), frozenset(legacy[:2]))
        self.assertEqual(user.panel, frozenset({capabilities.MANAGE_PANEL_SETTINGS}))
        # Saved in the current form at the next change.
        users.set_capabilities("ck:42", [capabilities.MANAGE_PANEL_SETTINGS], {})
        stored = self.stored_users()["ck:42"]
        self.assertEqual((stored["capabilities"], stored["servers"]), ([capabilities.MANAGE_PANEL_SETTINGS], {"1": sorted(legacy[:2])}))


class ProviderFileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "login-providers.json")
        self.fake = mock.Mock(base="https://forum.example.com/index.php", CLIENT_ID="id", SECRET="secret")

    def load(self, *entries):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"providers": list(entries)}, f)
        return [p.id for p in login_providers.load(self.path)]

    def test_valid(self):
        self.assertEqual(self.load(provider_entry(self.fake)), ["ck"])

    def test_mistakes_leave_the_provider_out(self):
        good = provider_entry(self.fake)
        self.assertEqual(self.load({**good, "type": "saml"}), [])
        self.assertEqual(self.load({**good, "id": "CK forum"}), [])
        self.assertEqual(self.load({**good, "client_id": ""}), [])
        self.assertEqual(self.load({**good, "token_url": "ftp://forum.example.com/token"}), [])
        self.assertEqual(self.load({**good, "redirect_uri": "https://panel.example.com/callback"}), [])
        self.assertEqual(self.load({**good, "client_secret": "", "pkce": False}), [])
        self.assertEqual(self.load({k: v for k, v in good.items() if k != "user_id_field"}), [])

    def test_duplicate_id(self):
        good = provider_entry(self.fake)
        self.assertEqual(self.load(good, {**good, "label": "Other"}), ["ck"])

    def test_example_file(self):
        example = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "login-providers.example.json")
        self.assertEqual([p.id for p in login_providers.load(example)], ["forum"])

    def test_missing_or_broken_file(self):
        self.assertEqual(login_providers.load(self.path), [])
        with open(self.path, "w") as f:
            f.write("{")
        self.assertEqual(login_providers.load(self.path), [])


if __name__ == "__main__":
    unittest.main()
