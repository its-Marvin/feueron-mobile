"""Dienstbericht: checking the submitted form against what feueron offers."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Callable, Iterable

from ... import localtime
from ..tauglichkeiten import einweisung_vehicle, vehicle_auflagen
from .models import (
    KM_MAX,
    MODULE_MINUTES,
    MODULES_MAX,
    PERSON_TAUGLICHKEITEN,
    PERSONS_MAX,
    PLZ_MAX,
    REPORT_HOURS_MAX,
    ROLE_PARTICIPANT,
    ROLE_TRAINER,
    SHORT_MAX,
    TEXT_MAX,
    VEHICLES_MAX,
    VERFASSER_MAX,
    VORBEREITUNG_MAX_MINUTES,
    Choice,
    Member,
    ModuleSlot,
    PersonTauglichkeit,
    ReportDraft,
    ReportOptions,
    Staff,
    Topic,
    VehicleUse,
    has_modules,
    is_youth,
    max_modules,
    roles_for,
    split_time,
)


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


def _digits(text: str) -> bool:
    """Only 0-9: isdigit() alone also takes "²", which int() refuses, and digits of other scripts."""
    return text.isascii() and text.isdigit()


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

    Accepts "1:30", "01:30", "1,5"/"1.5" (hours) and plain minutes ("90"). "1.30" is refused:
    meant as 1:30 or as 1.3 hours, nobody can tell.
    """
    text = raw.strip()
    if not text:
        return ""
    if m := re.fullmatch(r"(\d{1,2}):([0-5]\d)", text):
        minutes = int(m.group(1)) * 60 + int(m.group(2))
    elif m := re.fullmatch(r"(\d{1,2})[,.](\d)", text):
        minutes = round(float(f"{m.group(1)}.{m.group(2)}") * 60)
    elif _digits(text) and len(text) <= 4:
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
    if plz and not (_digits(plz) and len(plz) <= PLZ_MAX):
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
        if km and not (_digits(km) and len(km) <= KM_MAX):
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
            vehicle = ""
            if kind.vehicle:  # one of the vehicles ticked in this report
                use = next((v for v in vehicles if v.id == get(f"fzg_{pid}")), None)
                if use is None or not einweisung_vehicle(use.label):
                    errors[f"fzg_{pid}"] = ("Fahrzeug der Einweisungsfahrt wählen: eines der "
                                            "Fahrzeuge dieses Berichts.")
                    continue
                vehicle = vehicle_auflagen(use.label)
            own.append(PersonTauglichkeit(member, kind, minutes, vehicle))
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
    if not persons and "person" not in errors:
        # feueron keeps both on the person entries: without people they would be lost silently
        if chosen_modules:
            errors["person"] = "Ausbildungsmodule werden bei den Personen eingetragen: bitte mindestens eine wählen."
        elif tauglichkeit is not None:
            errors["person"] = "Für die „Tauglichkeit für alle“ bitte mindestens eine Person wählen."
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
