"""In a real browser: the report form's own script (modules, duration, people, errors)."""
from __future__ import annotations

import asyncio

from playwright.async_api import async_playwright

from .fakes import GOOD_PASS, GOOD_USER


async def _open_form(p, url):
    browser = await p.chromium.launch()
    page = await browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.goto(url + "/dienstbericht/neu")
    await page.fill("input[name=username]", GOOD_USER)
    await page.fill("input[name=password]", GOOD_PASS)
    await page.click("button[type=submit]")
    await page.wait_for_selector("#bericht")
    return browser, page, errors


def test_modules_follow_the_reports_duration(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            await page.fill("input[name=beginn]", "19:00")
            await page.fill("input[name=ende]", "20:40")  # 100 minutes: 2 modules
            await page.dispatch_event("input[name=ende]", "change")
            assert "bis zu 2 Module" in await page.text_content("#modul-grenze")
            assert await page.text_content("#dauer") == "Dauer: 1:40 Std."
            await page.click("#modul-dazu")
            assert await page.is_disabled("#modul-dazu")  # the second one is shown, no third
            await page.fill("input[name=ende]", "19:30")
            await page.dispatch_event("input[name=ende]", "change")
            assert "überzählige Module" in await page.text_content("#modul-grenze")
            # past midnight, and a typo that would be 23 hours
            await page.fill("input[name=beginn]", "22:00")
            await page.fill("input[name=ende]", "01:00")
            await page.dispatch_event("input[name=ende]", "change")
            assert await page.text_content("#dauer") == "Dauer: 3:00 Std. (Ende am nächsten Tag)"
            await page.fill("input[name=beginn]", "19:00")
            await page.fill("input[name=ende]", "18:00")
            await page.dispatch_event("input[name=ende]", "change")
            assert "Länger als 12 Stunden" in await page.text_content("#dauer")
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_people_filter_and_counter(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            assert await page.is_visible("#personen-filter")
            assert await page.text_content("#personen-gewaehlt") == "0 ausgewählt"
            await page.check("input[name=person][value='12']")  # Erika Musterfrau
            assert await page.text_content("#personen-gewaehlt") == "1 ausgewählt"
            await page.fill("#personen-filter", "mustermann")
            rows = "Array.from(document.querySelectorAll('#personen li.person')).filter(r => !r.hidden)" \
                   ".map(r => r.querySelector('input[name=person]').value)"
            # the match, and the ticked person (it stays visible)
            assert sorted(await page.evaluate(rows)) == ["11", "12"]
            await page.uncheck("input[name=person][value='12']")
            await page.fill("#personen-filter", "Mustermann")
            assert await page.evaluate(rows) == ["11"]
            await page.fill("#personen-filter", "")
            assert sorted(await page.evaluate(rows)) == ["11", "12"]
            # the filter is not part of the form
            keys = "Array.from(new FormData(document.getElementById('bericht')).keys())"
            assert not any("filter" in k for k in await page.evaluate(keys))
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_fields_with_errors_are_marked_and_the_first_gets_focus(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            await page.evaluate("document.getElementById('bericht').noValidate = true")
            await page.fill("input[name=beginn]", "19:00")
            await page.fill("input[name=ende]", "18:00")  # 23 hours: an error at Ende
            await page.click("#bericht button[type=submit]")
            await page.wait_for_selector("#err-ende")
            assert await page.get_attribute("input[name=ende]", "aria-invalid") == "true"
            assert await page.get_attribute("input[name=ende]", "aria-describedby") == "err-ende"
            # the first field with an error has the focus (Datum is set; Thema is missing too)
            focused = await page.evaluate("document.activeElement.name")
            assert focused == "ende"
            assert errors == []
            await browser.close()

    asyncio.run(run())


async def _fill_valid(page):
    await page.fill("input[name=datum]", "2026-12-13")
    await page.fill("input[name=beginn]", "19:00")
    await page.fill("input[name=ende]", "21:00")
    await page.select_option("select[name=thema]", index=1)
    await page.fill("textarea[name=kurzbericht]", "Leitern geübt")


def test_enter_in_the_people_filter_does_not_send_the_report(served):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            await _fill_valid(page)
            await page.fill("#personen-filter", "muster")
            await page.press("#personen-filter", "Enter")
            await page.wait_for_timeout(300)
            assert page.url.endswith("/dienstbericht/neu")
            assert gateway.sessions[-1].reports == []
            assert errors == []
            await browser.close()

    asyncio.run(run())


DRAFT = """() => Object.keys(localStorage).filter(k => k.startsWith('feueron-mobil.entwurf.'))
    .map(k => JSON.parse(localStorage.getItem(k)))"""


def test_draft_is_marked_before_the_report_is_sent(served):
    """A lost answer to the send must not leave the draft looking unsent."""
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            await _fill_valid(page)
            await page.route("**/dienstbericht", lambda route: route.abort())  # the answer never comes
            await page.click("#bericht button[type=submit]")
            await page.wait_for_timeout(300)
            await page.unroute("**/dienstbericht")
            await page.goto(url + "/static/css/app.css")  # same origin, no report.js
            drafts = await page.evaluate(DRAFT)
            assert len(drafts) == 1 and drafts[0]["pending"] is True
            # the form comes back (the answer was lost): it warns, and keeps warning
            for _ in range(2):
                await page.goto(url + "/dienstbericht/neu")
                await page.wait_for_selector("#entwurf-verwerfen")
                assert "bevor du ihn noch einmal sendest" in await page.text_content(".alert-error")
                assert await page.input_value("textarea[name=kurzbericht]") == "Leitern geübt"
                await page.wait_for_timeout(100)
            assert gateway.sessions[-1].reports == []
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_draft_needing_corrections_is_not_marked(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            await _fill_valid(page)
            await page.fill("input[name=ende]", "19:00")  # same as Beginn: the server refuses it
            await page.click("#bericht button[type=submit]")
            await page.wait_for_selector(".alert-error")
            await page.wait_for_timeout(100)
            drafts = await page.evaluate(DRAFT)
            assert len(drafts) == 1 and drafts[0]["pending"] is False
            assert errors == []
            await browser.close()

    asyncio.run(run())
