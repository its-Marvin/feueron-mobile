import time

from feueron_mobile.config import Settings
from feueron_mobile.security import LOGIN_CSRF_COOKIE

from .conftest import SESSION_COOKIE, csrf_from, login
from .fakes import GOOD_PASS, GOOD_USER


def test_root_redirects_to_login(client):
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_the_start_page_after_login_is_the_overview(client):
    r = login(client)
    assert r.headers["location"] == "/"
    page = client.get("/")
    assert page.status_code == 200 and "<h1 class=\"page-title\">Übersicht</h1>" in page.text
    assert 'href="/personen"' in page.text and 'href="/dienstbericht/neu"' in page.text
    assert 'class="brand" href="/"' in client.get("/personen").text  # the icon leads back here
    assert 'href="/komponenten"' in page.text


def test_the_overview_ends_with_the_feueron_session(client, gateway):
    login(client)
    gateway.sessions[-1].mode = "expired"
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login?grund=abgelaufen"
    assert gateway.sessions[-1].closed and len(client.app.state.store) == 0


def test_the_overview_shows_while_feueron_is_unreachable(client, gateway):
    login(client)
    gateway.sessions[-1].mode = "unreachable"
    r = client.get("/")
    assert r.status_code == 200 and "Übersicht" in r.text


def test_login_page_shows_organisation_and_sets_csrf_cookie(client):
    r = client.get("/login")
    assert r.status_code == 200
    assert "Musterstadt, FF" in r.text
    cookie = r.headers["set-cookie"]
    assert "__Host-fm_login_csrf=" in cookie
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie


def test_login_page_shows_the_version_at_the_bottom(client):
    from feueron_mobile import __version__
    r = client.get("/login")
    footer = r.text.split('<footer class="page-footer">', 1)[1].split("</footer>", 1)[0]
    assert f"feueron mobil {__version__}" in footer
    login(client)
    assert "page-footer" not in client.get("/personen").text  # not on the working pages


def test_login_success_sets_hardened_session_cookie(client, gateway):
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/"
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


def _concurrent_logins(settings, gateway, password, n, ips=None, usernames=None):
    """n login POSTs at the same time, each held open by the gateway's delay.

    `ips`: client address per request (default: all from one address);
    `usernames`: username per request (default: the good user)."""
    import asyncio

    import httpx

    from feueron_mobile.app import create_app

    from .conftest import csrf_from

    ips = ips or ["203.0.113.1"] * n
    usernames = usernames or [GOOD_USER] * n

    async def run():
        app = create_app(settings, gateway)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as c:
            page = await c.get("/login")
            token, cookies = csrf_from(page.text), dict(page.cookies)

        async def post(ip, username):
            # own client per request: answers must not change the others' cookies
            t = httpx.ASGITransport(app=app, client=(ip, 40000))
            async with httpx.AsyncClient(transport=t, base_url="https://testserver",
                                         cookies=cookies) as c:
                return await c.post("/login", data={"username": username, "password": password,
                                                    "csrf_token": token})
        return await asyncio.gather(*[post(ip, u) for ip, u in zip(ips, usernames, strict=True)])
    return asyncio.run(run())


def _ips(n, prefix="198.51.100."):
    return [f"{prefix}{i + 1}" for i in range(n)]


def test_few_logins_at_a_time_per_client(gateway):
    settings = Settings(feueron_organisation="Musterstadt, FF", max_sessions=50)
    gateway.delay = 0.05
    users = [f"user{i}" for i in range(12)]
    rs = _concurrent_logins(settings, gateway, "falsch", 12, usernames=users)
    assert gateway.login_calls == settings.logins_per_client == 3
    assert [r.status_code for r in rs].count(429) == 12 - settings.logins_per_client
    assert "laufen schon mehrere Anmeldungen" in next(r.text for r in rs if r.status_code == 429)


def test_concurrent_logins_respect_failure_limit_per_account(gateway):
    settings = Settings(feueron_organisation="Musterstadt, FF", max_sessions=50,
                        max_pending_logins=50)
    gateway.delay = 0.05
    rs = _concurrent_logins(settings, gateway, "falsch", 15, ips=_ips(15))
    # every client is below its own limit, but the account's limit holds across all of them
    assert gateway.login_calls == settings.login_max_attempts_per_user
    assert [r.status_code for r in rs].count(429) == 15 - settings.login_max_attempts_per_user


def test_concurrent_logins_respect_session_limit(settings, gateway):
    gateway.delay = 0.05
    rs = _concurrent_logins(settings, gateway, GOOD_PASS, 5, ips=_ips(5))
    assert gateway.login_calls == settings.max_sessions == 3  # no browser context beyond the limit
    assert [r.status_code for r in rs].count(503) == 2


def test_failing_logins_cannot_take_every_slot(gateway):
    """Logins in progress have their own cap below the session limit."""
    settings = Settings(feueron_organisation="Musterstadt, FF", max_sessions=50,
                        max_pending_logins=4)
    gateway.delay = 0.05
    users = [f"user{i}" for i in range(10)]
    rs = _concurrent_logins(settings, gateway, "falsch", 10, ips=_ips(10), usernames=users)
    assert gateway.login_calls == 4
    assert [r.status_code for r in rs].count(503) == 6


def test_failure_limit_per_account_holds_across_clients(settings, gateway):
    from fastapi.testclient import TestClient

    from feueron_mobile.app import create_app
    app = create_app(settings, gateway)

    def attempt(ip, username=GOOD_USER, password="falsch"):
        with TestClient(app, base_url="https://testserver", follow_redirects=False,
                        client=(ip, 40000)) as c:
            return login(c, username, password).status_code

    for i in range(settings.login_max_attempts_per_user):
        assert attempt(f"198.51.100.{i + 1}") == 401
    assert attempt("192.0.2.200", password=GOOD_PASS) == 429  # blocked for this account ...
    assert attempt("192.0.2.200", username="anna", password="x") == 401  # ... not for others
    assert gateway.login_calls == settings.login_max_attempts_per_user + 1


def test_ipv6_clients_are_limited_per_64_network(gateway):
    from fastapi.testclient import TestClient

    from feueron_mobile.app import create_app
    settings = Settings(feueron_organisation="Musterstadt, FF", login_max_attempts_per_client=5)
    app = create_app(settings, gateway)

    def attempt(ip, username):
        with TestClient(app, base_url="https://testserver", follow_redirects=False,
                        client=(ip, 40000)) as c:
            return login(c, username, "falsch").status_code

    codes = [attempt(f"2001:db8:1:2::{i + 1:x}", f"user{i}") for i in range(8)]
    assert codes == [401] * 5 + [429] * 3
    assert attempt("2001:db8:1:3::1", "other") == 401  # the next /64 is another client


def test_one_account_cannot_hold_every_session(gateway):
    from fastapi.testclient import TestClient

    from feueron_mobile.app import create_app
    settings = Settings(feueron_organisation="Musterstadt, FF", max_sessions=10,
                        max_sessions_per_user=2)
    with TestClient(create_app(settings, gateway), base_url="https://testserver",
                    follow_redirects=False) as c:
        cookies = []
        for _ in range(3):
            c.cookies.clear()
            assert login(c).status_code == 303
            cookies.append(c.cookies.get(SESSION_COOKIE))
        # the oldest session ended (feueron logout included), the newer two still work
        assert gateway.sessions[0].closed and not any(s.closed for s in gateway.sessions[1:])
        c.cookies.clear()
        c.cookies.set(SESSION_COOKIE, cookies[0])
        assert c.get("/personen").status_code == 303
        for sid in cookies[1:]:
            c.cookies.clear()
            c.cookies.set(SESSION_COOKIE, sid)
            assert c.get("/personen").status_code == 200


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


def test_client_waits_until_evicted_sessions_are_closed(gateway):
    """A login holds its reservations until the sessions it ends are closed."""
    import asyncio

    import httpx

    from feueron_mobile.app import create_app
    settings = Settings(feueron_organisation="Musterstadt, FF", max_sessions=10,
                        max_sessions_per_user=1, logins_per_client=1)

    async def run():
        app = create_app(settings, gateway)
        transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 40000))

        async def attempt():
            async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as c:
                page = await c.get("/login")
                return (await c.post("/login", data={
                    "username": GOOD_USER, "password": GOOD_PASS,
                    "csrf_token": csrf_from(page.text)})).status_code

        assert await attempt() == 303
        closing = asyncio.Event()
        first = gateway.sessions[0]

        async def slow_close():
            closing.set()
            await asyncio.sleep(0.2)  # feueron logout + closing the browser context
            first.closed = True
        first.close = slow_close
        second = asyncio.create_task(attempt())  # ends the first session
        await closing.wait()
        assert await attempt() == 429  # same client, while the old context still closes
        assert await second == 303 and first.closed
    asyncio.run(run())


def _attempts_from(app):
    from fastapi.testclient import TestClient

    def attempt(ip, username=GOOD_USER, password="falsch"):
        with TestClient(app, base_url="https://testserver", follow_redirects=False,
                        client=(ip, 40000)) as c:
            return login(c, username, password).status_code
    return attempt


def test_own_login_does_not_reset_the_clients_failures(gateway):
    """SEC-1: a member logging in with their own account between guesses gains nothing."""
    from feueron_mobile.app import create_app
    settings = Settings(feueron_organisation="Musterstadt, FF", login_max_attempts_per_client=4)
    attempt = _attempts_from(create_app(settings, gateway))
    ip = "203.0.113.9"
    for i in range(3):
        assert attempt(ip, username=f"victim{i}") == 401
    assert attempt(ip, password=GOOD_PASS) == 303  # own account
    assert attempt(ip, username="victim9") == 401  # the 4th failure
    assert attempt(ip, username="victim10") == 429  # blocked: the success reset nothing


def test_shared_address_one_members_typos_do_not_lock_out_the_others(settings, gateway):
    """SEC-3: station Wi-Fi or carrier NAT: everybody comes from one address."""
    from feueron_mobile.app import create_app
    attempt = _attempts_from(create_app(settings, gateway))
    ip = "203.0.113.20"
    for _ in range(settings.login_max_attempts):
        assert attempt(ip, username="anna") == 401
    assert attempt(ip, username="anna", password="x") == 429  # anna is blocked on this address
    assert attempt(ip, password=GOOD_PASS) == 303  # the others are not


def test_clients_failures_have_a_loose_limit(gateway):
    from feueron_mobile.app import create_app
    settings = Settings(feueron_organisation="Musterstadt, FF")
    attempt = _attempts_from(create_app(settings, gateway))
    ip = "203.0.113.30"
    codes = [attempt(ip, username=f"user{i}") for i in range(settings.login_max_attempts_per_client + 1)]
    assert codes == [401] * settings.login_max_attempts_per_client + [429]
    assert attempt(ip, password=GOOD_PASS) == 429


# --- review of 2026-12-25 ------------------------------------------------------------------

def test_a_new_login_ends_the_session_the_browser_had(client, gateway):
    login(client)
    old, token = client.cookies.get(SESSION_COOKIE), "t" * 32  # a login form left open in another tab
    client.cookies.clear()
    resp = client.post("/login", data={"username": GOOD_USER, "password": GOOD_PASS, "csrf_token": token},
                       headers={"Cookie": f"{SESSION_COOKIE}={old}; __Host-{LOGIN_CSRF_COOKIE}={token}"})
    assert resp.status_code == 303 and len(gateway.sessions) == 2
    assert gateway.sessions[0].closed and not gateway.sessions[1].closed
    assert len(client.app.state.store) == 1


def test_a_new_login_waits_for_the_old_sessions_report(client, gateway):
    from .test_reports import _form
    login(client)
    _, data = _form(client)
    gateway.sessions[0].report_delay = True
    client.post("/dienstbericht", data=data)
    old, token = client.cookies.get(SESSION_COOKIE), "t" * 32
    client.cookies.clear()
    client.post("/login", data={"username": GOOD_USER, "password": GOOD_PASS, "csrf_token": token},
                headers={"Cookie": f"{SESSION_COOKIE}={old}; __Host-{LOGIN_CSRF_COOKIE}={token}"})
    assert not gateway.sessions[0].closed and not gateway.sessions[0].report_cancelled
    client.portal.call(gateway.sessions[0].report_release.set)
    for _ in range(300):
        if gateway.sessions[0].closed:
            return
        time.sleep(0.01)
    raise AssertionError("the old session was not closed")


def test_a_login_feueron_does_not_finish_is_explained_and_not_counted(client, gateway, settings):
    gateway.incomplete = True
    for _ in range(settings.login_max_attempts + 2):
        resp = login(client)
        assert resp.status_code == 403 and "Passwort abgelaufen" in resp.text
    gateway.incomplete = False
    assert login(client).status_code == 303  # not locked out


def test_healthz_tells_that_the_browser_is_gone_and_starts_it_again(client, gateway):
    assert client.get("/healthz").json() == {"status": "ok"}
    gateway.browser_runs = gateway.browser_starts = False
    assert client.get("/healthz").status_code == 503
    assert client.get("/healthz").status_code == 503 and gateway.recoveries >= 1
    gateway.browser_starts = True
    client.get("/healthz")
    for _ in range(100):
        if client.get("/healthz").status_code == 200:
            return
        time.sleep(0.01)
    raise AssertionError("still unhealthy")
