"""Ausbildungsfortschritt: who gets it, and the modules by Qualifikationsstufe."""
from __future__ import annotations

import datetime as dt

import pytest

from feueron_mobile.feueron import FeueronUnavailable
from feueron_mobile.feueron.ausbildung import basic_levels, in_training, progress_from_json, short_name

from .fakes import MODULES_JSON


def lehrgang(name: str, short: str, status: str = "BESTANDEN") -> dict:
    return {"id": "1", "status": status, "statusAusLehrgang": "Bestanden (Gemeinde)",
            "lehrgang": {"bezeichnung": name, "bezeichnungKurz": short, "von": "2025-01-01", "bis": "2025-02-01"}}


QS1 = lehrgang("Qualifikationsstufe Einsatzfähigkeit", "QS1")
QS2 = lehrgang("Qualifikationsstufe Truppmitglied", "QS2")
TM1 = lehrgang("Truppmannausbildung Teil 1", "")
TM2 = lehrgang("Irgendein Name", "tm2")
GA = lehrgang(" Grundausbildung ", None)
OTHER = lehrgang("Sprechfunker Digitalfunk", "SF-D")


@pytest.mark.parametrize("items, levels", [
    ([QS1], {1}), ([TM1], {1}), ([QS2], {2}), ([TM2], {2}), ([GA], {1, 2}),
    ([lehrgang("Grundausbildung", "GA")], {1, 2}), ([QS1, TM2, OTHER], {1, 2}), ([OTHER], set()), ([], set()),
])
def test_levels_by_short_or_full_name(items, levels):
    assert basic_levels(items) == levels


@pytest.mark.parametrize("items, button", [
    ([], True),                  # nothing yet
    ([OTHER], True),
    ([QS1], True),               # QS2 still missing
    ([TM1], True),
    ([QS2], True),               # level 1 missing
    ([QS1, QS2], False),
    ([TM1, TM2], False),
    ([QS1, TM2], False),
    ([GA], False),               # the old Grundausbildung covers both
    ([GA, QS1], False),
])
def test_button_while_one_of_the_two_levels_is_missing(items, button):
    assert in_training(["Einsatzabteilung"], items) is button


def test_only_a_passed_lehrgang_counts():
    assert basic_levels([lehrgang("Qualifikationsstufe Einsatzfähigkeit", "QS1", "TEILGENOMMEN")]) == set()
    assert basic_levels([{"status": "BESTANDEN", "lehrgang": None}, "x", None]) == set()


def test_trainees_are_current_members_of_the_einsatzabteilung():
    assert in_training(["Jugendfeuerwehr", "Einsatzabteilung FF Musterdorf"], []) is True
    assert in_training(["Jugendfeuerwehr"], []) is False
    assert in_training([], []) is False
    # unreadable Ausbildungen: no button rather than a wrong one
    assert basic_levels({"error": 1}) is None
    assert in_training(["Einsatzabteilung"], {"error": 1}) is False


def test_short_names():
    assert short_name("MGA - QS1 - Einsatzfähigkeit") == "QS1 – Einsatzfähigkeit"
    assert short_name("MGA - 4.4 Rettungsgeräte - Knoten und Stiche") == "4.4 Rettungsgeräte – Knoten und Stiche"
    assert short_name("Vorbereitungsmodul Gruppenführer") == "Vorbereitungsmodul Gruppenführer"


def test_modules_by_stage_open_first_in_module_order():
    progress = progress_from_json(MODULES_JSON)
    assert [s.name for s in progress.stages] == ["QS1 – Einsatzfähigkeit", "QS2 – Truppmitglied", "Ergänzungsmodule"]
    qs1 = progress.stages[0]
    assert [m.title for m in qs1.open] == ["4.2 Löschgeräte, Schläuche, Armaturen", "4.10 Testmodul"]
    assert [m.title for m in qs1.done] == ["4.4 Rettungsgeräte – Knoten und Stiche"]
    assert qs1.done[0].reached == dt.date(2026, 9, 1) and qs1.open[0].reached is None


def test_minutes_per_kind_and_what_is_missing():
    qs2 = progress_from_json(MODULES_JSON).stages[1]
    m = qs2.open[0]
    assert [(p.label, p.required, p.done, p.missing) for p in m.parts] == [
        ("Theorie", 45, 0, 45), ("Praxis", 180, 200, 0), ("KatS", 135, 75, 60)]
    # more Praxis than required does not make up for missing Theorie
    assert (m.credited, m.required) == (255, 360)


def test_minutes_reached_but_feuerons_status_decides():
    m = progress_from_json(MODULES_JSON).stages[0].open[0]
    assert m.credited == m.required == 90 and not m.done


def test_unknown_status_counts_as_open_and_unknown_kinds_are_shown():
    item = dict(MODULES_JSON[2], status="NEUER_STATUS", statusErreichtAm="2026-09-01")
    item["erbrachteLerneinheiten"] = [*item["erbrachteLerneinheiten"],
                                      {"art": "EINSATZ", "erbrachteDauerInMinuten": 30},
                                      {"art": "PRAXIS", "erbrachteDauerInMinuten": "viel"}, "x"]
    stage = progress_from_json([item]).stages[0]
    assert not stage.done and stage.open[0].reached is None
    assert [(p.label, p.required, p.done) for p in stage.open[0].parts] == [("Praxis", 90, 90), ("Einsatz", 0, 30)]


def test_modules_without_stage_or_name():
    no_stage = dict(MODULES_JSON[0], qualifikationsstufe=None)
    progress = progress_from_json([no_stage, {"bezeichnung": ""}, None])
    assert [s.name for s in progress.stages] == ["Ohne Qualifikationsstufe"]
    assert progress_from_json([]).stages == ()


@pytest.mark.parametrize("data", [{"error": "x"}, None, [None, {"status": "IN_ARBEIT"}]])
def test_unexpected_answers_fail(data):
    with pytest.raises(FeueronUnavailable):
        progress_from_json(data)


def test_done_percentage_per_stage_from_open_and_total_minutes():
    qs1, qs2, extra = progress_from_json(MODULES_JSON).stages
    # QS1: 4.2 (90 required, nothing open), 4.10 (135, 90 Praxis open), 4.4 absolviert (90)
    assert (qs1.required, qs1.missing, qs1.percent) == (315, 90, 71)
    # QS2: 9.2 requires 360, open 45 Theorie + 60 KatS (extra Praxis doesn't count)
    assert (qs2.required, qs2.missing, qs2.percent) == (360, 105, 70)
    assert (extra.missing, extra.percent) == (0, 100)


def test_an_absolviert_module_counts_in_full_and_100_only_when_nothing_is_open():
    short = dict(MODULES_JSON[2], erbrachteLerneinheiten=[])  # absolviert by feueron with no minutes
    almost = dict(MODULES_JSON[3], geforderteLerneinheitenTheorieInMinuten=10_000,
                  erbrachteLerneinheiten=[{"art": "THEORIE", "erbrachteDauerInMinuten": 9_999},
                                          {"art": "PRAXIS", "erbrachteDauerInMinuten": 45}])
    stage = progress_from_json([short, almost]).stages[0]
    assert stage.missing == 1 and stage.percent == 99
    no_minutes = dict(MODULES_JSON[2], geforderteLerneinheitenPraxisInMinuten=0)
    assert progress_from_json([no_minutes]).stages[0].percent is None


def test_fully_done_stages_go_below_the_active_ones():
    qs1_done = [dict(m, status="ABSOLVIERT", statusErreichtAm="2026-09-01")
                for m in MODULES_JSON if m["qualifikationsstufe"]["name"].startswith("MGA - QS1")]
    rest = [m for m in MODULES_JSON if not m["qualifikationsstufe"]["name"].startswith("MGA - QS1")]
    stages = progress_from_json(qs1_done + rest).stages
    assert [s.name for s in stages] == ["QS2 – Truppmitglied", "QS1 – Einsatzfähigkeit", "Ergänzungsmodule"]
    assert stages[1].percent == 100 and not stages[1].open
