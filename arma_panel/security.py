"""Authentication, access rules, CSRF protection, login rate limiting and
response headers.

Every route declares who may use it: @public, @requires(capabilities...) or
@root_only. check_access() runs before each request and refuses a route that
declares nothing, so a route can't be left open by forgetting a decorator.
The capabilities held per server are checked on the server of the route
(<server:server>); a route without one can only need panel-wide ones.
"""

import hmac
import os
import secrets
import time
from functools import wraps

import bcrypt
from flask import current_app, g, jsonify, redirect, request, session
from flask.sessions import SecureCookieSessionInterface

from . import config
from .capabilities import READ_SERVER_STATUS
from .i18n import t
from .log import logger
from .servers import Server
from .services import users

LOGIN_WINDOW_SEC = 60.0
LOGIN_MAX_ATTEMPTS = 5

_login_buckets: dict[str, list[float]] = {}


def load_or_create_secret(path):
    """Persistent secret key so sessions survive panel restarts."""
    try:
        if os.path.exists(path):
            with open(path, "rb") as f:
                data = f.read().strip()
                if len(data) >= 32:
                    return data
    except OSError:
        pass
    data = secrets.token_bytes(48)
    try:
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o600)
    except OSError as e:
        logger.warning("could not persist session secret (%s); using ephemeral one.", e)
    return data


def client_ip():
    # Behind nginx, ProxyFix has already put the client's address here (see
    # create_app). X-Forwarded-For isn't read directly: any client can send one.
    return request.remote_addr or "unknown"


def login_rate_ok(ip: str) -> bool:
    now = time.time()
    bucket = [t for t in _login_buckets.get(ip, []) if now - t < LOGIN_WINDOW_SEC]
    if len(bucket) >= LOGIN_MAX_ATTEMPTS:
        _login_buckets[ip] = bucket
        return False
    bucket.append(now)
    _login_buckets[ip] = bucket
    return True


def verify_password(plain: str) -> bool:
    if not plain:
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), config.PANEL_PASSWORD_HASH.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def current_user():
    """The logged-in user (services/users.User), or None. Looked up once per
    request, so capabilities changed by the root user apply at the next one."""
    if "user" not in g:
        g.user = users.from_session(session.get("user"))
    return g.user


def is_logged_in() -> bool:
    return current_user() is not None


def request_server_id():
    """Id of the server the request is about, or None for a route without one."""
    server = (request.view_args or {}).get("server")
    return server.id if isinstance(server, Server) else None


def can(*capabilities) -> bool:
    """Whether the logged-in user holds `capabilities`, on the server of the
    request for the ones held per server."""
    user = current_user()
    return user is not None and user.can(*capabilities, server=request_server_id())


def visible_servers():
    """The servers whose status the logged-in user can read, the first one
    first."""
    user = current_user()
    if user is None:
        return []
    return [server for server in config.SERVERS if user.can(READ_SERVER_STATUS, server=server.id)]


def ensure_csrf() -> str:
    tok = session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["csrf"] = tok
    return tok


PUBLIC = "public"
ROOT_ONLY = "root"


def public(view):
    """Anyone can use the route, logged in or not."""
    view.panel_access = PUBLIC
    return view


def requires(*capabilities):
    """A logged-in user holding every one of `capabilities` can use the
    route; with none, any logged-in user can."""
    def decorate(view):
        view.panel_access = frozenset(capabilities)
        return view
    return decorate


def root_only(view):
    view.panel_access = ROOT_ONLY
    return view


def check_access():
    """before_request hook enforcing the rule each route declares."""
    if request.endpoint is None or request.endpoint == "static":
        # No route matched (Flask answers 404 or 405), or a static file.
        return None
    access = getattr(current_app.view_functions.get(request.endpoint), "panel_access", None)
    if access == PUBLIC:
        return None
    user = current_user()
    if user is None:
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "unauthorized"}), 401
        return redirect("/login")
    if access is None:
        logger.error("route %s declares no access rule: refused", request.endpoint)
        return _forbidden()
    if access == ROOT_ONLY and not user.is_root:
        return _forbidden()
    if isinstance(access, frozenset) and not user.can(*access, server=request_server_id()):
        return _forbidden()
    return None


def _forbidden():
    return jsonify({"ok": False, "error": t("api.forbidden")}), 403


def csrf_protected(view):
    """Check the CSRF token from the X-CSRF-Token header or the `_csrf` body
    field before running a state-changing view."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        expected = session.get("csrf")
        supplied = (
            request.headers.get("X-CSRF-Token", "")
            or (request.get_json(silent=True) or {}).get("_csrf", "")
            or request.form.get("_csrf", "")
        )
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            return jsonify({"ok": False, "error": t("api.csrf_invalid")}), 403
        return view(*args, **kwargs)
    return wrapper


class SessionInterface(SecureCookieSessionInterface):
    """Marks the session cookie Secure when the page was requested over HTTPS,
    so a session opened over HTTPS is never sent back in clear."""

    def get_cookie_secure(self, app):
        return request.is_secure


def add_security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp
