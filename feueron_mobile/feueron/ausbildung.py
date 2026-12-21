"""Ausbildungsfortschritt: a trainee's Ausbildungsmodule (QS1, QS2, ...) from feueron.

feueron's person tab "Ausbildungsmodule" (``API_PERSON_MODULES``) lists every module the person has
at least one Lerneinheit for, with its Qualifikationsstufe, feueron's status and the minutes it
requires per kind of Lerneinheit (verified 2026-12-21, attended). Modules without any entry are not
listed: feueron has no catalogue of the modules per Qualifikationsstufe that a person could read.

The app offers the overview only to people still in training: current members of the
Einsatzabteilung who lack one of the two levels of the basic training (``LEVELS``). Before the modules
existed they were Truppmannausbildung Teil 1/2, or both at once the Grundausbildung (owner).

The modules of QS1 and QS2 and the minutes each requires are kept in ``ausbildungsmodule.json``
(``CATALOGUE_FILE``, taken from a person with both levels done, attended 2026-12-21), with each stage's
total: for a level not passed yet, the modules nobody has entered for the person are listed as not
started, and the stage's done share counts them.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import FeueronUnavailable
from .sections import parse_date

#: Abteilungen whose members train with Ausbildungsmodule (matched by name prefix, like the reports).
TRAINING_ABTEILUNGEN = ("Einsatzabteilung",)

#: The levels of the basic training each Lehrgang (Ausbildungen tab) completes, by short name
#: (lehrgang.bezeichnungKurz) or full name (lehrgang.bezeichnung), compared without case: level 1 is
#: QS1 or TM1, level 2 QS2 or TM2; the old Grundausbildung (GA) covers both (owner). Verified
#: 2026-12-21: QS1 = "Qualifikationsstufe Einsatzfähigkeit". UNVERIFIED: the other names;
#: "Truppmannausbildung Teil 1" is the owner's word, the QS2 name follows the stage "QS2 - Truppmitglied".
LEVELS = (1, 2)
BASIC_TRAINING_SHORT = {"qs1": {1}, "tm1": {1}, "qs2": {2}, "tm2": {2}, "ga": {1, 2}}
BASIC_TRAINING_NAMES = {
    "qualifikationsstufe einsatzfähigkeit": {1}, "truppmannausbildung teil 1": {1},
    "qualifikationsstufe truppmitglied": {2}, "truppmannausbildung teil 2": {2}, "grundausbildung": {1, 2},
}
#: Only a passed Lehrgang counts (verified: BESTANDEN, TEILGENOMMEN). A person with another status
#: still gets the button: showing it once too often costs nothing, hiding it from a trainee would.
PASSED = "BESTANDEN"

#: Module status: done; anything else (IN_ARBEIT, or a value not known yet) counts as open.
DONE = "ABSOLVIERT"

#: Kinds of Lerneinheit, in display order: (kind in erbrachteLerneinheiten, required minutes field, label)
KINDS = (
    ("THEORIE", "geforderteLerneinheitenTheorieInMinuten", "Theorie"),
    ("PRAXIS", "geforderteLerneinheitenPraxisInMinuten", "Praxis"),
    ("KATS", "geforderteLerneinheitenKatSInMinuten", "KatS"),
)

#: The modules of each stage of the basic training (see the module docstring).
CATALOGUE_FILE = Path(__file__).with_name("ausbildungsmodule.json")

_PREFIX = re.compile(r"^\s*MGA\s*-\s*")  # "MGA - " (Modulare Grundausbildung) in every name
_STAGE_NO = re.compile(r"\bQS\s*(\d+)\b", re.IGNORECASE)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _minutes(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def short_name(name: str) -> str:
    """"MGA - QS1 - Einsatzfähigkeit" -> "QS1 – Einsatzfähigkeit"."""
    return _PREFIX.sub("", name).replace(" - ", " – ")


def basic_levels(ausbildungen: Any) -> set[int] | None:
    """The levels of the basic training the Ausbildungen tab's passed Lehrgänge complete; None if unreadable."""
    if not isinstance(ausbildungen, list):
        return None
    levels: set[int] = set()
    for item in ausbildungen:
        lehrgang = item.get("lehrgang") if isinstance(item, dict) else None
        if not isinstance(lehrgang, dict) or _text(item.get("status")) != PASSED:
            continue
        levels |= BASIC_TRAINING_SHORT.get(_text(lehrgang.get("bezeichnungKurz")).lower(), set())
        levels |= BASIC_TRAINING_NAMES.get(_text(lehrgang.get("bezeichnung")).lower(), set())
    return levels


def in_training(abteilungen: Iterable[str], ausbildungen: Any) -> bool:
    """True for current members of the Einsatzabteilung who lack QS1/TM1/GA or QS2/TM2/GA.

    `abteilungen`: the names of the person's current Abteilungen. Unreadable data: False (no button)."""
    if not any(a.startswith(TRAINING_ABTEILUNGEN) for a in abteilungen):
        return False
    levels = basic_levels(ausbildungen)
    return levels is not None and not set(LEVELS) <= levels


@dataclass(frozen=True)
class Part:
    """One kind of Lerneinheit of a module: what it requires and what was done."""
    label: str
    required: int  # minutes
    done: int

    @property
    def missing(self) -> int:
        return max(0, self.required - self.done)


@dataclass(frozen=True)
class Module:
    title: str
    done: bool  # feueron's status: absolviert
    reached: dt.date | None  # when it was absolviert
    parts: tuple[Part, ...]
    started: bool = True  # False: from the catalogue, nothing entered for the person yet

    @property
    def required(self) -> int:
        return sum(p.required for p in self.parts)

    @property
    def credited(self) -> int:
        """Minutes done, each kind counted up to what it requires (for the progress bar)."""
        return sum(min(p.done, p.required) for p in self.parts)

    @property
    def missing(self) -> int:
        """Minutes still open: none once feueron has it absolviert."""
        return 0 if self.done else sum(p.missing for p in self.parts)

    @property
    def percent(self) -> int:
        """Done share of the required minutes (rounded down; 100 once absolviert)."""
        if self.done:
            return 100
        return min(99, self.credited * 100 // self.required) if self.required else 0


@dataclass(frozen=True)
class Stage:
    """A Qualifikationsstufe (QS1, QS2, Ergänzungsmodule, ...) and the person's modules of it.

    feueron lists only the modules entered so far: a stage of the basic training (QS1, QS2) whose
    level the person has not passed (`unpassed`) is never finished, even with all of them done."""
    name: str
    open: tuple[Module, ...]
    done: tuple[Module, ...]
    unpassed: bool = False
    #: from the catalogue: the stage's total minutes (with any module the catalogue doesn't know);
    #: None where only the person's own modules are listed
    total: int | None = None

    @property
    def catalogued(self) -> bool:
        """All of the stage's modules are listed (not only those with an entry)."""
        return self.total is not None

    @property
    def level(self) -> int | None:
        return stage_level(self.name)

    @property
    def finished(self) -> bool:
        """Nothing open and, for QS1/QS2, the level passed: such a stage goes below, hidden."""
        return not self.open and not self.unpassed

    @property
    def required(self) -> int:
        """Minutes the stage requires: the catalogue's total, else what its listed modules require."""
        if self.total is not None:
            return self.total
        return sum(m.required for m in (*self.open, *self.done))

    @property
    def missing(self) -> int:
        return sum(m.missing for m in self.open)

    @property
    def percent(self) -> int | None:
        """Done share of the required minutes ((total - open) / total), rounded down: 100 only when
        no module is open (one that requires no minutes is still open). None when no minutes are required."""
        if not self.required:
            return None
        pct = (self.required - self.missing) * 100 // self.required
        return min(99, pct) if self.open else pct


@dataclass(frozen=True)
class ModuleProgress:
    stages: tuple[Stage, ...] = ()


def _natural(text: str) -> tuple:
    """Sort key: "4.10" after "4.9", "E02" after "E01"."""
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t.lower())
                 for t in re.findall(r"\d+|\D+", text))


def stage_level(name: str) -> int | None:
    """The level of the basic training a stage leads to: "QS1 – Einsatzfähigkeit" -> 1; else None."""
    m = _STAGE_NO.search(name)
    return int(m.group(1)) if m and int(m.group(1)) in LEVELS else None


def _stage_key(name: str) -> tuple:
    m = _STAGE_NO.search(name)
    return (0, int(m.group(1)), name) if m else (1, 0, name.lower())


def module_from_json(item: Any) -> tuple[str, Module] | None:
    """(stage name, module) of one entry; None when it has no name."""
    if not isinstance(item, dict):
        return None
    title = short_name(_text(item.get("bezeichnung")))
    if not title:
        return None
    stage = item.get("qualifikationsstufe")
    stage_name = short_name(_text(stage.get("name"))) if isinstance(stage, dict) else ""
    done_by_kind: dict[str, int] = {}
    units = item.get("erbrachteLerneinheiten")
    for unit in units if isinstance(units, list) else ():
        if isinstance(unit, dict):
            kind = _text(unit.get("art")).upper()
            done_by_kind[kind] = done_by_kind.get(kind, 0) + _minutes(unit.get("erbrachteDauerInMinuten"))
    parts = []
    for kind, field, label in KINDS:
        required, done = _minutes(item.get(field)), done_by_kind.pop(kind, 0)
        if required or done:
            parts.append(Part(label, required, done))
    # a kind feueron adds later is still shown (nothing required of it that the app knows of)
    parts += [Part(kind.capitalize() or "Sonstige", 0, done) for kind, done in sorted(done_by_kind.items()) if done]
    done_flag = _text(item.get("status")) == DONE
    return stage_name or "Ohne Qualifikationsstufe", Module(
        title, done_flag, parse_date(item.get("statusErreichtAm")) if done_flag else None, tuple(parts))


@dataclass(frozen=True)
class CatalogueStage:
    name: str  # short name, as the stages are shown ("QS1 – Einsatzfähigkeit")
    level: int
    total: int  # minutes all its modules require
    modules: tuple[Module, ...]  # not started


@functools.cache
def catalogue(path: Path = CATALOGUE_FILE) -> dict[str, CatalogueStage]:
    """The stages of the basic training and their modules, by short name (read once)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    stages = {}
    for st in raw["stages"]:
        modules = tuple(
            Module(short_name(m["name"]), False, None, tuple(
                Part(label, m[f"{label.lower()}_minutes"], 0)
                for _, _, label in KINDS if m[f"{label.lower()}_minutes"]), started=False)
            for m in st["modules"])
        name = short_name(st["name"])
        stages[name] = CatalogueStage(name, st["level"], st["total_minutes"], modules)
    return stages


def progress_from_json(data: Any, passed: Collection[int] = (),
                       stages_of: dict[str, CatalogueStage] | None = None) -> ModuleProgress:
    """The person's modules by Qualifikationsstufe: unfinished stages first, finished ones after them
    (each group QS1, QS2, ..., then the others by name); in a stage the open modules first, both in
    module order (started ones before those not started). `passed`: the levels the person has passed
    (``basic_levels``); a QS stage of another level is never finished, and lists all its modules from
    the catalogue (`stages_of`, default ``catalogue()``)."""
    if not isinstance(data, list):
        raise FeueronUnavailable("unexpected answer for Ausbildungsmodule")
    by_stage: dict[str, list[Module]] = {}
    for item in data:
        parsed = module_from_json(item)
        if parsed:
            by_stage.setdefault(parsed[0], []).append(parsed[1])
    if data and not by_stage:
        raise FeueronUnavailable("unexpected format of Ausbildungsmodule")
    totals: dict[str, int] = {}
    for cat in (catalogue() if stages_of is None else stages_of).values():
        if cat.level in passed:
            continue  # a level passed: only what was entered (it may be from before the modules)
        entered = by_stage.setdefault(cat.name, [])
        known = {m.title for m in cat.modules}
        totals[cat.name] = cat.total + sum(m.required for m in entered if m.title not in known)
        titles = {m.title for m in entered}
        entered += [m for m in cat.modules if m.title not in titles]
    stages = []
    for name in sorted(by_stage, key=_stage_key):
        modules = sorted(by_stage[name], key=lambda m: _natural(m.title))
        level = stage_level(name)
        stages.append(Stage(name, tuple(sorted((m for m in modules if not m.done), key=lambda m: not m.started)),
                            tuple(m for m in modules if m.done),
                            unpassed=level is not None and level not in passed, total=totals.get(name)))
    stages.sort(key=lambda s: s.finished)  # stable: keeps the stage order within each group
    return ModuleProgress(tuple(stages))
