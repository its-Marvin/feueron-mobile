import asyncio

from feueron_mobile.app import clean_query
from feueron_mobile.config import Settings
from feueron_mobile.security import LoginThrottle
from feueron_mobile.sessions import SessionStore

from .conftest import csrf_from, login
from .fakes import FakeSession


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
    assert r.status_code == 200 and r.headers.get("cache-control") != "no-store"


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
    t.fail("ip"); t.fail("ip")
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


def test_csrf_compare():
    async def run():
        store = SessionStore(Settings())
        s = store.create("max", FakeSession())
        assert s.check_csrf(s.csrf_token)
        assert not s.check_csrf("") and not s.check_csrf(None) and not s.check_csrf("x")
    asyncio.run(run())


def test_throttle_reserve_and_release():
    t = LoginThrottle(2, 60, Clock())
    assert t.reserve("ip") and t.reserve("ip")
    assert not t.reserve("ip")  # third attempt refused while the first two still run
    t.release("ip")
    assert t.reserve("ip")
    t.reset("ip")
    assert not t.blocked("ip")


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
