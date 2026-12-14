# 🚒 feueron mobil

Eine **mobilfreundliche Oberfläche für [feueron](https://feueron.de)** – die Verwaltungssoftware vieler Freiwilliger Feuerwehren.
Statt feueron 1:1 nachzubauen, zeigt die App nur das, was man unterwegs wirklich braucht: schnell, übersichtlich, mit dem Daumen bedienbar.
Sie funktioniert auf dem Smartphone genauso wie auf Tablet und Desktop.

> Status: **v0.1.0**. Anmeldung, Personensuche, Personenansicht und Dienstberichte funktionieren (siehe [ROADMAP.md](ROADMAP.md)).

## Funktionen

- **Personensuche**: Vor- und/oder Nachname in beliebiger Reihenfolge, auch die Personalnummer.
  Umlaute sind egal: „Mueller“ findet „Müller“ (in feueron selbst nicht).
- **Personenansicht**: alles zu einer Person auf einer Seite. Kontakt mit Anruf- und Mail-Knopf ganz oben,
  dann Überblick (Dienstgrad, Funktion, Abteilung, Alter, Adresse) und eine Sprungleiste zu den Abschnitten:
  Abteilungen, Dienstgrade, Ausbildungen, Abzeichen, Ehrungen, Ausweise, Dienststellungen, Züge/Gruppen,
  Tauglichkeiten, Fahrerlaubnisse, persönliche Ausrüstung, Kleiderkammer. Es erscheint nur, was die eigene
  feueron-Berechtigung hergibt und was Einträge hat.
- **Nur das Aktuelle**: beendete oder abgelaufene Einträge sind eingeklappt („frühere Einträge anzeigen“).
  Tauglichkeiten zeigen je Art den aktuellen Stand: rot abgelaufen, orange fällig in 90 Tagen, grün gültig.
  Abgelaufene bleiben dort zwei Jahre sichtbar, danach stehen sie nur noch im Verlauf.
- **Dienstbericht anlegen**: ein Formular statt fünf feueron-Seiten, für Einsatzabteilung, Jugendfeuerwehr,
  Kinderfeuerwehr und Alters-/Ehrenabteilung. Datum und Uhrzeit, Dienstart – Thema in einer Liste (nur die
  Paare, die feueron für die Abteilung anbietet), Ort, Ausbildungsmodul, Fahrzeuge mit Kilometern,
  Teilnehmende (auch aus anderen Abteilungen), beliebig viele Ausbilder und in Jugend- und Kinderfeuerwehr
  Betreuer, jeweils mit Vor-/Nachbereitungszeit (dort stehen die Personen der Gruppe „JFW bzw. KFW und
  Betreuer/innen“ immer zur Auswahl; mindestens ein Ausbilder ist dort Pflicht), Kurzbericht, besondere Vorkommnisse und Verfasser. Den
  Verfasser merkt sich das Gerät für den nächsten Bericht.
  Die App füllt feueron im Hintergrund Seite für Seite aus und zeigt danach die Berichtsnummer. Klappt ein
  Teil nicht, steht dort, was in feueron noch zu ergänzen ist. Doppelt absenden legt keinen zweiten Bericht an.
  Alles Übrige (Ebene örtlich, Kategorie Dienstveranstaltung, nicht kostenpflichtig, …) bleibt auf feuerons
  Vorgaben.

## Wie funktioniert das?

feueron hat keine öffentliche Schnittstelle. Die App steuert deshalb auf dem Server einen unsichtbaren Browser (Playwright/Chromium):

- **Anmeldung mit den echten feueron-Zugangsdaten.** Die App prüft sie direkt bei feueron und speichert sie nicht.
- **Eine eigene, abgeschottete Browser-Sitzung pro Nutzer.**
- **Die Sitzung endet mit der feueron-Sitzung.** Wenn feueron abmeldet, meldet auch die App ab. Umgekehrt meldet „Abmelden“ in der App auch bei feueron ab.
- Die Organisation (Feuerwehr) wird einmalig auf dem Server eingestellt. Nutzer geben nur Benutzername und Passwort ein.

## Für Nutzer

1. Seite im Browser öffnen und mit den feueron-Zugangsdaten anmelden.
2. Optional über „Zum Startbildschirm hinzufügen“ wie eine App installieren.
3. Nach 30 Minuten ohne Aktivität (oder wenn feueron die Sitzung beendet) ist eine neue Anmeldung nötig.

## Für Administratoren

### Mit Docker (empfohlen)

Das Image wird von GitHub Actions gebaut und liegt unter `ghcr.io/its-marvin/feueron-mobile`
(amd64 und arm64). Gebraucht werden nur die beiden Dateien aus [`docker/`](docker/):
`docker-compose.yml` und `.env.example`.

```bash
cd docker
cp .env.example .env      # FEUERON_ORGANISATION eintragen
docker compose up -d
```

Die App lauscht dann auf `127.0.0.1:8000` und muss **hinter einem HTTPS-Reverse-Proxy** laufen
(z. B. Caddy, nginx, Traefik), denn Cookies werden nur über HTTPS gesendet. Aktualisieren:
`docker compose pull && docker compose up -d`. Mit `FEUERON_MOBILE_VERSION` in `.env` lässt sich
eine bestimmte Version festhalten. Es werden keine Daten gespeichert; ein Neustart meldet alle ab.

Selbst bauen statt herunterladen:
`docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build` (im Ordner `docker/`).

### Ohne Docker

```bash
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/playwright install --with-deps chromium
FEUERON_ORGANISATION="Musterstadt, FF" .venv/bin/python -m feueron_mobile
```

### Einstellungen (Umgebungsvariablen)

| Variable | Standard | Bedeutung |
| --- | --- | --- |
| `FEUERON_ORGANISATION` | – (Pflicht) | Name der Organisation **genau** wie in der feueron-Anmeldeliste |
| `FEUERON_BASE_URL` | `https://feueron.de/feueron` | Adresse von feueron |
| `FM_HOST` / `FM_PORT` | `127.0.0.1` / `8000` | Adresse und Port des Servers |
| `FM_TRUSTED_PROXIES` | `127.0.0.1` | IP-Adressen des Reverse-Proxys, dem `X-Forwarded-For` geglaubt wird |
| `FM_COOKIE_SECURE` | `true` | Nur für lokale Entwicklung ohne HTTPS auf `false` setzen |
| `FM_SESSION_IDLE_MINUTES` | `30` | Abmeldung nach so vielen Minuten Inaktivität |
| `FM_SESSION_MAX_HOURS` | `12` | Maximale Dauer einer Sitzung |
| `FM_MAX_SESSIONS` | `50` | Maximale Zahl gleichzeitiger Sitzungen (jede braucht RAM) |
| `FM_LOGIN_MAX_ATTEMPTS` / `FM_LOGIN_WINDOW_SECONDS` | `5` / `900` | Fehlversuche pro IP und Zeitfenster |
| `FM_BROWSER_TIMEOUT_MS` | `20000` | Zeitlimit für einzelne Aktionen in feueron |

Vorlagen: [docker/.env.example](docker/.env.example) für Docker, [.env.example](.env.example) ohne Docker.

## Entwicklung

Siehe [DEVELOPMENT.md](DEVELOPMENT.md) (englisch).

## Lizenz

[MIT](LICENSE)
