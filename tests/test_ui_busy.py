"""In a real browser: forms that talk to feueron show that they are busy and are sent once."""
from __future__ import annotations

import asyncio

from playwright.async_api import async_playwright

from .fakes import GOOD_PASS, GOOD_USER


def test_login_button_is_busy_and_a_second_tap_sends_nothing(served):
    url, gateway = served
    gateway.delay = 0.3

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(url + "/login")
            await page.fill("input[name=username]", GOOD_USER)
            await page.fill("input[name=password]", GOOD_PASS)
            # right after the tap (busy.js has run): the button is busy, a second submit is dropped
            await page.evaluate("""() => window.addEventListener("submit", (e) => {
                if (!e.isTrusted) return;
                const button = e.target.querySelector("button[type=submit]");
                const again = new Event("submit", {cancelable: true, bubbles: true});
                e.target.dispatchEvent(again);
                sessionStorage.setItem("seen", JSON.stringify(
                    [button.disabled, button.textContent, again.defaultPrevented]));
            })""")
            await page.click("form[action^='/login'] button[type=submit]")
            await page.wait_for_url("**/personen", timeout=10_000)
            seen = await page.evaluate("() => JSON.parse(sessionStorage.getItem('seen'))")
            assert seen == [True, "Wird angemeldet …", True]
            assert gateway.login_calls == 1 and len(gateway.sessions) == 1
            assert errors == []
            await browser.close()

    asyncio.run(run())


async def _login(page, user=GOOD_USER):
    await page.fill("input[name=username]", user)
    await page.fill("input[name=password]", GOOD_PASS)
    await page.click("button[type=submit]")
    await page.wait_for_load_state()


def test_draft_of_a_report_whose_outcome_was_lost_comes_back_with_a_warning(served):
    """UX-3: the session ends while the report is entered; the form must not be lost."""
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(url + "/dienstbericht/neu")
            await _login(page)
            gateway.sessions[-1].report_delay = True  # the job runs until released
            await page.fill("input[name=datum]", "2026-12-13")
            await page.fill("input[name=beginn]", "19:00")
            await page.fill("input[name=ende]", "21:00")
            assert await page.text_content("#dauer") == "Dauer: 2:00 Std."
            await page.select_option("select[name=thema]", index=1)
            await page.fill("textarea[name=kurzbericht]", "Leitern geübt")
            await page.click("#bericht button[type=submit]")
            await page.wait_for_selector("text=Bericht wird eingetragen")
            await page.wait_for_timeout(200)
            # the app session is lost before the outcome is known (timeout, restart)
            await context.clear_cookies()
            await page.goto(url + "/dienstbericht/neu")
            await _login(page)
            await page.wait_for_selector("#entwurf-verwerfen")
            assert await page.input_value("textarea[name=kurzbericht]") == "Leitern geübt"
            assert "bevor du ihn noch einmal sendest" in await page.text_content(".alert-error")
            await browser.close()

    asyncio.run(run())
