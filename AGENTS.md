# AGENTS.md – notes for coding agents

Handover notes for agents continuing work on this repo. `README.md` covers what the app does for
users and admins, `DEVELOPMENT.md` the API, security model, tests, Docker and CI. This file covers
how the code fits together and which rules must not break. It also records how the owner likes to
work and what was decided along the way.

## What this is

Mobile friendly interface for the feueron website which is used by volunteer fire departments in Germany to manage most parts of daily business.
It contains personel, vehicles, tools, equipment and documents training and live calls.

This web app does not simply give 1to1 features but instead improves on existing features by only showing relevant parts in a user centric way.

Requirements from the owner: **no Java**, tests and README required. Security is important, check project against owasp top 10 and similar frameworks.


## Decisions (2026-12-13)

- **Stack**: Python 3.12+, FastAPI, Jinja2 templates + htmx (vendored, SRI). No JS build step, no Node.
  Server-side async Playwright/Chromium talks to feueron. UI language German; code, comments, DEVELOPMENT.md English; README German.
- **Organisation is fixed per deployment** via `FEUERON_ORGANISATION`; users enter username + password only.
- **New feueron features are discovered attended**: run `tools/discover.py` (visible browser), the owner
  logs in, and owner and agent explore together. Don't guess feueron URLs or selectors; mark unverified ones `UNVERIFIED` in
  `feueron/selectors.py`.

## Decisions (2026-12-13, Dienstbericht)

- Scope: core fields plus Ausbildung (Ausbildungsmodul, Art der Lerneinheit). Ebene, Kategorie, KatS,
  Tagesveranstaltung, Kostenpflicht, Zug/Gruppe and per-person times stay on feueron's defaults.
- Saved in **one step**: the app walks through all of feueron's wizard pages. If a step after the first save
  fails, the user gets the report number and the list of missing parts to finish in feueron.
- Dienstart/Thema pairs and the people list depend on the Abteilung (owner's note); both are reloaded when
  the Abteilung changes.

## Decisions (2026-12-14, Dienstbericht round 2)

- Reports only for four Abteilungen (`REPORT_ABTEILUNGEN`, matched by name prefix): Einsatzabteilung,
  Jugendfeuerwehr, Kinderfeuerwehr, "Altersabteilung, Ehrenabteilung". All Abteilungen stay available to add people.
- Dienstart and Thema stay one dropdown; each option shows both ("Dienstart – Thema").
- Any number of Ausbilder (feueron `ausbilderTaetigkeit=A`); Betreuer (`B`) only in Jugend-/Kinderfeuerwehr.
  Both with Vor-/Nachbereitungszeit (`dauerVorNachbereitung`, "hh:mm"). The first Ausbilder is the
  Lerneinheit's "Ausgebildet durch".
- Verfasser is remembered per device in `localStorage` (`static/js/report.js`), not on the server.
- The Kurzbericht also goes into "Bemerkung" (`dbuBemerkung`) on the first page.
- JF/KF always also offer the members of Zug/Gruppe "JFW und Betreuer/innen" / "KFW und Betreuer/innen"
  (`STAFF_GRUPPEN`); they are the Ausbilder and Betreuer there.
- JF/KF reports need at least one Ausbilder (validation error "ausbilder" otherwise).

## Decisions (2026-12-14, login hardening after the pen test)

- The app is public facing. Login limits: failures per client (IPv6 per /64), failures per username
  across clients, one login at a time per client, a separate cap for logins in progress, and at most
  `max_sessions_per_user` sessions per account (a new login ends the oldest).
- No global cap on failed logins: it would let an attacker lock everybody out. A rate limit in the
  reverse proxy is recommended in the README as a second layer.
- Query strings never go into the access log (names searched for are personal data).
- The Docker image installs only `docker/requirements-docker.txt` (pip-compile, hashes, generated
  in the base image) and runs the app from `/app`.

## Decisions (2026-12-14, Ausbildungsmodule)

- Ausbildungsmodule only for the Einsatzabteilung (`MODULE_ABTEILUNGEN`). One module per full 45 minutes of the
  report, at least one (`max_modules`); the report's time is split evenly into back-to-back slots.
- Modules are set per person entry, not on the first page (as the owner demonstrated): every ticked person
  gets one entry per module with that module's times. Ausbilder are shared by all modules (their entries get
  role A); Art der Lerneinheit is chosen per module; their Vor-/Nachbereitungszeit is split evenly.
- Reports are entered as a background job with a progress page (one job per session).

## Decisions (2026-12-15, login and drafts)

- After a login the user goes back to the page that needed it (`?weiter=`, allowlist `login_target`).
  Query strings only for a page's choice, never free text: the Tauglichkeiten view, Ortsfeuerwehr and order
  (owner, 2026-12-19).
- An unsent report form is kept on the device (`localStorage`), never on the server, and comes back only
  for the same account (`draft_owner` marker). Cleared after sending, on logout and after 12 hours.

## Decisions (2026-12-15, Tauglichkeiten)

- One general Tauglichkeit per report ("Tauglichkeit für alle", in the Ausbildung section, all report
  Abteilungen). The choices are configured (`FM_TAUGLICHKEITEN`, feueron id + label), not in code.
  The owner's list: 2182, 53, 921, 48.
- Everyone in the report gets it (Teilnehmer, Ausbilder, Betreuer), once per person: with modules on the first
  module's entry.
- A person holds only one Tauglichkeit: the general one together with a person's own one is a validation error.
- Tauglichkeiten of single people (`PERSON_TAUGLICHKEITEN`, in code; Einsatzabteilung only) are extra values of
  the Rolle dropdown: "AGT Übung" (25), "G26.3" (1761), "AGT Strecke" (42), "Einweisungsfahrt" (1035,
  moved from the general list by the owner). Such a person is Teilnehmer.
  In feueron an Ausbilder could hold one too; the app does not need that (owner).
- AGT Übung and AGT Strecke take the time under breathing apparatus (the field the Ausbilder's
  Vor-/Nachbereitungszeit uses, in minutes) and get an entry on the report's Atemschutz page
  (Tätigkeit "Einsatzübung unter Atemschutz" / "jährliche Belastungsübung (AS-ÜS)"). G26.3 and
  Einweisungsfahrt are the Tauglichkeit only.

## Decisions (2026-12-16, review findings)

- Owner chose to fix all findings of FINDINGS.md except the big refactors (splitting `create_app()`,
  `client.py`, `dienstbericht.py`). SEC-10 (drafts expire only where `report.js` runs) stays as it is.
- Shared addresses (station Wi-Fi, carrier NAT): failed logins counted strictly per client + username (5),
  loosely per client (30); 3 logins at a time per client. A success never clears the client's count.
- The lock of an account after 10 failures from anywhere stays and is not documented further: feueron
  locks the account itself after too many failures (owner).
- Person page: short per-session cache and sections loaded lazily. A report longer than 12 h is an error.
- CI: ruff + mypy (not strict); a weekly job checks the vendored htmx version. One test job installs
  exactly the image's pinned requirements (`docker/requirements-docker.txt`).

## Decisions (2026-12-17, remaining findings)

- MAINT-2 done: `client.py` split into `api.py` (JSON API), `pages.py` (form pages), `wizard.py` (entering a
  report) and the session/gateway; `dienstbericht.py` became a package (`models`, `validation`, `parsing`) that
  re-exports everything. MAINT-1 (splitting `create_app()`) is accepted as it is (owner).
- PERF-3: report choices that two requests load at the same time are loaded twice; accepted (owner).
- Only static files are compressed (gzip in the app). Pages never: BREACH (CSRF token next to user text).
- A draft on the device sets the cookie `fm_entwurf=1` (no personal data), so `/dienstbericht/neu` shows a
  loading page and builds the form once, with the draft.

## Decisions (2026-12-17, start page)

- The version is shown at the bottom of the login page (and the overview), with a link to `/komponenten`:
  the open-source components with license and version, open without login. The list is kept in
  `components.py`; a test ties it to `docker/requirements-docker.txt`.
- After a login the start page is the overview (`/`), not the person search; the logo leads back there.

## Decisions (2026-12-17, person filters)

- Filters on the Personen page (folding "Filter" section), in this order: Abteilung, Zug/Gruppe,
  Dienststellung, Ortsfeuerwehr. Ortsfeuerwehr goes last: only a login with Ortsfeuerwehren below it has
  it, and the other fields must never move (owner). feueron has no Dienstgrad filter; filtering by
  Dienstgrad would need every person's details, so it is left out. feueron's "Ort" (where people live) and
  "Funktion" are left out too (owner, after testing).
- Only values from feueron's own lists: feueron matches names exactly.

## Decisions (2026-12-18, Tauglichkeiten page)

- A page Tauglichkeiten for the Einsatzabteilung only (owner), with an Ortsfeuerwehr dropdown when the login
  has some. Two views: Übersicht (UVV, Sonder- und Wegerechte, Motorsäge, Atemschutz) and Atemschutz (its parts).
- Atemschutz is valid while all four parts are: G26.3 or E ASG G3 (the one valid longest), Unterweisung,
  Strecke (jährliche Belastungsübung (AS-ÜS)), Übung (Einsatzübung unter Atemschutz, the misspelled
  "…Atemschutzt" feueron also has, or Einsatz unter Atemschutz). Names in `feueron/tauglichkeiten.py`.
- The Atemschutz view lists only the Zug/Gruppe "Atemschutz" (owner); where feueron has no such Gruppe, people
  with an Atemschutz entry. The Übersicht lists the whole Einsatzabteilung.
- States as on the person page: green, orange within 90 days, red expired, grey none; tap/hover shows the dates.
- Fail closed (review of #13): only an empty "Bis" is unbefristet; an unreadable date never counts as valid.
- Confirmed by the owner (2026-12-20): the report's Abteilung filter lists only current members; an empty "Bis"
  is feueron's unbefristet; the four-part Atemschutz rule (G26.3 or E ASG G3, the later counts) is checked
  with the Wehr's Atemschutz side.
- Column headers sort (server side, `sort`/`richtung` in the address): by a Tauglichkeit the least valid first
  (none, expired, by end date, unbefristet last), a second tap turns it round; shared names stay at the bottom.
- Data from feueron's report "Tauglichkeiten Übersicht" (CSV, one request), not one request per person.
- Einweisungsfahrten are left out for now: feueron does not record the vehicle. Idea (owner): the Dienstbericht
  writes the vehicle into a field of the Tauglichkeit; old entries would be completed by hand.

## Decisions (2026-12-18, top bar)

- The top bar links Personen, Tauglichkeiten, Dienstbericht (and since v1.4.0 Berichte). Below 52rem they and Abmelden go behind a menu
  button (a `<details>`, works without JS; `static/js/menu.js` only closes it on a tap outside or Esc).
- The username is shown in the Abmelden button (wide) and above it in the menu (owner, 2026-12-25).

## Decisions (2026-12-21, dependency updates)

- Dependabot's pip updates are off: they compiled `docker/requirements-docker.txt` without `pyproject.toml`
  (#15). The workflow `lock.yml` regenerates the lock weekly in the base image and proposes it (owner).
- A new base image from Dependabot: run "Docker dependencies" by hand on Dependabot's branch; it bumps
  `playwright` in `requirements-docker.in` and commits the lock regenerated in that image to the branch.
- Review of #16: code from PyPI never runs next to a token that can write. `lock.yml` has a read-only
  `compile` job (pip-tools hash-pinned in `.github/pip-tools.txt`, `--no-build-isolation`, wheels only,
  checkout mounted read-only) and a `propose` job that runs only git and gh. It dispatches Tests and Docker
  image on what it pushes, and never force-pushes over commits it didn't make.

## Decisions (2026-12-21, Ausbildungsfortschritt, v1.3.0)

- Person exports are dropped from the roadmap (owner).
- A button "Ausbildungsfortschritt" on the person page for current members of the Einsatzabteilung while
  one level is missing: (QS1, TM1, GA all missing) or (QS2, TM2, GA all missing) (owner). TM1/TM2/GA are
  the old names, from before the Ausbildungsmodule; GA covers both levels. It loads feueron's slow module
  list only when tapped.
- Each stage shows a done percentage from the minutes: (required - open) / required (owner).
- It sits in the Ausbildungen section (a section of its own only where the person has no Ausbildungen);
  the stages are highlighted blocks, the modules below them smaller and indented (owner).
- Stages with open modules come first, fully done ones (e.g. QS1) below them, hidden until "Abgeschlossene
  anzeigen" (right of the heading) is tapped (owner). A checkbox and CSS, no JavaScript.
- Review of #17: a QS1/QS2 stage counts as finished only once its level is passed (Ausbildungen tab), since
  feueron lists only the modules entered so far; until then it stays on top as "nicht abgeschlossen".
  A stage with an open module never shows 100 %.
- Answers to the review of #17 (owner): feueron's module list came well below the 20 s request timeout for
  everyone checked, so no timeout of its own. Only the Einsatzabteilung: the Jugendfeuerwehr's people have
  no such tabs in feueron.
- The overview groups the person's modules by Qualifikationsstufe (QS1, QS2, then e.g. Ergänzungsmodule):
  open ones with minutes done/required per kind, done ones with their date.
- Module catalogue (owner, in #17, replacing "only feueron's own data"): the modules of QS1 and QS2 with
  their minutes and each stage's precomputed total are in `feueron/ausbildungsmodule.json`, taken from a
  person with both levels done (attended, 2026-12-21: 12 + 20 modules, 27 h and 80 h 13 min). For a level
  not passed, the modules nobody entered are listed as not started (0 %) and the stage's percentage uses
  the catalogue's total. A level passed lists only what was entered. Ergänzungsmodule stay as feueron
  lists them (only those with an entry), and the page says so.

## Decisions (2026-12-22, Dienstbericht with a Samtgemeinde login)

- feueron's pickers search one Feuerwehr; for a Samtgemeinde login that is its own unit, which has no vehicles
  or people. With more than one Feuerwehr in the pickers' chooser, the form shows each Feuerwehr's name with its
  vehicles / people below, folded by default and loaded when opened, for the speed of the whole form (owner).
- Only one Feuerwehr (nothing below): no names, everything loads directly, as before (owner).
- Review of #18 (owner's answers): an Ortsfeuerwehr login still gets the old form (checked); no Samtgemeinde
  with more than 20 units below it is known, and logins above a Samtgemeinde are out of scope; feueron takes
  an Ortsfeuerwehr's vehicles on a Samtgemeinde report, as its people.

## Decisions (2026-12-23, roadmap)

- Dropped from the roadmap (owner): person reports (no use on mobile) and the Dienstbericht roles
  Fahrzeugführer and Maschinist (not used in Dienstberichte).

## Decisions (2026-12-23, v1.4.0)

- Version 1.4.0: Einweisungsfahrten per vehicle (Dienstbericht and person page), a list of Dienstberichte
  to read, and more columns on the Tauglichkeiten page (owner).
- Dienstbericht: a person with the role Einweisungsfahrt picks one of the vehicles ticked in the report.
- Tauglichkeiten page: the Übersicht also gets Erste-Hilfe and Führungszeugnis; a third view "Einweisungen"
  has one column per vehicle, leaving out vehicles whose name contains "privat", "Anhänger" or "haus"
  (the last added by the owner, 2026-12-25). The same vehicles are not offered for an Einweisungsfahrt in the Dienstbericht.
- The table head stays visible on long lists in every view (owner, 2026-12-25): it sticks
  below the top bar while the whole page scrolls. The table must never scroll up and down in a box of its own.
  The legend is always in view, at the bottom of the screen or right below a short table. The help text is
  behind a question mark in the filter card.
- An Einweisungsfahrt never expires. A Führungszeugnis counts until its "Bis"; without one, 3 years after
  "Von" (corrected by the owner the same day; the length is configurable, `FM_FUEHRUNGSZEUGNIS_JAHRE`,
  default 3). The Einweisungen view's first column "Allgemein" is green for
  any Einweisungsfahrt, with or without a known vehicle; its tooltip lists the entries (Auflagen, Von).
- A login that may read Dienstberichte but no Einsatzberichte can use the list too: it never gets feueron's
  general search, only the Dienstbuch's (checked by the owner, 2026-12-25).
- Dienstberichte list: every report feueron lists for the login, narrowed with filters; nothing is listed
  until the user searches. Read only.

## Decisions (2026-12-25, review of 1.4.0)

- Person page and Tauglichkeiten page share one rule for validity (`valid_until()`, `summarize()` in
  `feueron/sections.py`), also for Erste Hilfe and Einweisungsfahrten (owner). An unreadable "Bis" never
  counts as valid. "Voraussetzungen nicht erfüllt" is red; the owner's Wehr never uses it.
- On a phone in landscape only the legend is released; the table head stays fixed (owner).
- Berichtsnummern are unique only per Ortsfeuerwehr (owner): never identify a report by its number alone.
- After a failed save the wizard goes on only in a report whose number it has not seen before.
- The outcome of a report is shown before a new one can be started or sent.
- A draft on the device is never overwritten by another report's form that comes back: it is put aside
  (review of 2026-12-26).
- An expired password leads to a change-password page in feueron (owner); a wrong one to the login form with
  an error. The app sends the user to feueron and doesn't count it as a failed attempt.

## Rules that must not break

- Never store, log or echo feueron credentials. Never commit `.discovery/` (personal data).
- One Playwright `BrowserContext` per app session; drive a session's page only while holding its `_lock`.
- App session must end when the feueron session ends (`SessionExpired` → destroy + redirect). A report's outcome
  its user has not seen is shown on the way, and a report still being entered is not stopped by it. feueron
  signals expiry with HTTP 200 + `<title>Timeout</title>` on the requested URL, not with a redirect.
- Keep the CSP strict: no inline scripts or styles, no `unsafe-*`. New JS goes into `static/js/`.
- All feueron URLs, selectors and API paths live in `feueron/selectors.py`.
- Prefer feueron's internal JSON API (`/api/...`, called with the context's cookies via
  `api_get`) over DOM scraping. Validate every id from user input (digits only) before it goes into an API path.
- After login the hidden page is parked on `about:blank`: feueron pages poll in the background and would
  otherwise keep the feueron session alive by themselves.
- feueron's old form pages (Dienstbuch) are driven through `FeueronPages.submit()` (`feueron/pages.py`): fill the page's own form and submit it,
  so feueron's CSRF token and hidden fields go along. Pass values as `page.evaluate` arguments only. A dropdown value feueron does not offer stops
  the step before anything is sent (`strict`, default): such a value made feueron save and then crash. Check the
  landing page after every step; never report success for a step that did not reach its page.
- Writing to feueron must not happen twice for one form: keep the one-time report token.
- Every feature needs tests (fake gateway for routes; local fake server for Playwright logic).
- Login limits reserve before the first `await` in the login route and give the attempt back only
  when feueron was unreachable or took the password without finishing the login (`LoginIncomplete`). Limits keyed by client use `security.client_key` (IPv6 per /64).
