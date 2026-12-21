"""Ausbildungsfortschritt: who gets it, and the modules by Qualifikationsstufe."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from feueron_mobile.feueron import FeueronUnavailable
from feueron_mobile.feueron.ausbildung import (
    CATALOGUE_FILE,
    basic_levels,
    catalogue,
    in_training,
    progress_from_json,
    short_name,
    stage_level,
)

from .fakes import MODULES_JSON


def parse(data, passed=()):
    """feueron's answer alone, without the catalogue of QS1/QS2 modules."""
    return progress_from_json(data, passed, stages_of={})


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
    progress = parse(MODULES_JSON)
    assert [s.name for s in progress.stages] == ["QS1 – Einsatzfähigkeit", "QS2 – Truppmitglied", "Ergänzungsmodule"]
    qs1 = progress.stages[0]
    assert [m.title for m in qs1.open] == ["4.2 Löschgeräte, Schläuche, Armaturen", "4.10 Testmodul"]
    assert [m.title for m in qs1.done] == ["4.4 Rettungsgeräte – Knoten und Stiche"]
    assert qs1.done[0].reached == dt.date(2026, 9, 1) and qs1.open[0].reached is None


def test_minutes_per_kind_and_what_is_missing():
    qs2 = parse(MODULES_JSON).stages[1]
    m = qs2.open[0]
    assert [(p.label, p.required, p.done, p.missing) for p in m.parts] == [
        ("Theorie", 45, 0, 45), ("Praxis", 180, 200, 0), ("KatS", 135, 75, 60)]
    # more Praxis than required does not make up for missing Theorie
    assert (m.credited, m.required) == (255, 360)


def test_minutes_reached_but_feuerons_status_decides():
    m = parse(MODULES_JSON).stages[0].open[0]
    assert m.credited == m.required == 90 and not m.done


def test_unknown_status_counts_as_open_and_unknown_kinds_are_shown():
    item = dict(MODULES_JSON[2], status="NEUER_STATUS", statusErreichtAm="2026-09-01")
    item["erbrachteLerneinheiten"] = [*item["erbrachteLerneinheiten"],
                                      {"art": "EINSATZ", "erbrachteDauerInMinuten": 30},
                                      {"art": "PRAXIS", "erbrachteDauerInMinuten": "viel"}, "x"]
    stage = parse([item]).stages[0]
    assert not stage.done and stage.open[0].reached is None
    assert [(p.label, p.required, p.done) for p in stage.open[0].parts] == [("Praxis", 90, 90), ("Einsatz", 0, 30)]


def test_modules_without_stage_or_name():
    no_stage = dict(MODULES_JSON[0], qualifikationsstufe=None)
    progress = parse([no_stage, {"bezeichnung": ""}, None])
    assert [s.name for s in progress.stages] == ["Ohne Qualifikationsstufe"]
    assert parse([]).stages == ()


@pytest.mark.parametrize("data", [{"error": "x"}, None, [None, {"status": "IN_ARBEIT"}]])
def test_unexpected_answers_fail(data):
    with pytest.raises(FeueronUnavailable):
        parse(data)


def test_done_percentage_per_stage_from_open_and_total_minutes():
    qs1, qs2, extra = parse(MODULES_JSON).stages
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
    stage = parse([short, almost]).stages[0]
    assert stage.missing == 1 and stage.percent == 99
    no_minutes = dict(MODULES_JSON[2], geforderteLerneinheitenPraxisInMinuten=0)
    assert parse([no_minutes]).stages[0].percent is None


def test_fully_done_stages_go_below_the_active_ones():
    qs1_done = [dict(m, status="ABSOLVIERT", statusErreichtAm="2026-09-01")
                for m in MODULES_JSON if m["qualifikationsstufe"]["name"].startswith("MGA - QS1")]
    rest = [m for m in MODULES_JSON if not m["qualifikationsstufe"]["name"].startswith("MGA - QS1")]
    stages = parse(qs1_done + rest, passed={1}).stages
    assert [s.name for s in stages] == ["QS2 – Truppmitglied", "QS1 – Einsatzfähigkeit", "Ergänzungsmodule"]
    assert stages[1].percent == 100 and stages[1].finished and not stages[0].finished


def test_a_level_not_passed_is_never_finished_even_with_all_entered_modules_done():
    # early in the training: only two QS1 modules entered, both absolviert, QS1 not passed yet
    qs1_done = [dict(m, status="ABSOLVIERT", statusErreichtAm="2026-09-01")
                for m in MODULES_JSON if m["qualifikationsstufe"]["name"].startswith("MGA - QS1")][:2]
    extra = [m for m in MODULES_JSON if m["qualifikationsstufe"]["name"].startswith("MGA - Erg")]
    qs1, ergaenzung = parse(qs1_done + extra).stages
    assert qs1.name == "QS1 – Einsatzfähigkeit" and not qs1.open
    assert qs1.unpassed and not qs1.finished  # stays on top, not hidden
    assert ergaenzung.finished and not ergaenzung.unpassed  # no level: done when nothing is open
    # passed level 2 (QS2/TM2) doesn't finish QS1; GA counts for both
    assert not parse(qs1_done, passed={2}).stages[0].finished
    assert parse(qs1_done, passed={1, 2}).stages[0].finished


def test_stage_levels():
    assert [stage_level(n) for n in ("QS1 – Einsatzfähigkeit", "QS2 – Truppmitglied", "QS3 – Truppführer",
                                     "Ergänzungsmodule")] == [1, 2, None, None]


def test_an_open_module_without_required_minutes_keeps_the_stage_below_100():
    done = MODULES_JSON[2]  # absolviert, 90 required
    nothing_required = dict(MODULES_JSON[1], status="IN_ARBEIT", geforderteLerneinheitenTheorieInMinuten=0,
                            geforderteLerneinheitenPraxisInMinuten=0)
    stage = parse([done, nothing_required]).stages[0]
    assert (stage.missing, len(stage.open), stage.percent) == (0, 1, 99)


# --- the catalogue of QS1/QS2 modules (ausbildungsmodule.json) -----------------------------------

def test_catalogue_file_is_consistent():
    raw = json.loads(CATALOGUE_FILE.read_text(encoding="utf-8"))
    assert [(st["level"], short_name(st["name"])) for st in raw["stages"]] == [
        (1, "QS1 – Einsatzfähigkeit"), (2, "QS2 – Truppmitglied")]
    for st in raw["stages"]:
        names = [m["name"] for m in st["modules"]]
        assert len(names) == len(set(names))
        for m in st["modules"]:
            assert m["total_minutes"] == m["theorie_minutes"] + m["praxis_minutes"] + m["kats_minutes"] > 0
        assert st["total_minutes"] == sum(m["total_minutes"] for m in st["modules"])
    qs1, qs2 = catalogue().values()
    assert (len(qs1.modules), qs1.total, len(qs2.modules), qs2.total) == (12, 1620, 20, 4813)


def test_nothing_entered_lists_every_module_of_the_missing_levels_at_0_percent():
    qs1, qs2 = progress_from_json([]).stages
    assert (qs1.name, qs2.name) == ("QS1 – Einsatzfähigkeit", "QS2 – Truppmitglied")
    assert all(not m.started and m.percent == 0 for m in (*qs1.open, *qs2.open))
    assert (qs1.required, qs1.missing, qs1.percent) == (1620, 1620, 0)
    assert qs1.catalogued and not qs1.finished
    first_aid = next(m for m in qs1.open if m.title == "5.1 Erste Hilfe")
    assert [(p.label, p.required, p.done) for p in first_aid.parts] == [("Theorie", 405, 0)]
    # a level passed adds nothing (it may be from before the modules); both passed: nothing to show
    assert [s.name for s in progress_from_json([], passed={1}).stages] == ["QS2 – Truppmitglied"]
    assert progress_from_json([], passed={1, 2}).stages == ()


def test_entered_modules_replace_the_catalogues_and_come_before_those_not_started():
    qs1 = progress_from_json(MODULES_JSON).stages[0]
    titles = [m.title for m in (*qs1.open, *qs1.done)]
    assert len(titles) == len(set(titles)) == 13  # 12 of the catalogue + the fixture's 4.10 Testmodul
    assert [m.title for m in qs1.open][:2] == ["4.2 Löschgeräte, Schläuche, Armaturen", "4.10 Testmodul"]
    assert all(not m.started for m in qs1.open[2:])
    # the total is the catalogue's plus the module it doesn't know (4.10: 45 + 90)
    assert qs1.total == qs1.required == 1620 + 135
    # open: 4.10's 90 Praxis plus every module not started
    not_started = sum(m.required for m in qs1.open if not m.started)
    assert qs1.missing == 90 + not_started and qs1.percent == (1755 - qs1.missing) * 100 // 1755


def test_all_catalogue_modules_done_but_level_not_passed_is_not_finished():
    qs1 = next(iter(catalogue().values()))
    done = [{"bezeichnung": "MGA - " + m.title.replace(" – ", " - "), "status": "ABSOLVIERT",
             "statusErreichtAm": "2026-09-01", "qualifikationsstufe": {"name": "MGA - QS1 - Einsatzfähigkeit"},
             "erbrachteLerneinheiten": []} for m in qs1.modules]
    stage = progress_from_json(done, passed={2}).stages[0]
    assert not stage.open and len(stage.done) == 12 and stage.percent == 100
    assert stage.unpassed and not stage.finished
    assert progress_from_json(done, passed={1, 2}).stages[0].finished
