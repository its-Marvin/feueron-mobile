"""Filters of the person list: Abteilung, Zug/Gruppe, Dienststellung, Ortsfeuerwehr."""
from feueron_mobile.feueron.persons import PersonFilter

from .conftest import login


def test_the_page_offers_feuerons_choices(client):
    login(client)
    t = client.get("/personen").text
    assert '<details id="filter" class="card filters">' in t  # closed while no filter is set
    # in this order; Ortsfeuerwehr last (not every login has it, and the others never move)
    positions = [t.index(f'<select name="{name}" form="suche"')
                 for name in ("abteilung", "gruppe", "dienststellung", "feuerwehr")]
    assert positions == sorted(positions)
    assert 'name="funktion"' not in t  # not needed (owner)
    assert '<option value="11">Musterdorf, OF</option>' in t and ">– Drehleiter</option>" in t
    assert '<option value="Atemschutz">Atemschutz</option>' in t
    assert "oder einen Filter wählen" in t


def test_a_filter_alone_lists_who_matches(client, gateway):
    login(client)
    r = client.get("/personen", params={"gruppe": "Atemschutz"})
    assert r.status_code == 200
    assert "1 Person<" in r.text and "Max Mustermann" in r.text and "Erika" not in r.text
    assert '<details id="filter" class="card filters" open>' in r.text and "1 aktiv" in r.text
    assert '<option value="Atemschutz" selected>' in r.text
    assert gateway.sessions[-1].filters[-1] == PersonFilter(gruppe="Atemschutz")
    assert gateway.sessions[-1].queries[-1] == ""  # no name sent
    assert 'href="/personen/1?gruppe=Atemschutz"' in r.text
    assert '<a class="btn-secondary" href="/personen">Alle Filter zurücksetzen</a>' in r.text
    assert 'hx-swap-oob' not in r.text  # the whole page: no out-of-band parts


def test_filters_and_a_name_together(client, gateway):
    login(client)
    r = client.get("/personen/suche", params={"q": "max", "feuerwehr": "11", "abteilung": "Einsatzabteilung"})
    assert "Max Mustermann" in r.text and "Erika" not in r.text
    assert gateway.sessions[-1].filters[-1] == PersonFilter(feuerwehr="11", abteilung="Einsatzabteilung")
    assert 'href="/personen/1?q=max&amp;abteilung=Einsatzabteilung&amp;feuerwehr=11"' in r.text
    r = client.get("/personen/suche", params={"q": "erika", "gruppe": "Atemschutz"})
    assert "Keine Person gefunden zu „erika“ mit diesen Filtern." in r.text


def test_values_feueron_does_not_offer_are_dropped(client, gateway):
    login(client)
    r = client.get("/personen/suche", params={"dienststellung": "atemschutzbeauftragter", "feuerwehr": "11/../12",
                                             "gruppe": "<script>", "funktion": "Gruppenleiter 1.Gruppe"})
    assert gateway.sessions[-1].filters == []  # nothing left to search for: no request
    assert "Mindestens 2 Zeichen" in r.text and "<script>" not in r.text
    client.get("/personen/suche", params={"q": "max", "feuerwehr": "99"})
    assert gateway.sessions[-1].filters[-1] == PersonFilter()


def test_a_short_name_with_a_filter_searches_by_the_filter(client, gateway):
    login(client)
    client.get("/personen/suche", params={"q": "m", "gruppe": "Atemschutz"})
    assert gateway.sessions[-1].queries[-1] == "" and gateway.sessions[-1].filters[-1].gruppe == "Atemschutz"


def test_the_person_page_leads_back_to_the_filtered_list(client):
    login(client)
    t = client.get("/personen/1", params={"q": "max", "gruppe": "Atemschutz", "abteilung": "x" * 300}).text
    assert f'href="/personen?q=max&amp;abteilung={"x" * 100}&amp;gruppe=Atemschutz"' in t
    assert f'href="/personen/1/abschnitte?q=max&amp;abteilung={"x" * 100}&amp;gruppe=Atemschutz"' in t


def test_without_the_choices_the_search_still_works(client, gateway):
    login(client)
    for mode in ("denied", "unavailable", "notfound"):
        gateway.sessions[-1].filter_options_mode = mode
        t = client.get("/personen").text
        assert 'id="filter"' not in t and "oder einen Filter wählen" not in t
        r = client.get("/personen/suche", params={"q": "max", "gruppe": "Atemschutz"})
        assert "Max Mustermann" in r.text and gateway.sessions[-1].filters[-1] == PersonFilter()


def test_the_choices_are_not_loaded_for_a_plain_name_search(client, gateway):
    login(client)
    gateway.sessions[-1].filter_options_mode = "denied"  # would show if they were loaded
    r = client.get("/personen/suche", params={"q": "max"})
    assert "Max Mustermann" in r.text and gateway.sessions[-1].filters[-1] == PersonFilter()


def test_an_expired_session_ends_with_the_filters_too(client, gateway):
    login(client)
    gateway.sessions[-1].mode = "expired"
    r = client.get("/personen", params={"gruppe": "Atemschutz"})
    assert r.status_code == 303 and r.headers["location"].startswith("/login?grund=abgelaufen")


def test_each_result_updates_the_count_and_the_reset(client):
    """A changed select reloads only the results: the summary's count and the reset come along."""
    login(client)
    every_select = {"abteilung": "", "gruppe": "", "dienststellung": "", "feuerwehr": ""}
    t = client.get("/personen/suche", params={**every_select, "q": "max", "gruppe": "Atemschutz",
                                             "feuerwehr": "11"}).text
    assert '<span id="filter-count" hx-swap-oob="true"><span class="count">2 aktiv</span></span>' in t
    assert ('<p id="filter-reset" class="filter-reset" hx-swap-oob="true"><a class="btn-secondary" '
            'href="/personen?q=max">Alle Filter zurücksetzen</a></p>') in t
    t = client.get("/personen/suche", params={**every_select, "q": "max"}).text  # all back to "Alle"
    assert '<span id="filter-count" hx-swap-oob="true"></span>' in t
    assert '<p id="filter-reset" class="filter-reset" hx-swap-oob="true"></p>' in t
    # a page without the filter section sends no selects: nothing out of band for it
    assert "hx-swap-oob" not in client.get("/personen/suche", params={"q": "max"}).text


def test_the_address_follows_the_search(client):
    """htmx swaps only the results: the address is replaced too, so the back button and a reload
    show the search as it was (the dropdowns don't come back on their own: autocomplete off)."""
    login(client)
    r = client.get("/personen/suche", params={"q": "max", "gruppe": "Atemschutz", "abteilung": "",
                                             "dienststellung": "", "feuerwehr": ""})
    assert r.headers["HX-Replace-Url"] == "/personen?q=max&gruppe=Atemschutz"
    r = client.get("/personen/suche", params={"q": "", "gruppe": "keine Gruppe"})  # dropped
    assert r.headers["HX-Replace-Url"] == "/personen"
    assert client.get("/personen").text.count('autocomplete="off"') >= 5  # the name and every select
