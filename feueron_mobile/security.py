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
from dataclasses import dataclass
from typing import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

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
        """Clear the failures so far; attempts still running keep counting."""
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


#: Pages a login may lead back to. Only the app's own pages, without query strings:
#: no open redirect, and no search terms (names) in the login URL.
_LOGIN_TARGETS = re.compile(r"/(?:personen(?:/\d{1,12})?|dienstbericht/(?:neu|fortschritt))")


def login_target(path: str | None) -> str | None:
    """`path` if a login may lead back to it, else None."""
    if path and len(path) <= 40 and _LOGIN_TARGETS.fullmatch(path):
        return path
    return None


def draft_owner(organisation: str, username: str) -> str:
    """Marks a form draft kept on the device: it is filled in again only for the same account.

    Not a secret (the device holds the draft anyway); it keeps one user's draft out of
    another user's form on a shared phone and doesn't show the username in plain text."""
    raw = f"feueron-mobile draft\0{organisation}\0{username_key(username)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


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
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())
