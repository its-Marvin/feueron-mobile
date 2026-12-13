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
- Every feature needs tests (fake gateway for routes; local fake server for Playwright logic).
