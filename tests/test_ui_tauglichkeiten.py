"""In a real browser: the Tauglichkeiten table loads, follows the view, and shows dates on a tap."""
from __future__ import annotations

import asyncio

from playwright.async_api import async_playwright

from .fakes import GOOD_PASS, GOOD_USER


def test_views_dates_on_a_tap_and_the_way_back(served):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 390, "height": 800}, has_touch=True)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            await page.goto(url + "/tauglichkeiten")
            await page.fill("input[name=username]", GOOD_USER)
            await page.fill("input[name=password]", GOOD_PASS)
            await page.click("button[type=submit]")
            await page.wait_for_url("**/tauglichkeiten")
            await page.wait_for_selector(".tg-table")  # loaded after the page
            assert await page.text_content("#tabelle .result-count") == "4 Personen"
            tip = page.locator("tr", has_text="Max Mustermann").locator(".tg-tip").nth(2)
            width = 'e => e.getBoundingClientRect().width'
            assert await tip.evaluate(width) <= 1  # there for screen readers, hidden on screen
            await page.locator("tr", has_text="Max Mustermann").locator(".tg").nth(2).tap()
            assert await tip.evaluate(width) > 100
            assert "Motorkettensäge: abgelaufen am" in await tip.text_content()
            await page.select_option("select[name=ansicht]", "atemschutz")
            await page.wait_for_selector("th:has-text('Strecke')")
            await page.wait_for_url("**/tauglichkeiten?ansicht=atemschutz")
            await page.click("text=Max Mustermann")
            await page.wait_for_url("**/personen/1")
            await page.go_back()
            await page.wait_for_selector("th:has-text('Strecke')")  # the view as it was
            assert await page.input_value("select[name=ansicht]") == "atemschutz"
            assert errors == []  # no CSP violation either
            await browser.close()

    asyncio.run(run())


def test_a_tap_on_a_header_sorts(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 390, "height": 800}, has_touch=True)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            await page.goto(url + "/tauglichkeiten")
            await page.fill("input[name=username]", GOOD_USER)
            await page.fill("input[name=password]", GOOD_PASS)
            await page.click("button[type=submit]")
            await page.wait_for_selector(".tg-table")
            names = "e => Array.from(e.querySelectorAll('tbody th')).map(t => t.textContent.trim())"
            await page.locator("th.tg-sort a", has_text="UVV").tap()
            await page.wait_for_url("**/tauglichkeiten?sort=uvv")
            assert await page.locator(".tg-table").evaluate(names) == [
                "Erika Musterfrau", "Hans Ohnefurcht", "Max Mustermann", "Fritz Extern"]
            assert await page.locator("th[aria-sort=ascending] .tg-arrow").text_content() == "▲"
            await page.locator("th.tg-sort a", has_text="UVV").tap()  # again: turned round
            await page.wait_for_url("**/tauglichkeiten?sort=uvv&richtung=ab")
            assert await page.locator("th[aria-sort=descending] .tg-arrow").text_content() == "▼"
            await page.select_option("select[name=feuerwehr]", "11")  # the order stays
            await page.wait_for_url("**/tauglichkeiten?feuerwehr=11&sort=uvv&richtung=ab")
            assert await page.locator("th[aria-sort=descending]").count() == 1
            assert errors == []
            await browser.close()

    asyncio.run(run())
