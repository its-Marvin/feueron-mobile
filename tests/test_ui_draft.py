"""In a real browser: an unsent report form survives a new login of the same account.

The app runs with the fake gateway; losing the session is simulated by dropping the
session cookie (as after a timeout)."""
from __future__ import annotations

import asyncio
import socket
import threading
import time

import pytest
import uvicorn
from playwright.async_api import async_playwright

from feueron_mobile.app import create_app
from feueron_mobile.config import Settings

from .fakes import GOOD_PASS, GOOD_USER, OTHER_USER, FakeGateway


@pytest.fixture
def app_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    settings = Settings(feueron_organisation="Musterstadt, FF", cookie_secure=False)
    server = uvicorn.Server(uvicorn.Config(create_app(settings, FakeGateway()), host="127.0.0.1",
                                           port=port, log_level="warning", lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)


async def _login(page, user):
    await page.fill("input[name=username]", user)
    await page.fill("input[name=password]", GOOD_PASS)
    await page.click("button[type=submit]")
    await page.wait_for_load_state()


def test_unsent_form_comes_back_after_login_for_the_same_account_only(app_url):
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            context = await browser.new_context()
            page = await context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # a direct link: login first, then the form (not the person search)
            await page.goto(app_url + "/dienstbericht/neu")
            assert "/login" in page.url
            await _login(page, GOOD_USER)
            assert page.url.endswith("/dienstbericht/neu")

            await page.fill("textarea[name=kurzbericht]", "Knoten geübt")
            await page.check("input[name=person][value='12']")
            await page.wait_for_timeout(700)  # the draft is saved shortly after typing

            # the session ends (timeout); the next request leads to the login
            # (sending the form instead: see test_form_sent_after_the_session_ended_...)
            await context.clear_cookies()
            await page.reload()
            assert "/login" in page.url and "weiter=" in page.url
            await _login(page, GOOD_USER)
            await page.wait_for_selector("#entwurf-verwerfen")  # filled in again
            assert page.url.endswith("/dienstbericht/entwurf")
            assert await page.input_value("textarea[name=kurzbericht]") == "Knoten geübt"
            assert await page.is_checked("input[name=person][value='12']")

            # another account on the same phone gets an empty form
            await context.clear_cookies()
            await page.goto(app_url + "/dienstbericht/neu")
            await _login(page, OTHER_USER)
            assert page.url.endswith("/dienstbericht/neu")
            await page.wait_for_timeout(300)
            assert await page.input_value("textarea[name=kurzbericht]") == ""

            # back to the first account: still there; "Verwerfen" removes it
            await context.clear_cookies()
            await page.goto(app_url + "/dienstbericht/neu")
            await _login(page, GOOD_USER)
            await page.wait_for_selector("#entwurf-verwerfen")
            await page.click("#entwurf-verwerfen")
            await page.wait_for_load_state()
            await page.wait_for_timeout(300)
            assert page.url.endswith("/dienstbericht/neu")
            assert await page.input_value("textarea[name=kurzbericht]") == ""
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_form_sent_after_the_session_ended_comes_back_after_login(app_url):
    """As on the phone: filled in, the session ran out, "Bericht anlegen" pressed."""
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(app_url + "/login")
            await _login(page, GOOD_USER)
            await page.goto(app_url + "/dienstbericht/neu")
            await page.fill("textarea[name=kurzbericht]", "Schlauch gerollt")
            await page.check("input[name=person][value='12']")
            await context.clear_cookies()
            # the required fields don't matter here; sending saves the draft at once
            await page.evaluate("document.getElementById('bericht').noValidate = true")
            await page.click("#bericht button[type=submit]")
            await page.wait_for_load_state()
            assert "/login" in page.url and "weiter=%2Fdienstbericht%2Fneu" in page.url
            await _login(page, GOOD_USER)
            await page.wait_for_selector("#entwurf-verwerfen")
            assert await page.input_value("textarea[name=kurzbericht]") == "Schlauch gerollt"
            assert await page.is_checked("input[name=person][value='12']")

            # landing elsewhere first and opening the form later also brings it back
            await context.clear_cookies()
            await page.goto(app_url + "/login")
            await _login(page, GOOD_USER)
            assert page.url.endswith("/personen")
            await page.goto(app_url + "/dienstbericht/neu")
            await page.wait_for_selector("#entwurf-verwerfen")
            assert await page.input_value("textarea[name=kurzbericht]") == "Schlauch gerollt"
            await browser.close()

    asyncio.run(run())


def test_sent_report_removes_only_its_own_draft(app_url):
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            await page.goto(app_url + "/dienstbericht/neu")
            await _login(page, GOOD_USER)
            # another account's draft on the same phone
            await page.evaluate("""localStorage.setItem('feueron-mobil.entwurf.' + 'f'.repeat(32),
                JSON.stringify({saved: Date.now(), entries: [["kurzbericht", "fremd"]], token: "x"}))""")
            await page.fill("input[name=datum]", "2026-12-13")
            await page.fill("input[name=beginn]", "19:00")
            await page.fill("input[name=ende]", "21:00")
            await page.select_option("select[name=thema]", index=1)
            await page.fill("textarea[name=kurzbericht]", "Knoten geübt")
            await page.click("#bericht button[type=submit]")
            await page.wait_for_selector("text=Dienstbericht angelegt")
            await page.wait_for_timeout(200)
            drafts = "Object.keys(localStorage).filter(k => k.includes('.entwurf.'))"
            assert await page.evaluate(drafts) == ["feueron-mobil.entwurf." + "f" * 32]
            # the form comes empty again; going back to the result later keeps a new draft
            await page.goto(app_url + "/dienstbericht/neu")
            assert await page.input_value("textarea[name=kurzbericht]") == ""
            await page.fill("textarea[name=kurzbericht]", "Nächster Bericht")
            await page.wait_for_timeout(700)
            await page.goto(app_url + "/dienstbericht/fortschritt")
            await page.wait_for_timeout(200)
            assert len(await page.evaluate(drafts)) == 2
            await browser.close()

    asyncio.run(run())


def test_logout_removes_drafts_from_the_device(app_url):
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            await page.goto(app_url + "/dienstbericht/neu")
            await _login(page, GOOD_USER)
            await page.fill("textarea[name=kurzbericht]", "Knoten geübt")
            await page.wait_for_timeout(700)
            keys = await page.evaluate("Object.keys(localStorage)")
            assert any(k.startswith("feueron-mobil.entwurf.") for k in keys)
            await page.click("form.logout button")
            await page.wait_for_load_state()
            await page.wait_for_timeout(200)
            keys = await page.evaluate("Object.keys(localStorage)")
            assert not any(k.startswith("feueron-mobil.entwurf.") for k in keys)
            await browser.close()

    asyncio.run(run())


def test_a_kept_draft_builds_the_form_only_once(app_url):
    """PERF-6: with the marker cookie, /dienstbericht/neu shows a small loading page and the
    form is built once, with the draft (one report token instead of two)."""
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            context = await browser.new_context()
            page = await context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(app_url + "/dienstbericht/neu")
            await _login(page, GOOD_USER)
            await page.fill("textarea[name=kurzbericht]", "Leitern")
            await page.wait_for_timeout(700)
            marker = [c for c in await context.cookies() if c["name"] == "fm_entwurf"]
            assert marker and marker[0]["value"] == "1" and marker[0]["path"] == "/dienstbericht"

            async def end_session():  # a timeout: the app's cookie goes, the device keeps its own
                await context.clear_cookies()
                await context.add_cookies(marker)

            bodies: dict[str, str] = {}

            async def record(route):  # read each answer before the page moves on
                response = await route.fetch(max_redirects=0)
                if response.status == 200:
                    bodies[route.request.url.split(app_url, 1)[1]] = await response.text()
                await route.fulfill(response=response)
            # opened again later (a redirect, as after a login, is not routed by Playwright)
            await page.route("**/dienstbericht/*", record)
            await page.goto(app_url + "/dienstbericht/neu")
            await page.wait_for_selector("#entwurf-verwerfen")
            assert await page.input_value("textarea[name=kurzbericht]") == "Leitern"
            assert "data-draft-loading" in bodies["/dienstbericht/neu"]
            assert 'name="report_token"' not in bodies["/dienstbericht/neu"]
            assert 'name="report_token"' in bodies["/dienstbericht/entwurf"]
            await page.unroute("**/dienstbericht/*")

            # after a new login too
            await end_session()
            await page.goto(app_url + "/dienstbericht/neu")
            await _login(page, GOOD_USER)
            await page.wait_for_selector("#entwurf-verwerfen")
            assert await page.input_value("textarea[name=kurzbericht]") == "Leitern"

            # the marker, but no draft of this account: the empty form
            await end_session()
            await page.goto(app_url + "/dienstbericht/neu")
            await _login(page, OTHER_USER)
            await page.wait_for_url("**/dienstbericht/neu?ohne_entwurf=1")
            await page.wait_for_selector("textarea[name=kurzbericht]")
            assert await page.input_value("textarea[name=kurzbericht]") == ""

            # logged out on purpose: drafts and the marker go
            await page.click("form.logout button")
            await page.wait_for_load_state()
            await page.wait_for_timeout(300)
            assert not [c for c in await context.cookies() if c["name"] == "fm_entwurf"]
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_the_loading_page_opens_the_empty_form_when_storage_is_blocked(app_url):
    """The marker cookie is there but the page cannot read localStorage (blocked by the
    browser): no endless loading page; the empty form opens and the marker goes."""
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            context = await browser.new_context()
            page = await context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(app_url + "/dienstbericht/neu")
            await _login(page, GOOD_USER)
            await context.add_cookies([{"name": "fm_entwurf", "value": "1", "domain": "127.0.0.1",
                                        "path": "/dienstbericht"}])
            await page.add_init_script(
                "Object.defineProperty(window, 'localStorage',"
                " {get() { throw new DOMException('blocked', 'SecurityError'); }});")
            await page.goto(app_url + "/dienstbericht/neu")
            await page.wait_for_url("**/dienstbericht/neu?ohne_entwurf=1")
            await page.wait_for_selector("textarea[name=kurzbericht]")
            assert not [c for c in await context.cookies() if c["name"] == "fm_entwurf"]
            assert errors == []
            await browser.close()

    asyncio.run(run())
