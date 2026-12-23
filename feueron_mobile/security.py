"""Security helpers: response headers, login throttling, CSRF for anonymous forms."""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode

from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger(__name__)

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "manifest-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


class SecurityHeadersMiddleware:
    """Adds security headers to every response; HSTS only when served via HTTPS."""

    def __init__(self, app: ASGIApp, hsts: bool):
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                for k, v in SECURITY_HEADERS.items():
                    headers.append((k.lower().encode(), v.encode()))
                if self.hsts:
                    headers.append((b"strict-transport-security", b"max-age=31536000"))
                if not path.startswith("/static/"):
                    # Pages may contain personal data: never cache them.
                    headers.append((b"cache-control", b"no-store"))
            await send(message)

        await self.app(scope, receive, send_wrapper)


@dataclass(eq=False)  # compared by identity: each attempt is its own
class Attempt:
    """One login attempt counted by a LoginThrottle."""
    at: float
    done: bool = False  # True once it failed; False while the login still runs


class LoginThrottle:
    """Sliding window counter of failed logins per key (client, account).

    Attempts count from the moment they start: without this, concurrent requests
    could all pass the check while their logins are still running and guess more
    passwords than allowed. Each attempt is settled on its own:
    ``failed()``, ``release()`` (didn't count) or ``succeeded()``.
    """

    def __init__(self, max_attempts: int, window_seconds: int,
                 clock: Callable[[], float] = time.monotonic):
        self.max_attempts = max_attempts
        self.window = window_seconds
        self._clock = clock
        self._failures: dict[str, deque[Attempt]] = defaultdict(deque)

    def _prune(self, key: str) -> deque[Attempt]:
        q = self._failures[key]
        cutoff = self._clock() - self.window
        while q and q[0].at < cutoff:
            q.popleft()
        if not q:
            del self._failures[key]
        return q

    def blocked(self, key: str) -> bool:
        return len(self._prune(key)) >= self.max_attempts

    def fail(self, key: str) -> None:
        """Count a failed attempt right away."""
        self._failures[key].append(Attempt(self._clock(), done=True))

    def reserve(self, key: str) -> Attempt | None:
        """Count an attempt *before* it is made; None when the key is blocked."""
        if self.blocked(key):
            return None
        attempt = Attempt(self._clock())
        self._failures[key].append(attempt)
        return attempt

    @staticmethod
    def failed(attempt: Attempt) -> None:
        attempt.done = True

    def release(self, key: str, attempt: Attempt) -> None:
        """Take back this one attempt (e.g. feueron was unreachable)."""
        q = self._failures.get(key)
        if q is not None:
            with contextlib.suppress(ValueError):
                q.remove(attempt)
            if not q:
                del self._failures[key]

    def succeeded(self, key: str, attempt: Attempt) -> None:
        """Clear the failures so far; attempts still running keep counting.

        Only for keys a success proves something about (the account, or the client together
        with the account). Not per client alone: anyone in the organisation could log in with
        their own account between guesses and so reset the client's count."""
        q = self._failures.get(key)
        if q is not None:
            self._failures[key] = deque(a for a in q if not a.done and a is not attempt)
            if not self._failures[key]:
                del self._failures[key]

    def purge(self) -> None:
        """Forget keys whose failures are all outside the window (memory housekeeping)."""
        for key in list(self._failures):
            self._prune(key)


class InFlight:
    """Counts requests in progress per key, e.g. logins per client."""

    def __init__(self, limit: int):
        self.limit = limit
        self._count: dict[str, int] = {}

    def acquire(self, key: str) -> bool:
        n = self._count.get(key, 0)
        if n >= self.limit:
            return False
        self._count[key] = n + 1
        return True

    def release(self, key: str) -> None:
        n = self._count.get(key, 0) - 1
        if n > 0:
            self._count[key] = n
        else:
            self._count.pop(key, None)


def client_key(host: str | None) -> str:
    """Key for per-client limits: the IPv4 address, or the /64 network of an IPv6 address.

    One IPv6 connection usually comes with a whole /64, so counting single
    addresses would let one client guess passwords without limit.
    """
    if not host:
        return "unknown"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network((ip, 64), strict=False))
    return str(ip)


def username_key(username: str) -> str:
    """Key for per-account limits; case does not make another account."""
    return " ".join(username.split()).casefold()


def pair_key(client: str, user: str) -> str:
    """Key for the limit per client and account (`client_key`, `username_key`).

    Strict, while the limit per client alone is loose: many members share one address
    (the station's Wi-Fi, a carrier's NAT), and one member's typos must not lock out the rest."""
    return f"{client}\0{user}"


#: Pages a login may lead back to. Only the app's own pages: no open redirect.
_LOGIN_TARGETS = re.compile(r"/(?:personen(?:/\d{1,12}(?:/ausbildungsfortschritt)?)?|tauglichkeiten"
                            r"|dienstbericht/(?:neu|fortschritt)|dienstberichte)")

#: Query strings only where they hold a choice, never free text (no search terms, i.e. names, in
#: the login URL): the parameters allowed per page, each once, with a short value of [a-z0-9-]
#: (a sort key may be "fzg-<id>"). The Berichte list's filters hold names: not kept.
_LOGIN_TARGET_PARAMS = {"/tauglichkeiten": frozenset({"ansicht", "feuerwehr", "sort", "richtung"})}
_CHOICE_VALUE = re.compile(r"[a-z0-9][a-z0-9-]{0,19}")


def login_target(target: str | None) -> str | None:
    """`target` (path, perhaps with a query string) if a login may lead back to it, else None."""
    if not target or len(target) > 200:
        return None
    path, sep, query = target.partition("?")
    if not _LOGIN_TARGETS.fullmatch(path):
        return None
    if not sep:
        return path
    allowed = _LOGIN_TARGET_PARAMS.get(path)
    if allowed is None:
        return None
    try:
        pairs = parse_qsl(query, strict_parsing=True, max_num_fields=len(allowed))
    except ValueError:
        return None
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys) or not all(k in allowed and _CHOICE_VALUE.fullmatch(v) for k, v in pairs):
        return None
    return f"{path}?{urlencode(pairs)}" if pairs else path


def draft_owner(organisation: str, username: str) -> str:
    """Marks a form draft kept on the device: it is filled in again only for the same account.

    Not a secret (the device holds the draft anyway); it keeps one user's draft out of
    another user's form on a shared phone and doesn't show the username in plain text."""
    raw = f"feueron-mobile draft\0{organisation}\0{username_key(username)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


#: Largest request body per path (bytes); every other path gets BODY_MAX_DEFAULT.
BODY_MAX = {"/login": 16 * 1024, "/logout": 4 * 1024}
BODY_MAX_DEFAULT = 512 * 1024  # a report form: text up to 4000 characters, people, modules
FORM_TYPE = "application/x-www-form-urlencoded"


class _BodyTooLarge(HTTPException):
    """Raised while the body is read. An HTTPException, because FastAPI turns any other
    error in its body parser into a 400; the middleware answers it with its own 413."""

    def __init__(self) -> None:
        super().__init__(status_code=413)


class BodyLimitMiddleware:
    """Refuses request bodies that are too large or not a plain form, before they are parsed.

    The parser allows 1 MB per field and keeps multipart files in /tmp without a limit
    (in Docker the tmpfs Chromium needs). The app's forms are all url-encoded and small."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        limit = BODY_MAX.get(scope.get("path", ""), BODY_MAX_DEFAULT)
        headers = dict(scope.get("headers", []))
        length = headers.get(b"content-length")
        ctype = headers.get(b"content-type", b"").split(b";", 1)[0].strip().decode("latin-1")
        if length is not None and (not length.isdigit() or int(length) > limit):
            await _plain(send, 413, "Anfrage zu groß")
            return
        if length != b"0" and ctype.lower() != FORM_TYPE:
            await _plain(send, 415, "Ungültige Anfrage")
            return
        seen = 0
        too_large = False
        answered = False

        async def counted_receive() -> Message:
            nonlocal seen, too_large
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:  # sent in chunks without (or with a wrong) length
                    too_large = True
                    raise _BodyTooLarge()
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal answered
            if not too_large:
                await send(message)
            elif not answered:  # the app's answer to _BodyTooLarge: ours instead
                answered = True
                await _plain(send, 413, "Anfrage zu groß")

        try:
            await self.app(scope, counted_receive, guarded_send)
        except _BodyTooLarge:
            if not answered:
                answered = True
                await _plain(send, 413, "Anfrage zu groß")


async def _plain(send: Send, status: int, text: str) -> None:
    body = text.encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                            (b"content-length", str(len(body)).encode()),
                            (b"connection", b"close")]})
    await send({"type": "http.response.body", "body": body})


class UntrustedProxyWarning:
    """Logs once per peer when X-Forwarded-For arrives from an address that is not trusted.

    uvicorn then keeps the peer as the client: behind a proxy missing from
    FM_TRUSTED_PROXIES every user shares the proxy's address, and the login limits per
    client hit everybody at once. A trusted proxy's address becomes the forwarded one."""

    PEERS_REMEMBERED = 16

    def __init__(self, app: ASGIApp):
        self.app = app
        self._warned: set[str] = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and len(self._warned) < self.PEERS_REMEMBERED:
            forwarded = [v for k, v in scope.get("headers", []) if k == b"x-forwarded-for"]
            client = scope.get("client")
            peer = client[0] if client else ""
            if forwarded and peer and peer not in self._warned:
                hops = {h.strip() for v in forwarded for h in v.decode("latin-1").split(",")}
                if peer not in hops:  # uvicorn did not take the forwarded address
                    self._warned.add(peer)
                    log.warning(
                        "X-Forwarded-For from %s, which is not in FM_TRUSTED_PROXIES: if this is "
                        "the reverse proxy, add it there, else all users share its address "
                        "for the login limits", peer)
        await self.app(scope, receive, send)


class DropQueryString(logging.Filter):
    """Strips the query string from uvicorn's access log lines.

    Queries carry personal data (the names searched for) that must not end up in logs.
    uvicorn logs ``(client, method, path_with_query, http_version, status)``.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = (*args[:2], args[2].split("?", 1)[0], *args[3:])
        return True


def install_access_log_filter() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, DropQueryString) for f in logger.filters):
        logger.addFilter(DropQueryString())


LOGIN_CSRF_COOKIE = "fm_login_csrf"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def tokens_match(a: str | None, b: str | None) -> bool:
    # compared as bytes: compare_digest raises TypeError for non-ASCII str
    return bool(a and b) and hmac.compare_digest(str(a).encode(), str(b).encode())
