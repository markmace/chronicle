"""Sign-in: one person, one password. Used by the web page and, through OAuth, by AI assistants."""
import hashlib
import hmac
import re
import secrets
import time

from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
                                      OAuthAuthorizationServerProvider, RefreshToken, RegistrationError, TokenError)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

from . import config
from .config import JsonFile

SCOPE = "chronicle"
ACCESS, REFRESH, SESSION = 8 * 3600, 90 * 86400, 90 * 86400
# Where a sign-in may be sent. More can be added with "./chronicle allow-app"
KNOWN = [("Claude", r"https://claude\.(ai|com)/api/mcp/auth_callback"),
         ("ChatGPT", r"https://chatgpt\.com/(connector_platform_oauth_redirect|connector/oauth/[\w-]+)")]


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_ok(given):
    return bool(config.APP_PASSWORD) and hmac.compare_digest(given.strip().encode(), config.APP_PASSWORD.encode())


def app_at(uri):
    """The name of the assistant that a sign-in would go to, or None if it may not have one. Never the name it gives itself."""
    for name, pattern in KNOWN:
        if re.fullmatch(pattern, str(uri)):
            return name
    if uri.scheme == "http" and uri.host in ("localhost", "127.0.0.1", "[::1]"):
        return "an app on this computer"
    return config.settings.load().get("apps", {}).get(str(uri))


def allow_app(name, address):
    """Let one more assistant sign in. Only this exact address will do."""
    try:
        uri = AnyUrl(address.strip())
    except ValueError:
        uri = None
    if not name.strip() or uri is None or uri.scheme in ("http", "javascript", "data", "file"):
        raise config.UserError("Give a name and the assistant's full callback address, such as https://example.com/oauth/callback")
    with config.settings.lock:
        s = config.settings.load()
        config.settings.save({**s, "apps": {**s.get("apps", {}), str(uri): name.strip()}})
    return str(uri)


class Auth(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    def __init__(self):
        self.file = JsonFile(config.DATA / "auth.json", {"clients": {}, "access": {}, "refresh": {}, "sessions": {}})
        self.waiting = {}  # sign-ins in progress: id -> (client, params, expiry)
        self.codes = {}

    def _edit(self, change):
        with self.file.lock:
            data, now = self.file.load(), time.time()
            for kind in ("access", "refresh", "sessions"):
                data[kind] = {k: v for k, v in data[kind].items() if v["expires"] > now}
            result = change(data)
            self.file.save(data)
            return result

    # --- web page sessions ---

    def new_session(self):
        token = secrets.token_urlsafe(32)
        self._edit(lambda d: d["sessions"].update({digest(token): {"expires": time.time() + SESSION}}))
        return token

    def session_ok(self, token):
        s = self.file.load()["sessions"].get(digest(token)) if token else None
        return bool(s and s["expires"] > time.time())

    def end_session(self, token):
        self._edit(lambda d: d["sessions"].pop(digest(token), None))

    # --- OAuth for assistants ---

    async def get_client(self, client_id):
        c = self.file.load()["clients"].get(client_id)
        return OAuthClientInformationFull.model_validate(c) if c else None

    async def register_client(self, client_info):
        # Some list several addresses. Keep those that are allowed
        client_info.redirect_uris = [u for u in client_info.redirect_uris or [] if app_at(u)]
        if not client_info.redirect_uris:
            raise RegistrationError("invalid_redirect_uri", "This assistant isn't allowed yet. See allow-app in the README.")

        def change(d):
            # Anyone can register, so keep the list short: drop the oldest that never signed in
            used = {t["client"] for kind in ("access", "refresh") for t in d[kind].values()}
            idle = [k for k in d["clients"] if k not in used]
            for k in idle[:max(0, len(idle) - 40)]:
                del d["clients"][k]
            d["clients"][client_info.client_id] = client_info.model_dump(mode="json", exclude_none=True)
        self._edit(change)

    async def authorize(self, client, params: AuthorizationParams):
        if not app_at(params.redirect_uri):
            raise AuthorizeError("invalid_request", "This assistant isn't allowed yet. See allow-app in the README.")
        now = time.time()
        self.waiting = {k: v for k, v in list(self.waiting.items())[-100:] if v[2] > now}
        key = secrets.token_urlsafe(24)
        self.waiting[key] = (client.client_id, params, now + 600)
        return f"{config.BASE_URL}/connect?id={key}"

    def approve(self, key):
        """The person typed the password: finish the sign-in and say where to send the browser."""
        from mcp.server.auth.provider import construct_redirect_uri
        client_id, p, expires = self.waiting.pop(key, (None, None, 0))
        if expires < time.time():
            return None
        code = secrets.token_urlsafe(32)
        self.codes = {k: v for k, v in self.codes.items() if v.expires_at > time.time()}
        self.codes[code] = AuthorizationCode(
            code=code, scopes=[SCOPE], expires_at=time.time() + 300, client_id=client_id, code_challenge=p.code_challenge,
            redirect_uri=p.redirect_uri, redirect_uri_provided_explicitly=p.redirect_uri_provided_explicitly, resource=p.resource)
        return construct_redirect_uri(str(p.redirect_uri), code=code, state=p.state, iss=config.BASE_URL)

    async def load_authorization_code(self, client, authorization_code):
        c = self.codes.get(authorization_code)
        return c if c and c.client_id == client.client_id and c.expires_at > time.time() else None

    def _tokens(self, client_id, drop=None):
        access, refresh, now = secrets.token_urlsafe(32), secrets.token_urlsafe(32), time.time()

        def change(d):
            if drop and d["refresh"].pop(digest(drop), None) is None:
                return False
            d["access"][digest(access)] = {"client": client_id, "expires": now + ACCESS}
            d["refresh"][digest(refresh)] = {"client": client_id, "expires": now + REFRESH}
            return True
        if not self._edit(change):
            raise TokenError("invalid_grant", "Sign in again.")
        return OAuthToken(access_token=access, expires_in=ACCESS, scope=SCOPE, refresh_token=refresh)

    async def exchange_authorization_code(self, client, authorization_code):
        if self.codes.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "That code was already used.")
        return self._tokens(client.client_id)

    async def load_refresh_token(self, client, refresh_token):
        t = self.file.load()["refresh"].get(digest(refresh_token))
        if not t or t["client"] != client.client_id or t["expires"] < time.time():
            return None
        return RefreshToken(token=refresh_token, client_id=t["client"], scopes=[SCOPE], expires_at=int(t["expires"]))

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        return self._tokens(client.client_id, drop=refresh_token.token)

    async def load_access_token(self, token):
        t = self.file.load()["access"].get(digest(token))
        if not t or t["expires"] < time.time():
            return None
        return AccessToken(token=token, client_id=t["client"], scopes=[SCOPE], expires_at=int(t["expires"]), subject="owner")

    async def revoke_token(self, token):
        self._edit(lambda d: [d[k].pop(digest(token.token), None) for k in ("access", "refresh")])

    def sign_out_everywhere(self):
        self._edit(lambda d: [d[k].clear() for k in ("access", "refresh", "sessions")])
