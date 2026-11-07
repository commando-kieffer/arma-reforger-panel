"""Login systems users can log in with besides the root password.

The system administrator lists them in login-providers.json in the panel
directory (see login-providers.example.json); the panel reads it when it
starts. Only OAuth2 (authorization code flow, with PKCE) is supported:

    {"providers": [{
        "id": "ck-forum",                      # in URLs and user keys: a-z, 0-9 and -
        "type": "oauth2",
        "label": "Commando Kieffer forum",     # on the login button
        "client_id": "...",
        "client_secret": "...",                # left out for a public client
        "authorize_url": "https://forum.example.com/index.php?oauth2/authorize",
        "token_url": "https://forum.example.com/index.php?api/oauth2/token",
        "userinfo_url": "https://forum.example.com/index.php?api/me",
        "scope": "user:read",
        "user_id_field": "me.user_id",         # where the userinfo answer holds a unique,
        "user_name_field": "me.username",      # stable user id, and the name to show
        "redirect_uri": "https://panel.example.com/login/oauth/ck-forum/callback",
        "pkce": true                           # optional, true by default
    }]}

A provider with a mistake is left out (and logged) rather than offered half
working. The panel identifies a user by the provider id and the user id the
provider gives, so changing either makes the panel see a new user.
"""

import base64
import hashlib
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .. import config
from ..log import logger

ID_RE = re.compile(r"^[a-z0-9-]{1,32}$")
REQUEST_TIMEOUT = 10
MAX_ANSWER_BYTES = 256 * 1024

_providers = None


class OAuthError(Exception):
    """A login couldn't be completed; the message says why, for the log."""


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    client_id: str
    client_secret: str
    authorize_url: str
    token_url: str
    userinfo_url: str
    scope: str
    user_id_field: str
    user_name_field: str
    redirect_uri: str
    pkce: bool


def all_providers():
    """The providers that passed the checks, in the order of the file."""
    global _providers
    if _providers is None:
        _providers = load(config.LOGIN_PROVIDERS_FILE)
    return _providers


def get(provider_id):
    return next((p for p in all_providers() if p.id == provider_id), None)


def reload():
    """Read the file again (tests, and nothing else: the panel reads it once)."""
    global _providers
    _providers = None
    return all_providers()


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        logger.error("login systems not loaded: %s can't be read: %s", path, e)
        return []
    entries = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        logger.error('login systems not loaded: %s has no "providers" list', path)
        return []
    providers = []
    for index, entry in enumerate(entries):
        try:
            provider = _parse(entry)
        except ValueError as e:
            logger.error("login system #%d of %s left out: %s", index + 1, path, e)
            continue
        if any(p.id == provider.id for p in providers):
            logger.error('login system #%d of %s left out: the id "%s" is already used', index + 1, path, provider.id)
            continue
        providers.append(provider)
    return providers


def _parse(entry):
    if not isinstance(entry, dict):
        raise ValueError("not an object")
    if entry.get("type") != "oauth2":
        raise ValueError('"type" must be "oauth2", the only kind supported')

    def text(key, required=True):
        value = entry.get(key, "")
        if not isinstance(value, str) or (required and not value.strip()):
            raise ValueError(f'"{key}" must be a non-empty string' if required else f'"{key}" must be a string')
        return value.strip()

    provider_id = text("id")
    if not ID_RE.match(provider_id):
        raise ValueError('"id" may only hold lowercase letters, digits and dashes (32 at most)')
    urls = {key: text(key) for key in ("authorize_url", "token_url", "userinfo_url", "redirect_uri")}
    for key, url in urls.items():
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("https", "http") or not parts.netloc:
            raise ValueError(f'"{key}" must be an http(s) URL')
        if parts.scheme == "http":
            logger.warning('login system "%s": %s is plain http, so codes and tokens travel unencrypted. '
                           "Only use it for testing.", provider_id, key)
    expected_path = f"/login/oauth/{provider_id}/callback"
    if urllib.parse.urlsplit(urls["redirect_uri"]).path != expected_path:
        raise ValueError(f'"redirect_uri" must end with {expected_path}, where the panel receives the answer')
    pkce = entry.get("pkce", True)
    if not isinstance(pkce, bool):
        raise ValueError('"pkce" must be true or false')
    secret = text("client_secret", required=False)
    if not secret and not pkce:
        raise ValueError('a client without "client_secret" (public client) needs "pkce"')
    return Provider(
        id=provider_id, label=text("label"), client_id=text("client_id"), client_secret=secret,
        scope=text("scope", required=False), user_id_field=text("user_id_field"),
        user_name_field=text("user_name_field", required=False), pkce=pkce, **urls,
    )


def start(provider):
    """Begin a login: returns (URL to send the browser to, state, PKCE
    verifier). The state and verifier stay in the session until the
    provider sends the browser back."""
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    params = {"response_type": "code", "client_id": provider.client_id,
              "redirect_uri": provider.redirect_uri, "state": state}
    if provider.scope:
        params["scope"] = provider.scope
    if provider.pkce:
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        params["code_challenge"] = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        params["code_challenge_method"] = "S256"
    return _with_query(provider.authorize_url, params), state, verifier


def finish(provider, code, verifier):
    """Exchange the code the provider sent back for a token, then ask who
    the user is. Returns (user id, name). Raises OAuthError."""
    body = {"grant_type": "authorization_code", "code": code, "redirect_uri": provider.redirect_uri,
            "client_id": provider.client_id}
    # In the body rather than HTTP Basic: XenForo only reads it there.
    if provider.client_secret:
        body["client_secret"] = provider.client_secret
    if provider.pkce:
        body["code_verifier"] = verifier
    token = _request(provider.token_url, data=body)
    access_token = token.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise OAuthError(f"the token endpoint gave no access_token (answer keys: {sorted(token)})")
    token_type = token.get("token_type", "bearer")
    if not isinstance(token_type, str) or token_type.lower() != "bearer":
        raise OAuthError(f"unsupported token type {token_type!r}")
    info = _request(provider.userinfo_url, headers={"Authorization": f"Bearer {access_token}"})
    user_id = _field(info, provider.user_id_field)
    if isinstance(user_id, bool) or not isinstance(user_id, (int, str)) or not str(user_id).strip():
        raise OAuthError(f'no user id at "{provider.user_id_field}" in the userinfo answer')
    user_id = str(user_id).strip()
    name = _field(info, provider.user_name_field) if provider.user_name_field else None
    if not isinstance(name, str) or not name.strip():
        name = user_id
    return user_id, name.strip()[:100]


def _with_query(url, params):
    """Add params to a URL that may already have a query: XenForo's are
    routes such as index.php?oauth2/authorize, kept as they are."""
    return url + ("&" if urllib.parse.urlsplit(url).query else "?") + urllib.parse.urlencode(params)


def _field(data, path):
    """The value at a dotted path ("me.user_id") of a JSON object, or None."""
    for key in path.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _request(url, data=None, headers=None):
    request = urllib.request.Request(
        url, data=urllib.parse.urlencode(data).encode("ascii") if data is not None else None,
        headers={"Accept": "application/json", "User-Agent": "arma-reforger-panel", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            body = response.read(MAX_ANSWER_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise OAuthError(f"{url} answered HTTP {e.code}: {e.read(500)!r}") from None
    except (urllib.error.URLError, OSError) as e:
        raise OAuthError(f"{url} unreachable: {e}") from None
    if len(body) > MAX_ANSWER_BYTES:
        raise OAuthError(f"{url} sent an answer over {MAX_ANSWER_BYTES} bytes")
    try:
        answer = json.loads(body)
    except ValueError:
        raise OAuthError(f"{url} didn't answer JSON: {body[:200]!r}") from None
    if not isinstance(answer, dict):
        raise OAuthError(f"{url} didn't answer a JSON object")
    return answer
