"""Entering a Dienstbericht: walking through all of feueron's report pages in one go.

The first save creates the report in feueron. Every later step that fails leaves a saved
report: the result then carries its number and the parts that are missing.
"""
from __future__ import annotations

import contextlib
import dataclasses
import functools
import logging
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable

from playwright.async_api import Error as PlaywrightError

from ..localtime import de_date, de_time
from . import selectors as S
from .dienstbericht import (
    GRID_FUNKTION,
    GRID_YES,
    ROLE_PARTICIPANT,
    AsEntry,
    Member,
    ModuleSlot,
    PersonTauglichkeit,
    ReportDraft,
    ReportEntry,
    ReportResult,
    Staff,
    as_entries_from_grid,
    entries_from_grid,
    entry_ids_by_label,
    entry_is_done,
    first_entries,
    km_rows,
    options_from_new_form,
    parse_form,
    report_number,
    same_km,
    shows_report,
    shows_text,
    split_duration,
)
from .errors import AccessDenied, FeueronUnavailable, ReportNotSaved, SessionExpired
from .pages import FeueronPages, StepFailed, StepSkipped

log = logging.getLogger(__name__)

#: Progress of entering a report: (what happens now, steps done, steps in all).
Progress = Callable[[str, int, int], None]
#: One step after the first save: returns the parts it could not enter (or nothing).
Step = Callable[[], Awaitable[list[str] | None]]

# Rows of vehicles on feueron's Fahrzeuge page: [[km field name, row text, km], ...]
_VEHICLE_ROWS_JS = """
() => Array.from(document.querySelectorAll('input[name^="fl["][name$="].gefKm"]'))
  .map(i => [i.name, (i.closest('tr') || i).innerText.replace(/\\s+/g, ' ').trim(), i.value])
"""

_STEP_TITLES = {"Bearbeitung": "Bearbeitung beginnen", "Fahrzeuge": "Fahrzeuge eintragen",
                "Personen": "Personen eintragen", "Abschluss": "Abschluss eintragen"}


class _Tracker:
    """Counts the steps of entering a report for the progress page."""

    def __init__(self, report: Progress | None, total: int):
        self._report = report
        self.total = max(1, total)
        self.done = 0

    def say(self, text: str) -> None:
        if self._report:
            self._report(text, self.done, self.total)

    def step(self, n: int = 1) -> None:
        self.done = min(self.total, self.done + n)
        self.say("")


@dataclasses.dataclass(frozen=True)
class _EntryPlan:
    """What one person entry of one module must get."""
    id: str
    name: str
    role: str  # ROLE_PARTICIPANT, ROLE_TRAINER, ROLE_CARER
    vorbereitung: str  # "hh:mm" or ""
    trainer_entry: str  # "Ausgebildet durch": entry id, or ""


class ReportWizard:
    """Enters one report through feueron's wizard pages (the caller holds the page's lock)."""

    def __init__(self, pages: FeueronPages, draft: ReportDraft, progress: Progress | None = None):
        self.p = pages
        self.d = draft
        n = len(draft.modules)
        people = (n * (1 + len(draft.persons))) if n else (1 + len(draft.staff))
        people += 1 if draft.tauglichkeit and draft.persons else 0
        self.with_as = any(pt.kind.atemschutz for pt in draft.person_tauglichkeiten)
        people += len(draft.person_tauglichkeiten) + (1 if self.with_as else 0)
        self.track = _Tracker(progress, 4 + people)  # Eröffnung, Bearbeitung, Fahrzeuge, Abschluss

    async def run(self) -> ReportResult:
        self.track.say("Bericht wird angelegt")
        number = await self._save_first_page()
        self.track.step()
        # The other pages. A failure there leaves a saved report: report what is missing.
        # A step returns the parts it could not enter (or nothing), and moves the progress on.
        steps = self._steps()
        skipped: list[str] = []
        for i, (title, step) in enumerate(steps):
            ended = False
            try:
                self.track.say(_STEP_TITLES.get(title, f"{title} eintragen"))
                skipped += await step() or []
                if not title.startswith("Modul"):  # a module counts its own steps
                    self.track.step()
                continue
            except StepSkipped:
                skipped.append(title)
                continue
            except SessionExpired:
                ended = True
            except (StepFailed, PlaywrightError):  # PlaywrightError includes timeouts
                pass
            missing = tuple(skipped) + tuple(t for t, _ in steps[i:] if t != "Bearbeitung")
            log.warning("report step %d failed; %d part(s) missing", i, len(missing))
            if not ended:
                ended = await self.p.end_editing()
            return ReportResult(number, missing or ("Bearbeitung",), session_ended=ended)
        if skipped:
            log.warning("report entered; %d part(s) skipped", len(skipped))
        return ReportResult(number, tuple(skipped))

    async def _save_first_page(self) -> str:
        """Eröffnung: nothing exists in feueron until "save" succeeds. Returns the number."""
        d, p = self.d, self.p
        try:
            reopened = await p.open_new_report()
            if options_from_new_form(await p.content()) is None:
                raise AccessDenied()
            await p.submit(S.DBU_NEW, "dbuAbteilung", {"dbuAbteilung": d.abteilung}, S.DBU_NEW)
            if d.place_id:  # feueron fills in the address of the chosen object
                await p.submit(S.DBU_NEW, "search-selection",
                               {"adressIdLandDbu": d.place_id}, S.DBU_NEW)
            fields = {
                "eaVDat.date": de_date(d.beginn), "eaVDat.time": de_time(d.beginn),
                "eaBDat.date": de_date(d.ende), "eaBDat.time": de_time(d.ende),
                "dbuDienstart": d.topic.dienstart, "dbuThema": d.topic.thema, "dbuArt": d.art,
                "dbuBemerkung": d.kurzbericht,  # Kurzbericht also as the Bemerkung on page 1
                "artEinsatz": "E", "selectedVorlage": "",
                # No Lerneinheit on the first page (modules go on the person entries), as the
                # owner demonstrated; feueron presets "Art der Lerneinheit" there.
                "selectedAusbildungsmodulId": "", "selectedLerneinheitArt": "",
                "selectedPersonIdAusbilderLerneinheit": "",
            }
            if not d.place_id:
                fields.update({"db1EiObjName": d.objekt, "db1EiPlz": d.plz, "db1EiOrt": d.ort,
                               "db1EiStrasse": d.strasse, "db1EiHausnr": d.hausnr})
            try:
                await p.submit(S.DBU_NEW, "save", fields, S.DBU_MAIN)
            except StepFailed as exc:
                # A refused save shows the form again. Seen live: feueron saved the report and
                # answered the save with "Interner Fehler (Servlet/JSP)" (no form, same URL).
                # Like a user, open the Dienstbuch again: it shows the report used last.
                if (p.path().endswith(S.DBU_NEW)
                        and options_from_new_form(await p.content()) is not None):
                    raise
                await p.goto(S.DBU_START)
                # It may also be another one with the same times and Thema, reopened because
                # nothing was saved: only a report not seen before is this one. Numbers repeat
                # per Ortsfeuerwehr; then the user is asked to check once too often.
                page = await p.content()
                number = report_number(page)
                known = {"", p.last_read, *([reopened] if reopened is not None else [])}
                if (not (p.path().endswith(S.DBU_MAIN) and shows_report(page, d))
                        or number in known or reopened == ""):
                    await p.debug_dump("reopen")
                    raise StepFailed(exc.reason, uncertain=True) from None
                log.warning("feueron showed an error page after saving; report found again")
        except StepFailed as exc:
            if exc.uncertain:  # HTTP error or strange page after save: the report may exist
                raise FeueronUnavailable("unclear answer to save") from None
            raise ReportNotSaved(exc.reason) from None
        return report_number(await p.content())

    def _steps(self) -> list[tuple[str, Step]]:
        d = self.d
        steps: list[tuple[str, Step]] = [("Bearbeitung", self._step_edit_start)]
        steps.append(("Fahrzeuge", self._step_vehicles))
        if d.modules:  # one entry per person and module, each with its own times
            for i, slot in enumerate(d.modules):
                steps.append((f"Modul {i + 1} ({slot.label})",
                              functools.partial(self._step_module, i, slot)))
        else:
            steps.append(("Personen", self._step_persons))
            for st in d.staff:
                steps.append((st.title, functools.partial(self._step_staff, st)))
        if d.tauglichkeit and d.persons:
            steps.append((f"Tauglichkeit ({d.tauglichkeit.label})", self._step_tauglichkeit))
        under_as: list[PersonTauglichkeit] = []  # people whose entry reached the Atemschutz page
        for pt in d.person_tauglichkeiten:
            steps.append((pt.title,
                          functools.partial(self._step_person_tauglichkeit, pt, under_as)))
        if self.with_as:
            steps.append(("Atemschutz", functools.partial(self._step_atemschutz, under_as)))
        steps.append(("Abschluss", self._step_finish))
        return steps

    async def _entries(self) -> list[ReportEntry]:
        """The report's person entries, from the grid of the Personen page."""
        return await self.p.grid(S.DBU_MANNS, S.DBU_MANNS_LIST_PARAMS, entries_from_grid,
                                 "Personenliste")

    async def _as_entries(self) -> list[AsEntry]:
        """The entries of the report's Atemschutz page."""
        return await self.p.grid(S.DBU_AS, S.DBU_AS_LIST_PARAMS, as_entries_from_grid,
                                 "Atemschutzliste")

    async def _step_edit_start(self) -> None:
        await self.p.submit(S.DBU_MAIN, "ea-edit-start", {}, S.DBU_MAIN)

    async def _step_vehicles(self) -> list[str]:
        """Returns the vehicles whose kilometres feueron did not take ("Kilometer MTW")."""
        d, p = self.d, self.p
        wanted = [v for v in d.vehicles if v.km]
        fields: dict[str, str] = {}  # vehicle -> its km field
        await p.submit(S.DBU_MAIN, "fzg", {}, S.DBU_FZG)
        if d.vehicles:
            await p.submit(S.DBU_FZG, "search-selection",
                           {"selectionIds": ",".join(v.id for v in d.vehicles)}, S.DBU_FZG)
            rows = await p.page.evaluate(_VEHICLE_ROWS_JS)
            if len(rows) < len(d.vehicles):
                raise StepFailed("Fahrzeuge wurden nicht übernommen")
            fields = km_rows([(name, text) for name, text, _ in rows], [v.label for v in d.vehicles])
        sent = {fields[label]: v.km for v in wanted if (label := " ".join(v.label.split())) in fields}
        # the vehicles' times default to the report's times
        await p.submit(S.DBU_FZG, "manns", sent, S.DBU_MANNS)
        kept: set[str] = set()  # the vehicles whose km feueron shows when the page is opened again
        if sent:
            try:
                await p.submit(S.DBU_MANNS, "fzg", {}, S.DBU_FZG)
                rows = await p.page.evaluate(_VEHICLE_ROWS_JS)
                now = km_rows([(name, text) for name, text, _ in rows], [v.label for v in d.vehicles])
                shown = {name: value for name, _, value in rows}
                kept = {v.id for v in wanted if (label := " ".join(v.label.split())) in fields
                        and same_km(v.km, shown.get(now.get(label, ""), ""))}
                await p.submit(S.DBU_FZG, "manns", {}, S.DBU_MANNS)
            except (StepFailed, PlaywrightError):  # not read back: the other pages can still go on
                await p.goto(S.DBU_MANNS)
                if not p.path().endswith(S.DBU_MANNS):
                    raise StepFailed() from None
        return [f"Kilometer {v.label}" for v in wanted if v.id not in kept]

    async def _add_persons(self) -> None:
        await self.p.submit(S.DBU_MANNS, "search-selection", {
            "selectedTaetigkeit": "T",  # Teilnehmer; Ausbilder/Betreuer are changed afterwards
            "selectionIds": ",".join(p.id for p in self.d.persons),
        }, S.DBU_MANNS)

    async def _step_persons(self) -> None:
        """Reports without modules: every person once, with the report's times."""
        if not self.d.persons:
            return
        await self._add_persons()
        entries = entry_ids_by_label(await self.p.content())
        labels = Counter(p.entry_label for p in self.d.persons)
        if any(len(entries.get(label, [])) < n for label, n in labels.items()):
            raise StepFailed("Personen wurden nicht übernommen")

    async def _step_module(self, i: int, slot: ModuleSlot) -> list[str]:
        """Add every person once more and give the new entries this module and its time slot.

        Returns what could not be entered ("Modul 2: Max Mustermann")."""
        d, track = self.d, self.track
        n = len(d.modules)
        prefix = f"Modul {i + 1} von {n}" if n > 1 else "Modul"
        if not d.persons:
            track.step(1)
            return []
        track.say(f"{prefix}: Personen hinzufügen")
        before = {e.id for e in await self._entries()}
        await self._add_persons()
        new = [e for e in await self._entries() if e.id not in before]
        if len(new) != len(d.persons):
            raise StepFailed("Personen wurden nicht übernommen")
        track.step()

        # Entries only carry the name: people with the same name can't be told apart.
        by_label: dict[str, list[Member]] = defaultdict(list)
        for p in d.persons:
            by_label[p.entry_label].append(p)
        problems: list[str] = []
        trainer = d.trainer
        trainer_entry = ""
        if trainer and len(by_label[trainer.entry_label]) == 1:
            trainer_entry = next((e.id for e in new if e.label == trainer.entry_label), "")
        plans: list[_EntryPlan] = []
        for e in new:
            namesakes = by_label.get(e.label, [])
            member = namesakes[0] if len(namesakes) == 1 else None
            staff = d.role_of(member.id) if member else None
            if member is None:
                for m in namesakes:  # can't say which entry is theirs: their role stays open
                    if (st := d.role_of(m.id)) and f"{st.title} ({prefix})" not in problems:
                        problems.append(f"{st.title} ({prefix})")
            role = staff.role if staff else ROLE_PARTICIPANT
            share = split_duration(staff.vorbereitung, n)[i] if staff else ""
            plans.append(_EntryPlan(e.id, member.name if member else e.label, role, share,
                                    e.id if role != ROLE_PARTICIPANT and staff else trainer_entry))

        # First the short way (open, save with every field), then check feueron's list
        # and give the entries that didn't take the long way, step by step as in feueron.
        for k, plan in enumerate(plans):
            track.say(f"{prefix}: {plan.name} ({k + 1} von {len(plans)})")
            with contextlib.suppress(StepFailed):
                await self._edit_entry(plan, slot, full=False)
            track.step()
        todo = _not_done(plans, slot, await self._entries())
        for plan in todo:
            track.say(f"{prefix}: {plan.name} (zweiter Versuch)")
            with contextlib.suppress(StepFailed):
                await self._edit_entry(plan, slot, full=True)
        if todo:
            todo = _not_done(todo, slot, await self._entries())
        problems += [f"{prefix}: {plan.name}" for plan in todo]
        return problems

    async def _edit_entry(self, plan: _EntryPlan, slot: ModuleSlot, full: bool) -> None:
        """Open one person entry and save it with its module, times and role.

        `full`: the way feueron's page goes, every change reloading the page first."""
        p = self.p
        await p.open_entry(S.DBU_MANNS, plan.id)
        role = "" if plan.role == ROLE_PARTICIPANT else plan.role
        if full:
            await p.submit(S.DBU_MANNS, S.ENTRY_TIME_ORIGIN,
                           {S.ENTRY_TIME_ORIGIN: S.ENTRY_TIME_OWN}, S.DBU_MANNS)
            if role:
                await p.submit(S.DBU_MANNS, S.ENTRY_ROLE, {S.ENTRY_ROLE: role}, S.DBU_MANNS)
            await p.submit(S.DBU_MANNS, S.ENTRY_MODULE, {S.ENTRY_MODULE: slot.modul}, S.DBU_MANNS)
        fields = {
            S.ENTRY_TIME_ORIGIN: S.ENTRY_TIME_OWN,
            S.ENTRY_FROM_DATE: de_date(slot.beginn), S.ENTRY_FROM_TIME: de_time(slot.beginn),
            S.ENTRY_TO_DATE: de_date(slot.ende), S.ENTRY_TO_TIME: de_time(slot.ende),
            S.ENTRY_ROLE: role,
            S.ENTRY_MODULE: slot.modul, S.ENTRY_LERNEINHEIT: slot.lerneinheit,
            S.ENTRY_TRAINER: plan.trainer_entry,
        }
        if plan.vorbereitung:
            fields[S.ENTRY_PREPARATION] = plan.vorbereitung
        await p.submit(S.DBU_MANNS, "save", fields, S.DBU_MANNS)

    async def _step_tauglichkeit(self) -> list[str]:
        """Give everyone in the report the general Tauglichkeit, on one entry per person
        (with modules: the first module's), with feueron's bulk change.

        Returns the people it did not reach ("Tauglichkeit: Mustermann, Max")."""
        d = self.d
        if d.tauglichkeit is None:
            return []
        feueron_label = await self._tauglichkeit_label(d.tauglichkeit.value)
        before = first_entries(await self._entries(), d.persons)
        if not before:
            raise StepSkipped("Personen nicht gefunden")
        await self.p.submit(S.DBU_MANNS, S.BULK_SUBMIT, {
            S.BULK_FUNCTION: S.BULK_TAUGLICHKEIT_FUNCTION,
            S.BULK_TAUGLICHKEIT: d.tauglichkeit.value,
            S.BULK_TAUGLICHKEIT_STATUS: S.BULK_TAUGLICHKEIT_DONE,
            S.BULK_ENTRIES: ",".join(e.id for e in before),
        }, S.DBU_MANNS)
        after = {e.id: e for e in await self._entries()}
        problems = []
        for e in before:
            now = after.get(e.id)
            # it must carry the Tauglichkeit, and nothing else of the entry may have changed
            if (now is None or now.tauglichkeit.casefold() != feueron_label.casefold()
                    or dataclasses.replace(now, tauglichkeit=e.tauglichkeit) != e):
                problems.append(f"Tauglichkeit: {e.label}")
        if len(before) < len(d.persons):
            problems.append("Tauglichkeit: nicht alle Personen gefunden")
        return problems

    async def _tauglichkeit_label(self, tauglichkeit_id: str) -> str:
        """feueron's name of a Tauglichkeit, read on the Personen page (the page stays open).

        StepSkipped when feueron does not offer it (an id not, or no longer, in its list)."""
        p = self.p
        await p.goto(S.DBU_MANNS)
        if not p.path().endswith(S.DBU_MANNS):
            raise StepFailed()
        offered = {value: " ".join(label.split()) for value, label, _ in
                   parse_form(await p.content()).selects.get(S.BULK_TAUGLICHKEIT, [])}
        label = offered.get(tauglichkeit_id, "")
        if not label:
            log.warning("Tauglichkeit %s is not offered by feueron", tauglichkeit_id)
            raise StepSkipped("feueron bietet diese Tauglichkeit nicht an")
        return label

    async def _step_person_tauglichkeit(self, pt: PersonTauglichkeit,
                                        under_as: list[PersonTauglichkeit]) -> list[str]:
        """Give one Teilnehmer their own Tauglichkeit, on their first entry, as the owner
        showed it: choose it (feueron reloads), save; with Atemschutz open the entry again
        and save it "unter Atemschutz". Adds the person to `under_as` when that took."""
        p = self.p
        if sum(1 for m in self.d.persons if m.entry_label == pt.member.entry_label) != 1:
            raise StepSkipped("Person nicht eindeutig")  # entries only carry the name
        feueron_label = await self._tauglichkeit_label(pt.kind.tauglichkeit)
        mine = first_entries(await self._entries(), [pt.member])
        if not mine:
            raise StepSkipped("Person nicht gefunden")
        before = mine[0]
        fields = {S.ENTRY_TAUGLICHKEIT_STATUS: S.BULK_TAUGLICHKEIT_DONE}
        if pt.vehicle:  # an Einweisungsfahrt names its vehicle (owner, 2026-12-23)
            fields[S.ENTRY_TAUGLICHKEIT_AUFLAGEN] = pt.vehicle
        vehicle_ok = not pt.vehicle
        with contextlib.suppress(StepFailed):  # the check below decides
            await p.open_entry(S.DBU_MANNS, before.id)
            await p.submit(S.DBU_MANNS, S.ENTRY_TAUGLICHKEIT,
                           {S.ENTRY_TAUGLICHKEIT: pt.kind.tauglichkeit}, S.DBU_MANNS)
            await p.submit(S.DBU_MANNS, "save", fields, S.DBU_MANNS)
            if pt.kind.atemschutz:
                await p.open_entry(S.DBU_MANNS, before.id)
                await p.submit(S.DBU_MANNS, "save", {S.ENTRY_UNDER_AS: "true"}, S.DBU_MANNS)
            if pt.vehicle:  # the entry, opened again, shows what feueron kept
                await p.open_entry(S.DBU_MANNS, before.id)
                kept = parse_form(await p.content()).inputs_by_name.get(S.ENTRY_TAUGLICHKEIT_AUFLAGEN, "")
                vehicle_ok = " ".join(kept.split()) == pt.vehicle
        now = next((e for e in await self._entries() if e.id == before.id), None)
        await p.goto(S.DBU_MANNS)  # leave a form feueron may still hold open
        # it must carry the Tauglichkeit (and be under Atemschutz), and nothing else may change
        if (now is None or now.tauglichkeit.casefold() != feueron_label.casefold()
                or (pt.kind.atemschutz and now.unter_as != GRID_YES)
                or dataclasses.replace(now, tauglichkeit=before.tauglichkeit,
                                       unter_as=before.unter_as) != before
                or not vehicle_ok):
            return [pt.title]
        if pt.kind.atemschutz:
            under_as.append(pt)
        return []

    async def _step_atemschutz(self, under_as: list[PersonTauglichkeit]) -> list[str]:
        """On the Atemschutz page, give the entries feueron made for `under_as` their
        Tätigkeit and time. Returns the people that did not get them."""
        if not under_as:  # the people's own steps already list who is missing
            return []
        p = self.p
        await p.goto(S.DBU_MANNS)
        await p.submit(S.DBU_MANNS, "as", {}, S.DBU_AS)
        rows = await self._as_entries()
        problems: list[str] = []
        todo: list[tuple[PersonTauglichkeit, AsEntry]] = []
        for pt in under_as:
            free = [r for r in rows if r.label == pt.member.entry_label and not r.taetigkeit]
            if len(free) == 1:
                todo.append((pt, free[0]))
            else:
                problems.append(f"Atemschutz: {pt.member.name}")
        for pt, row in todo:
            with contextlib.suppress(StepFailed):  # the check below decides
                await p.open_entry(S.DBU_AS, row.id)
                await p.submit(S.DBU_AS, "save", {
                    S.AS_MINUTES: pt.minutes, S.AS_TAETIGKEIT: pt.kind.atemschutz,
                    S.AS_STATUS: S.BULK_TAUGLICHKEIT_DONE}, S.DBU_AS)
        after = {r.id: r for r in await self._as_entries()}
        for pt, row in todo:
            r = after.get(row.id)
            if r is None or r.minutes != pt.minutes or r.taetigkeit != pt.kind.atemschutz:
                problems.append(f"Atemschutz: {pt.member.name}")
        await p.goto(S.DBU_AS)  # leave a form feueron may still hold open
        await p.submit(S.DBU_AS, "manns", {}, S.DBU_MANNS)  # Abschluss starts there
        return problems

    async def _step_staff(self, st: Staff) -> list[str]:
        """Mark one person entry as Ausbilder or Betreuer, with Vor-/Nachbereitungszeit.

        Saving stays on the same page, so feueron's list decides whether it took. Returns the
        person's title when role or time are not there."""
        p = self.p
        ids = entry_ids_by_label(await p.content()).get(st.member.entry_label, [])
        if len(ids) != 1:  # not found, or two people with the same name
            raise StepSkipped("Person nicht eindeutig")
        await p.open_entry(S.DBU_MANNS, ids[0])
        await p.submit(S.DBU_MANNS, "ausbilderTaetigkeit", {"ausbilderTaetigkeit": st.role},
                       S.DBU_MANNS)
        fields = {"dauerVorNachbereitung": st.vorbereitung} if st.vorbereitung else {}
        await p.submit(S.DBU_MANNS, "save", fields, S.DBU_MANNS)
        try:
            entry = next((e for e in await self._entries() if e.id == ids[0]), None)
        except StepFailed:  # can't be checked: say so, and go on
            entry = None
        if (entry is None or not entry.funktion.startswith(GRID_FUNKTION[st.role])
                or (st.vorbereitung and entry.vorbereitung != st.vorbereitung)):
            return [st.title]
        return []

    async def _step_finish(self) -> list[str]:
        """The last page. Returns its texts that feueron does not show after saving."""
        d = self.d
        await self.p.submit(S.DBU_MANNS, "abschluss", {}, S.DBU_ABSCHLUSS)
        await self.p.submit(S.DBU_ABSCHLUSS, "ea-edit-end", {
            "absVerlauf": d.kurzbericht, "absBemerk": d.vorkommnisse, "verfasser": d.verfasser,
        }, S.DBU_ABSCHLUSS)
        page = await self.p.content()
        return [f"Abschluss: {title}" for title, text in (
            ("Kurzbericht", d.kurzbericht), ("Besondere Vorkommnisse", d.vorkommnisse),
            ("Verfasser", d.verfasser)) if text.strip() and not shows_text(page, text)]


def _not_done(plans: list[_EntryPlan], slot: ModuleSlot,
              entries: list[ReportEntry]) -> list[_EntryPlan]:
    by_id = {e.id: e for e in entries}
    return [p for p in plans
            if not ((e := by_id.get(p.id)) and entry_is_done(e, slot, p.role, p.vorbereitung))]
