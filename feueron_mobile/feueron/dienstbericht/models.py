"""Dienstbericht (service report): the domain model and its rules.

feueron spreads a report over several pages (Eröffnung, Fahrzeuge, Personen,
Abschluss). The app asks for everything on one mobile form and only offers what
matters for a normal service evening; feueron's remaining fields keep their
defaults (Ebene örtlich, Kategorie Dienstveranstaltung, not kostenpflichtig, ...).
"""
from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Iterable
from dataclasses import dataclass

from ..selectors import AS_BELASTUNG, AS_UEBUNG

TEXT_MAX = 4000
#: A longer report is a typo (e.g. 19:00–18:00 would become 23 hours over midnight).
REPORT_HOURS_MAX = 12
SHORT_MAX = 100
VERFASSER_MAX = 50  # feueron's maxlength
PLZ_MAX = 10
KM_MAX = 5  # digits
PERSONS_MAX = 200
VEHICLES_MAX = 30
TOPIC_SEP = "||"
EXTRA_ABTEILUNGEN_MAX = 5
VORBEREITUNG_MAX_MINUTES = 24 * 60

#: Abteilungen a report can be written for, matched by the start of feueron's name
#: (feueron calls the first one e.g. "Einsatzabteilung FF").
REPORT_ABTEILUNGEN = ("Einsatzabteilung", "Jugendfeuerwehr", "Kinderfeuerwehr",
                      "Altersabteilung, Ehrenabteilung")
#: Abteilungen with Betreuer (feueron's Ausbildertätigkeit "B").
YOUTH_ABTEILUNGEN = ("Jugendfeuerwehr", "Kinderfeuerwehr")
#: Zug/Gruppe whose members (Warte, Betreuer) are always offered for a youth Abteilung.
STAFF_GRUPPEN = {"Jugendfeuerwehr": "JFW und Betreuer/innen",
                 "Kinderfeuerwehr": "KFW und Betreuer/innen"}

#: Roles of a person in a report: Teilnehmer, and feueron's Ausbildertätigkeit.
ROLE_PARTICIPANT = "T"
ROLE_TRAINER = "A"  # Ausbilder/Leiter
ROLE_CARER = "B"  # Betreuer
ROLE_LABELS = {ROLE_PARTICIPANT: "Teilnehmer", ROLE_TRAINER: "Ausbilder", ROLE_CARER: "Betreuer"}

#: Art der Lerneinheit, as offered by feueron (used when the page has no select yet).
DEFAULT_LERNEINHEITEN = (("THEORIE", "Theorie"), ("PRAXIS", "Praxis"), ("KATS", "KatS"))

#: Abteilungen whose reports carry Ausbildungsmodule (matched like REPORT_ABTEILUNGEN).
MODULE_ABTEILUNGEN = ("Einsatzabteilung",)
#: One Ausbildungsmodul takes 45 to 60 minutes: a report may have one per full 45 minutes.
MODULE_MINUTES = 45
#: Rows the form offers at most, whatever the duration (a long day of training).
MODULES_MAX = 8
#: Abteilungen whose people can get a Tauglichkeit of their own (matched like REPORT_ABTEILUNGEN).
PERSON_TAUGLICHKEIT_ABTEILUNGEN = ("Einsatzabteilung",)


@dataclass(frozen=True)
class Choice:
    value: str
    label: str


@dataclass(frozen=True)
class TauglichkeitKind:
    """A Tauglichkeit chosen per person in the Rolle dropdown. Such a person is Teilnehmer."""
    code: str  # value in the Rolle dropdown
    label: str  # short name, as the form shows it
    tauglichkeit: str  # feueron's id of the "Erlangte Tauglichkeit"
    #: Tätigkeit of the person's entry on the report's Atemschutz page, with the time under
    #: breathing apparatus; "" = no Atemschutz entry (no time)
    atemschutz: str = ""
    #: the person picks one of the report's vehicles, written into the Tauglichkeit's
    #: "Auflagen Stichwort" (owner, 2026-12-23)
    vehicle: bool = False


#: As the owner chose them (2026-12-15).
PERSON_TAUGLICHKEITEN = (
    TauglichkeitKind("AGT_UEBUNG", "AGT Übung", "25", AS_UEBUNG),  # Einsatzübung unter Atemschutz
    TauglichkeitKind("G26_3", "G26.3", "1761"),  # Eignungsuntersuchung von Atemschutzgeräteträgern
    TauglichkeitKind("AGT_STRECKE", "AGT Strecke", "42", AS_BELASTUNG),  # jährliche Belastungsübung
    TauglichkeitKind("EINWEISUNGSFAHRT", "Einweisungsfahrt", "1035", vehicle=True),
)
#: The Rolle value of the one with a vehicle.
EINWEISUNG_ROLE = next(k.code for k in PERSON_TAUGLICHKEITEN if k.vehicle)


@dataclass(frozen=True)
class Topic:
    dienstart: str
    thema: str

    @property
    def key(self) -> str:
        return f"{self.dienstart}{TOPIC_SEP}{self.thema}"

    @property
    def label(self) -> str:
        return f"{self.dienstart} – {self.thema}"


def sorted_topics(topics: Iterable[Topic]) -> list[Topic]:
    return sorted(topics, key=lambda t: (t.dienstart.casefold(), t.thema.casefold()))


def is_report_abteilung(name: str) -> bool:
    return name.startswith(REPORT_ABTEILUNGEN)


def is_youth(abteilung: str) -> bool:
    """Jugend- and Kinderfeuerwehr have Betreuer."""
    return abteilung.startswith(YOUTH_ABTEILUNGEN)


def staff_gruppe(abteilung: str) -> str:
    """The Zug/Gruppe of the Ausbilder/Betreuer of a youth Abteilung, "" for the others."""
    return next((g for prefix, g in STAFF_GRUPPEN.items() if abteilung.startswith(prefix)), "")


def has_modules(abteilung: str) -> bool:
    """Only reports of the Einsatzabteilung carry Ausbildungsmodule."""
    return abteilung.startswith(MODULE_ABTEILUNGEN)


def max_modules(beginn: dt.datetime, ende: dt.datetime) -> int:
    """Modules a report of this duration may have: one per full 45 minutes, at least one."""
    minutes = int((ende - beginn).total_seconds() // 60)
    return min(MODULES_MAX, max(1, minutes // MODULE_MINUTES))


def split_time(beginn: dt.datetime, ende: dt.datetime, n: int) -> list[tuple[dt.datetime, dt.datetime]]:
    """The report's time divided into n equal, back-to-back slots (whole minutes)."""
    minutes = int((ende - beginn).total_seconds() // 60)
    bounds = [beginn + dt.timedelta(minutes=round(i * minutes / n)) for i in range(n)] + [ende]
    return list(itertools.pairwise(bounds))


def split_duration(hhmm: str, n: int) -> list[str]:
    """A Vor-/Nachbereitungszeit ("hh:mm") divided over n entries; the parts add up to it.

    Leftover minutes go to the first entries. A part of 0 minutes is "" (left empty)."""
    if not hhmm or n < 1:
        return [""] * max(n, 0)
    h, m = hhmm.split(":")
    total = int(h) * 60 + int(m)
    parts = [total // n + (1 if i < total % n else 0) for i in range(n)]
    return [f"{p // 60:02d}:{p % 60:02d}" if p else "" for p in parts]


def has_person_tauglichkeiten(abteilung: str) -> bool:
    """Only the Einsatzabteilung offers AGT Übung, G26.3 and AGT Strecke."""
    return abteilung.startswith(PERSON_TAUGLICHKEIT_ABTEILUNGEN)


def roles_for(abteilung: str) -> tuple[Choice, ...]:
    """The Rolle dropdown: the roles, then the Tauglichkeiten of single people."""
    codes = [ROLE_PARTICIPANT, ROLE_TRAINER] + ([ROLE_CARER] if is_youth(abteilung) else [])
    kinds = PERSON_TAUGLICHKEITEN if has_person_tauglichkeiten(abteilung) else ()
    return (tuple(Choice(c, ROLE_LABELS[c]) for c in codes)
            + tuple(Choice(k.code, k.label) for k in kinds))


@dataclass(frozen=True)
class Member:
    """A person that can be added to a report (from feueron's person picker)."""
    id: str
    vorname: str
    nachname: str
    geburt: dt.date | None = None

    @property
    def name(self) -> str:
        return f"{self.vorname} {self.nachname}".strip()

    @property
    def entry_label(self) -> str:
        """How feueron lists the person inside a report ("Nachname, Vorname")."""
        return f"{self.nachname}, {self.vorname}"


@dataclass(frozen=True)
class ReportOptions:
    """Everything the form offers that does not depend on the Abteilung."""
    fwk: str  # feueron's id of the user's organisation unit (e.g. Ortsfeuerwehr)
    organisation: str
    abteilungen: tuple[Choice, ...]
    abteilung: str  # preselected by feueron
    arten: tuple[Choice, ...]
    module: tuple[Choice, ...]
    lerneinheiten: tuple[Choice, ...]
    vehicles: tuple[Choice, ...] = ()
    places: tuple[Choice, ...] = ()
    verfasser: str = ""
    #: The Feuerwehren the pickers can search (value: fwk), from feueron's chooser. More than
    #: one (a Samtgemeinde login): vehicles and people are loaded per Feuerwehr when asked for.
    feuerwehren: tuple[Choice, ...] = ()

    @property
    def per_feuerwehr(self) -> bool:
        return len(self.feuerwehren) > 1

    def feuerwehr(self, fwk: str) -> Choice | None:
        return next((f for f in self.feuerwehren if f.value == fwk), None)

    @property
    def report_abteilungen(self) -> tuple[Choice, ...]:
        """The Abteilungen a report can be written for (see REPORT_ABTEILUNGEN)."""
        return tuple(c for c in self.abteilungen if is_report_abteilung(c.value))

    @property
    def default_abteilung(self) -> str:
        allowed = self.report_abteilungen
        if any(c.value == self.abteilung for c in allowed):
            return self.abteilung
        return allowed[0].value if allowed else ""


@dataclass(frozen=True)
class Staff:
    """An Ausbilder or Betreuer of the report, with their Vor-/Nachbereitungszeit ("h:mm")."""
    member: Member
    role: str  # ROLE_TRAINER or ROLE_CARER
    vorbereitung: str = ""

    @property
    def role_label(self) -> str:
        return ROLE_LABELS[self.role]

    @property
    def title(self) -> str:
        return f"{self.role_label} {self.member.name}"


@dataclass(frozen=True)
class PersonTauglichkeit:
    """A Teilnehmer with a Tauglichkeit of their own (AGT Übung, ...)."""
    member: Member
    kind: TauglichkeitKind
    minutes: str = ""  # time under breathing apparatus, only with kind.atemschutz
    vehicle: str = ""  # the vehicle's name, only with kind.vehicle

    @property
    def title(self) -> str:
        on = f" ({self.vehicle})" if self.vehicle else ""
        return f"{self.kind.label} {self.member.name}{on}"


@dataclass(frozen=True)
class ModuleSlot:
    """One Ausbildungsmodul of a report, with its share of the report's time."""
    modul: str  # feueron's id of the Ausbildungsmodul
    label: str
    lerneinheit: str  # Art der Lerneinheit (THEORIE, PRAXIS, ...)
    beginn: dt.datetime
    ende: dt.datetime
    lerneinheit_label: str = ""  # as feueron shows it ("Praxis")


@dataclass(frozen=True)
class VehicleUse:
    id: str
    label: str
    km: str = ""


@dataclass(frozen=True)
class ReportDraft:
    """A validated report, ready to be entered into feueron."""
    abteilung: str
    beginn: dt.datetime
    ende: dt.datetime
    topic: Topic
    art: str = ""
    place_id: str = ""
    objekt: str = ""
    plz: str = ""
    ort: str = ""
    strasse: str = ""
    hausnr: str = ""
    modules: tuple[ModuleSlot, ...] = ()
    vehicles: tuple[VehicleUse, ...] = ()
    persons: tuple[Member, ...] = ()
    staff: tuple[Staff, ...] = ()
    kurzbericht: str = ""
    vorkommnisse: str = ""
    verfasser: str = ""
    #: "Erlangte Tauglichkeit" for everyone in the report (value = feueron's id), or None
    tauglichkeit: Choice | None = None
    #: Teilnehmer with a Tauglichkeit of their own; none of them when `tauglichkeit` is set
    person_tauglichkeiten: tuple[PersonTauglichkeit, ...] = ()

    @property
    def trainer(self) -> Member | None:
        """The first Ausbilder: "Ausgebildet durch" of the participants' Lerneinheiten."""
        return next((s.member for s in self.staff if s.role == ROLE_TRAINER), None)

    def role_of(self, member_id: str) -> Staff | None:
        return next((s for s in self.staff if s.member.id == member_id), None)


@dataclass(frozen=True)
class ReportResult:
    """Outcome of entering a report: its number and the parts that could not be entered."""
    number: str
    missing: tuple[str, ...] = ()
    session_ended: bool = False  # feueron's session ended while entering the report



# --- a report's entries, as feueron's grids list them ------------------------------------

@dataclass(frozen=True)
class ReportEntry:
    """A person entry of a report, as listed in the grid of feueron's Personen page."""
    id: str
    label: str  # "Nachname, Vorname"
    funktion: str = ""  # "Teilnehmer", "Ausbilder/Leiter", "Betreuer"
    lerneinheiten: str = ""  # "<Modul>: <Art>", empty without a Lerneinheit
    zeiten: str = ""  # "dd.mm.yyyy hh:mm - dd.mm.yyyy hh:mm", or "wie Bericht..."
    vorbereitung: str = ""  # "hh:mm"
    tauglichkeit: str = ""  # "Erlangte Tauglichkeit", as feueron names it
    unter_as: str = ""  # "Ja" when the entry is on the Atemschutz page

    @property
    def number(self) -> int:
        return int(self.id)



@dataclass(frozen=True)
class AsEntry:
    """An entry of the report's Atemschutz page."""
    id: str
    label: str  # "Nachname, Vorname"
    minutes: str = ""
    taetigkeit: str = ""



#: How the grids show a ticked box (e.g. "unterAs").
GRID_YES = "Ja"

#: How the grid names the roles (feueron's Ausbildertätigkeit), "" = Teilnehmer.
GRID_FUNKTION = {ROLE_PARTICIPANT: "Teilnehmer", ROLE_TRAINER: "Ausbilder", ROLE_CARER: "Betreuer"}
