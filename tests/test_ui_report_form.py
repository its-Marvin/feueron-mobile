"""In a real browser: the report form's own script (modules, duration, people, errors)."""
from __future__ import annotations

import asyncio

import pytest
from playwright.async_api import async_playwright

from .fakes import GOOD_PASS, GOOD_USER


async def _open_form(p, url):
    browser = await p.chromium.launch()
    page = await (await browser.new_context()).new_page()  # a context of its own: more tabs can follow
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


def test_feuerwehren_load_when_opened(served):
    # a Samtgemeinde login: one folded group per Feuerwehr, loaded once on opening; the people
    # chosen there count, and nobody is offered twice
    url, gateway = served
    gateway.next_feuerwehren = True

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            fake = gateway.sessions[-1]
            asked: list[str] = []
            page.on("request", lambda r: asked.append(r.url) if "/dienstbericht/feuerwehr/" in r.url else None)
            people = page.locator("#personen details.fire-group")
            assert await people.count() == 3 and fake.fire_loads == []
            await people.nth(0).locator("summary").click()
            await page.wait_for_selector("#personen input[name=person][value='61']")
            assert fake.fire_loads == [("personen", "DEF0001A")]
            await page.check("input[name=person][value='61']")
            assert await page.text_content("#personen-gewaehlt") == "1 ausgewählt"
            # Südheim: Erika is already on the form (Nordheim), so only Sven
            await people.nth(1).locator("summary").click()
            await page.wait_for_selector("#personen input[name=person][value='71']")
            assert await page.locator("#personen input[name=person][value='12']").count() == 1
            # closing and opening again doesn't load again
            await people.nth(0).locator("summary").click()
            await people.nth(0).locator("summary").click()
            assert sum("personen?fwk=DEF0001A" in u for u in asked) == 1
            vehicles = page.locator("details.fire-group:has(.fire-load[hx-get*='fahrzeuge'])")
            await vehicles.nth(0).locator("summary").click()
            await page.wait_for_selector("input[name=fahrzeug][value='601']")
            # typing a name opens a loaded group that has it
            await people.nth(0).locator("summary").click()  # close Nordheim
            await page.fill("#personen-filter", "nora")
            assert await people.nth(0).get_attribute("open") is not None
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_feuerwehren_opened_quickly_offer_nobody_twice_and_retry_after_a_lost_answer(served):
    # feueron's picker is slow: a second group opened while the first loads waits for it, so it
    # knows who is on the form already. A group whose answer got lost loads when opened again.
    url, gateway = served
    gateway.next_feuerwehren = True

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            fake = gateway.sessions[-1]
            fake.fire_delay = 0.5
            people = page.locator("#personen details.fire-group")
            await people.nth(0).locator("summary").click()
            await people.nth(1).locator("summary").click()  # while Nordheim still loads
            await page.wait_for_selector("#personen input[name=person][value='71']")
            await page.wait_for_selector("#personen input[name=person][value='61']")
            # Erika is in both Feuerwehren: one row, so her role is sent once
            assert await page.locator("#personen input[name=person][value='12']").count() == 1
            await page.check("input[name=person][value='12']")
            await page.select_option("select[name=rolle_12]", "A")
            roles = "new FormData(document.getElementById('bericht')).getAll('rolle_12')"
            assert await page.evaluate(roles) == ["A"]
            # the answer for the third group gets lost: opening it again loads it
            fake.fire_delay = 0
            lost = {"done": False}

            async def drop_once(route):
                if not lost["done"]:
                    lost["done"] = True
                    await route.abort()
                else:
                    await route.continue_()
            await page.route("**/dienstbericht/feuerwehr/personen?fwk=DEF0001&**", drop_once)
            third = people.nth(2).locator("summary")
            await third.click()
            await page.wait_for_timeout(300)
            assert await people.nth(2).locator(".loading-fire").count() == 1  # still loading
            await third.click()  # closed
            await third.click()  # and opened again
            await page.wait_for_selector("#personen input[name=geladen][value^='DEF0001|']", state="attached")
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_einweisungsfahrt_offers_the_ticked_vehicles(served):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            field = page.locator("select[name=fzg_11]")
            await page.check("input[name=person][value='11']")
            assert not await field.is_visible()  # only with the role Einweisungsfahrt
            await page.select_option("select[name=rolle_11]", "EINWEISUNGSFAHRT")
            assert await field.is_visible()

            async def offered():
                return [await o.get_attribute("value") for o in await field.locator("option").all()]
            assert await offered() == [""]  # no vehicle ticked yet
            await page.check("input[name=fahrzeug][value='502']")
            await page.check("input[name=fahrzeug][value='501']")
            assert await offered() == ["", "501", "502"]
            await field.select_option("502")
            await page.uncheck("input[name=fahrzeug][value='501']")
            assert await offered() == ["", "502"] and await field.input_value() == "502"
            await page.uncheck("input[name=fahrzeug][value='502']")
            assert await offered() == [""] and await field.input_value() == ""
            assert errors == []
            await browser.close()

    asyncio.run(run())


def test_einweisungsfahrt_offers_vehicles_of_a_feuerwehr_loaded_later(served):
    url, gateway = served
    gateway.next_feuerwehren = True

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            people = page.locator("#personen details.fire-group")
            await people.nth(0).locator("summary").click()
            await page.wait_for_selector("#personen input[name=person][value='61']")
            await page.check("input[name=person][value='61']")
            await page.select_option("select[name=rolle_61]", "EINWEISUNGSFAHRT")
            vehicles = page.locator("details.fire-group:has(.fire-load[hx-get*='fahrzeuge'])")
            await vehicles.nth(0).locator("summary").click()
            await page.wait_for_selector("input[name=fahrzeug][value='601']")
            await page.check("input[name=fahrzeug][value='601']")
            options = page.locator("select[name=fzg_61] option")
            assert [await o.text_content() for o in await options.all()] == [
                "– Fahrzeug wählen –", "NH_LF - 14-42-1"]
            assert errors == []
            await browser.close()

    asyncio.run(run())


# --- review of 2026-12-25 ------------------------------------------------------------------

@pytest.mark.parametrize("field", ["vn_11", "km_501", "verfasser", "personen-filter"])
def test_enter_in_a_field_does_not_send_a_half_filled_report(served, field):
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            await _fill_valid(page)
            await page.check("input[name=person][value='11']")
            await page.select_option("select[name=rolle_11]", "A")
            await page.check("input[name=fahrzeug][value='501']")
            sent = []
            page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
            box = page.locator("#personen-filter" if field == "personen-filter" else f"[name={field}]")
            await box.fill("1")
            await box.press("Enter")
            await page.wait_for_timeout(200)
            assert sent == [] and page.url.endswith("/dienstbericht/neu")
            area = page.locator("textarea[name=kurzbericht]")  # a new line, as ever
            await area.fill("a")
            await area.press("Enter")
            assert await area.input_value() == "a\n"
            await page.click("#bericht button[type=submit]")  # the button sends it
            await page.wait_for_url("**/dienstbericht/fortschritt")
            assert len(sent) == 1 and errors == []
            await browser.close()

    asyncio.run(run())
    assert len(gateway.sessions[-1].reports) == 1


def test_typing_while_the_report_is_sent_keeps_the_drafts_mark(served):
    url, _ = served

    async def run():
        async with async_playwright() as p:
            browser, page, errors = await _open_form(p, url)
            await _fill_valid(page)
            await page.wait_for_timeout(600)

            async def slow(route):  # the answer never arrives
                await asyncio.sleep(1.5)
                await route.abort("aborted")  # the form stays, instead of the browser's error page
            await page.route("**/dienstbericht", slow)
            await page.click("#bericht button[type=submit]", no_wait_after=True)
            # locators would wait for the answer; the keyboard types right away
            await page.evaluate("document.querySelector('textarea[name=kurzbericht]').focus()")
            await page.keyboard.type("noch etwas")
            assert await page.evaluate("document.querySelector('textarea[name=kurzbericht]').value"
                                       ".endsWith('noch etwas')")
            await page.wait_for_timeout(700)  # longer than the draft waits before it saves
            [draft] = await page.evaluate(DRAFT)
            assert draft["pending"] is True and errors == []
            await browser.close()

    asyncio.run(run())


@pytest.mark.parametrize("outcome", ["not_saved", "unavailable"])
def test_a_second_report_waits_while_the_first_ones_form_is_back(served, outcome):
    """Its form was told "Deine Eingaben bleiben auf diesem Gerät"."""
    url, gateway = served

    async def run():
        async with async_playwright() as p:
            browser, first, errors = await _open_form(p, url)
            second = await first.context.new_page()
            second.on("pageerror", lambda e: errors.append(str(e)))
            await second.goto(url + "/dienstbericht/neu?ohne_entwurf=1")
            await _fill_valid(second)
            await second.fill("textarea[name=kurzbericht]", "Bericht B")
            await _fill_valid(first)
            await first.fill("textarea[name=kurzbericht]", "Bericht A")
            session = gateway.sessions[-1]
            session.report_outcome = outcome
            session.report_delay = True
            await first.click("#bericht button[type=submit]")
            await first.wait_for_selector("#fortschritt")
            await first.close()
            session.report_delay = False
            session.report_release._loop.call_soon_threadsafe(session.report_release.set)

            page = second
            for _ in range(50):  # until A's outcome is there
                await page.click("#bericht button[type=submit]")
                await page.wait_for_load_state()
                if await page.locator("text=Ergebnis ansehen").count():
                    break
                await page.go_back()
            await page.click("text=Ergebnis ansehen")
            await page.wait_for_selector("#bericht[data-draft-of]")
            for _ in range(2):  # a reload changes nothing
                assert await page.input_value("textarea[name=kurzbericht]") == "Bericht A"
                await page.fill("textarea[name=kurzbericht]", "Bericht A, neu")
                await page.wait_for_timeout(600)
                texts = sorted(dict(d["entries"])["kurzbericht"] for d in await page.evaluate(DRAFT))
                assert texts == ["Bericht A, neu", "Bericht B"]
                await page.goto(url + "/dienstbericht/fortschritt")
                await page.wait_for_selector("#bericht[data-draft-of]")

            session.report_outcome = "ok"  # A goes through: then B is back
            await page.click("#bericht button[type=submit]")
            await page.wait_for_selector("text=Weiteren Bericht anlegen")
            await page.click("text=Weiteren Bericht anlegen")
            await page.wait_for_selector("#entwurf-verwerfen")
            assert await page.input_value("textarea[name=kurzbericht]") == "Bericht B"
            assert [d.kurzbericht for d in session.reports] == ["Bericht A"] * len(session.reports)
            await page.click("#entwurf-verwerfen")
            await page.wait_for_selector("#bericht[data-draft=fresh]:not([data-draft-loading])")
            assert await page.input_value("textarea[name=kurzbericht]") == ""
            assert errors == []
            await browser.close()

    asyncio.run(run())
