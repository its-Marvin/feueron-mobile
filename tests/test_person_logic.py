import datetime as dt

from feueron_mobile.feueron.persons import (
    MAX_FILTER_RESULTS,
    PersonFilter,
    detail_from_json,
    einsatzfahrer_label,
    filter_options_from_json,
    fold,
    merge_and_filter,
    search_terms,
)

from .fakes import STAMMDATEN


def p(pid, vorname, nachname, nr="", org="Musterdorf"):
    return {"id": pid, "vorname": vorname, "nachname": nachname, "personalnummer": nr,
            "organisation": {"name": org}}


def test_fold():
    assert fold("Müller") == fold("MUELLER") == "mueller"
    assert fold("Weiß") == "weiss"
    assert fold("René") == "rene"


def test_search_terms_use_longest_word_with_umlaut_variants():
    assert search_terms("max mueller") == ["mueller", "müller"]
    assert search_terms("Müller") == ["müller", "mueller"]
    assert search_terms("weiss") == ["weiss", "weiß"]
    assert search_terms("Max") == ["max"]
    assert search_terms("   ") == []
    assert all(len(search_terms(q)) <= 4 for q in ["Groeßmueller", "aeoeuess"])


def test_search_terms_cover_mixed_spellings():
    # every umlaut spelled independently: finds "Müller-Loewe" as well as "Mueller-Löwe"
    assert set(search_terms("Mueller-Loewe")) == {
        "mueller-loewe", "müller-loewe", "mueller-löwe", "müller-löwe"}
    # too many combinations: one part of the word that is spelled the same either way
    assert search_terms("Groeßmueller") == ["ller"]


def test_merge_dedupes_filters_all_words_and_sorts():
    a = [p("1", "Max", "Müller"), p("2", "Erika", "Müller")]
    b = [p("1", "Max", "Müller"), p("3", "Anna", "Mueller-Schmidt")]
    names = [x.name for x in merge_and_filter("mueller", [a, b])]
    assert names == ["Erika Müller", "Max Müller", "Anna Mueller-Schmidt"]  # by last, first name
    only_max = merge_and_filter("müller max", [a, b])  # any order, umlaut-insensitive
    assert [x.id for x in only_max] == ["1"]
    assert [x.id for x in merge_and_filter("0042", [[p("7", "Jo", "X", nr="00420")]])] == ["7"]


def test_merge_ignores_garbage_and_non_numeric_ids():
    res = merge_and_filter("max", [[p("../1", "Max", "A"), "x", None, p("5", "Max", "B")]])
    assert [x.id for x in res] == ["5"]


def test_merge_caps_results():
    many = [p(str(i), "Max", f"N{i:03d}") for i in range(80)]
    assert len(merge_and_filter("max", [many])) == 50


def test_detail_parsing():
    d = detail_from_json(STAMMDATEN)
    assert d.name == "Max Mustermann" and d.dienstgrad == "Oberfeuerwehrmann"
    assert [c.href for c in d.contacts] == ["tel:01711234567", "mailto:max@example.org"]
    assert d.address_lines == ["Hauptstraße 1", "12345 Musterdorf"]
    assert d.departments[0].since == dt.date(2008, 3, 1)
    assert d.age(dt.date(2026, 5, 16)) == 35 and d.age(dt.date(2026, 5, 17)) == 36


def test_detail_tolerates_missing_fields():
    d = detail_from_json({"id": "9"})
    assert d.name == "(ohne Namen)" and d.contacts == [] and d.geburtsdatum is None


def test_contacts_reject_unsafe_values():
    data = {"id": "1", "erreichbarkeiten": {
        "emailPrivat": "javascript:alert(1)", "emailDienstlich": "a@b.de\" onclick=\"x",
        "mobilPrivat": "+49 (171) 12+34", "telefonPrivat": "n/a"}}
    d = detail_from_json(data)
    assert [c.href for c in d.contacts] == ["tel:+491711234"]


def test_einsatzfahrer_labels():
    assert einsatzfahrer_label("UP_TO_3_5_TONS") == "bis 3,5 t"
    assert einsatzfahrer_label("UP_TO_12_TONS") == "bis 12 t"
    assert einsatzfahrer_label("OVER_7_5_TONS") == "über 7,5 t"
    assert einsatzfahrer_label("") == ""
    assert einsatzfahrer_label("SOMETHING_ELSE") == "Something else"


def test_personal_facts_and_last_changed():
    d = detail_from_json(STAMMDATEN)
    assert d.personal_facts == (("Geburtsort", "Musterstadt"), ("Geschlecht", "männlich"),
                                ("Staatsangehörigkeit", "deutsch"), ("Spind-Nr.", "12"))
    assert d.last_changed == "24.11.2026 von Gerätewart"


def test_search_terms_never_build_all_combinations():
    import time
    t = time.perf_counter()
    terms = search_terms("ae" * 30)
    assert len(terms) <= 4 and time.perf_counter() - t < 0.5


# The shape of feueron's organisation tree (recorded 2026-12-17), with made-up names.
TREE = {"selectable": False, "children": [
    {"organisationId": "100", "bezeichnung": "Musterland, Samtgemeinde", "selectable": True, "children": [
        {"organisationId": "110", "bezeichnung": "Übergeordnete Einheiten", "selectable": True, "children": [
            {"organisationId": "111", "bezeichnung": "ELW", "selectable": True, "children": []},
            {"organisationId": "112", "bezeichnung": "Gesperrt", "selectable": False, "children": []},
        ]},
        {"organisationId": "101", "bezeichnung": "Musterdorf, OF", "selectable": True, "children": []},
        {"organisationId": "x1", "bezeichnung": "Keine Zahl", "selectable": True, "children": []},
        {"organisationId": "102", "bezeichnung": "", "selectable": True, "children": []},
    ]},
]}


def _options():
    return filter_options_from_json(
        [{"type": "SONSTIGES", "name": "Einsatzabteilung"}, {"type": "JUGEND", "name": "Jugendfeuerwehr"},
         {"type": "X"}, "kaputt"],
        ["Zugführer", "atemschutzbeauftragter", "Zugführer", "", None, "x" * 101],
        ["Atemschutz"], TREE, root_id="100")


def test_filter_choices_from_feuerons_lists():
    o = _options()
    assert o.abteilungen == ("Einsatzabteilung", "Jugendfeuerwehr")
    assert o.dienststellungen == ("atemschutzbeauftragter", "Zugführer")  # unique, sorted, no junk
    assert o.gruppen == ("Atemschutz",)
    # below the login's organisation, deeper ones indented; not selectable or no id/name: left out
    assert o.feuerwehren == (("110", "Übergeordnete Einheiten"), ("111", "– ELW"), ("101", "Musterdorf, OF"))


def test_filter_choices_tolerate_unexpected_answers():
    o = filter_options_from_json(None, {"a": 1}, "text", [], root_id="100")
    assert o == type(o)()


def test_only_offered_filter_values_are_kept():
    o = _options()
    f = o.validate(PersonFilter(abteilung="Einsatzabteilung", feuerwehr="101", dienststellung="Zugführer",
                                gruppe="Atemschutz"))
    assert f == PersonFilter(abteilung="Einsatzabteilung", feuerwehr="101", dienststellung="Zugführer",
                             gruppe="Atemschutz")
    # feueron matches exactly ("Gruppenleiter 1. Gruppe" found nobody): only listed values stay
    assert o.validate(PersonFilter(dienststellung="zugführer", gruppe="Atemschutz ")) == PersonFilter()
    assert o.validate(PersonFilter(feuerwehr="100")) == PersonFilter()  # the whole organisation: no filter
    assert o.validate(PersonFilter(feuerwehr="112")) == PersonFilter()  # not selectable


def test_filter_parameters_for_feueron():
    f = PersonFilter(abteilung="Einsatzabteilung", feuerwehr="101", gruppe="Atemschutz")
    assert f.api_params() == {"abteilung": "Einsatzabteilung", "gruppe": "Atemschutz"}
    assert f.active() and f.count() == 3
    assert not PersonFilter().active() and PersonFilter().api_params() == {}


def test_a_filter_without_name_lists_everyone_up_to_the_filter_limit():
    people = [p(str(i), "Vor", f"Name{i:04d}") for i in range(MAX_FILTER_RESULTS + 5)]
    assert len(merge_and_filter("", [people], MAX_FILTER_RESULTS)) == MAX_FILTER_RESULTS
    assert len(merge_and_filter("", [people])) == 50
