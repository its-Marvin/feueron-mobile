from feueron_mobile.config import Settings

from .fakes import GOOD_PASS, GOOD_USER
from .conftest import SESSION_COOKIE, csrf_from, login


def test_root_redirects_to_login(client):
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_login_page_shows_organisation_and_sets_csrf_cookie(client):
    r = client.get("/login")
    assert r.status_code == 200
    assert "Musterstadt, FF" in r.text
    cookie = r.headers["set-cookie"]
    assert "__Host-fm_login_csrf=" in cookie
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie


def test_login_success_sets_hardened_session_cookie(client, gateway):
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/personen"
    cookies = r.headers.get_list("set-cookie")
    sess = next(c for c in cookies if c.startswith(SESSION_COOKIE + "="))
    assert "HttpOnly" in sess and "Secure" in sess and "SameSite=strict" in sess
    assert "Max-Age" not in sess  # browser session cookie only
    assert len(gateway.sessions) == 1
    assert client.get("/personen").status_code == 200


def test_login_requires_csrf_token(client, gateway):
    client.get("/login")
    r = client.post("/login", data={"username": "max", "password": "geheim", "csrf_token": "x"})
    assert r.status_code == 400
    assert gateway.sessions == []


def test_wrong_password_is_rejected_generically(client):
    r = login(client, password="falsch")
    assert r.status_code == 401
    assert "fehlgeschlagen" in r.text
    assert "Benutzername oder Passwort falsch" not in r.text  # feueron's wording is not relayed
    assert SESSION_COOKIE not in r.headers.get("set-cookie", "")


def test_password_is_never_echoed(client):
    r = login(client, password="SuperGeheim123")
    assert "SuperGeheim123" not in r.text


def test_too_many_failures_are_throttled(client, settings, gateway):
    for _ in range(settings.login_max_attempts):
        assert login(client, password="falsch").status_code == 401
    r = login(client)  # even correct credentials are blocked now
    assert r.status_code == 429
    assert gateway.sessions == []


def test_overlong_username_rejected_before_feueron(client, gateway):
    r = login(client, username="a" * 36)
    assert r.status_code == 400
    assert gateway.sessions == []


def test_each_login_gets_fresh_session_id(client):
    first = client.cookies.get(SESSION_COOKIE)
    login(client)
    a = client.cookies.get(SESSION_COOKIE)
    client.cookies.clear()
    login(client)
    b = client.cookies.get(SESSION_COOKIE)
    assert first is None and a and b and a != b


def test_logout_requires_csrf_and_closes_feueron_session(client, gateway):
    login(client)
    page = client.get("/personen")
    assert client.post("/logout", data={"csrf_token": "wrong"}).status_code == 400
    assert not gateway.sessions[0].closed
    r = client.post("/logout", data={"csrf_token": csrf_from(page.text)})
    assert r.status_code == 303 and r.headers["location"] == "/login?grund=abgemeldet"
    assert gateway.sessions[0].closed
    assert client.get("/personen").status_code == 303


def test_session_limit(client, settings):
    for _ in range(settings.max_sessions):
        client.cookies.clear()
        assert login(client).status_code == 303
    client.cookies.clear()
    assert login(client).status_code == 503


def test_shutdown_closes_all_sessions(settings, gateway):
    from fastapi.testclient import TestClient

    from feueron_mobile.app import create_app
    with TestClient(create_app(settings, gateway), base_url="https://testserver",
                    follow_redirects=False) as c:
        login(c)
    assert gateway.sessions[0].closed and gateway.stopped


def _concurrent_logins(settings, gateway, password, n):
    """n login POSTs at the same time, each held open by the gateway's delay."""
    import asyncio

    import httpx

    from feueron_mobile.app import create_app

    from .conftest import csrf_from

    async def run():
        app = create_app(settings, gateway)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as c:
            page = await c.get("/login")
            token, cookies = csrf_from(page.text), dict(page.cookies)

        async def post():
            # own client per request: answers must not change the others' cookies
            async with httpx.AsyncClient(transport=transport, base_url="https://testserver",
                                         cookies=cookies) as c:
                return await c.post("/login", data={"username": GOOD_USER, "password": password,
                                                    "csrf_token": token})
        return await asyncio.gather(*[post() for _ in range(n)])
    return asyncio.run(run())


def test_concurrent_logins_respect_failure_limit(gateway):
    settings = Settings(feueron_organisation="Musterstadt, FF", max_sessions=50)
    gateway.delay = 0.05
    rs = _concurrent_logins(settings, gateway, "falsch", 12)
    assert gateway.login_calls == settings.login_max_attempts
    assert sorted(r.status_code for r in rs).count(429) == 12 - settings.login_max_attempts


def test_concurrent_logins_respect_session_limit(settings, gateway):
    gateway.delay = 0.05
    rs = _concurrent_logins(settings, gateway, GOOD_PASS, 5)
    assert gateway.login_calls == settings.max_sessions == 3  # no browser context beyond the limit
    assert [r.status_code for r in rs].count(503) == 2


def test_unreachable_feueron_does_not_count_as_failure(client, settings, gateway):
    gateway.unavailable = True
    for _ in range(settings.login_max_attempts + 1):
        assert login(client).status_code == 502
    gateway.unavailable = False
    assert login(client).status_code == 303


def test_oversized_password_is_not_echoed(client, gateway):
    secret = "Geheim" + "x" * 5000
    page = client.get("/login")
    r = client.post("/login", data={"username": GOOD_USER, "password": secret,
                                    "csrf_token": csrf_from(page.text)})
    assert r.status_code == 400 and "Geheim" not in r.text
    assert gateway.login_calls == 0
