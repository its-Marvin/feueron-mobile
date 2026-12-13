import datetime as dt

from feueron_mobile.feueron.persons import (
    detail_from_json,
    einsatzfahrer_label,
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
