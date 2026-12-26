"""In a real browser: the Tauglichkeiten table loads, follows the view, and shows dates on a tap."""
from __future__ import annotations

import asyncio

import pytest
from playwright.async_api import async_playwright

from .fakes import GOOD_PASS, GOOD_USER
from .test_ui_menu import _login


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


# --- long lists on a phone: the page scrolls, head and legend stay ---

LONG_LIST = """() => { const body = document.querySelector(".tg-table tbody"), rows = [...body.rows];
  for (let i = 0; i < 40; i++) rows.forEach(r => body.append(r.cloneNode(true))); }"""
#: As a Feuerwehr with ten more vehicles.
MORE_COLUMNS = """() => { for (const row of document.querySelectorAll(".tg-table tr"))
  for (let i = 0; i < 10; i++) row.append(row.lastElementChild.cloneNode(true)); }"""
WHERE = """() => { const at = e => { const r = e.getBoundingClientRect();
    return {top: r.top, bottom: r.bottom, left: r.left, right: r.right}; };
  const table = document.querySelector(".tg-table"), head = table.tHead, body = table.tBodies[0];
  const cells = [...head.rows[0].cells], name = at(cells[0]);
  const row = [...body.rows].find(r => at(r).top > at(head).bottom);
  return {bar: at(document.querySelector("header")).bottom, height: innerHeight, scrollY,
    head: at(head), legend: at(document.querySelector(".tg-legend")), table: at(table), name, rowName: at(row.cells[0]),
    onTop: cells[0].contains(document.elementFromPoint(name.left + 20, name.bottom - 8)),
    misaligned: Math.max(...cells.map((c, i) => Math.abs(at(c).left - at(row.cells[i]).left)
                                              + Math.abs(at(c).right - at(row.cells[i]).right))),
    headLeft: head.scrollLeft, bodyLeft: body.scrollLeft,
    ownScroll: Math.max(body.scrollHeight - body.clientHeight, head.scrollHeight - head.clientHeight),
    pageSideways: document.documentElement.scrollWidth - document.documentElement.clientWidth}; }"""
IN_STEP = """left => { const t = document.querySelector(".tg-table");
  return t.tHead.scrollLeft === left && t.tBodies[0].scrollLeft === left; }"""


def _phone(served, check, console=True, **options):
    """Runs `check(page, url)` in a browser on the Tauglichkeiten page; no script or CSP errors."""
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(**{"viewport": {"width": 390, "height": 600}, "has_touch": True, **options})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if console and m.type == "error" else None)
            await _login(page, url, "/tauglichkeiten")
            await page.wait_for_selector(".tg-table")
            await check(page, url)
            assert errors == []
            await browser.close()

    asyncio.run(run())


@pytest.mark.parametrize("view", ["uebersicht", "atemschutz", "einweisungen&feuerwehr=11"])
def test_head_and_legend_stay_while_the_page_scrolls(served, view):
    async def check(page, url):
        await page.goto(f"{url}/tauglichkeiten?ansicht={view}")
        await page.wait_for_selector(".tg-table")
        at = await page.evaluate(WHERE)
        assert 0 <= at["legend"]["top"] - at["table"]["bottom"] < 5 or at["legend"]["bottom"] == at["height"]
        await page.evaluate(LONG_LIST)
        if view.startswith("einweisungen"):
            await page.evaluate(MORE_COLUMNS)
        at = await page.evaluate(WHERE)
        assert at["legend"]["bottom"] == at["height"], at  # before any scrolling
        await page.evaluate("() => scrollBy({top: 1200, behavior: 'instant'})")
        at = await page.evaluate(WHERE)
        assert at["scrollY"] == 1200 and at["ownScroll"] <= 0 and at["pageSideways"] <= 0, at
        assert abs(at["head"]["top"] - at["bar"]) < 1 and at["onTop"], at
        assert at["legend"]["bottom"] == at["height"] and at["misaligned"] < 1, at
        # at the very end of the page both are still there, the legend below the last row
        await page.evaluate("() => scrollTo({top: document.body.scrollHeight, behavior: 'instant'})")
        end = await page.evaluate("""() => { const b = e => document.querySelector(e).getBoundingClientRect();
          return [b(".tg-table thead").top - b("header").bottom, b(".tg-legend").top - b(".tg-table").bottom,
                  innerHeight - b(".tg-legend").bottom]; }""")
        assert abs(end[0]) < 1 and end[1] >= 0 and end[2] >= 0, end

    _phone(served, check)


def test_head_and_rows_scroll_sideways_together(served):
    async def check(page, url):
        await page.evaluate(MORE_COLUMNS)
        await page.evaluate(LONG_LIST)
        await page.evaluate("() => scrollBy({top: 900, behavior: 'instant'})")
        for part, left in (("tbody", 150), ("thead", 40), ("tbody", 0), ("tbody", 220)):
            await page.locator(f".tg-table {part}").evaluate("(e, x) => { e.scrollLeft = x; }", left)
            await page.wait_for_function(IN_STEP, arg=left, timeout=3000)
            at = await page.evaluate(WHERE)
            assert at["misaligned"] < 1 and at["onTop"], at
            assert abs(at["name"]["left"] - at["table"]["left"]) < 1, at  # the names stay
            assert abs(at["rowName"]["left"] - at["table"]["left"]) < 1, at

    _phone(served, check)


def test_the_dates_of_every_row_are_on_the_screen(served):
    async def check(page, url):
        for row in (0, -1):
            icons = page.locator(".tg-table tbody tr").nth(row).locator(".tg")
            for i in (0, await icons.count() - 1):
                await icons.nth(i).tap()
                tip = await icons.nth(i).locator(".tg-tip").evaluate(
                    """e => { const r = e.getBoundingClientRect(), x = r.left + r.width / 2;
                      return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: innerWidth,
                        height: innerHeight, bar: document.querySelector("header").getBoundingClientRect().bottom,
                        seen: [r.top + 4, r.bottom - 4].every(y => e.contains(document.elementFromPoint(x, y)))}; }""")
                assert tip["left"] >= 0 and tip["right"] <= tip["width"], (row, i, tip)
                assert tip["top"] >= tip["bar"] and tip["bottom"] <= tip["height"] and tip["seen"], (row, i, tip)
        body = "e => e.scrollHeight - e.clientHeight"
        assert await page.locator(".tg-table tbody").evaluate(body) <= 0  # a tip adds no scrolling

    _phone(served, check)


def test_the_help_opens_from_the_question_mark_and_follows_the_view(served):
    async def check(page, url):
        panel = page.locator(".tg-help-panel")
        assert not await panel.is_visible()
        await page.tap(".tg-help summary")
        assert await panel.is_visible() and "Führungszeugnis" in await panel.text_content()
        await page.touchscreen.tap(195, 590)  # a tap outside closes it
        assert not await panel.is_visible()
        await page.select_option("select[name=ansicht]", "atemschutz")
        await page.wait_for_selector("th:has-text('Strecke')")
        await page.tap(".tg-help summary")
        assert await panel.is_visible() and "Führungszeugnis" not in await panel.text_content()
        await page.keyboard.press("Escape")
        assert not await panel.is_visible()

    _phone(served, check)


# --- review of 2026-12-25 ------------------------------------------------------------------

def test_a_view_chosen_while_the_first_table_loads_wins(served):
    async def check(page, url):
        async def slow_first(route):
            if "ansicht=" not in route.request.url or "uebersicht" in route.request.url:
                await asyncio.sleep(1)
            await route.continue_()
        await page.route("**/tauglichkeiten/tabelle*", slow_first)
        await page.goto(f"{url}/tauglichkeiten")
        await page.select_option("select[name=ansicht]", "atemschutz")
        await page.wait_for_selector("th:has-text('Strecke')")
        await page.wait_for_timeout(1200)  # the first answer would be here by now
        assert await page.locator("th:has-text('Strecke')").count() == 1

    _phone(served, check, console=False)  # htmx logs the request it dropped


HIDDEN_FOCUS = """() => { const e = document.activeElement;
  if (!e || !e.closest(".tg-table tbody")) return null;
  const r = e.getBoundingClientRect(), head = document.querySelector(".tg-table thead").getBoundingClientRect(),
    legend = document.querySelector(".tg-legend"), names = e.closest("tr").cells[0].getBoundingClientRect(),
    low = getComputedStyle(legend).position === "sticky" ? legend.getBoundingClientRect().top : innerHeight;
  return {hidden: r.top < head.bottom - 1 || r.bottom > low + 1
            || (e.closest("td") && r.left < names.right - 1) || r.right > innerWidth + 1,
          at: [r.top, r.bottom, r.left, r.right], head: head.bottom, low, names: names.right}; }"""


@pytest.mark.parametrize("view", ["uebersicht", "einweisungen&feuerwehr=11"])
def test_the_keyboard_focus_is_never_behind_head_legend_or_names(served, view):
    async def check(page, url):
        await page.goto(f"{url}/tauglichkeiten?ansicht={view}")
        await page.wait_for_selector(".tg-table")
        await page.evaluate(LONG_LIST)
        await page.evaluate(MORE_COLUMNS)
        await page.locator(".tg-table tbody .tg").first.focus()
        for key, times in (("Tab", 80), ("Shift+Tab", 60)):
            for n in range(times):
                await page.keyboard.press(key)
                await page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                at = await page.evaluate(HIDDEN_FOCUS)
                assert at is None or not at["hidden"], (key, n, at)

    _phone(served, check)


def test_in_landscape_the_legend_gives_its_room_to_the_rows(served):
    async def check(page, url):
        await page.goto(f"{url}/tauglichkeiten?ansicht=einweisungen&feuerwehr=11")
        await page.wait_for_selector(".tg-table")
        await page.evaluate(LONG_LIST)
        await page.evaluate("() => scrollBy({top: 1000, behavior: 'instant'})")
        at = await page.evaluate(WHERE)
        assert abs(at["head"]["top"] - at["bar"]) < 1 and at["onTop"], at  # the head stays (owner)
        assert at["legend"]["top"] > at["height"], at

    _phone(served, check, viewport={"width": 740, "height": 360})
