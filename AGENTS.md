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
- An unsent report form is kept on the device (`localStorage`), never on the server, and comes back only
  for the same account (`draft_owner` marker). Cleared after sending, on logout and after 12 hours.

## Rules that must not break

- Never store, log or echo feueron credentials. Never commit `.discovery/` (personal data).
- One Playwright `BrowserContext` per app session; drive a session's page only while holding its `_lock`.
- App session must end when the feueron session ends (`SessionExpired` → destroy + redirect). feueron
  signals expiry with HTTP 200 + `<title>Timeout</title>` on the requested URL, not with a redirect.
- Keep the CSP strict: no inline scripts or styles, no `unsafe-*`. New JS goes into `static/js/`.
- All feueron URLs, selectors and API paths live in `feueron/selectors.py`.
- Prefer feueron's internal JSON API (`/api/...`, called with the context's cookies via
  `api_get`) over DOM scraping. Validate every id from user input (digits only) before it goes into an API path.
- After login the hidden page is parked on `about:blank`: feueron pages poll in the background and would
  otherwise keep the feueron session alive by themselves.
- feueron's old form pages (Dienstbuch) are driven through `_submit()`: fill the page's own form and submit it,
  so feueron's CSRF token and hidden fields go along. Pass values as `page.evaluate` arguments only. A dropdown value feueron does not offer stops
  the step before anything is sent (`strict`, default): such a value made feueron save and then crash. Check the
  landing page after every step; never report success for a step that did not reach its page.
- Writing to feueron must not happen twice for one form: keep the one-time report token.
- Every feature needs tests (fake gateway for routes; local fake server for Playwright logic).
- Login limits reserve before the first `await` in the login route and give the attempt back only
  when feueron was unreachable. Limits keyed by client use `security.client_key` (IPv6 per /64).
