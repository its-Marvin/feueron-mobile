"""Dienstbericht (service report): choices, input validation and parsing of feueron's pages.

Pure functions only (no I/O), so this is tested without a browser. The
Playwright side (filling feueron's wizard) lives in client.py.

feueron spreads a report over several pages (Eröffnung, Fahrzeuge, Personen,
Abschluss). The app asks for everything on one mobile form and only offers what
matters for a normal service evening; feueron's remaining fields keep their
defaults (Ebene örtlich, Kategorie Dienstveranstaltung, not kostenpflichtig, ...).
"""
from __future__ import annotations

import datetime as dt
import html
import itertools
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

from .. import localtime
from .selectors import AS_BELASTUNG, AS_UEBUNG, DBU_NR_TEXT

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


#: As the owner chose them (2026-12-15).
PERSON_TAUGLICHKEITEN = (
    TauglichkeitKind("AGT_UEBUNG", "AGT Übung", "25", AS_UEBUNG),  # Einsatzübung unter Atemschutz
    TauglichkeitKind("G26_3", "G26.3", "1761"),  # Eignungsuntersuchung von Atemschutzgeräteträgern
    TauglichkeitKind("AGT_STRECKE", "AGT Strecke", "42", AS_BELASTUNG),  # jährliche Belastungsübung
    TauglichkeitKind("EINWEISUNGSFAHRT", "Einweisungsfahrt", "1035"),
)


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
    def title(self) -> str:
        return f"{ROLE_LABELS[self.role]} {self.member.name}"


@dataclass(frozen=True)
class PersonTauglichkeit:
    """A Teilnehmer with a Tauglichkeit of their own (AGT Übung, ...)."""
    member: Member
    kind: TauglichkeitKind
    minutes: str = ""  # time under breathing apparatus, only with kind.atemschutz

    @property
    def title(self) -> str:
        return f"{self.kind.label} {self.member.name}"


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


# --- formatting for feueron's form fields -------------------------------------

def de_date(d: dt.date) -> str:
    return d.strftime("%d.%m.%Y")


def de_time(t: dt.datetime) -> str:
    return t.strftime("%H:%M")


# --- validation ---------------------------------------------------------------

def clean_text(raw: str | None, limit: int, multiline: bool = False) -> str:
    """NFC, no control characters (newlines only where allowed), trimmed."""
    if not raw:
        return ""
    text = unicodedata.normalize("NFC", raw).replace("\r\n", "\n").replace("\r", "\n")
    keep = {"\n"} if multiline else set()
    text = "".join(ch if ch in keep or unicodedata.category(ch)[0] != "C" else " " for ch in text)
    if multiline:
        text = "\n".join(" ".join(line.split()) for line in text.split("\n"))
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
    else:
        text = " ".join(text.split())
    return text[:limit]


def _parse_date(raw: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _parse_time(raw: str) -> dt.time | None:
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", raw.strip())
    return dt.time(int(m.group(1)), int(m.group(2))) if m else None


def parse_duration(raw: str) -> str | None:
    """Vor-/Nachbereitungszeit as feueron takes it ("hh:mm"); "" when empty, None when invalid.

    Accepts "1:30", "01:30", "1,5"/"1.5" (hours) and plain minutes ("90").
    """
    text = raw.strip()
    if not text:
        return ""
    if m := re.fullmatch(r"(\d{1,2}):([0-5]\d)", text):
        minutes = int(m.group(1)) * 60 + int(m.group(2))
    elif m := re.fullmatch(r"(\d{1,2})[,.](\d{1,2})", text):
        minutes = round(float(f"{m.group(1)}.{m.group(2)}") * 60)
    elif text.isdigit() and len(text) <= 4:
        minutes = int(text)
    else:
        return None
    if minutes > VORBEREITUNG_MAX_MINUTES:
        return None
    return "" if minutes == 0 else f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_minutes(raw: str) -> str:
    """Time under breathing apparatus as feueron takes it (whole minutes, "20");
    "" when empty or invalid. Accepts what parse_duration accepts ("20" = 20 minutes)."""
    hhmm = parse_duration(raw)
    if not hhmm:
        return ""
    h, m = hhmm.split(":")
    return str(int(h) * 60 + int(m))


def validate_draft(
    get: Callable[[str], str],
    getlist: Callable[[str], list[str]],
    options: ReportOptions,
    topics: Iterable[Topic],
    members: Iterable[Member],
    today: dt.date | None = None,
    tauglichkeiten: Iterable[Choice] = (),
) -> tuple[ReportDraft | None, dict[str, str]]:
    """Check the submitted form against what feueron offers. Returns (draft, errors).

    `tauglichkeiten`: the configured choices for "Tauglichkeit für alle". A person gets one
    Tauglichkeit only: that one, or one of their own (PERSON_TAUGLICHKEITEN)."""
    today = today or localtime.today()
    errors: dict[str, str] = {}

    abteilung = get("abteilung")
    if abteilung not in {c.value for c in options.report_abteilungen}:
        errors["abteilung"] = "Bitte eine Abteilung wählen."

    datum = _parse_date(get("datum"))
    earliest = dt.date(today.year - 5, today.month, min(today.day, 28 if today.month == 2 else 31))
    if datum is None or not (earliest <= datum <= today + dt.timedelta(days=366)):
        errors["datum"] = "Bitte ein gültiges Datum angeben."
    von, bis = _parse_time(get("beginn")), _parse_time(get("ende"))
    if von is None:
        errors["beginn"] = "Bitte die Uhrzeit für den Beginn angeben (hh:mm)."
    if bis is None:
        errors["ende"] = "Bitte die Uhrzeit für das Ende angeben (hh:mm)."
    beginn = ende = None
    if datum and von and bis:
        beginn = dt.datetime.combine(datum, von)
        ende = dt.datetime.combine(datum, bis)
        if ende <= beginn:  # e.g. 19:00–01:00: the service ended after midnight
            ende += dt.timedelta(days=1)
        if ende - beginn > dt.timedelta(hours=REPORT_HOURS_MAX):
            errors["ende"] = (f"Der Dienst wäre länger als {REPORT_HOURS_MAX} Stunden. "
                              "Bitte Beginn und Ende prüfen.")

    topic_by_key = {t.key: t for t in topics}
    topic = topic_by_key.get(get("thema"))
    if topic is None:
        errors["thema"] = "Bitte Dienstart und Thema wählen."

    art = get("art")
    if art and art not in {c.value for c in options.arten}:
        errors["art"] = "Ungültige Art."

    place_id = get("ort_id")
    if place_id and place_id not in {c.value for c in options.places}:
        errors["ort_id"] = "Ungültiger Ort."
    plz = get("plz").strip()
    if plz and not (plz.isdigit() and len(plz) <= PLZ_MAX):
        errors["plz"] = "Die PLZ besteht nur aus Ziffern."

    chosen_modules: list[tuple[str, str]] = []  # (modul, lerneinheit)
    module_label = {c.value: c.label for c in options.module}
    art_label = {c.value: c.label for c in options.lerneinheiten}
    if has_modules(abteilung):  # the other Abteilungen have no modules: their fields are ignored
        art_values = {c.value for c in options.lerneinheiten}
        default_art = options.lerneinheiten[0].value if options.lerneinheiten else ""
        for i in range(1, MODULES_MAX + 1):
            modul = get(f"modul_{i}")
            if not modul:
                continue
            if modul not in module_label:
                errors[f"modul_{i}"] = "Ungültiges Ausbildungsmodul."
                continue
            if any(modul == m for m, _ in chosen_modules):
                errors[f"modul_{i}"] = "Dieses Modul ist schon gewählt."
                continue
            lerneinheit = get(f"lerneinheit_{i}") or default_art
            if lerneinheit not in art_values:
                errors[f"lerneinheit_{i}"] = "Ungültige Art der Lerneinheit."
                continue
            chosen_modules.append((modul, lerneinheit))
        if beginn and ende and len(chosen_modules) > (limit := max_modules(beginn, ende)):
            errors["module"] = (f"Für diese Dauer {'ist' if limit == 1 else 'sind'} höchstens "
                                f"{limit} {'Modul' if limit == 1 else 'Module'} möglich "
                                f"(je mindestens {MODULE_MINUTES} Minuten).")

    vehicle_by_id = {c.value: c for c in options.vehicles}
    vehicles: list[VehicleUse] = []
    for vid in dict.fromkeys(getlist("fahrzeug")):
        if vid not in vehicle_by_id:
            errors["fahrzeug"] = "Ungültiges Fahrzeug."
            continue
        km = get(f"km_{vid}").strip()
        if km and not (km.isdigit() and len(km) <= KM_MAX):
            errors[f"km_{vid}"] = "Kilometer als ganze Zahl angeben."
        vehicles.append(VehicleUse(vid, vehicle_by_id[vid].label, km.lstrip("0") or ("0" if km else "")))
    if len(vehicles) > VEHICLES_MAX:
        errors["fahrzeug"] = "Zu viele Fahrzeuge."

    tauglichkeit = None
    if raw := get("tauglichkeit"):
        tauglichkeit = next((c for c in tauglichkeiten if c.value == raw), None)
        if tauglichkeit is None:
            errors["tauglichkeit"] = "Ungültige Tauglichkeit."

    member_by_id = {m.id: m for m in members}
    allowed_roles = {c.value for c in roles_for(abteilung)}
    kinds = {k.code: k for k in PERSON_TAUGLICHKEITEN}
    persons: list[Member] = []
    staff: list[Staff] = []
    own: list[PersonTauglichkeit] = []
    for pid in dict.fromkeys(getlist("person")):
        member = member_by_id.get(pid)
        if member is None:
            errors["person"] = "Ungültige Person."
            continue
        persons.append(member)
        role = get(f"rolle_{pid}") or ROLE_PARTICIPANT
        if role not in allowed_roles:
            errors[f"rolle_{pid}"] = "Ungültige Rolle."
            continue
        if kind := kinds.get(role):  # a Teilnehmer with a Tauglichkeit of their own
            if tauglichkeit is not None:
                errors[f"rolle_{pid}"] = ("Nur eine Tauglichkeit pro Person: die „Tauglichkeit "
                                          "für alle“ ist schon gewählt.")
                continue
            minutes = ""
            if kind.atemschutz:
                minutes = parse_minutes(get(f"vn_{pid}"))
                if not minutes:
                    errors[f"vn_{pid}"] = "Zeit unter Atemschutz angeben, z. B. 20 (Minuten) oder 0:20."
                    continue
            own.append(PersonTauglichkeit(member, kind, minutes))
            continue
        if role == ROLE_PARTICIPANT:
            continue
        vorbereitung = parse_duration(get(f"vn_{pid}"))
        if vorbereitung is None:
            errors[f"vn_{pid}"] = "Zeit als h:mm angeben, z. B. 0:30."
            continue
        staff.append(Staff(member, role, vorbereitung))
    if len(persons) > PERSONS_MAX:
        errors["person"] = "Zu viele Personen."
    if is_youth(abteilung) and not any(s.role == ROLE_TRAINER for s in staff):
        errors["ausbilder"] = "Für Jugend- und Kinderfeuerwehr ist mindestens ein Ausbilder nötig."

    if errors or beginn is None or ende is None or topic is None:
        return None, errors
    has_place = bool(place_id)
    return ReportDraft(
        abteilung=abteilung, beginn=beginn, ende=ende, topic=topic, art=art,
        place_id=place_id,
        objekt="" if has_place else clean_text(get("objekt"), SHORT_MAX),
        plz="" if has_place else plz,
        ort="" if has_place else clean_text(get("ort"), SHORT_MAX),
        strasse="" if has_place else clean_text(get("strasse"), SHORT_MAX),
        hausnr="" if has_place else clean_text(get("hausnr"), 10),
        modules=tuple(ModuleSlot(m, module_label[m], le, start, end, art_label.get(le, ""))
                      for (m, le), (start, end)
                      in zip(chosen_modules, split_time(beginn, ende, len(chosen_modules) or 1), strict=False)),
        vehicles=tuple(vehicles), persons=tuple(persons), staff=tuple(staff),
        kurzbericht=clean_text(get("kurzbericht"), TEXT_MAX, multiline=True),
        vorkommnisse=clean_text(get("vorkommnisse"), TEXT_MAX, multiline=True),
        verfasser=clean_text(get("verfasser"), VERFASSER_MAX),
        tauglichkeit=tauglichkeit, person_tauglichkeiten=tuple(own),
    ), {}


# --- parsing feueron's pages ---------------------------------------------------

class _FormParser(HTMLParser):
    """Collects <select> options and <input> values of a page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.selects: dict[str, list[tuple[str, str, bool]]] = {}
        self.inputs_by_name: dict[str, str] = {}
        self.inputs_by_id: dict[str, str] = {}
        self._select: str | None = None
        self._option: list | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "select" and a.get("name"):
            self._select = a["name"]
            self.selects.setdefault(self._select, [])
        elif tag == "option" and self._select is not None:
            self._close_option()
            self._option = [a.get("value"), [], "selected" in a]
        elif tag == "input":
            if a.get("name"):
                self.inputs_by_name.setdefault(a["name"], a.get("value", ""))
            if a.get("id"):
                self.inputs_by_id.setdefault(a["id"], a.get("value", ""))

    def handle_data(self, data: str) -> None:
        if self._option is not None:
            self._option[1].append(data)

    def _close_option(self) -> None:
        if self._option is not None and self._select is not None:
            value, text, selected = self._option
            label = " ".join("".join(text).split())
            self.selects[self._select].append((label if value is None else value, label, selected))
        self._option = None

    def handle_endtag(self, tag: str) -> None:
        if tag == "option":
            self._close_option()
        elif tag == "select":
            self._close_option()
            self._select = None


def parse_form(page_html: str) -> _FormParser:
    parser = _FormParser()
    parser.feed(page_html)
    parser.close()
    return parser


def _choices(form: _FormParser, name: str, keep_empty: bool = False) -> tuple[Choice, ...]:
    return tuple(Choice(v, label) for v, label, _ in form.selects.get(name, [])
                 if keep_empty or v.strip())


def _selected(form: _FormParser, name: str) -> str:
    options = form.selects.get(name, [])
    for value, _, selected in options:
        if selected:
            return value
    return options[0][0] if options else ""


def options_from_new_form(page_html: str) -> ReportOptions | None:
    """Read the choices from feueron's "new report" page; None if it is not that page."""
    form = parse_form(page_html)
    if "dbuAbteilung" not in form.selects or "fwk" not in form.inputs_by_name:
        return None
    lerneinheiten = _choices(form, "selectedLerneinheitArt") or tuple(
        Choice(v, label) for v, label in DEFAULT_LERNEINHEITEN)
    return ReportOptions(
        fwk=form.inputs_by_name["fwk"],
        organisation=form.inputs_by_id.get("fwkName", ""),
        abteilungen=_choices(form, "dbuAbteilung"),
        abteilung=_selected(form, "dbuAbteilung"),
        arten=_choices(form, "dbuArt"),
        module=_choices(form, "selectedAusbildungsmodulId"),
        lerneinheiten=lerneinheiten,
    )


_TOPIC_ROW = re.compile(r"""select\(\s*'((?:[^'\\]|\\.)*)'\s*,\s*'((?:[^'\\]|\\.)*)'\s*\)""")


def _js_uri_decode(text: str) -> str:
    """Like JavaScript's decodeURIComponent (no "+" to space)."""
    from urllib.parse import unquote
    return unquote(text.replace("\\'", "'"))


def topics_from_menu(page_html: str) -> tuple[Topic, ...]:
    """Dienstart/Thema pairs of feueron's kombimenu popup, in feueron's order."""
    seen: dict[str, Topic] = {}
    for m in _TOPIC_ROW.finditer(html.unescape(page_html)):
        dienstart = _js_uri_decode(m.group(1)).strip()
        thema = _js_uri_decode(m.group(2)).strip()
        if dienstart and thema:
            t = Topic(dienstart, thema)
            seen.setdefault(t.key, t)
    return tuple(seen.values())


def _rows(data: Any) -> list[dict]:
    rows = data.get("rows") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _id(row: dict) -> str:
    value = str(row.get("id", "")).strip()
    return value if value.isdigit() and len(value) <= 12 else ""


def _text(value: Any) -> str:
    return " ".join(str(value).split()) if value not in (None, "") else ""


def members_from_json(data: Any) -> tuple[Member, ...]:
    """Rows of the person picker: {nachname, vorname, geburt, id}, sorted by name."""
    out = []
    for r in _rows(data):
        if not _id(r):
            continue
        born = None
        raw = _text(r.get("geburt"))[:10]
        if raw:
            try:
                born = dt.date.fromisoformat(raw)
            except ValueError:
                born = None
        out.append(Member(_id(r), _text(r.get("vorname")), _text(r.get("nachname")), born))
    return tuple(sorted(out, key=lambda m: (m.nachname.casefold(), m.vorname.casefold(), m.id)))


def vehicles_from_json(data: Any) -> tuple[Choice, ...]:
    """Rows of the vehicle picker: {listCaption, typBezeichnung, id}."""
    out = [Choice(_id(r), _text(r.get("listCaption")) or _text(r.get("typBezeichnung")))
           for r in _rows(data) if _id(r)]
    return tuple(sorted(out, key=lambda c: c.label.casefold()))


def places_from_json(data: Any) -> tuple[Choice, ...]:
    """Rows of the address picker: {name1, fwk: {label}, id}."""
    out = []
    for r in _rows(data):
        if not _id(r) or not _text(r.get("name1")):
            continue
        fwk = r.get("fwk")
        owner = _text(fwk.get("label")) if isinstance(fwk, dict) else ""
        out.append(Choice(_id(r), _text(r.get("name1")) + (f" ({owner})" if owner else "")))
    return tuple(sorted(out, key=lambda c: c.label.casefold()))


def entry_ids_by_label(page_html: str) -> dict[str, list[str]]:
    """Person entries of a report on feueron's Personen page: "Nachname, Vorname" -> entry ids."""
    out: dict[str, list[str]] = {}
    for value, label, _ in parse_form(page_html).selects.get("selectedAusbildungsleiterId", []):
        if value.isdigit():
            out.setdefault(label, []).append(value)
    return out


@dataclass(frozen=True)
class Entry:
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


def entries_from_grid(data: Any) -> tuple[list[Entry], int]:
    """Entries of one page of the Personen grid and the grid's total number of rows."""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise ValueError("unexpected grid data")
    out = []
    for row in data["rows"]:
        if not isinstance(row, dict) or not str(row.get("id", "")).isdigit():
            continue
        out.append(Entry(
            id=str(row["id"]), label=" ".join(str(row.get("person") or "").split()),
            funktion=str(row.get("funktion") or ""),
            lerneinheiten=" ".join(str(row.get("lerneinheiten") or "").split()),
            zeiten=" ".join(str(row.get("zeiten") or "").split()),
            vorbereitung=str(row.get("dauerVorNachbereitung") or ""),
            tauglichkeit=" ".join(str(row.get("erlangteTauglichkeit") or "").split()),
            unter_as=str(row.get("unterAs") or "")))
    total = str(data.get("totalrows"))
    return out, int(total) if total.isdigit() else len(out)


@dataclass(frozen=True)
class AsEntry:
    """An entry of the report's Atemschutz page."""
    id: str
    label: str  # "Nachname, Vorname"
    minutes: str = ""
    taetigkeit: str = ""


def as_entries_from_grid(data: Any) -> tuple[list[AsEntry], int]:
    """Entries of one page of the Atemschutz grid and the grid's total number of rows."""
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise ValueError("unexpected grid data")
    out = [AsEntry(id=str(row["id"]), label=" ".join(str(row.get("person") or "").split()),
                   minutes=str(row.get("einsUaMin") or "").strip(),
                   taetigkeit=" ".join(str(row.get("tatigkeit") or "").split()))
           for row in data["rows"]
           if isinstance(row, dict) and str(row.get("id", "")).isdigit()]
    total = str(data.get("totalrows"))
    return out, int(total) if total.isdigit() else len(out)


def first_entries(entries: Iterable[Entry], persons: Iterable[Member]) -> list[Entry]:
    """One entry per person: the oldest (with modules, the first module's).

    Entries only carry the name: for people with the same name, as many entries as there
    are such people."""
    wanted = Counter(p.entry_label for p in persons)
    out: list[Entry] = []
    for e in sorted(entries, key=lambda e: e.number):
        if wanted[e.label] > 0:
            wanted[e.label] -= 1
            out.append(e)
    return out


def grid_times(beginn: dt.datetime, ende: dt.datetime) -> str:
    """How the grid shows an entry's own times."""
    return f"{de_date(beginn)} {de_time(beginn)} - {de_date(ende)} {de_time(ende)}"


#: How the grids show a ticked box (e.g. "unterAs").
GRID_YES = "Ja"

#: How the grid names the roles (feueron's Ausbildertätigkeit), "" = Teilnehmer.
GRID_FUNKTION = {ROLE_PARTICIPANT: "Teilnehmer", ROLE_TRAINER: "Ausbilder", ROLE_CARER: "Betreuer"}


def entry_is_done(entry: Entry, slot: ModuleSlot, role: str, vorbereitung: str = "") -> bool:
    """True when feueron lists the entry with the module, its time slot, the role and
    (when one is given) the Vor-/Nachbereitungszeit."""
    # the grid shows "<Modul>: <Art>" (verified with "Theorie"); the Art must match too
    lerneinheit = entry.lerneinheiten.casefold()
    if slot.lerneinheit_label:
        matches = lerneinheit == f"{slot.label}: {slot.lerneinheit_label}".casefold()
    else:  # Art label unknown: the module at least
        matches = lerneinheit.startswith(slot.label.casefold())
    return (matches
            and entry.zeiten == grid_times(slot.beginn, slot.ende)
            and entry.funktion.startswith(GRID_FUNKTION[role])
            and (not vorbereitung or entry.vorbereitung == vorbereitung))


def _page_text(page_html: str) -> str:
    text = re.sub(r"<script\b.*?</script>|<style\b.*?</style>", " ", page_html, flags=re.S | re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _text_blocks(page_html: str) -> list[str]:
    """The page's text, one entry per element (whitespace normalised, empty ones dropped)."""
    text = re.sub(r"<script\b.*?</script>|<style\b.*?</style>", "<>", page_html, flags=re.S | re.I)
    blocks = (" ".join(html.unescape(part).split()) for part in re.split(r"<[^>]*>", text))
    return [b for b in blocks if b]


def _shows_value(blocks: list[str], label: str, value: str) -> bool:
    """True when an element reading `label` is followed by elements reading exactly `value`
    (one element, or several such as date and time)."""
    value = " ".join(value.split())
    for i, block in enumerate(blocks):
        if block != label:
            continue
        seen = ""
        for following in blocks[i + 1:]:
            seen = f"{seen} {following}" if seen else following
            if seen == value:
                return True
            if not value.startswith(seen + " "):
                break
    return False


def shows_report(page_html: str, draft: ReportDraft) -> bool:
    """True when feueron's report page (read mode) shows this draft's times, Dienstart and Thema.

    Used to find the report again after feueron crashed on the page that follows its save.
    Every value must match completely: a report whose Thema only starts the same is another one."""
    blocks = _text_blocks(page_html)
    return all(_shows_value(blocks, label, value) for label, value in (
        ("Beginn:", f"{de_date(draft.beginn)} {de_time(draft.beginn)}"),
        ("Ende:", f"{de_date(draft.ende)} {de_time(draft.ende)}"),
        ("Dienstart:", draft.topic.dienstart), ("Thema:", draft.topic.thema)))


def report_number(page_html: str) -> str:
    """The report's number ("2026-41") from its edit inputs or, in read mode, from the page text."""
    form = parse_form(page_html)
    year = form.inputs_by_name.get("berichtnrJahr", "").strip()
    number = form.inputs_by_name.get("berichtnr", "").strip()
    if year.isdigit() and number.isdigit():
        return f"{year}-{number}"
    m = re.search(DBU_NR_TEXT, _page_text(page_html))
    return f"{m.group(1)}-{m.group(2)}" if m else ""
