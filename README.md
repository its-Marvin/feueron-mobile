# 🚒 feueron mobil

Eine **mobilfreundliche Oberfläche für [feueron](https://feueron.de)** – die Verwaltungssoftware vieler Freiwilliger Feuerwehren.
Statt feueron 1:1 nachzubauen, zeigt die App nur das, was man unterwegs wirklich braucht: schnell, übersichtlich, mit dem Daumen bedienbar.
Sie funktioniert auf dem Smartphone genauso wie auf Tablet und Desktop.

> Status: **v0.5**. Anmeldung, Personensuche und Personenansicht funktionieren (siehe [ROADMAP.md](ROADMAP.md)).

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

```bash
docker build -t feueron-mobile .
docker run -d --name feueron-mobile -p 127.0.0.1:8000:8000 \
  -e FEUERON_ORGANISATION="Musterstadt, FF" \
  -e FM_TRUSTED_PROXIES="172.17.0.1" \
  feueron-mobile
```

Die App muss **hinter einem HTTPS-Reverse-Proxy** laufen (z. B. Caddy, nginx, Traefik). Cookies werden standardmäßig nur über HTTPS gesendet.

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

Eine Vorlage liegt in [.env.example](.env.example).

## Entwicklung

Siehe [DEVELOPMENT.md](DEVELOPMENT.md) (englisch).

## Lizenz

[MIT](LICENSE)
