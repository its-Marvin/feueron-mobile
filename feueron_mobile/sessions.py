"""Server-side session store.

The browser only ever gets an opaque random id. Everything else (the feueron
browser context, CSRF token, timestamps) stays in server memory, so a restart
logs everybody out. That is intended: feueron sessions do not survive it either.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypedDict

from .config import Settings
from .feueron import FeueronSession
from .security import username_key

if TYPE_CHECKING:
    from .feueron.dienstbericht import ReportDraft, ReportResult

log = logging.getLogger(__name__)

REPORT_TOKENS_KEPT = 5
USED_TOKENS_KEPT = 20
#: How long ending a session waits for a cancelled report job to stop.
JOB_STOP_SECONDS = 10.0


class JobForm(TypedDict):
    """What is needed to show the report form again after a report that was not saved."""
    values: dict[str, str]
    chosen: dict[str, set[str]]
    abteilung: str
    extra: list[str]
    loaded: list[str]  # the Feuerwehr groups loaded (several Feuerwehren only)
    vehicles_loaded: list[str]


@dataclass
class ReportJob:
    """A report being entered into feueron in the background (it can take minutes).

    The phone polls the progress page; the outcome stays here until the next report."""
    draft: ReportDraft | None
    form: JobForm
    text: str = "Bericht wird angelegt"
    done: int = 0
    total: int = 1
    finished: bool = False
    result: ReportResult | None = None
    error: str = ""  # nothing (or unclear) was saved: the form comes back with this message
    notice: str = ""  # not allowed: the form comes back with this notice
    expired: bool = False  # feueron's session ended before the report was saved
    uncertain: bool = False  # it may be in feueron although the step failed: check before sending again
    seen: bool = False  # the user has seen the outcome (until then the app leads to it)
    token: str = ""  # the form's one-time report token (its draft on the phone is removed by it)
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def progress(self, text: str, done: int, total: int) -> None:
        if text:
            self.text = text
        self.done, self.total = done, max(1, total)

    @property
    def percent(self) -> int:
        return round(100 * self.done / self.total)


@dataclass
class AppSession:
    id: str
    username: str
    feueron: FeueronSession
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    created: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)

    #: one-time tokens of open Dienstbericht forms: a report is entered only once,
    #: even when the form is sent twice (double tap, reload, back button)
    report_tokens: list[str] = field(default_factory=list)
    #: tokens of forms sent already (to tell a form sent twice from one too old to know)
    used_report_tokens: list[str] = field(default_factory=list)
    #: the report entered last (or being entered now) from this session
    report_job: ReportJob | None = None
    #: ended by a newer login, but closed only once its report job is done
    ending: bool = False

    @property
    def busy(self) -> bool:
        """True while a report is being entered from this session."""
        task = self.report_job.task if self.report_job else None
        return task is not None and not task.done()

    def check_csrf(self, token: str | None) -> bool:
        if not token:
            return False
        return hmac.compare_digest(self.csrf_token.encode(), token.encode())

    def new_report_token(self) -> str:
        token = secrets.token_urlsafe(16)
        self.report_tokens = [*self.report_tokens, token][-REPORT_TOKENS_KEPT:]
        return token

    def has_report_token(self, token: str | None) -> bool:
        """True while the token is issued and not used yet."""
        return token is not None and any(hmac.compare_digest(k.encode(), token.encode())
                                         for k in self.report_tokens)

    def report_token_was_used(self, token: str | None) -> bool:
        """True for the token of a form that was sent (and so not for one merely too old)."""
        return token is not None and any(hmac.compare_digest(k.encode(), token.encode())
                                         for k in self.used_report_tokens)

    def use_report_token(self, token: str | None) -> bool:
        """True (once) for a token issued by new_report_token()."""
        for known in self.report_tokens:
            if token and hmac.compare_digest(known.encode(), token.encode()):
                self.report_tokens.remove(known)
                self.used_report_tokens = [*self.used_report_tokens, known][-USED_TOKENS_KEPT:]
                return True
        return False


class SessionLimitReached(Exception):
    pass


class SessionStore:
    def __init__(self, settings: Settings, clock: Callable[[], float] = time.monotonic):
        self._settings = settings
        self._clock = clock
        self._sessions: dict[str, AppSession] = {}
        self._pending = 0  # logins in progress that hold a slot
        self._closers: set[asyncio.Task] = set()  # sessions closed once their job is done

    def __len__(self) -> int:
        return len(self._sessions)

    def _expired(self, s: AppSession, now: float) -> bool:
        idle = self._settings.session_idle_minutes * 60
        max_age = self._settings.session_max_hours * 3600
        # A report being entered is never idle: stopped half way it would stay unfinished in
        # feueron. Its session may also be ending (nobody polls it). The maximum age still holds.
        return (now - s.last_seen > idle and not s.busy) or now - s.created > max_age

    def has_capacity(self) -> bool:
        return len(self._sessions) + self._pending < self._settings.max_sessions

    def reserve(self) -> bool:
        """Hold a slot for a login in progress (each one starts a browser context).

        Logins in progress have their own, smaller cap: failing logins alone must
        not be able to take every slot and keep everybody else out.
        """
        if not self.has_capacity() or self._pending >= self._settings.max_pending_logins:
            return False
        self._pending += 1
        return True

    def release(self) -> None:
        """Give back a reserved slot; call after ``create()`` or when the login failed."""
        self._pending = max(0, self._pending - 1)

    def create(self, username: str, feueron: FeueronSession, reserved: bool = False) -> AppSession:
        if not reserved and not self.has_capacity():
            raise SessionLimitReached()
        now = self._clock()
        sid = secrets.token_urlsafe(32)
        session = AppSession(id=sid, username=username, feueron=feueron, created=now, last_seen=now)
        self._sessions[sid] = session
        return session

    async def get(self, sid: str | None) -> AppSession | None:
        """Return the live session for ``sid`` and mark it as used."""
        if not sid:
            return None
        session = self._sessions.get(sid)
        if session is None or session.ending:
            return None
        now = self._clock()
        if self._expired(session, now):
            await self.destroy(sid)
            return None
        session.last_seen = now
        return session

    async def limit_user(self, session: AppSession) -> int:
        """End the oldest sessions of ``session``'s account beyond the per-user cap.

        One account must not be able to hold every slot. Sessions entering a report go last,
        and only once the report is done: stopped half way, it would stay in feueron
        unfinished, and nobody would see its number. Returns how many ended."""
        key = username_key(session.username)
        mine = sorted((s for s in self._sessions.values() if s.id != session.id
                       and not s.ending and username_key(s.username) == key),
                      key=lambda s: (s.busy, s.created))
        excess = mine[:max(0, len(mine) + 1 - self._settings.max_sessions_per_user)]
        for old in excess:
            if old.busy:
                self._end_after_job(old)
            else:
                await self.destroy(old.id)
        return len(excess)

    async def end_replaced(self, sid: str | None) -> bool:
        """End the session of the browser that has just logged in again: its cookie goes, so
        nobody could use or end it any more. One entering a report ends once that is done."""
        old = self._sessions.get(sid) if sid else None
        if old is None or old.ending:
            return False
        if old.busy:
            self._end_after_job(old)
        else:
            await self.destroy(old.id)
        return True

    def _end_after_job(self, session: AppSession) -> None:
        session.ending = True  # unusable from now on; it keeps its slot until closed
        job_task = session.report_job.task if session.report_job else None

        async def close_when_done() -> None:
            if job_task is not None:
                await asyncio.wait({job_task})
            log.info("session ended after its report was entered")
            await self.destroy(session.id)

        closer = asyncio.create_task(close_when_done())
        self._closers.add(closer)
        closer.add_done_callback(self._closers.discard)

    async def destroy(self, sid: str) -> None:
        session = self._sessions.pop(sid, None)
        if session is None:
            return
        task = session.report_job.task if session.report_job else None
        if task is not None and not task.done():
            # A report still being entered would hold the feueron page (and close() with it)
            # for minutes. Stop it: the session's user can no longer see its outcome anyway.
            # What was saved so far stays in feueron, like after any failed step.
            task.cancel()
            await asyncio.wait({task}, timeout=JOB_STOP_SECONDS)
            log.warning("report entry stopped because its session ended")
        try:
            await session.feueron.close()
        except Exception:  # noqa: BLE001 - closing must never break logout
            log.exception("closing feueron session failed")

    async def purge_expired(self) -> int:
        now = self._clock()
        stale = [sid for sid, s in self._sessions.items() if self._expired(s, now)]
        for sid in stale:
            await self.destroy(sid)
        return len(stale)

    async def close_all(self) -> None:
        """At shutdown: end every session at once (each logout may take seconds; one after
        the other would outlast the container's stop timeout). At most `max_sessions`."""
        for closer in list(self._closers):
            closer.cancel()
        await asyncio.gather(*(self.destroy(sid) for sid in list(self._sessions)))

    async def run_janitor(self, interval: float = 60.0) -> None:
        while True:
            await asyncio.sleep(interval)
            removed = await self.purge_expired()
            if removed:
                log.info("purged %d expired sessions", removed)
