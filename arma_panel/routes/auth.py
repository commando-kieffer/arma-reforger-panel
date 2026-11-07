"""Login (root password or a login system), logout and CSRF token endpoints."""

import hmac
import time

from flask import Blueprint, abort, jsonify, redirect, render_template, request, session

from ..i18n import t
from ..log import logger
from ..security import client_ip, ensure_csrf, login_rate_ok, public, requires, verify_password
from ..services import login_providers, users

bp = Blueprint("auth", __name__)

# How long the login system has to send the browser back.
OAUTH_PENDING_SECONDS = 10 * 60
# Messages the login page shows after a failed login through a login system.
LOGIN_ERRORS = ("oauth_expired", "oauth_denied", "oauth_failed", "users_unreadable")


@bp.get("/login")
@public
def login_page():
    error = request.args.get("error")
    provider = login_providers.get(request.args.get("provider"))
    message = None
    if error in LOGIN_ERRORS:
        message = t("login." + error, provider=provider.label if provider else "?")
    return render_template("login.html", providers=login_providers.all_providers(), error=message)


@bp.post("/login")
@public
def login():
    ip = client_ip()
    if not login_rate_ok(ip):
        return jsonify({"ok": False, "error": t("api.too_many_attempts")}), 429
    data = request.get_json(silent=True) or {}
    # bcrypt is intentionally slow — even on a successful login it adds ~100ms,
    # which is also a natural defense against brute force.
    if verify_password(data.get("password", "")):
        _open_session(users.ROOT_KEY)
        return jsonify({"ok": True, "csrf": session["csrf"]})
    return jsonify({"ok": False, "error": t("api.invalid_password")}), 401


@bp.get("/login/oauth/<provider_id>")
@public
def oauth_start(provider_id):
    """Send the browser to the login system, which sends it back to
    oauth_callback once the user has logged in there."""
    provider = login_providers.get(provider_id)
    if provider is None:
        abort(404)
    url, state, verifier = login_providers.start(provider)
    session["oauth"] = {"provider": provider.id, "state": state, "verifier": verifier, "at": int(time.time())}
    return redirect(url)


@bp.get("/login/oauth/<provider_id>/callback")
@public
def oauth_callback(provider_id):
    provider = login_providers.get(provider_id)
    if provider is None:
        abort(404)
    pending = session.pop("oauth", None)
    # The state proves the login was started from this browser, by oauth_start.
    state = request.args.get("state", "")
    if (not isinstance(pending, dict) or pending.get("provider") != provider.id
            or not hmac.compare_digest(str(pending.get("state", "")), state)
            or time.time() - pending.get("at", 0) > OAUTH_PENDING_SECONDS):
        return _login_failed("oauth_expired", provider)
    if "error" in request.args:
        logger.warning('login with "%s" refused by it: %s %s', provider.id,
                       request.args.get("error"), request.args.get("error_description", ""))
        return _login_failed("oauth_denied", provider)
    code = request.args.get("code", "")
    try:
        if not code:
            raise login_providers.OAuthError("no code in the answer")
        subject, name = login_providers.finish(provider, code, pending.get("verifier", ""))
    except login_providers.OAuthError as e:
        logger.warning('login with "%s" failed: %s', provider.id, e)
        return _login_failed("oauth_failed", provider)
    try:
        user = users.record_login(provider.id, subject, name)
    except (users.UsersUnreadable, OSError) as e:
        logger.error("login of %s:%s not recorded: %s", provider.id, subject, e)
        return _login_failed("users_unreadable", provider)
    _open_session(user.key)
    return redirect("/")


@bp.post("/logout")
@public
def logout():
    session.clear()
    return jsonify({"ok": True})


@bp.get("/api/csrf")
@requires()
def csrf_token():
    """Front-end fetches a CSRF token after login and on tab refresh."""
    return jsonify({"csrf": ensure_csrf()})


def _open_session(user_key):
    # A new session, so nothing set before the login carries over.
    session.clear()
    session.permanent = True
    session["user"] = user_key
    session["login_at"] = int(time.time())
    ensure_csrf()


def _login_failed(error, provider):
    return redirect(f"/login?error={error}&provider={provider.id}")
