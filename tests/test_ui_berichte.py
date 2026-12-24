"""In a real browser on a phone: a search of Dienstberichte opens at its hits, not at the filters."""
from __future__ import annotations

import asyncio

from playwright.async_api import async_playwright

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
