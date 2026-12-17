"""In a real browser: the person filters update the list and survive a visit to a person."""
from __future__ import annotations

import asyncio

from playwright.async_api import async_playwright

from .fakes import GOOD_PASS, GOOD_USER


async def _login(page, url):
    await page.goto(url + "/personen")
    await page.fill("input[name=username]", GOOD_USER)
    await page.fill("input[name=password]", GOOD_PASS)
    await page.click("button[type=submit]")
    await page.wait_for_url("**/personen")


def test_a_filter_updates_the_list_and_the_way_back_keeps_it(served):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 390, "height": 800})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            await _login(page, url)
            await page.click("#filter summary")
            await page.select_option("select[name=gruppe]", "Atemschutz")
            await page.wait_for_selector("#results .result-count")
            assert await page.text_content("#results .result-count") == "1 Person"
            assert await page.text_content("#filter-count") == "1 aktiv"  # updated with the results
            assert await page.is_visible("text=Alle Filter zurücksetzen")
            assert "Max Mustermann" in await page.text_content("#results")
            # a name on top of the filter
            await page.fill("input[name=q]", "erika")
            await page.wait_for_selector("text=mit diesen Filtern")
            await page.fill("input[name=q]", "")
            await page.wait_for_selector("#results .result-count")
            await page.click("#results a.list-item")
            await page.wait_for_url("**/personen/1?gruppe=Atemschutz")
            await page.click("a.back")
            await page.wait_for_url("**/personen?gruppe=Atemschutz")
            assert await page.eval_on_selector("#filter", "d => d.open")
            assert await page.input_value("select[name=gruppe]") == "Atemschutz"
            await page.click("text=Alle Filter zurücksetzen")
            await page.wait_for_url(url + "/personen")
            assert await page.input_value("select[name=gruppe]") == ""
            assert await page.text_content("#filter-count") == ""
            assert errors == []  # no CSP violation either
            await browser.close()

    asyncio.run(run())


def test_filters_work_without_javascript(served):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(java_script_enabled=False)
            await _login(page, url)
            await page.click("#filter summary")
            await page.select_option("select[name=feuerwehr]", "11")
            await page.click("#suche button[type=submit]")
            await page.wait_for_url(lambda u: "/personen?" in u and "feuerwehr=11" in u)
            assert await page.text_content("#results .result-count") == "2 Personen"
            await browser.close()

    asyncio.run(run())


def test_the_back_button_brings_back_the_filtered_list(served):
    """The phone's back gesture, not the page's link: the list must come back as it was shown,
    never as an unfiltered page with a hidden filter still in the dropdown."""
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await _login(page, url)
            await page.click("#filter summary")
            await page.select_option("select[name=gruppe]", "Atemschutz")
            await page.wait_for_url("**/personen?gruppe=Atemschutz")  # the address follows
            await page.click("#results a.list-item")
            await page.wait_for_url("**/personen/1?gruppe=Atemschutz")
            await page.go_back()
            await page.wait_for_url("**/personen?gruppe=Atemschutz")
            await page.wait_for_selector("#results .result-count")
            assert await page.eval_on_selector("#filter", "d => d.open")
            assert await page.text_content("#filter-count") == "1 aktiv"
            assert await page.input_value("select[name=gruppe]") == "Atemschutz"
            # back to "Alle": the address loses the filter, and back again shows no hidden one
            await page.select_option("select[name=gruppe]", "")
            await page.wait_for_url(url + "/personen")
            await page.click("a.brand")
            await page.wait_for_url(url + "/")
            await page.go_back()
            await page.wait_for_url(url + "/personen")
            assert await page.input_value("select[name=gruppe]") == ""
            assert errors == []
            await browser.close()

    asyncio.run(run())
