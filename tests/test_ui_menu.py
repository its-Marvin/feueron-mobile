"""In a real browser: the top bar shows the links on wide screens and a menu button on narrow ones."""
from __future__ import annotations

import asyncio

from playwright.async_api import async_playwright

from .fakes import GOOD_PASS, GOOD_USER


async def _login(page, url: str, target: str) -> None:
    await page.goto(url + target)
    await page.fill("input[name=username]", GOOD_USER)
    await page.fill("input[name=password]", GOOD_PASS)
    await page.click("button[type=submit]")
    await page.wait_for_url("**" + target)


def test_menu_button_on_a_phone(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 390, "height": 800}, has_touch=True)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            await _login(page, url, "/tauglichkeiten")
            assert not await page.locator(".mainnav").is_visible()
            panel = page.locator(".menu-panel")
            assert not await panel.is_visible()
            await page.tap(".menu summary")
            assert await panel.is_visible()
            links = panel.locator("nav a")
            assert await links.all_text_contents() == ["Personen", "Tauglichkeiten", "Dienstbericht", "Berichte"]
            assert await panel.locator("a[aria-current=page]").text_content() == "Tauglichkeiten"
            assert await panel.locator("button", has_text="Abmelden").is_visible()
            assert await panel.locator(".menu-user").text_content() == f"Angemeldet als {GOOD_USER}"
            await page.touchscreen.tap(200, 700)  # a tap outside closes it
            assert not await panel.is_visible()
            await page.tap(".menu summary")
            await page.keyboard.press("Escape")
            assert not await panel.is_visible()
            await page.tap(".menu summary")
            await panel.locator("a", has_text="Personen").tap()
            await page.wait_for_url("**/personen")
            assert not await page.locator(".menu-panel").is_visible()
            assert errors == []  # no CSP violation either
            await browser.close()

    asyncio.run(run())


def test_links_in_the_bar_on_a_wide_screen(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 1200, "height": 800})
            await _login(page, url, "/personen")
            assert not await page.locator(".menu").is_visible()
            nav = page.locator(".mainnav")
            assert await nav.locator("a").all_text_contents() == [
                "Personen", "Tauglichkeiten", "Dienstbericht", "Berichte"]
            assert await nav.locator("a[aria-current=page]").text_content() == "Personen"
            assert await page.locator(".nav-wide button", has_text="Abmelden").is_visible()
            user = page.locator(".nav-wide .logout-user")  # who is logged in, in the button
            assert await user.is_visible() and await user.text_content() == GOOD_USER
            await nav.locator("a", has_text="Tauglichkeiten").click()
            await page.wait_for_url("**/tauglichkeiten")
            await browser.close()

    asyncio.run(run())


def test_the_bar_fits_just_above_the_menu_width(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 834, "height": 800})  # 52rem + 2px
            await _login(page, url, "/personen")
            assert await page.locator(".mainnav").is_visible()
            fits = await page.evaluate(
                "() => { const b = document.querySelector('.topbar'); return b.scrollWidth <= b.clientWidth; }")
            assert fits
            # the longest username (35 characters) is cut, the bar still fits and is no higher
            height = "() => document.querySelector('.topbar').getBoundingClientRect().height"
            assert await page.evaluate(height) == 64
            await page.evaluate("() => { document.querySelector('.logout-user').textContent = 'M'.repeat(35); }")
            assert await page.evaluate(height) == 64
            # also where the system's font is wider: only the username gives way, nothing wraps
            await page.evaluate("() => { document.body.style.letterSpacing = '.6px'; }")
            assert await page.evaluate(
                "() => { const b = document.querySelector('.topbar'); return b.scrollWidth <= b.clientWidth; }")
            assert await page.evaluate(height) == 64
            await browser.close()

    asyncio.run(run())


def test_the_menu_can_be_scrolled_on_a_low_screen(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 600, "height": 280}, has_touch=True)
            await _login(page, url, "/")
            await page.tap(".menu summary")
            panel = await page.locator(".menu-panel").bounding_box()
            assert panel["y"] + panel["height"] <= 280
            button = page.locator(".menu-panel .logout button")
            await button.scroll_into_view_if_needed()
            box = await button.bounding_box()
            assert box["y"] + box["height"] <= 280
            await browser.close()

    asyncio.run(run())
