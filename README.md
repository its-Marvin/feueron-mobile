# 🚒 feueron mobil

Eine **mobilfreundliche Oberfläche für [feueron](https://feueron.de)** – die Verwaltungssoftware vieler Freiwilliger Feuerwehren.
Statt feueron 1:1 nachzubauen, zeigt die App nur das, was man unterwegs wirklich braucht: schnell, übersichtlich, mit dem Daumen bedienbar.
Sie funktioniert auf dem Smartphone genauso wie auf Tablet und Desktop.

> Status: **v1.4.0**. Anmeldung, Personensuche, Personenansicht mit Ausbildungsfortschritt, Tauglichkeiten mit Einweisungsfahrten je Fahrzeug, Dienstberichte anlegen und lesen funktionieren.
> Was geplant ist, steht in [ROADMAP.md](ROADMAP.md); was sich je Version geändert hat, in den
> [Releases](https://github.com/its-Marvin/feueron-mobile/releases).

## Warum feueron mobil?

- **Für das Handy gemacht**: große Knöpfe, eine Spalte, Dunkelmodus; lässt sich wie eine App auf dem
  Startbildschirm installieren.
- **Weniger Klicks**: ein Dienstbericht ist ein Formular statt fünf feueron-Seiten, mit
  Ausbildungsmodulen und Tauglichkeiten in einem Durchgang.
- **Das Wichtige zuerst**: bei einer Person Telefon und Mail ganz oben, abgelaufene und beendete Einträge
  eingeklappt, fällige Tauglichkeiten farbig markiert.
- **Findet mehr**: „Mueller“ findet „Müller“, Vor- und Nachname in beliebiger Reihenfolge.
- **Nichts geht verloren**: läuft die Sitzung beim Ausfüllen ab, steht der Bericht nach der neuen
  Anmeldung wieder im Formular.
- **Keine zusätzlichen Daten**: Anmeldung mit den eigenen feueron-Zugangsdaten und -Rechten. Der Server
  speichert weder Zugangsdaten noch Inhalte.

## Funktionen

- **Übersicht**: Nach der Anmeldung zeigt die Startseite alle Funktionen der App. Ein Tipp auf das Logo
  oben links führt jederzeit dorthin zurück.
- **Personensuche**: Vor- und/oder Nachname in beliebiger Reihenfolge, auch die Personalnummer.
  Umlaute sind egal: „Mueller“ findet „Müller“ (in feueron selbst nicht).
- **Filter**: Personen nach Abteilung, Zug/Gruppe, Dienststellung und Ortsfeuerwehr filtern, mit
  oder ohne Namen, z. B. „alle aus der Gruppe Atemschutz in Musterdorf“. Zur Auswahl steht, was feueron für
  die eigene Organisation kennt. Nach dem Blick auf eine Person führt „Zurück“ wieder zur gefilterten Liste.
- **Personenansicht**: alles zu einer Person auf einer Seite. Kontakt mit Anruf- und Mail-Knopf ganz oben,
  dann Überblick (Dienstgrad, Funktion, Abteilung, Alter, Adresse) und eine Sprungleiste zu den Abschnitten:
  Abteilungen, Dienstgrade, Ausbildungen, Abzeichen, Ehrungen, Ausweise, Dienststellungen, Züge/Gruppen,
  Tauglichkeiten, Fahrerlaubnisse, persönliche Ausrüstung, Kleiderkammer. Es erscheint nur, was die eigene
  feueron-Berechtigung hergibt und was Einträge hat.
- **Ausbildungsfortschritt**: bei Personen der Einsatzabteilung, denen noch eine Stufe der Grundausbildung
  fehlt (Stufe 1: QS1 oder Truppmannausbildung Teil 1, Stufe 2: QS2 oder Teil 2; die alte Grundausbildung
  zählt für beide), zeigt ein Knopf im Abschnitt Ausbildungen, welche Ausbildungsmodule absolviert sind und
  welche noch offen, nach Qualifikationsstufe (QS1, QS2, Ergänzungsmodule); Stufen mit offenen Modulen
  stehen oben; ganz erledigte sind ausgeblendet und erscheinen mit „Abgeschlossene anzeigen“. Für eine
  noch nicht bestandene Stufe QS1 oder QS2 stehen alle ihre Module da, auch die noch nicht begonnenen (mit
  0 %); die Liste der Module und ihre Zeiten liegen in der App (`feueron_mobile/feueron/ausbildungsmodule.json`).
  QS1 oder QS2 gilt erst als erledigt, wenn die Stufe bestanden ist. Je Stufe steht, wie viel Prozent
  erledigt sind (geforderte Zeit der ganzen Stufe minus offene Zeit, geteilt durch die geforderte Zeit),
  bei offenen Modulen je Art (Theorie, Praxis, KatS), wie viel Zeit erbracht ist und wie viel noch fehlt.
  feueron lädt diese Liste langsam; sie wird erst auf Knopfdruck geholt. Bei Ergänzungsmodulen führt
  feueron nur Module auf, für die schon etwas eingetragen ist.
- **Tauglichkeiten**: wer in der Einsatzabteilung was darf, alle auf einen Blick. Drei Ansichten:
  „Übersicht“ (Unterweisung UVV, Sonder- und Wegerechte, Motorkettensäge, Atemschutz, Erste Hilfe,
  Führungszeugnis), „Atemschutz“
  mit den vier Teilen: G26.3 bzw. Eignung Atemschutz (E ASG G3), Unterweisung, Strecke (jährliche
  Belastungsübung) und Übung (Einsatzübung oder Einsatz unter Atemschutz), und „Einweisungen“ mit einer
  Spalte je Fahrzeug der Ortsfeuerwehr (ohne Fahrzeuge, deren Name „privat“, „Anhänger“ oder „Haus“ enthält). Die Ansicht „Atemschutz“ zeigt nur
  die Mitglieder der Gruppe „Atemschutz“ (gibt es die in feueron nicht: alle mit einem Atemschutz-Eintrag).
  Atemschutz ist gültig, solange alle vier Teile es sind. Bei Erste Hilfe zählt der neueste Eintrag, egal
  unter welchem der vier feueron-Namen (Ausbildung in Erster Hilfe, Erste Hilfe, Erstausbildung bzw.
  Fortbildung Erste Hilfe). Ein Führungszeugnis gilt bis zu seinem „Bis“; ist keins eingetragen, drei Jahre ab „Von“
  (einstellbar, `FM_FUEHRUNGSZEUGNIS_JAHRE`).
  Eine Einweisungsfahrt gilt unbefristet; die Spalte „Allgemein“ zählt jede Einweisungsfahrt, auch ohne
  oder mit unbekanntem Fahrzeug (Antippen zeigt die Einträge); welches Fahrzeug, steht in feueron im Feld „Auflagen Stichwort“
  der Tauglichkeit (der Dienstbericht trägt es dort ein, ältere Einträge sind in feueron von Hand zu
  ergänzen). Mit Ortsfeuerwehren muss für „Einweisungen“ eine gewählt sein. Je Person und Tauglichkeit ein Zeichen: grün gültig, orange läuft in 90 Tagen ab, rot
  abgelaufen, grau nicht vorhanden. Antippen (oder mit der Maus darauf zeigen) zeigt die Daten.
  Ein Tipp auf eine Spaltenüberschrift sortiert danach (zuerst, was fehlt oder zuerst abläuft), ein zweiter
  dreht die Reihenfolge um. Tabellenkopf und Zeichenerklärung bleiben beim Scrollen sichtbar, die Hilfe
  steckt hinter dem Fragezeichen im Filter. Wer
  Ortsfeuerwehren unter sich hat, kann eine auswählen. Grundlage ist feuerons Auswertung „Tauglichkeiten
  Übersicht“, die feueron in einem Rutsch liefert.
- **Nur das Aktuelle**: beendete oder abgelaufene Einträge sind eingeklappt („frühere Einträge anzeigen“).
  Tauglichkeiten zeigen je Art den aktuellen Stand: rot abgelaufen, orange fällig in 90 Tagen, grün gültig;
  Einweisungsfahrten je Fahrzeug und unbefristet, von Erste Hilfe der neueste Eintrag, das Führungszeugnis
  ohne „Bis“ drei Jahre, also wie auf der Seite Tauglichkeiten. Ein Eintrag, dessen Voraussetzungen in feueron
  nicht erfüllt sind, ist rot, ein unlesbares „Bis“ gilt nie als gültig.
  Abgelaufene bleiben dort zwei Jahre sichtbar, danach stehen sie nur noch im Verlauf.
- **Dienstbericht anlegen**: ein Formular statt fünf feueron-Seiten, für Einsatzabteilung, Jugendfeuerwehr,
  Kinderfeuerwehr und Alters-/Ehrenabteilung. Datum und Uhrzeit, Dienstart – Thema in einer Liste (nur die
  Paare, die feueron für die Abteilung anbietet), Ort, Ausbildungsmodule (nur Einsatzabteilung), Fahrzeuge mit Kilometern,
  Teilnehmende (auch aus anderen Abteilungen), beliebig viele Ausbilder und in Jugend- und Kinderfeuerwehr
  Betreuer, jeweils mit Vor-/Nachbereitungszeit (dort stehen die Personen der Gruppe „JFW bzw. KFW und
  Betreuer/innen“ immer zur Auswahl; mindestens ein Ausbilder ist dort Pflicht), Kurzbericht, besondere Vorkommnisse und Verfasser. Den
  Verfasser merkt sich das Gerät für den nächsten Bericht.
  **Mehrere Ortsfeuerwehren** (z. B. Anmeldung als Samtgemeinde): Fahrzeuge und Personen stehen je
  Ortsfeuerwehr in einem zugeklappten Abschnitt und werden erst geladen, wenn er geöffnet wird. Mit nur
  einer Feuerwehr bleibt alles wie gewohnt.
  **Ausbildungsmodule** (Einsatzabteilung): ein Modul dauert 45–60 Minuten, daher ist je volle 45 Minuten
  Dienst ein Modul möglich (2 Std. → 2, 2:30 Std. → 3). Die Dienstzeit wird gleichmäßig auf die Module
  aufgeteilt; jede Person steht in feueron für jedes Modul einmal mit ihrer Zeit, die Ausbilder bilden in
  allen Modulen aus (ihre Vor-/Nachbereitungszeit wird verteilt).
  **Tauglichkeit für alle**: eine im Betrieb festgelegte Auswahl (z. B. Unterweisung UVV, Unterweisung Atemschutz;
  `FM_TAUGLICHKEITEN`) steht im Abschnitt Ausbildung. Alle Personen des Berichts, auch Ausbilder und
  Betreuer, erhalten sie in feueron als „Erlangte Tauglichkeit“, einmal pro Person (bei Modulen am Eintrag
  des ersten Moduls).
  **Tauglichkeit für einzelne Personen** (nur Einsatzabteilung): im Rollen-Feld einer Person stehen zusätzlich
  „AGT Übung“ (Einsatzübung unter Atemschutz), „G26.3“ (Eignungsuntersuchung), „AGT Strecke“ (jährliche
  Belastungsübung) und „Einweisungsfahrt“. Die Person ist dann Teilnehmer und erhält diese Tauglichkeit; bei AGT Übung und AGT Strecke
  wird die Zeit unter Atemschutz (Minuten oder h:mm) eingetragen und landet in feueron auf der
  Atemschutz-Seite des Berichts. Bei der Einweisungsfahrt wird eines der angehakten Fahrzeuge des Berichts
  gewählt; die App trägt es im „Auflagen Stichwort“ der Tauglichkeit ein. Jede Person erhält nur eine Tauglichkeit: zusammen mit einer „Tauglichkeit
  für alle“ geht das nicht.
  Die App füllt feueron im Hintergrund Seite für Seite aus – bei vielen Personen und Modulen dauert das
  einige Minuten; eine Fortschrittsanzeige läuft so lange – und zeigt danach die Berichtsnummer. Klappt ein
  Teil nicht, steht dort, was in feueron noch zu ergänzen ist. Doppelt absenden legt keinen zweiten Bericht an.
  Wer die Seite vorher verlässt, sieht das Ergebnis beim nächsten Öffnen; erst danach geht ein neuer Bericht.
  Solange die App einträgt, lassen sich „Berichte“ und „Tauglichkeiten“ nicht laden.
  Läuft die Sitzung ab, während du den Bericht ausfüllst, geht nichts verloren: das Gerät hebt die Eingaben
  auf, und nach der erneuten Anmeldung **mit demselben Benutzer** stehen sie wieder im Formular („Verwerfen“
  beginnt neu). Nach dem Absenden, beim Abmelden und nach 12 Stunden werden sie gelöscht.
  Alles Übrige (Ebene örtlich, Kategorie Dienstveranstaltung, nicht kostenpflichtig, …) bleibt auf feuerons
  Vorgaben.
- **Berichte lesen**: Dienstberichte aus feueron suchen, nach Abteilung, Zeitraum (höchstens drei Jahre),
  Status (gesperrt oder nicht) und Ortsfeuerwehr. Gesucht wird erst auf „Suchen“; die Liste zeigt die
  neuesten 200 Treffer. Ein Bericht zeigt seine Angaben, Fahrzeuge, Personen und den Abschluss, nur zum
  Lesen; geändert wird weiter in feueron.

Wer einen Link direkt öffnet (z. B. auf den Dienstbericht) oder abgemeldet wurde, landet nach der
Anmeldung wieder auf dieser Seite statt auf der Übersicht.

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
Neue Einstellungen einer Version wirken erst mit deren `docker-compose.yml`: vor dem Aktualisieren die
Datei aus [`docker/`](docker/) neu holen (eigene Änderungen daran übernehmen).

**Öffentlich erreichbar betreiben** – bitte beachten:

- `FM_TRUSTED_PROXIES` muss **genau** die Adresse des Reverse-Proxys sein, wie der Container sie
  sieht (bei Docker meist das Gateway des Bridge-Netzes, z. B. `172.17.0.1`), **niemals `*`**.
  Ist die Einstellung zu weit, kann jeder seine IP fälschen und die Sperre nach Fehlversuchen
  umgehen. Fehlt der Proxy darin, erscheinen alle Nutzer mit der IP des Proxys – dann gelten die
  Grenzen pro Adresse für alle zusammen. Die App schreibt dann eine Warnung mit der Adresse des
  Proxys ins Log („X-Forwarded-For from … not in FM_TRUSTED_PROXIES“).
- Der Port der App selbst darf nur für den Proxy erreichbar sein (Standard `BIND_ADDRESS=127.0.0.1`).
- Der Proxy muss `X-Forwarded-For` **mit der echten Client-Adresse überschreiben**, nicht den
  Wert des Clients weiterreichen – sonst kann jeder seine IP selbst wählen. nginx reicht den
  Header ohne eigene Einstellung unverändert durch; Caddy (`reverse_proxy`) überschreibt ihn von sich aus.
- Zusätzlich empfiehlt sich ein Ratenlimit für die Anmeldung im Proxy. Beispiel für nginx
  (`limit_req_zone` gehört in den `http`-Block):

  ```nginx
  limit_req_zone $binary_remote_addr zone=fm_login:10m rate=10r/m;

  server {
      # ... listen 443 ssl, server_name, Zertifikate ...
      proxy_set_header Host $host;
      proxy_set_header X-Forwarded-For $remote_addr;   # überschreiben, nicht anhängen
      proxy_set_header X-Forwarded-Proto $scheme;
      client_max_body_size 1m;   # die App nimmt ohnehin höchstens 512 KB an
      gzip off;   # die App komprimiert ihre statischen Dateien selbst; Seiten nie (BREACH)

      location = /login {
          limit_req zone=fm_login burst=5 nodelay;
          proxy_pass http://127.0.0.1:8000;
      }
      location / {
          proxy_pass http://127.0.0.1:8000;
      }
  }
  ```

  Bei Caddy geht das Ratenlimit mit dem Plugin `caddy-ratelimit`.
- **Viele Mitglieder hinter einer Adresse** (WLAN im Gerätehaus, Mobilfunk mit Carrier-NAT): Pro
  Adresse dürfen drei Anmeldungen gleichzeitig laufen. Fünf falsche Passwörter sperren nur diesen
  Benutzernamen an dieser Adresse für 15 Minuten, nicht die anderen. Erst nach 30 Fehlversuchen
  von einer Adresse (alle Benutzernamen zusammen) ist sie für alle gesperrt.
- Anfragen sind auf 512 KB begrenzt (Anmeldung: 16 KB) und müssen normale Formulare sein;
  alles andere lehnt die App ab, bevor sie es liest.
- Jede Anmeldung startet einen Browser-Kontext. Gleichzeitige Anmeldungen sind begrenzt
  (`FM_MAX_PENDING_LOGINS`); bei einem Angriff mit sehr vielen Adressen kann die Anmeldung trotzdem
  zeitweise mit „zu viele Nutzer“ abgewiesen werden. Wer schon angemeldet ist, merkt davon nichts.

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
| `FM_MAX_SESSIONS_PER_USER` | `3` | Sitzungen pro feueron-Benutzer; eine neue Anmeldung beendet die älteste |
| `FM_MAX_PENDING_LOGINS` | `10` | Anmeldungen, die gleichzeitig mit feueron sprechen dürfen |
| `FM_LOGIN_MAX_ATTEMPTS` / `FM_LOGIN_WINDOW_SECONDS` | `5` / `900` | Fehlversuche pro IP (IPv6: pro /64-Netz) und Benutzername, und das Zeitfenster |
| `FM_LOGIN_MAX_ATTEMPTS_PER_CLIENT` | `30` | Fehlversuche pro IP (IPv6: pro /64-Netz) im selben Zeitfenster, alle Benutzernamen zusammen |
| `FM_LOGINS_PER_CLIENT` | `3` | Anmeldungen, die von einer IP (IPv6: pro /64-Netz) gleichzeitig laufen dürfen |
| `FM_LOGIN_MAX_ATTEMPTS_PER_USER` | `10` | Fehlversuche pro Benutzername im selben Zeitfenster, über alle IPs |
| `FM_BROWSER_TIMEOUT_MS` | `20000` | Zeitlimit für einzelne Aktionen in feueron |
| `FM_TAUGLICHKEITEN` | – | Tauglichkeiten, die ein Dienstbericht allen Personen geben kann: `Nummer:Bezeichnung`, getrennt durch `;`, z. B. `53:Unterweisung UVV Feuerwehren;48:Unterweisung Atemschutz`. Die Nummer ist die von feueron (Liste „Erlangte Tauglichkeit“ auf der Personen-Seite eines Berichts), die Bezeichnung zeigt das Formular. Ein Fehler in der Liste verhindert den Start |
| `FM_FUEHRUNGSZEUGNIS_JAHRE` | `3` | Wie lange ein Führungszeugnis ohne „Bis“ gilt, in Jahren ab „Von“ (1 bis 50; Tauglichkeiten-Seite und Personenansicht). Ein eingetragenes „Bis“ gilt immer |
| `FM_HEADLESS` | `true` | Nur für die Entwicklung: `false` zeigt den Browser, der mit feueron spricht |
| `FM_DEBUG_DIR` | – | Nur für die Entwicklung: Ordner, in dem feueron-Seiten gespeichert werden, auf denen ein Schritt schiefging. Sie enthalten personenbezogene Daten: nicht im Betrieb setzen, danach löschen |

Vorlagen: [docker/.env.example](docker/.env.example) für Docker, [.env.example](.env.example) ohne Docker.

## Entwicklung

Siehe [DEVELOPMENT.md](DEVELOPMENT.md) (englisch).

## Lizenz

[MIT](LICENSE)

Die verwendeten Open-Source-Komponenten mit ihren Lizenzen zeigt die App unter `/komponenten`
(verlinkt unten auf der Anmeldeseite).
