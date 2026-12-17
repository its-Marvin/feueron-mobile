# This file contains the roadmap of planned features and ideas.

- Login happens with the real login data, app validates the login against https://feueron.de
- feueron does not have an api afaik, everything needs playwright
- Session in app ends with feueron session
- first feature: search and show a person by name

## Status

Stages 1–5 are released together as **v0.1.0**.
**v0.1.1** hardens the login for public deployment (limits per client, IPv6 /64 and account; per-account
session cap; no query strings in logs; image dependencies pinned with hashes).
**v1.0.0** adds several Ausbildungsmodule per report (entered in the background with a progress page),
Tauglichkeiten for everyone and for single people, drafts kept on the device across a new login, the
return to the requested page after login, and the fixes of the code review (login limits for shared
addresses, request limits, faster login and person page, cached static files, faster shutdown).
**v1.0.1** starts on an overview of the features after login, shows the version on the login page and
lists the open-source components (`/komponenten`).

### Stage 1 (done)
- [x] Login against feueron (organisation fixed by config), credentials never stored
- [x] Server-side sessions, one isolated browser context each; idle (30 min) / max (12 h) timeout
- [x] App session ends when feueron session ends (feueron "Timeout" page detected); logout also logs out of feueron
- [x] Mobile-first UI (German), dark mode, installable (PWA manifest), works without JS
- [x] Security baseline: CSP, CSRF, login throttling, hardened cookies, no-store; tests, bandit, pip-audit in CI
- [x] `tools/discover.py` for attended discovery sessions

### Stage 2 (done)
- [x] Discovery session: login flow and logout URL verified; feueron's internal JSON API found (`/api/personen`, `/api/personen/{id}/stammdaten`, `/api/context-info`)
- [x] Person search via the API. Improves on feueron: umlaut-insensitive ("Mueller" finds "Müller"), several words in any order, personnel number
- [x] Person detail page: tap-to-call/mail contacts first, then rank, functions, departments, driver licence class, birthday/age, address

### Stage 3 (done)
- [x] Live test: login, search (incl. first names) and person page work against real feueron
- [x] Comprehensive person page: every person tab visible to the account (Arten/Abteilungen, Dienstgrade,
      Ausweise, Ehrungen, Abzeichen/Nachweise, Dienststellungen, Persönliche Ausrüstung, Kleiderkammer) plus all
      master data; jump bar, current entries first, empty sections hidden; unknown fields rendered generically

### Stage 4 (done)
- [x] Broader account captured: Ausbildungen, Züge/Gruppen, Tauglichkeiten added
- [x] Tauglichkeiten: "current status" list, latest validity per kind, expired red, due within 90 days orange
- [x] Inactive entries (ended Dienststellungen, old Dienstgrade, expired Tauglichkeiten, …) collapsed by default
- [x] Expired Tauglichkeiten stay in the status list for two years, then only in the history

- [x] Fahrerlaubnisse (current licence classes, `hideOutdated=true` as feueron's UI requests them)

### Docker / CI (done)
- [x] Image on GHCR (amd64, arm64), published by GitHub releases; hardened compose file in `docker/`
- [x] Tests on every push and weekly, Dependabot, actions pinned to SHAs

### Stage 5 (done)
- [x] Discovery of feueron's Dienstbuch wizard (three attended sessions; popups and page HTML now recorded)
- [x] Dienstbericht anlegen: one mobile form instead of five feueron pages, entered page by page in the
      background; Dienstart/Thema and people follow the Abteilung; vehicles with km; Leitung becomes
      Ausbilder/Leiter and Ausbilder der Lerneinheit; Ausbildungsmodul and Art der Lerneinheit
- [x] Partial failures list what is missing (with the report number); double submits are ignored
- [x] Round 2: only the four report Abteilungen; "Dienstart – Thema" in one list; people from other
      Abteilungen; several Ausbilder and (JF/KF) Betreuer with Vor-/Nachbereitungszeit; Verfasser remembered
      per device

### Stage 6
- [x] Ausbildungsmodule per person entry (Einsatzabteilung only): one per full 45 minutes, the time split
      evenly, every person once per module with its own times; Ausbilder in every module with their
      Vor-/Nachbereitungszeit split
- [x] Reports are entered in the background with a progress page (long reports outlast proxy timeouts)
- [x] Live test: a report with 2 modules was entered in real feueron (2026-12-14)
- [x] A dropdown value feueron does not offer stops the step before sending (one crashed feueron live)
- [ ] Watch further module reports: short way vs. long way, timing

### Stage 7
- [x] After a login the user returns to the page that needed it (direct links, expired sessions)
- [x] An unsent report form survives a new login of the same account (kept on the device only)

### Stage 8: Tauglichkeiten
- [x] One general Tauglichkeit for everyone in a report (configured list, feueron's bulk change)
- [x] Live test of the general Tauglichkeit against real feueron
- [x] Tauglichkeiten of single people (AGT Übung with time under breathing apparatus, G26.3, AGT Strecke, Einweisungsfahrt)
- [ ] Live test of the Tauglichkeiten of single people (AGT Strecke and G26.3 not yet saved once in feueron)

### Next
- [x] Live test of the Dienstbericht against real feueron (2026-12-14, Einsatzabteilung)
- [ ] Verify how feueron shows validation errors in the Dienstbuch (`SEL_DBU_ERRORS` is a guess)
- [ ] Dienstbericht: Fahrzeugführer/Maschinist roles, list/edit own reports
- [ ] Verify how `/api/*` answers an expired session (assumed: 401 / redirect / HTML)
- [ ] Decide on caching of search results per session (speed vs. freshness)

### Out of scope (for now)
- Dokumente (Sonstige): file downloads
