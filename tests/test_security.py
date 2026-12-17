import asyncio

from feueron_mobile.app import STATIC_IMMUTABLE, clean_query, static_url
from feueron_mobile.config import Settings
from feueron_mobile.security import (
    DropQueryString,
    InFlight,
    LoginThrottle,
    client_key,
    username_key,
)
from feueron_mobile.sessions import ReportJob, SessionStore

from .conftest import csrf_from, login
from .fakes import GOOD_PASS, GOOD_USER, FakeSession


def test_security_headers_on_pages(client):
    r = client.get("/login")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"
    assert "max-age" in r.headers["strict-transport-security"]
    assert "server" not in r.headers or "uvicorn" not in r.headers["server"].lower()


def test_static_assets_are_cacheable(client):
    r = client.get("/static/css/app.css")
    assert r.status_code == 200 and r.headers.get("cache-control") == "no-cache"


def test_static_assets_with_their_hash_are_kept_and_compressed(client):
    url = static_url("js/htmx.min.js")
    r = client.get(url, headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["cache-control"] == STATIC_IMMUTABLE
    assert r.headers["content-encoding"] == "gzip"
    # an old hash: the file has changed since, so it must not be kept under that URL
    old = client.get("/static/js/htmx.min.js?v=000000000000")
    assert old.status_code == 200 and old.headers["cache-control"] == "no-cache"
    assert client.get("/static/js/missing.js?v=1").status_code == 404


def test_pages_are_never_compressed(client):
    # pages carry the CSRF token next to text the user controls (BREACH)
    r = client.get("/login", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and "content-encoding" not in r.headers


def test_api_docs_disabled(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_manifest(client):
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")


def test_missing_organisation_refuses_to_start():
    import pytest

    from feueron_mobile.app import create_app
    with pytest.raises(RuntimeError):
        create_app(Settings(feueron_organisation=""))


def test_clean_query():
    assert clean_query(None) == ""
    assert clean_query("  a \t b\n") == "a b"
    assert clean_query("Müller") == "Müller"  # NFC
    assert len(clean_query("x" * 500)) == 60


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_throttle_window_slides():
    clock = Clock()
    t = LoginThrottle(2, 60, clock)
    t.fail("ip")
    t.fail("ip")
    assert t.blocked("ip")
    clock.t += 61
    assert not t.blocked("ip")


def test_session_idle_and_max_age():
    async def run():
        clock = Clock()
        store = SessionStore(Settings(session_idle_minutes=10, session_max_hours=1), clock)
        fs = FakeSession()
        s = store.create("max", fs)
        clock.t += 9 * 60
        assert await store.get(s.id) is s  # refreshes last_seen
        clock.t += 9 * 60
        assert await store.get(s.id) is s
        clock.t += 11 * 60
        assert await store.get(s.id) is None and fs.closed

        fs2 = FakeSession()
        s2 = store.create("max", fs2)
        for _ in range(7):  # active, but beyond max age
            clock.t += 9 * 60
            await store.get(s2.id)
        assert await store.get(s2.id) is None and fs2.closed

    asyncio.run(run())


def test_session_entering_a_report_is_not_idle_but_still_ages():
    async def run():
        clock = Clock()
        store = SessionStore(Settings(session_idle_minutes=10, session_max_hours=1), clock)
        release = asyncio.Event()
        s = store.create("max", FakeSession())
        s.report_job = ReportJob(draft=None, form={})
        s.report_job.task = asyncio.create_task(release.wait())
        clock.t += 30 * 60  # nobody polls (phone locked, or the session is ending)
        assert await store.purge_expired() == 0 and not s.feueron.closed
        clock.t += 31 * 60  # beyond the maximum age: it goes, and its job with it
        assert await store.purge_expired() == 1 and s.feueron.closed
        assert s.report_job.task.cancelled()

        s2 = store.create("max", FakeSession())
        s2.report_job = ReportJob(draft=None, form={})
        s2.report_job.task = asyncio.create_task(release.wait())
        clock.t += 30 * 60
        release.set()
        await asyncio.sleep(0)
        assert await store.purge_expired() == 1  # done: idle again like any other session

    asyncio.run(run())


def test_csrf_compare():
    async def run():
        store = SessionStore(Settings())
        s = store.create("max", FakeSession())
        assert s.check_csrf(s.csrf_token)
        assert not s.check_csrf("") and not s.check_csrf(None) and not s.check_csrf("x")
    asyncio.run(run())


def test_throttle_reserve_and_release():
    t = LoginThrottle(2, 60, Clock())
    a, b = t.reserve("ip"), t.reserve("ip")
    assert a and b
    assert t.reserve("ip") is None  # third attempt refused while the first two still run
    t.release("ip", a)
    c = t.reserve("ip")
    assert c
    t.succeeded("ip", c)
    assert t.reserve("ip")  # b still runs and counts; c is gone
    assert t.blocked("ip")


def test_throttle_release_takes_back_that_attempt():
    """An attempt given back late must not remove a newer, real failure."""
    clock = Clock()
    t = LoginThrottle(2, 60, clock)
    early = t.reserve("user")
    clock.t += 30
    late = t.reserve("user")
    t.failed(late)
    t.release("user", early)  # the early one timed out: feueron unreachable
    clock.t += 31  # the early one would be out of the window by now, the failure is not
    assert len(t._failures["user"]) == 1 and t._failures["user"][0] is late
    clock.t += 30
    assert not t.blocked("user") and "user" not in t._failures


def test_success_keeps_attempts_that_still_run():
    t = LoginThrottle(3, 60, Clock())
    t.fail("user")
    running = t.reserve("user")
    mine = t.reserve("user")
    t.succeeded("user", mine)
    # the earlier failure is forgotten, the login still running counts on
    assert list(t._failures["user"]) == [running]
    t.failed(running)
    assert list(t._failures["user"]) == [running]


def test_clean_query_keeps_whitespace_between_words():
    assert clean_query("Max\tMustermann\n") == "Max Mustermann"


def test_non_ascii_csrf_tokens_are_rejected_not_crashing(client):
    client.get("/login")  # sets the (ASCII) login CSRF cookie
    r = client.post("/login", data={"username": "max", "password": "x", "csrf_token": "ä"})
    assert r.status_code == 400
    login(client)
    assert client.post("/logout", data={"csrf_token": "ä"}).status_code == 400


def test_logout_deletes_secure_session_cookie(client):
    login(client)
    page = client.get("/personen")
    r = client.post("/logout", data={"csrf_token": csrf_from(page.text)})
    deletion = [c for c in r.headers.get_list("set-cookie") if c.startswith("__Host-fm_session=")]
    assert deletion and "Secure" in deletion[0] and "Max-Age=0" in deletion[0]


def test_client_key_groups_ipv6_by_64_network():
    assert client_key("203.0.113.9") == "203.0.113.9"
    assert client_key("2001:db8:1:2::1") == client_key("2001:db8:1:2:ffff::42") == "2001:db8:1:2::/64"
    assert client_key("2001:db8:1:3::1") != client_key("2001:db8:1:2::1")
    assert client_key("::ffff:203.0.113.9") == "203.0.113.9"  # IPv4 seen through an IPv6 socket
    assert client_key(None) == "unknown"


def test_username_key_ignores_case_and_spacing():
    assert username_key(" Max.Muster ") == username_key("max.muster")
    assert username_key("max") != username_key("maxi")


def test_in_flight_counts_per_key():
    f = InFlight(limit=1)
    assert f.acquire("a") and not f.acquire("a") and f.acquire("b")
    f.release("a")
    assert f.acquire("a")
    f.release("a")
    f.release("a")  # one release too many does no harm
    assert f.acquire("a")


def test_throttle_purge_forgets_old_keys():
    clock = Clock()
    t = LoginThrottle(2, 60, clock)
    t.fail("old")
    clock.t += 61
    t.fail("new")
    t.purge()
    assert set(t._failures) == {"new"}


def test_store_ends_oldest_sessions_of_one_account():
    async def run():
        clock = Clock()
        store = SessionStore(Settings(max_sessions_per_user=2), clock)
        sessions = []
        for name in ("max", "MAX", "Max"):  # case does not make another account
            clock.t += 1
            s = store.create(name, FakeSession())
            sessions.append(s)
            await store.limit_user(s)
        other = store.create("anna", FakeSession())
        assert await store.limit_user(other) == 0
        assert sessions[0].feueron.closed and await store.get(sessions[0].id) is None
        assert all([await store.get(s.id) for s in sessions[1:]])
        assert len(store) == 3
    asyncio.run(run())


def test_pending_logins_have_their_own_cap():
    store = SessionStore(Settings(max_sessions=10, max_pending_logins=2))
    assert store.reserve() and store.reserve()
    assert not store.reserve()  # session slots are free, but only two logins may run
    store.release()
    assert store.reserve()


def test_access_log_drops_query_string():
    import logging
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                               '%s - "%s %s HTTP/%s" %d',
                               ("203.0.113.9:5000", "GET", "/personen/suche?q=Mustermann", "1.1", 200),
                               None)
    assert DropQueryString().filter(record)
    assert "Mustermann" not in record.getMessage()
    assert '"GET /personen/suche HTTP/1.1" 200' in record.getMessage()


def test_hsts_only_when_cookies_are_secure(gateway):
    from fastapi.testclient import TestClient

    from feueron_mobile.app import create_app
    for secure, base in ((True, "https://testserver"), (False, "http://testserver")):
        app = create_app(Settings(feueron_organisation="Musterstadt, FF", cookie_secure=secure),
                         gateway)
        with TestClient(app, base_url=base) as c:
            r = c.get("/login")
        assert ("strict-transport-security" in r.headers) is secure


def test_oversized_login_body_is_refused_before_parsing(client, gateway):
    page = client.get("/login")
    r = client.post("/login", data={"username": GOOD_USER, "password": "x" * 20_000,
                                    "csrf_token": csrf_from(page.text)})
    assert r.status_code == 413 and "x" * 20 not in r.text
    assert r.headers["content-security-policy"]  # still with the security headers
    assert gateway.login_calls == 0


def test_streamed_body_without_length_is_counted(client, gateway):
    page = client.get("/login")

    def chunks():
        yield f"csrf_token={csrf_from(page.text)}&username={GOOD_USER}&password=".encode()
        for _ in range(40):
            yield b"x" * 1024
    r = client.post("/login", content=chunks(),
                    headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413
    assert gateway.login_calls == 0


def test_multipart_and_other_bodies_are_refused(client, gateway):
    page = client.get("/login")
    token = csrf_from(page.text)
    r = client.post("/login", data={"username": GOOD_USER, "password": GOOD_PASS,
                                    "csrf_token": token},
                    files={"upload": ("a.bin", b"\0" * 100)})
    assert r.status_code == 415
    r = client.post("/login", json={"username": GOOD_USER})
    assert r.status_code == 415
    assert gateway.login_calls == 0


def test_report_form_may_be_larger(client):
    login(client)
    page = client.get("/personen")
    big = {"csrf_token": csrf_from(page.text), "kurzbericht": "x" * 100_000}
    r = client.post("/dienstbericht", data=big)
    assert r.status_code != 413
    r = client.post("/dienstbericht", data={**big, "kurzbericht": "x" * 600_000})
    assert r.status_code == 413


def test_untrusted_proxy_is_reported_once(caplog):
    import httpx

    from feueron_mobile.security import UntrustedProxyWarning

    async def ok(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    mw = UntrustedProxyWarning(ok)

    async def run(peer, xff):
        t = httpx.ASGITransport(app=mw, client=(peer, 1))
        async with httpx.AsyncClient(transport=t, base_url="http://t") as c:
            await c.get("/", headers={"x-forwarded-for": xff} if xff else {})

    caplog.set_level("WARNING", logger="feueron_mobile.security")
    asyncio.run(run("172.17.0.1", "203.0.113.7"))  # proxy not trusted: peer kept
    asyncio.run(run("172.17.0.1", "203.0.113.8"))
    asyncio.run(run("203.0.113.9", "203.0.113.9"))  # trusted: uvicorn took the forwarded one
    asyncio.run(run("10.0.0.1", None))
    warnings = [r for r in caplog.records if "FM_TRUSTED_PROXIES" in r.getMessage()]
    assert len(warnings) == 1 and "172.17.0.1" in warnings[0].getMessage()


def test_session_entering_a_report_ends_only_after_its_job():
    from feueron_mobile.sessions import ReportJob

    async def run():
        clock = Clock()
        store = SessionStore(Settings(max_sessions_per_user=2), clock)
        release = asyncio.Event()

        async def job_body():
            await release.wait()

        busy = store.create("max", FakeSession())
        busy.report_job = ReportJob(draft=None, form={})
        busy.report_job.task = asyncio.create_task(job_body())
        clock.t += 1
        idle = store.create("max", FakeSession())
        clock.t += 1
        newest = store.create("max", FakeSession())
        assert await store.limit_user(newest) == 1
        # the idle session went first, although the busy one is older
        assert idle.feueron.closed and not busy.feueron.closed
        clock.t += 1
        newer = store.create("max", FakeSession())
        assert await store.limit_user(newer) == 1
        assert newest.feueron.closed and await store.get(busy.id) is busy  # busy still goes last
        store._settings = Settings(max_sessions_per_user=1)
        clock.t += 1
        last = store.create("max", FakeSession())
        assert await store.limit_user(last) == 2
        # the busy one is ended but its report goes on; it closes once the job is done
        assert newer.feueron.closed
        assert await store.get(busy.id) is None and not busy.feueron.closed
        assert not busy.report_job.task.done()
        release.set()
        await asyncio.sleep(0.01)
        assert busy.feueron.closed and busy.report_job.task.done()
        assert not busy.report_job.task.cancelled()
        assert len(store) == 1
    asyncio.run(run())


def test_janitor_purges_expired_sessions_and_closing_errors_do_not_break_it():
    async def run():
        clock = Clock()
        store = SessionStore(Settings(session_idle_minutes=1), clock)
        stale = store.create("max", FakeSession())
        broken = store.create("anna", FakeSession())

        async def fails():
            raise RuntimeError("context already gone")
        broken.feueron.close = fails
        clock.t += 120
        fresh = store.create("erika", FakeSession())
        janitor = asyncio.create_task(store.run_janitor(interval=0.01))
        for _ in range(100):
            if len(store) == 1:
                break
            await asyncio.sleep(0.01)
        janitor.cancel()
        assert stale.feueron.closed and await store.get(fresh.id) is fresh
        await store.destroy("unknown")  # nothing to do
        await store.close_all()
        assert fresh.feueron.closed and len(store) == 0
    asyncio.run(run())


def test_shutdown_ends_all_sessions_at_once():
    async def run():
        store = SessionStore(Settings())
        sessions = [store.create(f"user{i}", FakeSession()) for i in range(5)]
        closing = done = 0
        all_closing = asyncio.Event()

        async def slow_logout():
            nonlocal closing, done
            closing += 1
            if closing == len(sessions):
                all_closing.set()
            await asyncio.wait_for(all_closing.wait(), 1)  # one after the other: times out
            done += 1

        for s in sessions:
            s.feueron.close = slow_logout
        await store.close_all()
        assert done == 5 and len(store) == 0
    asyncio.run(run())


def test_session_store_refuses_beyond_its_capacity():
    from feueron_mobile.sessions import SessionLimitReached
    store = SessionStore(Settings(max_sessions=1))
    store.create("max", FakeSession())
    try:
        store.create("anna", FakeSession())
    except SessionLimitReached:
        pass
    else:
        raise AssertionError("expected SessionLimitReached")


def test_main_runs_uvicorn_behind_trusted_proxies_only(monkeypatch):
    import feueron_mobile.__main__ as entry
    seen = {}
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **kw: seen.update(app=app, **kw))
    monkeypatch.setenv("FM_TRUSTED_PROXIES", "172.17.0.1")
    monkeypatch.setenv("FM_PORT", "9000")
    entry.main()
    assert seen["app"] == "feueron_mobile.app:create_app" and seen["factory"] is True
    assert seen["forwarded_allow_ips"] == "172.17.0.1" and seen["port"] == 9000
    assert seen["server_header"] is False
    assert seen["timeout_graceful_shutdown"] == entry.SHUTDOWN_REQUESTS_SECONDS
