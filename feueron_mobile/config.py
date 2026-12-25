"""Runtime configuration, read once from environment variables."""
from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, fields
from urllib.parse import urlsplit

TAUGLICHKEIT_LABEL_MAX = 100
#: FM_FUEHRUNGSZEUGNIS_JAHRE at most: a sane length, and dates stay far from year 9999
FUEHRUNGSZEUGNIS_YEARS_MAX = 50
_TAUGLICHKEIT = re.compile(r"\s*(\d{1,9})\s*:\s*(\S.*?)\s*")  # the label: not blank


def _bool(name: str, default: bool) -> bool:
    """Empty means the default. An unknown word stops the start: "ture" must not turn the Secure
    cookies off."""
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name}: expected true or false, got {raw!r}")


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name}: expected a whole number, got {raw.strip()!r}") from None


def parse_tauglichkeiten(raw: str) -> tuple[tuple[str, str], ...]:
    """FM_TAUGLICHKEITEN: "<id>:<label>;<id>:<label>" -> ((id, label), ...).

    The ids are feueron's (its "Erlangte Tauglichkeit" list); the labels are what the form
    shows. A mistake stops the start: a wrong list would send wrong data to feueron."""
    out: list[tuple[str, str]] = []
    for part in raw.split(";"):
        if not part.strip():
            continue
        m = _TAUGLICHKEIT.fullmatch(part)
        if not m or len(m.group(2)) > TAUGLICHKEIT_LABEL_MAX or any(c < " " for c in m.group(2)):
            raise ValueError(f"FM_TAUGLICHKEITEN: expected <id>:<label>, got {part.strip()!r}")
        if any(m.group(1) == known for known, _ in out):
            raise ValueError(f"FM_TAUGLICHKEITEN: id {m.group(1)} appears twice")
        out.append((m.group(1), m.group(2)))
    return tuple(out)


@dataclass(frozen=True)
class Settings:
    #: Base URL of the feueron application (without trailing slash).
    feueron_base_url: str = "https://feueron.de/feueron"
    #: Exact organisation name as shown in feueron's login dropdown.
    feueron_organisation: str = ""
    #: Run Chromium headless (set to false only for debugging).
    headless: bool = True
    #: Timeout for single Playwright actions in milliseconds.
    browser_timeout_ms: int = 20_000

    #: App session ends after this many minutes without a request.
    session_idle_minutes: int = 30
    #: App session ends after this many hours regardless of activity.
    session_max_hours: int = 12
    #: Upper bound for parallel sessions (each one holds a browser context).
    max_sessions: int = 50
    #: Sessions one feueron account may hold; a new login ends the oldest one.
    max_sessions_per_user: int = 3
    #: Logins talking to feueron at the same time (each starts a browser context).
    max_pending_logins: int = 10

    #: Send cookies only over HTTPS. Disable only for local development.
    cookie_secure: bool = True

    #: Failed login attempts allowed per client IP (IPv6: per /64) and username within the window.
    login_max_attempts: int = 5
    #: Failed login attempts allowed per client IP (IPv6: per /64), all usernames together.
    #: Loose: many members share one address (the station's Wi-Fi, a carrier's NAT).
    login_max_attempts_per_client: int = 30
    #: Logins one client IP (IPv6: per /64) may run at the same time.
    logins_per_client: int = 3
    #: Failed login attempts allowed per username, from all clients together.
    login_max_attempts_per_user: int = 10
    login_window_seconds: int = 900

    #: Development only: a folder for copies of feueron pages where a step went wrong.
    #: The pages contain personal data: use a git-ignored folder (.discovery/) and delete it after.
    debug_dir: str = ""

    #: Tauglichkeiten a report can give everyone in it: ((feueron id, label), ...).
    tauglichkeiten: tuple[tuple[str, str], ...] = ()
    #: How long a Führungszeugnis without "Bis" counts, in years from its "Von".
    fuehrungszeugnis_years: int = 3

    def __post_init__(self) -> None:
        """Nonsense values stop the start, naming the environment variable.

        E.g. FM_MAX_SESSIONS_PER_USER=0 would end every other session at each login."""
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name in ENV_NAMES and value < 1:
                raise ValueError(f"{ENV_NAMES[f.name]}: must be at least 1, got {value}")
        if self.fuehrungszeugnis_years > FUEHRUNGSZEUGNIS_YEARS_MAX:
            raise ValueError(f"FM_FUEHRUNGSZEUGNIS_JAHRE: at most {FUEHRUNGSZEUGNIS_YEARS_MAX}, "
                             f"got {self.fuehrungszeugnis_years}")
        url = urlsplit(self.feueron_base_url)
        if url.scheme != "https" and not (url.scheme == "http" and _is_loopback(url.hostname)):
            # credentials go there: plain http only to a test server on this machine
            raise ValueError(f"FEUERON_BASE_URL: must start with https://, got {self.feueron_base_url!r}")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            feueron_base_url=os.environ.get("FEUERON_BASE_URL", cls.feueron_base_url).rstrip("/"),
            feueron_organisation=os.environ.get("FEUERON_ORGANISATION", "").strip(),
            headless=_bool("FM_HEADLESS", cls.headless),
            browser_timeout_ms=_int("FM_BROWSER_TIMEOUT_MS", cls.browser_timeout_ms),
            session_idle_minutes=_int("FM_SESSION_IDLE_MINUTES", cls.session_idle_minutes),
            session_max_hours=_int("FM_SESSION_MAX_HOURS", cls.session_max_hours),
            max_sessions=_int("FM_MAX_SESSIONS", cls.max_sessions),
            max_sessions_per_user=_int("FM_MAX_SESSIONS_PER_USER", cls.max_sessions_per_user),
            max_pending_logins=_int("FM_MAX_PENDING_LOGINS", cls.max_pending_logins),
            cookie_secure=_bool("FM_COOKIE_SECURE", cls.cookie_secure),
            login_max_attempts=_int("FM_LOGIN_MAX_ATTEMPTS", cls.login_max_attempts),
            login_max_attempts_per_client=_int("FM_LOGIN_MAX_ATTEMPTS_PER_CLIENT",
                                               cls.login_max_attempts_per_client),
            logins_per_client=_int("FM_LOGINS_PER_CLIENT", cls.logins_per_client),
            login_max_attempts_per_user=_int("FM_LOGIN_MAX_ATTEMPTS_PER_USER",
                                             cls.login_max_attempts_per_user),
            login_window_seconds=_int("FM_LOGIN_WINDOW_SECONDS", cls.login_window_seconds),
            debug_dir=os.environ.get("FM_DEBUG_DIR", "").strip(),
            tauglichkeiten=parse_tauglichkeiten(os.environ.get("FM_TAUGLICHKEITEN", "")),
            fuehrungszeugnis_years=_int("FM_FUEHRUNGSZEUGNIS_JAHRE", cls.fuehrungszeugnis_years),
        )


#: Environment variable of each number setting, for error messages. All must be at least 1.
ENV_NAMES = {
    "browser_timeout_ms": "FM_BROWSER_TIMEOUT_MS",
    "session_idle_minutes": "FM_SESSION_IDLE_MINUTES",
    "session_max_hours": "FM_SESSION_MAX_HOURS",
    "max_sessions": "FM_MAX_SESSIONS",
    "max_sessions_per_user": "FM_MAX_SESSIONS_PER_USER",
    "max_pending_logins": "FM_MAX_PENDING_LOGINS",
    "login_max_attempts": "FM_LOGIN_MAX_ATTEMPTS",
    "login_max_attempts_per_client": "FM_LOGIN_MAX_ATTEMPTS_PER_CLIENT",
    "logins_per_client": "FM_LOGINS_PER_CLIENT",
    "login_max_attempts_per_user": "FM_LOGIN_MAX_ATTEMPTS_PER_USER",
    "login_window_seconds": "FM_LOGIN_WINDOW_SECONDS",
    "fuehrungszeugnis_years": "FM_FUEHRUNGSZEUGNIS_JAHRE",
}


def _is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
