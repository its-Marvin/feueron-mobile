"""In a real browser on a phone: a search of Dienstberichte opens at its hits, not at the filters."""
from __future__ import annotations

import asyncio
import dataclasses

from playwright.async_api import async_playwright

from . import fakes
from .test_ui_menu import _login

IN_VIEW = """() => { const e = document.getElementById("treffer"); if (!e || scrollY === 0) return false;
  const r = e.getBoundingClientRect(), bar = document.querySelector("header").getBoundingClientRect();
  return r.top >= bar.bottom - 1 && r.bottom <= innerHeight; }"""


def test_the_hits_are_in_view_after_a_search(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 390, "height": 500}, has_touch=True)
            await _login(page, url, "/dienstberichte")
            await page.fill("input[name=von]", "2026-01-01")
            await page.click(".berichte-suche button[type=submit]")
            await page.wait_for_url("**/dienstberichte?**#treffer")
            # moved past the filters (smooth scrolling: give it a moment), the count below the top bar
            await page.wait_for_function(IN_VIEW, timeout=3000)
            assert await page.evaluate("window.scrollY") > 0
            # back from a report: at the hits again
            await page.locator(".list-item").first.click()
            await page.click("a.back")
            await page.wait_for_url("**#treffer")
            await page.wait_for_function(IN_VIEW, timeout=3000)
            await browser.close()

    asyncio.run(run())


def test_long_links_and_addresses_stay_on_the_screen(served, monkeypatch):
    url, _ = served
    long = (("Bemerkung", "https://example.org/" + "abcdefghij" * 8), ("Mail", "x" * 40 + "@example.org"))
    monkeypatch.setattr(fakes, "REPORT_VIEW", dataclasses.replace(fakes.REPORT_VIEW, fields=long))

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 360, "height": 640})
            await _login(page, url, "/dienstberichte")
            await page.goto(url + "/dienstberichte/4711?nr=2026-17")
            for width in (360, 320):
                await page.set_viewport_size({"width": width, "height": 640})
                assert await page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0, width
            await browser.close()

    asyncio.run(run())


def test_texts_next_to_a_long_label_stay_readable(served, monkeypatch):
    """A long label must not squeeze the texts of its section into a narrow column."""
    url, _ = served
    closing = (("Kurzbericht", "Weihnachtsfeier mit Kekse backen, Kickern, Verstecken im dunklen Feuerwehrhaus. " * 4),
               ("Besondere Vorkommnisse (z.B. Unfälle, Verletzungen, Schäden)", "keine"),
               ("Verfasser", "Max Mustermann"))
    monkeypatch.setattr(fakes, "REPORT_VIEW", dataclasses.replace(fakes.REPORT_VIEW, closing=closing))

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 360, "height": 640})
            await _login(page, url, "/dienstberichte")
            await page.goto(url + "/dienstberichte/4711?nr=2026-17")
            section = page.locator("section", has=page.locator("h2", has_text="Abschluss"))
            for width in (360, 800):
                await page.set_viewport_size({"width": width, "height": 640})
                full = (await section.locator("dl").bounding_box())["width"]
                texts = [(await dd.bounding_box())["width"] for dd in await section.locator("dd").all()]
                assert texts[0] >= full - 1, (width, texts, full)  # the long text has the whole width
                assert min(texts[1:]) >= full * .45, (width, texts, full)
            await browser.close()

    asyncio.run(run())
