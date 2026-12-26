"""In a real browser: a part of a page that can't be loaded says so, offers another try and
never leaves old data under a new choice."""
from __future__ import annotations

import asyncio

import pytest
from playwright.async_api import async_playwright

from .test_ui_menu import _login

ERROR = ".request-error"


def _run(served, target, check):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 390, "height": 700})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await _login(page, url, target)
            await check(page, gateway)
            assert errors == []
            await browser.close()

    asyncio.run(run())


def _fail(how):
    async def handler(route):
        if how == "offline":
            await route.abort()
        else:  # as a reverse proxy answers
            await route.fulfill(status=502, content_type="text/html", body="<h1>Bad <b>Gateway</b></h1>")
    return handler


@pytest.mark.parametrize("how", ["offline", "proxy"])
def test_an_old_table_does_not_stay_under_a_new_choice(served, how):
    async def check(page, gateway):
        await page.wait_for_selector(".tg-table")
        await page.route("**/tauglichkeiten/tabelle*", _fail(how))
        await page.select_option("select[name=feuerwehr]", "12")
        await page.wait_for_selector(ERROR)
        assert not await page.locator(".tg-table").is_visible()
        text = await page.locator(ERROR).text_content()
        assert ("Keine Verbindung" in text) == (how == "offline") and "Gateway" not in text
        await page.click(f"{ERROR} button")  # still failing: one message, not two
        await page.wait_for_timeout(200)
        assert await page.locator(ERROR).count() == 1
        await page.unroute("**/tauglichkeiten/tabelle*")
        await page.click(f"{ERROR} button")
        await page.wait_for_selector(".tg-table")
        assert await page.locator(ERROR).count() == 0
        assert gateway.sessions[-1].tauglichkeit_calls[-1] == "12"  # what was chosen

    _run(served, "/tauglichkeiten", check)


def test_a_sorted_column_that_fails_can_be_tried_again(served):
    async def check(page, gateway):
        await page.wait_for_selector(".tg-table")
        await page.route("**/tauglichkeiten/tabelle*", _fail("offline"))
        await page.click("th:has-text('UVV') a")
        await page.wait_for_selector(ERROR)
        await page.unroute("**/tauglichkeiten/tabelle*")
        await page.click(f"{ERROR} button")
        await page.wait_for_selector("th[aria-sort]:has-text('UVV')")

    _run(served, "/tauglichkeiten", check)


def test_a_persons_sections_that_never_came_are_not_just_missing(served):
    async def check(page, gateway):
        await page.route("**/abschnitte*", _fail("offline"))
        await page.goto(page.url.split("/personen")[0] + "/personen/1")
        await page.wait_for_selector(f"#abschnitte {ERROR}")
        await page.unroute("**/abschnitte*")
        await page.click(f"{ERROR} button")
        await page.wait_for_selector("#tauglichkeiten")
        assert await page.locator(ERROR).count() == 0

    _run(served, "/personen", check)


def test_search_results_go_when_the_next_search_fails(served):
    async def check(page, gateway):
        await page.fill("input[name=q]", "Muster")
        await page.wait_for_selector("#results .list-item")
        await page.route("**/personen/suche*", _fail("offline"))
        await page.fill("input[name=q]", "Musterfrau")
        await page.wait_for_selector(f"#results {ERROR}")
        assert await page.locator("#results .list-item:visible").count() == 0
        await page.unroute("**/personen/suche*")
        await page.click(f"{ERROR} button")
        await page.wait_for_selector("#results .list-item")
        assert gateway.sessions[-1].queries[-1] == "Musterfrau"

    _run(served, "/personen", check)


def test_the_report_form_keeps_everything_when_the_abteilung_does_not_load(served):
    async def check(page, gateway):
        await page.fill("textarea[name=kurzbericht]", "Knoten geübt")
        await page.check("input[name=person][value='12']")
        await page.route("**/dienstbericht/abteilung*", _fail("proxy"))
        await page.select_option("select[name=abteilung]", "Jugendfeuerwehr")
        await page.wait_for_selector(ERROR)
        # the people and Themen shown are the old Abteilung's: so is the dropdown again
        assert await page.input_value("select[name=abteilung]") == "Einsatzabteilung FF"
        assert await page.is_checked("input[name=person][value='12']")
        assert await page.input_value("textarea[name=kurzbericht]") == "Knoten geübt"
        await page.unroute("**/dienstbericht/abteilung*")
        await page.click(f"{ERROR} button")
        await page.wait_for_selector("input[name=person][value='21']")
        assert await page.input_value("select[name=abteilung]") == "Jugendfeuerwehr"
        assert await page.locator(ERROR).count() == 0
        # and from there on that one is the last good value
        await page.route("**/dienstbericht/abteilung*", _fail("offline"))
        await page.select_option("select[name=abteilung]", "Einsatzabteilung FF")
        await page.wait_for_selector(ERROR)
        assert await page.input_value("select[name=abteilung]") == "Jugendfeuerwehr"

    _run(served, "/dienstbericht/neu", check)


def test_the_last_good_abteilung_is_known_as_soon_as_its_people_are_there(served):
    async def check(page, gateway):
        async def handler(route):
            await (route.abort() if "Einsatz" in route.request.url else route.continue_())
        await page.route("**/dienstbericht/abteilung*", handler)
        # chosen again right after the answer, before htmx has settled the new content
        await page.evaluate("""() => {
          const sel = document.querySelector("select[name=abteilung]");
          document.addEventListener("htmx:afterOnLoad", () => setTimeout(() => {
            sel.value = "Einsatzabteilung FF";
            sel.dispatchEvent(new Event("change", { bubbles: true }));
          }, 0), { once: true });
        }""")
        await page.select_option("select[name=abteilung]", "Jugendfeuerwehr")
        await page.wait_for_selector(ERROR)
        assert await page.input_value("select[name=abteilung]") == "Jugendfeuerwehr"
        assert await page.locator("input[name=person][value='21']").count() == 1

    _run(served, "/dienstbericht/neu", check)


def test_another_abteilungs_people_can_be_tried_again(served):
    async def check(page, gateway):
        await page.route("**/dienstbericht/weitere*", _fail("offline"))
        await page.select_option("#weitere-wahl", "Musikzug")
        await page.wait_for_selector(ERROR)
        assert await page.input_value("#weitere-wahl") == ""
        await page.unroute("**/dienstbericht/weitere*")
        await page.click(f"{ERROR} button")
        await page.wait_for_selector("input[name=weitere_abteilung][value=Musikzug]", state="attached")
        assert await page.locator(ERROR).count() == 0

    _run(served, "/dienstbericht/neu", check)


def test_the_progress_page_goes_on_asking(served):
    async def check(page, gateway):
        session = gateway.sessions[-1]
        session.report_delay = True
        await page.fill("input[name=beginn]", "19:00")
        await page.fill("input[name=ende]", "20:00")
        await page.select_option("select[name=thema]", index=1)
        await page.click("#bericht button[type=submit]")
        await page.wait_for_selector("#fortschritt")
        await page.route("**/dienstbericht/fortschritt", _fail("offline"))
        await page.wait_for_selector(f"#fortschritt {ERROR}")
        assert await page.locator("#fortschritt .status").is_visible()  # what was known stays
        await page.unroute("**/dienstbericht/fortschritt")
        await page.wait_for_selector(ERROR, state="detached", timeout=5000)

    _run(served, "/dienstbericht/neu", check)


def test_leaving_the_page_shows_no_error(served):
    async def check(page, gateway):
        await page.wait_for_selector(".tg-table")
        await page.evaluate("""() => { window.seen = 0; new MutationObserver(() => {
          if (document.querySelector(".request-error")) localStorage.setItem("seen", "1"); })
          .observe(document.body, {childList: true, subtree: true}); }""")

        async def slow(route):
            await asyncio.sleep(1)
            await route.abort()
        await page.route("**/tauglichkeiten/tabelle*", slow)
        await page.select_option("select[name=ansicht]", "atemschutz")
        await page.goto(page.url.split("/tauglichkeiten")[0] + "/komponenten")
        assert await page.evaluate("localStorage.getItem('seen')") is None

    _run(served, "/tauglichkeiten", check)
