"""Runtime configuration, read once from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return default if raw is None or raw.strip() == "" else int(raw)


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

    #: Failed login attempts allowed per client IP (IPv6: per /64) within the window.
    login_max_attempts: int = 5
    #: Failed login attempts allowed per username, from all clients together.
    login_max_attempts_per_user: int = 10
    login_window_seconds: int = 900

    #: Development only: a folder for copies of feueron pages where a step went wrong.
    #: The pages contain personal data: use a git-ignored folder (.discovery/) and delete it after.
    debug_dir: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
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
            login_max_attempts_per_user=_int("FM_LOGIN_MAX_ATTEMPTS_PER_USER",
                                             cls.login_max_attempts_per_user),
            login_window_seconds=_int("FM_LOGIN_WINDOW_SECONDS", cls.login_window_seconds),
            debug_dir=os.environ.get("FM_DEBUG_DIR", "").strip(),
        )
