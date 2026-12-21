"""In a real browser: the person page loads its sections after the master data."""
from __future__ import annotations

import asyncio

from playwright.async_api import async_playwright

from .fakes import GOOD_PASS, GOOD_USER


async def _open_person(p, url):
    browser = await p.chromium.launch()
    page = await browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.goto(url + "/personen/1")
    await page.fill("input[name=username]", GOOD_USER)
    await page.fill("input[name=password]", GOOD_PASS)
    await page.click("button[type=submit]")
    await page.wait_for_url("**/personen/1")
    return browser, page, errors


def test_sections_and_their_jump_links_come_after_the_master_data(served):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_person(p, url)
            await page.wait_for_selector("#abzeichen")
            assert "Leistungsabzeichen Stufe 2" in await page.text_content("#abschnitte")
            links = await page.eval_on_selector_all(".jump a", "els => els.map(e => e.getAttribute('href'))")
            # in page order: Kontakt, Überblick, the sections, Persönliches
            assert links[:2] == ["#kontakt", "#ueberblick"] and links[-1] == "#persoenlich"
            assert "#abzeichen" in links and "#tauglichkeiten" in links
            assert await page.is_hidden(".loading-sections")
            assert gateway.sessions[-1].section_loads == 1
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_sections_that_failed_can_be_loaded_again(served):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            gateway.next_sections_mode = "unavailable"
            browser, page, errors = await _open_person(p, url)
            await page.wait_for_selector("text=Erneut laden")
            assert "Max Mustermann" in await page.text_content("h1")  # the master data is there
            gateway.sessions[-1].sections_mode = ""
            await page.click("text=Erneut laden")
            await page.wait_for_selector("#abzeichen")
            assert await page.locator(".jump a[href='#abzeichen']").count() == 1
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_without_javascript_the_sections_are_one_tap_away(served):
    """Without JS the lazy part never loads: the <noscript> link opens the page with it.
    (Playwright's text= locator skips <noscript>, hence the CSS locator.)"""
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await (await browser.new_context(java_script_enabled=False)).new_page()
            await page.goto(url + "/personen/1?q=max")
            await page.fill("input[name=username]", GOOD_USER)
            await page.fill("input[name=password]", GOOD_PASS)
            await page.click("button[type=submit]")
            await page.wait_for_url("**/personen/1")
            await page.goto(url + "/personen/1?q=max")  # from the search list (the login drops ?q=)
            assert await page.is_hidden(".loading-sections")  # no endless "wird geladen"
            link = page.locator("#abschnitte noscript a")
            assert await link.is_visible() and await link.text_content() == "Weitere Angaben anzeigen"
            await link.click()
            await page.wait_for_selector("#abzeichen")
            assert await page.locator(".jump a[href='#abzeichen']").count() == 1
            assert await page.get_attribute("a.back", "href") == "/personen?q=max"
            await browser.close()

    asyncio.run(run())


def test_ausbildungsfortschritt_loads_when_tapped(served):
    url, gateway = served
    gateway.next_trainee = True

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_person(p, url)
            button = page.get_by_role("link", name="Ausbildungsfortschritt anzeigen")
            await button.wait_for()
            assert await page.is_hidden(".loading-progress")
            assert gateway.sessions[-1].module_loads == 0  # slow in feueron: only when asked for
            await button.click()
            await page.wait_for_selector("#fortschritt .stage")
            text = await page.text_content("#ausbildungsfortschritt")
            assert "QS1 – Einsatzfähigkeit" in text and "fehlt 45 min" in text
            # the open modules: QS1's two, QS2's 9.2 and its 19 modules not started (catalogue)
            assert await page.locator("#fortschritt .module-bar").count() == 22
            assert await page.locator("#fortschritt .not-started").count() == 19
            assert await page.locator("#fortschritt .stage-bar").count() == 3  # one per stage
            assert "71 % erledigt" in text
            # fully done stages only on request
            done = page.locator(".stage-done")
            assert await done.is_hidden() and await page.locator(".stage-group").first.is_visible()
            await page.click("text=Abgeschlossene anzeigen")
            assert await done.is_visible() and "Ergänzungsmodule" in await done.text_content()
            await page.click("text=Abgeschlossene ausblenden")
            assert await done.is_hidden()
            assert page.url.endswith("/personen/1")  # stays on the person page
            assert gateway.sessions[-1].module_loads == 1
            assert errors == []
            await browser.close()

    asyncio.run(run())
