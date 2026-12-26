"""FastAPI application: routes, session handling and error mapping."""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import functools
import hashlib
import logging
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from fastapi import FastAPI, Form, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import Scope

from . import __version__, localtime
from .components import SOURCE_URL, components
from .config import Settings
from .feueron import (
    AccessDenied,
    FeatureNotReady,
    FeueronBusy,
    FeueronError,
    FeueronGateway,
    FeueronUnavailable,
    LoginFailed,
    LoginIncomplete,
    NotFound,
    PlaywrightFeueronGateway,
    ReportNotSaved,
    SessionExpired,
)
from .feueron.berichte import MAX_ROWS as REPORT_ROWS_MAX
from .feueron.berichte import REPORT_NUMBER, STATUS, default_filter, parse_beginn
from .feueron.berichte import filter_from as report_filter_from
from .feueron.dienstbericht import (
    EINWEISUNG_ROLE,
    EXTRA_ABTEILUNGEN_MAX,
    MODULE_MINUTES,
    MODULES_MAX,
    TEXT_MAX,
    Choice,
    Member,
    ReportDraft,
    ReportOptions,
    has_modules,
    has_person_tauglichkeiten,
    is_youth,
    roles_for,
    sorted_topics,
    staff_gruppe,
    validate_draft,
)
from .feueron.persons import FILTER_VALUE_MAX, FilterOptions, PersonFilter
from .feueron.sections import format_minutes
from .feueron.tauglichkeiten import (
    EINWEISUNGEN,
    SORT_NAME,
    VIEW_BY_KEY,
    VIEWS,
    View,
    ambiguous_count,
    einweisung_vehicle,
    einweisungen_view,
    is_vehicle_key,
    rows_for,
    sort_rows,
    with_fuehrungszeugnis_years,
)
from .security import (
    LOGIN_CSRF_COOKIE,
    Attempt,
    BodyLimitMiddleware,
    InFlight,
    LoginThrottle,
    SecurityHeadersMiddleware,
    UntrustedProxyWarning,
    client_key,
    draft_owner,
    install_access_log_filter,
    login_target,
    new_token,
    pair_key,
    tokens_match,
    username_key,
)
from .sessions import AppSession, ReportJob, SessionStore

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent
USERNAME_MAX = 35  # feueron's own maxlength on the login field
PASSWORD_MAX = 256
QUERY_MIN, QUERY_MAX = 2, 60
SHORT_FIELD_MAX = 100
LOADED_MAX = 160  # "<fwk>|<Abteilung>" of a loaded Feuerwehr group
LOADED_COUNT_MAX = 100
# A report form sends two fields per person on it (role, time), ticked or not: with several
# Feuerwehren hundreds may be loaded. The body stays limited by BodyLimitMiddleware.
FORM_FIELDS_MAX = 10_000
SENT_UNKNOWN = ("Dieser Bericht wurde schon gesendet, aber das Ergebnis ist nicht bekannt. Bitte in "
                "feueron nachsehen, ob er angelegt wurde, bevor du ihn noch einmal sendest.")
STALE_FORM = ("Dieses Formular war zu alt und wurde nicht gesendet. Bitte prüfe die Angaben "
              "und sende es noch einmal.")
UNSEEN_OUTCOME = ("Dieser Bericht wurde noch nicht gesendet: Sieh dir zuerst an, was aus deinem letzten "
                  "Bericht geworden ist. Deine Eingaben bleiben auf diesem Gerät.")
UNREACHABLE = "feueron ist gerade nicht erreichbar."
#: Pages that need the session's page in feueron while the job of a report has it.
BUSY = "Dein Dienstbericht wird gerade eingetragen. Bis er fertig ist, lässt sich das hier nicht laden."
#: Set by report.js while a draft is kept on the device (only "1"; no personal data).
DRAFT_COOKIE = "fm_entwurf"
# Plain (non-htmx) forms and the page they are sent from, to lead back there after a login.
# The browser sends no Referer (Referrer-Policy: no-referrer).
FORM_PAGES = {"/dienstbericht": "/dienstbericht/neu", "/dienstbericht/entwurf": "/dienstbericht/neu"}
#: The query parameters of a search on the Berichte page.
REPORT_FILTER_PARAMS = ("abteilung", "von", "bis", "status", "feuerwehr", "suchen")
#: Parts of a page that are opened as a page without JavaScript: a login leads back to the page.
TABLE_PAGES = {"/tauglichkeiten/tabelle": "/tauglichkeiten"}


@functools.cache
def static_url(path: str) -> str:
    """URL of a static file with its content hash, so browsers never run an outdated copy."""
    digest = hashlib.sha256((BASE_DIR / "static" / path).read_bytes()).hexdigest()[:12]
    return f"/static/{path}?v={digest}"


#: Static files under their current hash URL (static_url) never change: browsers keep them.
STATIC_IMMUTABLE = "public, max-age=31536000, immutable"


class VersionedStaticFiles(StaticFiles):
    """Static files: cached for a year when asked for with their current hash (`?v=`),
    otherwise checked with the server on every use."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            version = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("v", [""])[0]
            current = static_url(path.replace("\\", "/")).rsplit("?v=", 1)[1]
            response.headers["cache-control"] = STATIC_IMMUTABLE if version == current else "no-cache"
        return response


class NotAuthenticated(Exception):
    pass


def clean_query(raw: str | None, limit: int = QUERY_MAX) -> str:
    """Normalise a search term; drop control characters, collapse whitespace."""
    if not raw:
        return ""
    text = unicodedata.normalize("NFC", raw)
    # control characters go, but whitespace (tab, newline) stays so split() makes it a space
    text = "".join(ch for ch in text if ch.isspace() or unicodedata.category(ch)[0] != "C")
    return " ".join(text.split())[:limit]


#: The person filters' query parameters (the app's own names).
FILTER_PARAMS = ("abteilung", "dienststellung", "gruppe", "feuerwehr")  # in the page's order


def filter_from(params: Any) -> PersonFilter:
    """The filters as sent; checked against feueron's choices only when they are used."""
    raw = {k: clean_query(params.get(k), FILTER_VALUE_MAX) for k in FILTER_PARAMS}
    if not (raw["feuerwehr"].isdigit() and len(raw["feuerwehr"]) <= 12):
        raw["feuerwehr"] = ""
    return PersonFilter(**raw)


def search_qs(q: str, filters: PersonFilter) -> str:
    """The search as a query string, for links from a person back to the list."""
    pairs = [("q", q)] if q else []
    pairs += [(k, getattr(filters, k)) for k in FILTER_PARAMS if getattr(filters, k)]
    return urlencode(pairs, quote_via=quote)


@dataclass(frozen=True)
class TgChoice:
    """What the Tauglichkeiten page shows: view, Ortsfeuerwehr and order."""
    view: View
    feuerwehr: str = ""
    sort: str = SORT_NAME  # "name" or the key of one of the view's parts
    descending: bool = False

    def qs(self, **change: Any) -> str:
        """The query string of this choice (defaults left out), with `change` applied."""
        c = replace(self, **change)
        pairs = [("ansicht", c.view.key)] if c.view is not VIEWS[0] else []
        pairs += [("feuerwehr", c.feuerwehr)] if c.feuerwehr else []
        pairs += [("sort", c.sort)] if c.sort != SORT_NAME else []
        pairs += [("richtung", "ab")] if c.descending else []
        return urlencode(pairs)

    def sort_qs(self, key: str) -> str:
        """A header's link: sorts by it, ascending; the current one again turns the order round."""
        return self.qs(sort=key, descending=key == self.sort and not self.descending)


def unavailable(exc: FeueronUnavailable) -> dict[str, Any]:
    """What a page shows in place of what feueron did not give."""
    if isinstance(exc, FeueronBusy):
        return {"notice": BUSY, "busy": True, "retry": False}
    return {"notice": UNREACHABLE, "busy": False, "retry": True}


def create_app(settings: Settings | None = None, gateway: FeueronGateway | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if not settings.feueron_organisation:
        raise RuntimeError("FEUERON_ORGANISATION must be set")
    gateway = gateway or PlaywrightFeueronGateway(settings)
    store = SessionStore(settings)
    window = settings.login_window_seconds
    throttle = LoginThrottle(settings.login_max_attempts_per_client, window)  # per client
    pair_throttle = LoginThrottle(settings.login_max_attempts, window)  # per client + account
    user_throttle = LoginThrottle(settings.login_max_attempts_per_user, window)  # per account
    logins_running = InFlight(limit=settings.logins_per_client)
    install_access_log_filter()

    # "__Host-" prefix: browser enforces Secure, Path=/ and no Domain attribute.
    prefix = "__Host-" if settings.cookie_secure else ""
    session_cookie = f"{prefix}fm_session"
    login_csrf_cookie = f"{prefix}{LOGIN_CSRF_COOKIE}"

    async def sweep_throttles(interval: float = 60.0) -> None:
        while True:
            await asyncio.sleep(interval)
            throttle.purge()
            pair_throttle.purge()
            user_throttle.purge()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await gateway.start()
        janitor = asyncio.create_task(store.run_janitor())
        sweeper = asyncio.create_task(sweep_throttles())
        try:
            yield
        finally:
            janitor.cancel()
            sweeper.cancel()
            await store.close_all()
            await gateway.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(UntrustedProxyWarning)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.cookie_secure)  # outermost
    # Compressed: static files only. Pages carry the CSRF token next to text a user can
    # control; compressing them would allow BREACH style guessing of the token.
    app.mount("/static", GZipMiddleware(VersionedStaticFiles(directory=BASE_DIR / "static")),
              name="static")
    templates = Jinja2Templates(directory=BASE_DIR / "templates")
    templates.env.filters["date_de"] = lambda d: localtime.de_date(d) if isinstance(d, dt.date) else ""
    templates.env.filters["minutes"] = lambda m: format_minutes(m) or "0 min"
    tauglichkeiten = tuple(Choice(value, label) for value, label in settings.tauglichkeiten)
    templates.env.globals.update(has_modules=has_modules, is_youth=is_youth,
                                 has_person_tauglichkeiten=has_person_tauglichkeiten,
                                 einweisung_vehicle=einweisung_vehicle, EINWEISUNG_ROLE=EINWEISUNG_ROLE,
                                 MODULES_MAX=MODULES_MAX,
                                 MODULE_MINUTES=MODULE_MINUTES, static_url=static_url,
                                 TAUGLICHKEITEN=tauglichkeiten, VERSION=__version__,
                                 FUEHRUNGSZEUGNIS_YEARS=settings.fuehrungszeugnis_years)
    app.state.store = store
    app.state.throttle = throttle
    app.state.pair_throttle = pair_throttle
    app.state.user_throttle = user_throttle

    # --- helpers --------------------------------------------------------------
    def set_cookie(resp: Response, name: str, value: str, max_age: int | None = None) -> None:
        resp.set_cookie(
            name, value, max_age=max_age, path="/", httponly=True,
            secure=settings.cookie_secure, samesite="strict",
        )

    def delete_cookie(resp: Response, name: str) -> None:
        # same attributes as when set: browsers ignore a non-Secure deletion of a __Host- cookie
        resp.delete_cookie(name, path="/", httponly=True, secure=settings.cookie_secure,
                           samesite="strict")

    def render(request: Request, name: str, status: int = 200, **ctx) -> HTMLResponse:
        return templates.TemplateResponse(request, name, ctx, status_code=status)

    def page_of(request: Request) -> str | None:
        """The app page a request belongs to, to lead back there after a login."""
        if request.headers.get("HX-Request"):
            url = request.headers.get("HX-Current-URL", "")  # the page, not the htmx fragment
        elif request.method == "GET":
            path, query = request.url.path, request.url.query
            # the Tauglichkeiten table without JavaScript: its page, with the same choice
            path = TABLE_PAGES.get(path, path)
            return login_target(f"{path}?{query}" if query else path) or login_target(path)
        else:  # a form sent from a page; no Referer arrives (Referrer-Policy: no-referrer)
            return FORM_PAGES.get(request.url.path)
        parts = urlsplit(url)
        if parts.netloc and parts.netloc != request.url.netloc:
            return None
        # a form shown after sending it (/dienstbericht, /dienstbericht/entwurf): its page
        path = FORM_PAGES.get(parts.path, parts.path)
        # the choice in the page's address (Tauglichkeiten) comes along where allowed
        return login_target(f"{path}?{parts.query}" if parts.query else path) or login_target(path)

    def to_login(request: Request, reason: str | None = None, back: bool = True) -> Response:
        params = {k: v for k, v in (("grund", reason), ("weiter", back and page_of(request)))
                  if v}
        url = "/login" + (f"?{urlencode(params)}" if params else "")
        if request.headers.get("HX-Request"):
            resp: Response = Response(status_code=401, headers={"HX-Redirect": url})
        else:
            resp = RedirectResponse(url, status_code=303)
        delete_cookie(resp, session_cookie)
        return resp

    async def current_session(request: Request) -> AppSession:
        session = await store.get(request.cookies.get(session_cookie))
        if session is None:
            raise NotAuthenticated()
        return session

    def has_outcome(job: ReportJob) -> bool:
        """Finished, and more to tell than the form with an error (its draft is on the phone)."""
        return job.finished and (job.result is not None or job.expired)

    async def last_outcome(request: Request, session: AppSession, job: ReportJob) -> Response:
        """feueron's session is over: end the app session too, but show what became of the report."""
        await store.destroy(session.id)
        saved = job.result is not None
        resp = render(request, "report_done.html", session=None, result=job.result,
                      draft=job.draft if saved else None, expired=not saved, session_ended=True,
                      sent_token=job.token if saved else None)
        delete_cookie(resp, session_cookie)
        return resp

    # --- error mapping -----------------------------------------------------------
    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> Response:
        # FastAPI's default answer echoes the rejected input, which may be a password.
        return Response("Ungültige Anfrage", status_code=400, media_type="text/plain")

    @app.exception_handler(405)
    async def _wrong_method(request: Request, exc: Exception) -> Response:
        # A form's address opened as a page (reload, old tab, bookmark): go to the page the form
        # belongs to, which leads through the login when needed, instead of an error page.
        if request.method in ("GET", "HEAD"):
            return RedirectResponse(FORM_PAGES.get(request.url.path, "/"), status_code=303)
        return Response("Nicht erlaubt", status_code=405, media_type="text/plain")

    @app.exception_handler(NotAuthenticated)
    async def _not_auth(request: Request, exc: NotAuthenticated) -> Response:
        return to_login(request)

    @app.exception_handler(SessionExpired)
    async def _expired(request: Request, exc: SessionExpired) -> Response:
        # feueron session ended -> app session ends as well. But first the outcome of a report
        # its user has not seen: after the next login nothing would know about it.
        session = await store.get(request.cookies.get(session_cookie))
        if session is None:
            return to_login(request, "abgelaufen")
        job = session.report_job
        if job is not None and not job.seen:
            # The progress page shows the outcome and ends the session. A job still running ends
            # by itself in a moment (stopped here, its number would be lost); htmx needs a whole page.
            if request.headers.get("HX-Request") and (has_outcome(job) or not job.finished):
                return Response(headers={"HX-Redirect": "/dienstbericht/fortschritt"})
            if not job.finished:
                return RedirectResponse("/dienstbericht/fortschritt", status_code=303)
            if has_outcome(job):
                return await last_outcome(request, session, job)
        await store.destroy(session.id)
        return to_login(request, "abgelaufen")

    @app.exception_handler(FeueronError)
    async def _feueron_error(request: Request, exc: FeueronError) -> Response:
        # Last resort: routes handle the errors they expect; nothing from feueron ends as a
        # bare 500. Only the type is logged (a message could carry form values).
        log.warning("unhandled feueron error on %s: %s", request.url.path, type(exc).__name__)
        if isinstance(exc, AccessDenied):
            return Response("Das darfst du in feueron nicht.", status_code=403,
                            media_type="text/plain")
        return Response("feueron ist gerade nicht erreichbar. Bitte später erneut versuchen.",
                        status_code=502, media_type="text/plain")

    # --- routes -----------------------------------------------------------------
    recovering: set[asyncio.Task[None]] = set()

    async def recover() -> None:
        with contextlib.suppress(FeueronUnavailable):  # logged there; the next check tries again
            await gateway.recover()

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> Response:
        """503 while the browser is gone (nobody can log in then); starts it again meanwhile."""
        if gateway.healthy():
            return JSONResponse({"status": "ok"})
        if not recovering:
            task = asyncio.create_task(recover())
            recovering.add(task)
            task.add_done_callback(recovering.discard)
        return JSONResponse({"status": "browser not running"}, status_code=503)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest() -> FileResponse:
        return FileResponse(BASE_DIR / "static" / "manifest.webmanifest",
                            media_type="application/manifest+json")

    groups = components()

    @app.get("/komponenten")
    async def components_page(request: Request) -> Response:
        """Open to everyone (linked from the login page)."""
        session = await store.get(request.cookies.get(session_cookie))
        return render(request, "components.html", session=session, groups=groups, source_url=SOURCE_URL)

    @app.get("/")
    async def overview(request: Request) -> Response:
        """The start page after a login (and the installed app's start_url): what the app can do.

        Asks feueron whether its session lives, like /personen: the page must not say
        "Angemeldet als ..." while feueron's session is over (SessionExpired ends both)."""
        session = await current_session(request)
        with contextlib.suppress(FeueronUnavailable):  # the overview needs nothing from feueron
            await session.feueron.check_alive()
        return render(request, "overview.html", session=session, job=session.report_job)

    def login_page(request: Request, error: str | None = None, status: int = 200,
                   username: str = "") -> HTMLResponse:
        token = new_token()
        resp = render(
            request, "login.html", status,
            csrf_token=token, error=error, username=username,
            reason=request.query_params.get("grund"),
            weiter=login_target(request.query_params.get("weiter")),
            organisation=settings.feueron_organisation,
        )
        set_cookie(resp, login_csrf_cookie, token, max_age=3600)
        return resp

    @app.get("/login")
    async def login_form(request: Request) -> Response:
        if await store.get(request.cookies.get(session_cookie)):
            target = login_target(request.query_params.get("weiter")) or "/"
            return RedirectResponse(target, status_code=303)
        return login_page(request)

    @app.post("/login")
    async def login(
        request: Request,
        username: str = Form("", max_length=USERNAME_MAX * 4),
        password: str = Form("", max_length=PASSWORD_MAX * 4),
        csrf_token: str = Form(""),
    ) -> Response:
        if not tokens_match(csrf_token, request.cookies.get(login_csrf_cookie)):
            return login_page(request, "Sitzung abgelaufen, bitte erneut versuchen.", 400)
        key = client_key(request.client.host if request.client else None)
        username = username.strip()
        if not username or not password or len(username) > USERNAME_MAX \
                or len(password) > PASSWORD_MAX:
            return login_page(request, "Bitte Benutzername und Passwort eingeben.", 400, username)
        user = username_key(username)
        # All checks reserve before the first await, so concurrent requests can't slip past them.
        pair = pair_key(key, user)
        if not logins_running.acquire(key):
            return login_page(request, "Es laufen schon mehrere Anmeldungen. Bitte kurz warten.",
                              429, username)
        try:
            # Per client and account (strict), per client (loose: many members share one
            # address) and per account (rotating addresses doesn't help against it).
            reserved: list[tuple[LoginThrottle, str, Attempt]] = []
            for limit, limit_key in ((pair_throttle, pair), (throttle, key),
                                     (user_throttle, user)):
                attempt = limit.reserve(limit_key)
                if attempt is None:
                    for t, k, a in reserved:
                        t.release(k, a)
                    return login_page(request, "Zu viele Fehlversuche. Bitte später erneut "
                                               "versuchen.", 429, username)
                reserved.append((limit, limit_key, attempt))

            def give_back() -> None:  # this attempt didn't count
                for t, k, a in reserved:
                    t.release(k, a)

            if not store.reserve():
                await store.purge_expired()
                if not store.reserve():
                    give_back()
                    return login_page(request, "Zurzeit sind zu viele Nutzer angemeldet.", 503,
                                      username)
            try:
                try:
                    feueron = await gateway.login(username, password)
                except LoginFailed:
                    for _, _, a in reserved:
                        LoginThrottle.failed(a)
                    log.info("login failed from %s", key)
                    return login_page(request, "Anmeldung bei feueron fehlgeschlagen. "
                                               "Benutzername oder Passwort prüfen.", 401, username)
                except LoginIncomplete:
                    give_back()  # feueron took the password: no failed attempt
                    return login_page(request, "feueron hat die Anmeldung nicht abgeschlossen. Vielleicht ist "
                                               "dein Passwort abgelaufen: Bitte melde dich einmal direkt in "
                                               "feueron an und folge den Hinweisen dort.", 403, username)
                except FeueronUnavailable as exc:
                    give_back()
                    # no traceback: a chained Playwright error could contain form values
                    log.warning("feueron unavailable during login: %s", exc)
                    return login_page(request, "feueron ist gerade nicht erreichbar.", 502,
                                      username)
                except BaseException:
                    give_back()
                    raise
                # The account's failures so far are cleared (other logins for it that still
                # run keep counting); the client's are not: anyone could reset them with their
                # own account between guesses. This attempt itself didn't fail.
                (_, _, by_pair), (_, _, by_client), (_, _, by_user) = reserved
                pair_throttle.succeeded(pair, by_pair)
                throttle.release(key, by_client)
                user_throttle.succeeded(user, by_user)
                session = store.create(username, feueron, reserved=True)
                if await store.end_replaced(request.cookies.get(session_cookie)):
                    log.info("ended the session this browser had before")
                # the reservations hold until the evicted browser contexts are closed,
                # so this client can't start new ones while old ones are still closing
                if ended := await store.limit_user(session):
                    log.info("ended %d older session(s) of the same account", ended)
            finally:
                store.release()
        finally:
            logins_running.release(key)

        # back to the page that needed the login (it travels in the form's URL)
        target = login_target(request.query_params.get("weiter")) or "/"
        resp = RedirectResponse(target, status_code=303)
        set_cookie(resp, session_cookie, session.id)  # session cookie: no max_age
        delete_cookie(resp, login_csrf_cookie)
        return resp

    @app.post("/logout")
    async def logout(request: Request, csrf_token: str = Form("")) -> Response:
        session = await store.get(request.cookies.get(session_cookie))
        if session is not None:
            if not session.check_csrf(csrf_token):
                return Response("Ungültige Anfrage", status_code=400)
            await store.destroy(session.id)
        return to_login(request, "abgemeldet", back=False)

    async def filter_options(session: AppSession) -> FilterOptions | None:
        """feueron's choices for the filters; None when they can't be loaded (no filters then)."""
        try:
            return await session.feueron.person_filter_options()
        except (AccessDenied, FeueronUnavailable, FeatureNotReady, NotFound):
            return None

    async def run_search(session: AppSession, q: str, wanted: PersonFilter, page: bool) -> dict:
        """A name (2+ characters), filters, or both. `page`: the whole page, which shows the
        filters, so their choices are loaded even when none is set."""
        options = await filter_options(session) if page or wanted.active() else None
        filters = options.validate(wanted) if options else PersonFilter()
        name = q if len(q) >= QUERY_MIN else ""
        ctx: dict = {"q": q, "persons": [], "notice": None, "options": options, "filters": filters,
                     "searched": bool(name) or filters.active(), "search_qs": search_qs(q, filters)}
        try:
            if not ctx["searched"]:
                # no search, but the page must still end with the feueron session
                await session.feueron.check_alive()
                return ctx
            ctx["persons"] = await session.feueron.search_persons(name, filters)
        except FeatureNotReady:
            ctx["notice"] = "Die Personensuche ist noch nicht mit feueron verbunden."
        except AccessDenied:
            ctx["notice"] = "Du hast in feueron keine Berechtigung für die Personensuche."
        except FeueronUnavailable:
            ctx["notice"] = "feueron ist gerade nicht erreichbar."
        return ctx

    @app.get("/personen")
    async def persons(request: Request, q: str | None = None) -> Response:
        session = await current_session(request)
        ctx = await run_search(session, clean_query(q), filter_from(request.query_params), page=True)
        return render(request, "persons.html", session=session, **ctx)

    @app.get("/personen/suche")
    async def persons_search(request: Request, q: str | None = None) -> Response:
        session = await current_session(request)
        ctx = await run_search(session, clean_query(q), filter_from(request.query_params), page=False)
        # the page has the filter section when its selects came along (also when all are empty):
        # the answer then updates the section's count and reset too
        filter_ui = any(k in request.query_params for k in FILTER_PARAMS)
        resp = render(request, "partials/person_results.html", session=session, filter_ui=filter_ui, **ctx)
        # the address follows the search, so the back button and a reload bring it back as shown
        # (the search is in the history anyway after "Zurück zur Suche"; never in the access log)
        resp.headers["HX-Replace-Url"] = "/personen" + (f"?{ctx['search_qs']}" if ctx["search_qs"] else "")
        return resp

    async def load_person(session: AppSession, person_id: str) -> tuple[dict, int]:
        ctx: dict = {"person": None, "notice": None, "person_id": person_id}
        if not person_id.isdigit() or len(person_id) > 12:
            ctx["notice"] = "Diese Person gibt es nicht."
            return ctx, 404
        try:
            ctx["person"] = await session.feueron.get_person(person_id)
        except NotFound:
            ctx["notice"] = "Diese Person gibt es nicht."
            return ctx, 404
        except AccessDenied:
            ctx["notice"] = "Du darfst diese Person in feueron nicht sehen."
            return ctx, 403
        except FeueronUnavailable:
            ctx["notice"] = "feueron ist gerade nicht erreichbar."
            return ctx, 502
        return ctx, 200

    async def load_sections(session: AppSession, person_id: str) -> dict:
        """The sections, or a notice in their place (retry: when trying again can help)."""
        ctx: dict = {"sections": None, "sections_notice": None, "retry": False}
        try:
            ctx["sections"] = await session.feueron.get_person_sections(person_id)
        except NotFound:
            ctx["sections_notice"] = "Diese Person gibt es nicht."
        except AccessDenied:
            ctx["sections_notice"] = "Du darfst die weiteren Angaben dieser Person in feueron nicht sehen."
        except FeueronUnavailable:
            ctx["sections_notice"], ctx["retry"] = "feueron ist gerade nicht erreichbar.", True
        return ctx

    async def load_progress(session: AppSession, person_id: str) -> dict:
        """The Ausbildungsfortschritt, or a notice in its place (retry: when trying again can help)."""
        ctx: dict = {"progress": None, "progress_notice": None, "progress_retry": False}
        try:
            ctx["progress"] = await session.feueron.get_person_modules(person_id)
        except NotFound:
            ctx["progress_notice"] = "Diese Person gibt es nicht."
        except AccessDenied:
            ctx["progress_notice"] = "Du darfst die Ausbildungsmodule dieser Person in feueron nicht sehen."
        except FeueronUnavailable:
            ctx["progress_notice"], ctx["progress_retry"] = "feueron ist gerade nicht erreichbar.", True
        return ctx

    @app.get("/personen/{person_id}")
    async def person_detail(request: Request, person_id: str, q: str | None = None) -> Response:
        """The master data at once; the sections follow (htmx), see person_sections."""
        session = await current_session(request)
        ctx, status = await load_person(session, person_id)
        back = search_qs(clean_query(q), filter_from(request.query_params))
        return render(request, "person.html", status, session=session, search_qs=back,
                      today=localtime.today(), lazy=True, **ctx)

    @app.get("/personen/{person_id}/abschnitte")
    async def person_sections(request: Request, person_id: str, q: str | None = None) -> Response:
        """The person page's sections (12 requests): an htmx partial, loaded by the page.

        Without JavaScript (opened by the page's <noscript> link): the whole page with them."""
        session = await current_session(request)
        if not person_id.isdigit() or len(person_id) > 12:
            return Response("Diese Person gibt es nicht.", status_code=404, media_type="text/plain")
        if not request.headers.get("HX-Request"):
            ctx, status = await load_person(session, person_id)
            if ctx["person"] is not None:
                ctx.update(await load_sections(session, person_id))
            back = search_qs(clean_query(q), filter_from(request.query_params))
            return render(request, "person.html", status, session=session, search_qs=back,
                          today=localtime.today(), lazy=False, **ctx)
        # always 200: htmx swaps only successful answers, and a notice belongs on the page
        return render(request, "partials/person_sections.html", session=session, person_id=person_id,
                      **await load_sections(session, person_id))

    @app.get("/personen/{person_id}/ausbildungsfortschritt")
    async def person_progress(request: Request, person_id: str, q: str | None = None) -> Response:
        """A trainee's Ausbildungsmodule (one slow request in feueron): only when asked for, as an
        htmx partial in place of the button. Without JavaScript: the whole page with it."""
        session = await current_session(request)
        if not person_id.isdigit() or len(person_id) > 12:
            return Response("Diese Person gibt es nicht.", status_code=404, media_type="text/plain")
        if not request.headers.get("HX-Request"):
            ctx, status = await load_person(session, person_id)
            if ctx["person"] is not None:
                ctx.update(await load_sections(session, person_id))
                ctx.update(await load_progress(session, person_id))
            back = search_qs(clean_query(q), filter_from(request.query_params))
            return render(request, "person.html", status, session=session, search_qs=back,
                          today=localtime.today(), lazy=False, **ctx)
        return render(request, "partials/person_progress.html", session=session, person_id=person_id,
                      **await load_progress(session, person_id))

    # --- Tauglichkeiten -----------------------------------------------------------
    VIEW_CHOICES = tuple((v.key, v.title) for v in VIEWS)

    def tauglichkeit_choice(params: Any, options: FilterOptions | None) -> TgChoice:
        """The choice as sent; only values the page offers."""
        view = VIEW_BY_KEY.get(clean_query(params.get("ansicht"), 20)) or VIEWS[0]
        wanted = clean_query(params.get("feuerwehr"), 12)
        known = {i for i, _ in options.feuerwehren} if options else set()
        sort = clean_query(params.get("sort"), 20)
        if view.key == EINWEISUNGEN:  # its columns are the vehicles: checked once they are loaded
            if not is_vehicle_key(sort):
                sort = SORT_NAME
        elif sort not in {part.key for part in view.parts}:
            sort = SORT_NAME  # also a part of another view: after the view changed
        return TgChoice(view, wanted if wanted in known else "", sort,
                        clean_query(params.get("richtung"), 4) == "ab")

    async def tauglichkeit_context(request: Request, session: AppSession) -> dict:
        options = await filter_options(session)
        choice = tauglichkeit_choice(request.query_params, options)
        return {"options": options, "view_choices": VIEW_CHOICES, "view": choice.view,
                "feuerwehr": choice.feuerwehr, "tg": choice, "qs": choice.qs()}

    async def einweisungen(session: AppSession, choice: TgChoice, options: FilterOptions | None,
                           ctx: dict) -> View | None:
        """The Einweisungen view with the Feuerwehr's vehicles as its columns; None (and a
        notice in `ctx`) when there are none to show."""
        if options and options.feuerwehren and not choice.feuerwehr:
            ctx["notice"] = "Wähle eine Ortsfeuerwehr: Fahrzeuge führt feueron je Feuerwehr."
            return None
        try:
            vehicles = await session.feueron.feuerwehr_vehicles(choice.feuerwehr)
        except NotFound:
            ctx["notice"] = "Für diese Feuerwehr gibt es in feueron keine Fahrzeugliste."
            return None
        except AccessDenied:
            ctx["notice"] = "Du darfst die Fahrzeuge in feueron nicht abrufen."
            return None
        except FeueronUnavailable as exc:
            ctx.update(unavailable(exc))
            return None
        view = einweisungen_view((v.value, v.label) for v in vehicles)
        if len(view.parts) < 2:  # only the general column
            ctx["notice"] = "feueron liefert für diese Feuerwehr keine Fahrzeuge."
            return None
        return view

    async def load_tauglichkeiten(session: AppSession, choice: TgChoice,
                                  options: FilterOptions | None) -> dict:
        view = choice.view
        ctx: dict = {"rows": None, "notice": None, "retry": False, "ambiguous": 0}
        if view.key == EINWEISUNGEN:
            found = await einweisungen(session, choice, options, ctx)
            if found is None:
                if not ctx["retry"]:  # maybe nothing asked feueron: the page must end with its session
                    with contextlib.suppress(FeueronUnavailable):
                        await session.feueron.check_alive()
                return ctx
            view = ctx["view"] = found  # the columns the table shows
        try:
            data = await session.feueron.tauglichkeiten(choice.feuerwehr)
        except NotFound:
            ctx["notice"] = "In feueron gibt es keine Einsatzabteilung, die du sehen darfst."
        except AccessDenied:
            ctx["notice"] = "Du darfst die Auswertung „Tauglichkeiten Übersicht“ in feueron nicht abrufen."
        except FeueronUnavailable as exc:
            ctx.update(unavailable(exc))
        else:
            view = with_fuehrungszeugnis_years(view, settings.fuehrungszeugnis_years)
            ctx["rows"] = sort_rows(rows_for(data, view, localtime.today()), view, choice.sort,
                                    choice.descending)
            ctx["ambiguous"] = ambiguous_count(ctx["rows"])
            ctx["gruppe_known"] = not view.gruppe or view.gruppe in data.gruppen
        return ctx

    @app.get("/tauglichkeiten")
    async def tauglichkeiten_page(request: Request) -> Response:
        """The page; the table follows (htmx), as feueron builds a report for it."""
        session = await current_session(request)
        ctx = await tauglichkeit_context(request, session)
        with contextlib.suppress(FeueronUnavailable):  # the table says so when it can't load
            await session.feueron.check_alive()
        return render(request, "tauglichkeiten.html", session=session, lazy=True, **ctx)

    @app.get("/tauglichkeiten/tabelle")
    async def tauglichkeiten_table(request: Request) -> Response:
        """The table: an htmx partial; without JavaScript the whole page with it."""
        session = await current_session(request)
        ctx = await tauglichkeit_context(request, session)
        ctx.update(await load_tauglichkeiten(session, ctx["tg"], ctx["options"]))
        if not request.headers.get("HX-Request"):
            return render(request, "tauglichkeiten.html", session=session, lazy=False, **ctx)
        resp = render(request, "partials/tauglichkeiten_table.html", session=session, oob=True, **ctx)
        # the address follows the choice, so the back button and a reload bring it back
        resp.headers["HX-Replace-Url"] = "/tauglichkeiten" + (f"?{ctx['qs']}" if ctx["qs"] else "")
        return resp

    # --- Berichte: list and read Dienstberichte -------------------------------------
    async def report_list_context(session: AppSession, params: Any) -> dict:
        """The search form (feueron's choices) and the filter as sent ("suchen"), else the
        default; nothing is searched here."""
        ctx: dict[str, Any] = {"search": None, "filter": default_filter(localtime.today()),
                               "errors": {}, "feuerwehren": (), "notice": None, "retry": False, "busy": False,
                               "result": None, "statuses": [(k, v[1]) for k, v in STATUS.items()]}
        try:
            search = await session.feueron.report_search_options()
        except AccessDenied:
            ctx["notice"] = "Du darfst in feueron keine Dienstberichte suchen."
            return ctx
        except (FeueronUnavailable, NotFound) as exc:
            ctx.update(unavailable(exc if isinstance(exc, FeueronUnavailable) else FeueronUnavailable()))
            return ctx
        options = await filter_options(session)
        # the person filter's Feuerwehren, by the code feueron's Dienstbuch uses
        feuerwehren = tuple((code, label) for oid, label in (options.feuerwehren if options else ())
                            if (code := options.fwk_of(oid) if options else ""))
        ctx.update(search=search, feuerwehren=feuerwehren)
        if params.get("suchen"):
            ctx["filter"], ctx["errors"] = report_filter_from(params, search, tuple(c for c, _ in feuerwehren),
                                                       localtime.today())
        return ctx

    @app.get("/dienstberichte")
    async def report_list(request: Request) -> Response:
        """The Berichte page: filters, and the reports they find once the user searches."""
        session = await current_session(request)
        params = request.query_params
        ctx = await report_list_context(session, params)
        if ctx["search"] is not None and params.get("suchen") and not ctx["errors"]:
            try:
                ctx["result"] = await session.feueron.search_reports(ctx["filter"])
            except AccessDenied:
                ctx["notice"] = "Du darfst in feueron keine Dienstberichte suchen."
            except (FeueronUnavailable, NotFound) as exc:
                ctx.update(unavailable(exc if isinstance(exc, FeueronUnavailable) else FeueronUnavailable()))
        if ctx["result"] is None and not ctx["retry"]:
            # the choices are cached: maybe nothing asked feueron, and the page must end with its session
            with contextlib.suppress(FeueronUnavailable):
                await session.feueron.check_alive()
        # "Erneut versuchen" asks for the same again
        ctx["retry_qs"] = urlencode([(k, params[k][:SHORT_FIELD_MAX]) for k in REPORT_FILTER_PARAMS
                                     if params.get(k)]) if params.get("suchen") else ""
        status = 422 if ctx["errors"] else 200
        return render(request, "berichte.html", status, session=session, max_rows=REPORT_ROWS_MAX,
                      today=localtime.today(), **ctx)

    @app.get("/dienstberichte/{report_id}")
    async def report_view(request: Request, report_id: str) -> Response:
        """One report, read from feueron's pages. Opened from the list: `nr` and `am` are its
        number and Beginn there, which the opened report must show."""
        session = await current_session(request)
        number, am = request.query_params.get("nr", ""), request.query_params.get("am", "")
        beginn = parse_beginn(am)
        if (not report_id.isdigit() or len(report_id) > 12 or not REPORT_NUMBER.fullmatch(number)
                or (am and beginn is None)):
            return render(request, "bericht.html", 404, session=session, report=None, back="",
                          notice="Diesen Bericht gibt es nicht. Bitte aus der Liste öffnen.")
        ctx = await report_list_context(session, request.query_params)
        back = ctx["filter"].qs() if request.query_params.get("suchen") and not ctx["errors"] else ""
        if ctx["search"] is None:
            return render(request, "bericht.html", 503 if ctx["retry"] or ctx["busy"] else 403, session=session,
                          report=None, back=back, notice=ctx["notice"], retry=ctx["retry"], busy=ctx["busy"])
        try:
            report = await session.feueron.read_report(report_id, number, ctx["filter"], beginn)
        except NotFound:
            return render(request, "bericht.html", 404, session=session, report=None, back=back,
                          notice="feueron zeigt diesen Bericht nicht (mehr). Bitte neu suchen.")
        except AccessDenied:
            return render(request, "bericht.html", 403, session=session, report=None, back=back,
                          notice="Du darfst diesen Bericht in feueron nicht sehen.")
        except FeueronUnavailable as exc:
            return render(request, "bericht.html", 503, session=session, report=None, back=back,
                          **unavailable(exc))
        return render(request, "bericht.html", session=session, report=report, number=number,
                      back=back)

    # --- Dienstbericht ----------------------------------------------------------
    def loaded_people(options: ReportOptions, values: Iterable[str], abteilungen: Iterable[str]
                      ) -> list[tuple[str, str]]:
        """(fwk, Abteilung) of the Feuerwehr groups of people already loaded on the form
        ("geladen" = "<fwk>|<Abteilung>"), only the chooser's Feuerwehren and the form's Abteilungen."""
        allowed = set(abteilungen)
        out: list[tuple[str, str]] = []
        for v in values:
            fwk, _, abt = v.partition("|")
            if options.feuerwehr(fwk) and abt in allowed and (fwk, abt) not in out:
                out.append((fwk, abt))
        return out

    async def report_context(session: AppSession, abteilung: str = "",
                             extra: list[str] | tuple[str, ...] = (),
                             loaded: Iterable[str] = (), vehicles_loaded: Iterable[str] = ()) -> dict:
        """Choices of the report form. `extra`: other Abteilungen whose people were added.

        With several Feuerwehren (a Samtgemeinde login) vehicles and people come per Feuerwehr,
        loaded when the user opens one: `loaded` ("<fwk>|<Abteilung>") and `vehicles_loaded` (fwk)
        are those the form has, so they are on it again and count when the report is checked."""
        # The choices are cached; make sure feueron's session still lives before showing them.
        await session.feueron.check_alive()
        options: ReportOptions = await session.feueron.report_options()
        if abteilung not in {c.value for c in options.report_abteilungen}:
            abteilung = options.default_abteilung
        if not abteilung:
            raise AccessDenied()  # none of the report Abteilungen is offered to this user
        topics, members = await session.feueron.report_abteilung(abteilung)
        known = {c.value for c in options.abteilungen}
        seen = {m.id for m in members}
        groups: list[tuple[str, tuple[Member, ...]]] = []
        staff: tuple[str, tuple[Member, ...]] | None = None
        # JF/KF: their Warte and Betreuer, always offered (with several Feuerwehren: in each one's group)
        if (gruppe := staff_gruppe(abteilung)) and not options.per_feuerwehr:
            people = await session.feueron.report_gruppe(gruppe)
            staff = (gruppe, tuple(m for m in people if m.id not in seen))
            seen.update(m.id for m in people)
        names = [n for n in dict.fromkeys(extra) if n != abteilung and n in known][:EXTRA_ABTEILUNGEN_MAX]
        fire_people: dict[str, list[tuple[Choice, tuple[Member, ...] | None]]] = {}
        fire_vehicles: list[tuple[Choice, tuple[Choice, ...] | None]] = []
        if options.per_feuerwehr:
            wanted = loaded_people(options, loaded, [abteilung, *names])
            gruppe = staff_gruppe(abteilung)
            for abt in (abteilung, *names):
                panels: list[tuple[Choice, tuple[Member, ...] | None]] = []
                for fw in options.feuerwehren:
                    if (fw.value, abt) not in wanted:
                        panels.append((fw, None))
                        continue
                    people = await session.feueron.report_members(abt, fw.value)
                    if abt == abteilung and gruppe:  # JF/KF: their Warte and Betreuer of that Feuerwehr
                        people += await session.feueron.report_gruppe(gruppe, fw.value)
                    people = tuple({m.id: m for m in people if m.id not in seen}.values())
                    seen.update(m.id for m in people)
                    panels.append((fw, people))
                fire_people[abt] = panels
            members = tuple(m for _, p in fire_people[abteilung] if p for m in p)
            groups = [(n, tuple(m for _, p in fire_people[n] if p for m in p)) for n in names]
            chosen_fw = [f for f in dict.fromkeys(vehicles_loaded) if options.feuerwehr(f)]
            for fw in options.feuerwehren:
                fire_vehicles.append((fw, await session.feueron.report_vehicles(fw.value)
                                      if fw.value in chosen_fw else None))
            # the vehicles on the form are those of the Feuerwehren loaded
            options = replace(options, vehicles=tuple(
                v for _, vs in fire_vehicles if vs for v in vs))
        else:
            for name in names:
                _, others = await session.feueron.report_abteilung(name)
                groups.append((name, tuple(m for m in others if m.id not in seen)))
                seen.update(m.id for m in others)
        return {"options": options, "abteilung": abteilung, "topics": sorted_topics(topics),
                "members": members, "staff_group": staff, "extra_groups": groups,
                "roles": roles_for(abteilung), "fire_people": fire_people, "fire_vehicles": fire_vehicles,
                "form_vehicles": options.vehicles,  # the vehicles on the form (Einweisungsfahrt)
                "all_members": members + (staff[1] if staff else ())
                + tuple(m for _, g in groups for m in g)}

    def report_page(request: Request, session: AppSession, status: int = 200, **ctx) -> HTMLResponse:
        base: dict[str, Any] = {"session": session, "options": None, "topics": (), "members": (), "errors": {},
                "extra_groups": [], "staff_group": None, "roles": (), "abteilung": "",
                "fire_people": {}, "fire_vehicles": [],
                "values": {}, "chosen": {"fahrzeug": set(), "person": set()}, "notice": None,
                "error": None, "restored": False, "fresh": False, "draft_of": "",
                "draft_owner": draft_owner(settings.feueron_organisation, session.username)}
        ctx.pop("all_members", None)
        if not ctx.get("report_token"):
            ctx["report_token"] = session.new_report_token()
        return render(request, "report_form.html", status, **{**base, **ctx})

    def report_notice(exc: Exception) -> tuple[str, int]:
        if isinstance(exc, AccessDenied):
            return "Du darfst in feueron keine Dienstberichte anlegen.", 403
        if isinstance(exc, FeueronBusy):
            return BUSY, 503
        return UNREACHABLE, 502

    @app.get("/dienstbericht/neu")
    async def report_form(request: Request) -> Response:
        session = await current_session(request)
        job = session.report_job
        # one report at a time; and an outcome nobody saw comes first: parts may be missing in feueron
        if job and not (job.finished and job.seen):
            return RedirectResponse("/dienstbericht/fortschritt", status_code=303)
        # fresh: report.js may fill in a draft this user left on the device. Unless it is the
        # draft of the report entered last (its result page may never have been opened).
        sent = job.token if job and job.result is not None else None
        if request.cookies.get(DRAFT_COOKIE) == "1" and "ohne_entwurf" not in request.query_params:
            # a draft is on the device: report.js sends it, and the form is built once, with it
            return render(request, "report_restoring.html", session=session, sent_token=sent,
                          draft_owner=draft_owner(settings.feueron_organisation, session.username))
        try:
            ctx = await report_context(session)
        except (AccessDenied, FeueronUnavailable) as exc:
            notice, status = report_notice(exc)
            return report_page(request, session, status, notice=notice)
        options = ctx["options"]
        values = {"datum": localtime.today().isoformat(), "verfasser": options.verfasser,
                  "abteilung": ctx["abteilung"]}
        return report_page(request, session, values=values, fresh=True, sent_token=sent, **ctx)

    @app.get("/dienstbericht/abteilung")
    async def report_abteilung(request: Request, abteilung: str = "") -> Response:
        """htmx: Dienstart/Thema and people after the Abteilung was changed."""
        session = await current_session(request)
        try:
            ctx = await report_context(session, abteilung[:SHORT_FIELD_MAX])
        except (AccessDenied, FeueronUnavailable) as exc:
            notice, status = report_notice(exc)
            return Response(notice, status_code=status, media_type="text/plain")
        ctx.pop("all_members")
        return render(request, "partials/report_abteilung.html", session=session, errors={},
                      values={}, chosen={"person": set()}, oob=True, **ctx)

    @app.get("/dienstbericht/weitere")
    async def report_more_people(request: Request, abteilung: str = "",
                                 weitere: str = "") -> Response:
        """htmx: the people of another Abteilung, to add them to the report.

        The Abteilungen loaded before come along (`weitere_abteilung`), so people
        already on the form are not offered a second time.
        """
        session = await current_session(request)
        loaded = [v[:SHORT_FIELD_MAX] for v in request.query_params.getlist("weitere_abteilung")
                  ][:EXTRA_ABTEILUNGEN_MAX]
        name = weitere[:SHORT_FIELD_MAX]
        if not name or name in loaded:
            return Response("", media_type="text/html")
        try:
            ctx = await report_context(session, abteilung[:SHORT_FIELD_MAX], [*loaded, name])
        except (AccessDenied, FeueronUnavailable) as exc:
            notice, status = report_notice(exc)
            return Response(notice, status_code=status, media_type="text/plain")
        group = next((g for g in ctx["extra_groups"] if g[0] == name), None)
        if group is None:
            return Response("", media_type="text/html")
        return render(request, "partials/report_more_people.html", session=session, errors={},
                      values={}, chosen={"person": set()}, group=group, roles=ctx["roles"],
                      options=ctx["options"], fire_people=ctx["fire_people"])

    @app.get("/dienstbericht/feuerwehr/personen")
    async def report_fire_people(request: Request, fwk: str = "", fuer: str = "",
                                 abteilung: str = "") -> Response:
        """htmx: the people of one Abteilung (`fuer`) in one Feuerwehr, when its group is opened.

        The groups loaded before come along (`geladen`), so nobody is offered twice."""
        session = await current_session(request)
        params = request.query_params
        weitere = [v[:SHORT_FIELD_MAX] for v in params.getlist("weitere_abteilung")][:EXTRA_ABTEILUNGEN_MAX]
        before = [v[:LOADED_MAX] for v in params.getlist("geladen")][:LOADED_COUNT_MAX]
        key = f"{fwk[:40]}|{fuer[:SHORT_FIELD_MAX]}"
        ctx: dict[str, Any] = {"fwk": fwk, "fuer": fuer, "people": None, "fire_notice": None}
        try:
            prior = await report_context(session, abteilung[:SHORT_FIELD_MAX], weitere,
                                         [b for b in before if b != key])
            options = prior["options"]
            form_abteilungen = [prior["abteilung"], *(n for n, _ in prior["extra_groups"])]
            if not loaded_people(options, [key], form_abteilungen):
                return Response("", media_type="text/html")  # not a group the form offers
            seen = {m.id for m in prior["all_members"]}
            now = await report_context(session, prior["abteilung"], weitere, [*before, key])
            people = dict(now["fire_people"][fuer])[options.feuerwehr(fwk)]
            ctx.update(people=tuple(m for m in people or () if m.id not in seen), roles=now["roles"])
        except (AccessDenied, FeueronUnavailable, NotFound) as exc:
            ctx["fire_notice"] = report_notice(exc if not isinstance(exc, NotFound) else FeueronUnavailable())[0]
        return render(request, "partials/report_fire_people.html", session=session, errors={},
                      values={}, chosen={"person": set()}, **ctx)

    @app.get("/dienstbericht/feuerwehr/fahrzeuge")
    async def report_fire_vehicles(request: Request, fwk: str = "") -> Response:
        """htmx: the vehicles of one Feuerwehr, when its group is opened."""
        session = await current_session(request)
        ctx: dict[str, Any] = {"fwk": fwk, "vehicles": None, "fire_notice": None}
        try:
            await session.feueron.check_alive()
            options = await session.feueron.report_options()
            if not options.per_feuerwehr or options.feuerwehr(fwk) is None:
                return Response("", media_type="text/html")
            ctx["vehicles"] = await session.feueron.report_vehicles(fwk)
        except (AccessDenied, FeueronUnavailable, NotFound) as exc:
            ctx["fire_notice"] = report_notice(exc if not isinstance(exc, NotFound) else FeueronUnavailable())[0]
        return render(request, "partials/report_fire_vehicles.html", session=session, errors={},
                      values={}, chosen={"fahrzeug": set()}, **ctx)

    class ReportForm:
        """A sent report form, every value cut to its limit."""

        def __init__(self, form) -> None:
            self._form = form
            self.values = {k: self.get(k) for k in form.keys()
                           if k not in ("csrf_token", "report_token")}
            self.chosen = {"fahrzeug": set(self.getlist("fahrzeug")),
                           "person": set(self.getlist("person"))}
            self.extra = [v[:SHORT_FIELD_MAX] for v in form.getlist("weitere_abteilung")
                          if isinstance(v, str)][:EXTRA_ABTEILUNGEN_MAX]
            # the Feuerwehr groups loaded on the form (several Feuerwehren only)
            self.loaded = [v[:LOADED_MAX] for v in form.getlist("geladen")
                           if isinstance(v, str)][:LOADED_COUNT_MAX]
            self.vehicles_loaded = [v[:40] for v in form.getlist("fahrzeuge_geladen")
                                    if isinstance(v, str)][:LOADED_COUNT_MAX]

        def get(self, name: str) -> str:
            value = self._form.get(name)
            return value[: TEXT_MAX * 2] if isinstance(value, str) else ""

        def getlist(self, name: str) -> list[str]:
            return [v[:20] for v in self._form.getlist(name) if isinstance(v, str)][:500]

    @app.post("/dienstbericht/entwurf")
    async def report_restore(request: Request) -> Response:
        """The form again with a draft kept on the device (report.js sends it after a login).

        Nothing is checked or sent to feueron here: the values only go back into the form."""
        session = await current_session(request)
        sent = ReportForm(await request.form(max_fields=FORM_FIELDS_MAX))
        if not session.check_csrf(sent.get("csrf_token")):
            return Response("Ungültige Anfrage", status_code=400)
        try:
            ctx = await report_context(session, sent.get("abteilung"), sent.extra, sent.loaded,
                                       sent.vehicles_loaded)
        except (AccessDenied, FeueronUnavailable) as exc:
            notice, status = report_notice(exc)
            return report_page(request, session, status, notice=notice)
        # a draft whose report was sent, but whose outcome the phone never got
        # (feueron's session ended meanwhile, or the server restarted)
        # The form keeps the mark (entwurf_gesendet) until the draft is sent and its outcome known.
        unknown = sent.get("entwurf_gesendet") == "1"
        error = SENT_UNKNOWN if unknown else None
        values = {k: v for k, v in sent.values.items() if k != "entwurf_gesendet"}
        if unknown:
            values["entwurf_gesendet"] = "1"
        return report_page(request, session, values=values, chosen=sent.chosen,
                           restored=True, error=error, **ctx)

    def already_sent(request: Request, session: AppSession, token: str) -> Response:
        """The form was sent before (double tap, reload after a lost answer, back button)."""
        if session.report_job and session.report_job.token == token:
            # the report entered last: its progress or outcome says what became of it
            return RedirectResponse("/dienstbericht/fortschritt", status_code=303)
        # sent_token: the phone removes this form's draft (the report went to feueron)
        return render(request, "report_done.html", 409, session=session, result=None,
                      draft=None, sent_token=token)

    @app.post("/dienstbericht")
    async def report_submit(request: Request) -> Response:
        session = await current_session(request)
        sent = ReportForm(await request.form(max_fields=FORM_FIELDS_MAX))
        get, getlist = sent.get, sent.getlist

        if not session.check_csrf(get("csrf_token")):
            return Response("Ungültige Anfrage", status_code=400)
        token = get("report_token")
        if not session.has_report_token(token) and session.report_token_was_used(token):
            return already_sent(request, session, token)  # double tap, reload, back button
        if session.report_job and not session.report_job.finished:
            # one report at a time; this form keeps its token for later
            return RedirectResponse("/dienstbericht/fortschritt", status_code=303)
        values, chosen, extra = sent.values, sent.chosen, sent.extra
        try:
            ctx = await report_context(session, get("abteilung"), extra, sent.loaded, sent.vehicles_loaded)
        except (AccessDenied, FeueronUnavailable) as exc:
            notice, status = report_notice(exc)
            return report_page(request, session, status, notice=notice)
        draft, errors = validate_draft(get, getlist, ctx["options"], ctx["topics"],
                                       ctx["all_members"], tauglichkeiten=tauglichkeiten)
        if not session.has_report_token(token):
            # never sent, but too old (more forms were opened since) or from another session:
            # the form again with a new token; the draft on the phone stays
            if session.report_token_was_used(token):
                return already_sent(request, session, token)
            return report_page(request, session, 409, values=values, chosen=chosen,
                               error=STALE_FORM, **ctx)
        if draft is None:
            # the token was not used: the corrected form keeps it
            return report_page(request, session, 422, values=values, chosen=chosen,
                               errors=errors, report_token=token, **ctx)
        if session.report_job and not session.report_job.finished:
            # checked again: another form may have started a job while this one was loading.
            # From here to assigning the job there is no await.
            return RedirectResponse("/dienstbericht/fortschritt", status_code=303)
        if session.report_job and not session.report_job.seen:
            # its outcome would be lost with the new job; this form keeps its token
            return report_page(request, session, 409, values=values, chosen=chosen, error=UNSEEN_OUTCOME,
                               outcome_link=True, report_token=token, **ctx)
        if not session.use_report_token(token):
            if session.report_token_was_used(token):  # sent from another tab meanwhile
                return already_sent(request, session, token)
            return report_page(request, session, 409, values=values, chosen=chosen,
                               error=STALE_FORM, **ctx)
        # Entering takes a page load per step, minutes for many people and modules:
        # longer than a reverse proxy waits for one answer. It runs in the background
        # and the phone follows it on the progress page.
        job = ReportJob(draft=draft, form={"values": values, "chosen": chosen,
                                           "abteilung": get("abteilung"), "extra": extra,
                                           "loaded": sent.loaded, "vehicles_loaded": sent.vehicles_loaded},
                        token=token)
        job.task = asyncio.create_task(enter_report(session, job, draft))
        session.report_job = job
        return RedirectResponse("/dienstbericht/fortschritt", status_code=303)

    async def enter_report(session: AppSession, job: ReportJob, draft: ReportDraft) -> None:
        try:
            job.result = result = await session.feueron.create_report(draft, job.progress)
            log.info("Dienstbericht entered (%d part(s) missing)", len(result.missing))
        except ReportNotSaved as exc:
            reason = f" feueron meldet: {exc.reason}" if exc.reason else ""
            job.error = "feueron hat den Bericht nicht gespeichert." + reason
        except FeueronUnavailable:
            job.uncertain = True
            job.error = ("feueron hat nicht wie erwartet geantwortet. Bitte in feueron nachsehen, "
                         "ob der Bericht angelegt wurde, bevor du ihn noch einmal sendest.")
        except AccessDenied as exc:
            job.notice = report_notice(exc)[0]
        except SessionExpired:
            job.expired = True
        except Exception as exc:  # noqa: BLE001 - the job must always finish
            # only the type: a traceback could carry form values (names of people)
            log.error("entering a report failed: %s", type(exc).__name__)
            job.uncertain = True
            job.error = ("Beim Eintragen ist ein Fehler aufgetreten. Bitte in feueron nachsehen, "
                         "ob der Bericht angelegt wurde, bevor du ihn noch einmal sendest.")
        finally:
            job.finished = True

    @app.get("/dienstbericht/fortschritt")
    async def report_progress(request: Request) -> Response:
        """While a report is entered: its progress (htmx polls it). Afterwards: the outcome."""
        session = await current_session(request)
        job = session.report_job
        htmx = bool(request.headers.get("HX-Request"))
        if job is None:
            if htmx:
                return Response(headers={"HX-Redirect": "/dienstbericht/neu"})
            return RedirectResponse("/dienstbericht/neu", status_code=303)
        if not job.finished:
            return render(request, "partials/report_progress.html" if htmx else "report_progress.html",
                          session=session, job=job)
        if htmx:  # done: load the whole page with the outcome
            return Response(headers={"HX-Redirect": "/dienstbericht/fortschritt"})
        if job.expired or (job.result is not None and job.result.session_ended):
            return await last_outcome(request, session, job)
        if job.result is not None:
            # When feueron's session has ended: SessionExpired shows a result not seen yet once
            # and ends the app session; one seen before leads to the login.
            try:
                await session.feueron.check_alive()
            except FeueronUnavailable:
                # the report is in feueron; only the details wait until feueron answers again
                job.seen = not job.result.missing  # what is missing still has to be shown
                return render(request, "report_done.html", 503, session=session,
                              result=job.result, draft=job.draft, unreachable=True,
                              sent_token=job.token)
            job.seen = True
            return render(request, "report_done.html", session=session, result=job.result,
                          draft=job.draft, sent_token=job.token)
        # not saved, unclear or not allowed: the form again, with what was entered
        form = job.form
        try:
            ctx = await report_context(session, form["abteilung"], form["extra"],
                                       form["loaded"], form["vehicles_loaded"])
        except (AccessDenied, FeueronUnavailable) as exc:
            notice, status = report_notice(exc)
            job.seen = isinstance(exc, AccessDenied)  # else the form comes back with the next visit
            # keep the outcome of the save visible (e.g. "check feueron before sending again")
            return report_page(request, session, status, notice=notice,
                               error=job.error or job.notice or None)
        job.seen = True
        if job.notice:
            return report_page(request, session, 403, notice=job.notice)
        values = dict(form["values"])
        if job.uncertain:  # its draft keeps the mark, so a restore warns again
            values["entwurf_gesendet"] = "1"
        return report_page(request, session, 502, values=values, chosen=form["chosen"],
                           error=job.error, draft_of=job.token, **ctx)

    return app
