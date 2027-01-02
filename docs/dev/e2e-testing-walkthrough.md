# End-to-End Test-Leitfaden (Step-by-Step, Phase 1 & Phase 2)

Dieser Leitfaden führt dich Schritt für Schritt durch einen vollständigen **End-to-End-Funktionstest (E2E)** des kompletten VereinsDraht-Stacks – vom Starten der Container über das Admin-Webinterface, die API-Suite in VS Code, das Zero-Payload-Push-Gateway und den SD-JWT-Vereinsausweis bis hin zur Flutter-App.

> Für die erstmalige Installation von Python-`.venv`, `podman compose` (inkl. SteamOS-Workaround) und `npm ci` siehe vorab [Lokales Entwicklungs- & E2E-Setup](local-e2e-setup.md).

---

## Benötigte Software & Werkzeuge

| Software | Zweck im E2E-Test | Empfohlene Version / Erweiterung |
| :--- | :--- | :--- |
| **Container-Runtime** | PostgreSQL 17, Continuwuity, Mailpit, Mock-Push-Gateway, Backend | Rootless **Podman (`podman compose`)** oder **Docker (`docker compose`)** |
| **Visual Studio Code** *(empfohlen)* | Ausführen der `.http`-Testsuite & vorgefertigter Tasks (`.vscode/tasks.json`) | Empfohlene Extensions aus [`.vscode/extensions.json`](../../.vscode/extensions.json), insbesondere **`REST Client` (`humao.rest-client`)** |
| **Moderner Webbrowser** | Admin-UI (`/admin`), Mailpit (`:8025`), Mock-Push-Inspector (`:5005`), OpenAPI (`/docs`) | Chromium, Chrome, Firefox oder Edge |
| **Python 3.14 (`.venv`)** | Migrationen, Demo-Seeder, Matrix-Bootstrap, Whitelabel-Skript, Pytest | `backend/.venv` (installiert mit `--require-hashes`) |
| **Node.js 24 LTS + `npm`** | Admin-UI Dev-Server (`npm run dev`) & Vitest-Suite | Node 24 LTS |
| **Flutter SDK** | Starten & Durchklicken der Mitglieder-App (`app/`) | **Flutter 3.50.4 / Dart 3.14.4** |
| **`curl` & `jq`** *(optional)* | Schnelle CLI-Prüfungen für Push-Gateway & `did:web`/SD-JWT | Standard-Linux-Tools |

---

## Schritt 1: Stack bauen, migrieren & Demo-Verein seeden

Alle Befehle im Repository-Wurzelverzeichnis (`VereinsDraht/`) ausführen:

```bash
# 1. Lokale .env anlegen (falls noch nicht vorhanden)
cp -n .env.example .env

# 2. Kompletten Dev-Stack inkl. neuem mock-push-gateway starten & bauen
podman compose -f docker-compose.dev.yml up -d --build
# Alternativ mit Docker:
# docker compose -f docker-compose.dev.yml up -d --build

# 3. Datenbank auf neuesten Stand migrieren (0001–0007)
backend/.venv/bin/python scripts/migrate.py
# Falls auf SteamOS/immutable Linux kein Host-pg_dump vorhanden ist:
# backend/.venv/bin/python scripts/migrate.py --skip-backup

# 4. Demo-Verein "TSV Musterstadt" frisch & deterministisch anlegen
backend/.venv/bin/python scripts/seed.py --reset

# 5. Continuwuity-Appservice einmalig idempotent registrieren
backend/.venv/bin/python scripts/bootstrap_dev_matrix.py
```

> **Wichtig:** Hebe dir die Ausgabe von `scripts/seed.py --reset` auf! Sie enthält direkt:
> * den **Admin-Magic-Link** (`http://localhost:5173/admin/auth/callback?token=...`),
> * den **Abteilungs-Beitritts-QR (Basketball)** (`?code=...`) und
> * den **persönlichen Einladungs-Link** (`?token=...`) für die Flutter-App.

### Übersicht aller lokalen Endpunkte

| Dienst | URL | Zweck |
| :--- | :--- | :--- |
| **Admin-UI (Vite Dev-Server)** | `http://localhost:5173/admin/` | Starten mit `cd admin-ui && npm run dev` (Proxy auf `:8000`) |
| **Admin-UI (Backend-Build)** | `http://localhost:8000/admin/` | Nach `cd admin-ui && npm run build` direkt über FastAPI erreichbar |
| **Backend API & Swagger** | `http://localhost:8000/docs` | Interaktive OpenAPI-Dokumentation & `/healthz` |
| **Mailpit (E-Mail-Postfach)** | `http://localhost:8025` | Fängt alle Magic-Links, Einladungs-Mails & 6-stellige OTPs ab |
| **Mock-Push-Gateway** | `http://127.0.0.1:5005/` | Live Zero-Payload-Inspector für alle ausgehenden Wake-Up-Pushes |
| **Continuwuity (Matrix)** | `http://localhost:8008` | Lokaler Matrix-Homeserver |

---

## Schritt 2: Admin-Webinterface im Browser testen (Phase 1 & Phase 2)

1. Starte in einem zweiten Terminal den Admin-UI-Dev-Server (oder nutze nach `npm run build` direkt `http://localhost:8000/admin/`):
   ```bash
   cd admin-ui && npm run dev
   ```
2. **Anmeldung prüfen:**
   * Öffne den ausgegebenen Admin-Magic-Link aus Schritt 1 im Browser (oder fordere unter `http://localhost:5173/admin/login` einen neuen Magic-Link für `admin@tsv-musterstadt.de` an und klicke den Link in **Mailpit** unter `http://localhost:8025`).
3. **4-Stufen-RBAC prüfen:**
   * Als `admin@tsv-musterstadt.de` (**System-Admin**) siehst du alle 11 Menüpunkte inkl. *System-Status*.
   * Teste zum Vergleich im Inkognito-Fenster einen Magic-Link für `leitung.basketball@tsv-musterstadt.de` (**Abteilungsleiter** – sieht eigene Abteilung, darf dort Trainer/Mitglieder verwalten, kein *Abteilungen*/*Audit-Log*/*Branding*/*Vereinsausweis*/*System-Status*) und `trainer.basketball@tsv-musterstadt.de` (**Trainer**).
4. **Mitglieder, Rollenwechsel & QR-Aushang (`/admin/members`):**
   * Neues Mitglied anlegen, **Rolle ändern** (hierarchisch geschützt), **Einladungs-QR** öffnen (Desktop-Modal prüfen & DIN-A4-Druckvorschau), Mitglied **sperren** und wieder **reaktivieren**.
   * **CSV-Import** testen: erst *Vorschau (Dry-Run)*, dann *Commit*.
5. **Sportstätten & Trainings (`/admin/facilities`, `/admin/trainings`):**
   * Sportstätte prüfen, aus einer Trainingsserie neue Termine generieren und Live-Zu-/Absagen (`YES`/`NO`/`MAYBE`) einsehen.
6. **Sportstätten-Mängelmelder (`/admin/facility-issues`):**
   * Neuen Mangel inkl. kleinem JPEG/PNG anlegen → Status über `OPEN` → `IN_PROGRESS` → `REPORTED_TO_CITY` (mit Aktenzeichen) → `RESOLVED` wechseln → **Sportamt-CSV exportieren** und Datei prüfen.
7. **Vereinsausweis-Template-Editor (`/admin/member-card-template`):**
   * Akzentfarbe, Untertitel, Gültigkeitshinweis und Feld-Toggles anpassen, Live-Vorschau prüfen und speichern (`PUT /api/v1/member-card/template`).
8. **Audit-Log & Branding (`/admin/audit-logs`, `/admin/branding`, `/admin/about`):**
   * Unter *Audit-Log* auf **Hash-Chain verifizieren** klicken (muss *gültig* melden) und JSON/CSV exportieren.
   * Unter *Branding* Vereinsfarbe/Name anpassen und `http://localhost:8000/.well-known/vereinsdraht.json` im Browser prüfen.

---

## Schritt 3: Kompletten API-Durchstich in VS Code (`REST Client`) ausführen

1. Öffne das Projekt in **VS Code** (`code .`) und installiere bei Rückfrage die empfohlenen Extensions (insbesondere **`humao.rest-client`**).
2. Öffne die Datei [`tests/http/phase1_onboarding_and_rsvp.http`](../../tests/http/phase1_onboarding_and_rsvp.http).
3. Klicke der Reihe nach oberhalb jeder Request-Sektion auf **`Send Request`** (Sektionen 1–8):
   * Discovery (`/.well-known/vereinsdraht.json`) & `/healthz`
   * Magic-Link anfordern → Token aus **Mailpit** (`http://localhost:8025`) übernehmen → einlösen
   * Abteilungen, Sportstätten, Trainingsserien & Termin-Generierung
   * Alle 3 Onboarding-Wege (Direkt-Anlage, Abteilungs-QR + 6-stelliges OTP aus Mailpit + 1-Klick-Freigabe, CSV-Bulk-Import)
   * Matrix-Aktivierung, Live-RSVP, Offboarding & Audit-Chain-Export

> **Tipp:** In VS Code kannst du über `Strg+Shift+P` → **`Tasks: Run Task`** zudem direkt alle vorgefertigten Aufgaben aus [`.vscode/tasks.json`](../../.vscode/tasks.json) starten (*Dev: Start Full E2E Stack*, *Reset & Seed*, *Whitelabel: Apply Demo-Verein Branding*, *Test: Run Full E2E Suite*).

---

## Schritt 4: Zero-Payload Wake-Up-Push live prüfen (`mock-push-gateway`)

Öffne den Web-Inspector im Browser unter **`http://127.0.0.1:5005/`** (zeigt `STRICT MODE AKTIV`).

1. **Positivtest (echter Wake-Up-Push über das Backend):**
   * Registriere mit einem gültigen Member-Bearer-Token (`$MEMBER_TOKEN`, z. B. aus `/docs` oder Schritt 3) einen anonymen `pushkey`:
     ```bash
     curl -sS -X POST http://localhost:8000/api/v1/push/subscriptions \
       -H "Authorization: Bearer $MEMBER_TOKEN" \
       -H "Content-Type: application/json" \
       -d '{"pushkey":"pk_e2e_demo_01","app_id":"org.vereinsdraht.app.android","platform":"fcm","device_label":"E2E Testgerät"}'
     ```
   * Löse als Trainer/Admin einen Trainingserinnerungs-Push aus (`$SESSION_ID` aus `GET /api/v1/trainings/sessions`):
     ```bash
     curl -sS -X POST "http://localhost:8000/api/v1/push/dispatch/training/$SESSION_ID" \
       -H "Authorization: Bearer $ADMIN_TOKEN" \
       -H "Content-Type: application/json" \
       -d '{"event_type":"training_reminder"}'
     ```
   * **Prüfung im Inspector (`http://127.0.0.1:5005/` neu laden):** Es erscheint ein grüner Eintrag **`ZERO-PAYLOAD OK`** – ausschließlich `event_id`, `training_reminder` und `pk_e2e_demo_01`, **keinerlei Namen, E-Mails, Trainingstitel oder Hallen**.
   * Löse die erhaltene `event_id` direkt per Bearer-Token am Backend auf:
     ```bash
     curl -sS "http://localhost:8000/api/v1/push/events/$EVENT_ID" \
       -H "Authorization: Bearer $MEMBER_TOKEN"
     ```
     → Liefert erst jetzt Titel, Sportstätte und `["rsvp_yes", "rsvp_no"]`.
2. **Negativtest (Beweis, dass Klartext blockiert wird):**
   ```bash
   curl -i -X POST http://127.0.0.1:5005/_matrix/push/v1/notify \
     -H "Content-Type: application/json" \
     -d '{"notification":{"event_id":"evt_bad","content":{"body":"Geheimtext"},"devices":[{"app_id":"org.vereinsdraht.app","pushkey":"pk_bad"}]}}'
   ```
   → Muss **HTTP `422`** zurückgeben und im Inspector rot als **`VIOLATION BLOCKED`** erscheinen.

---

## Schritt 5: Digitaler Vereinsausweis (`did:web` & `SD-JWT`) testen

1. **Öffentlichen Vereins-Schlüssel (`did:web`) abrufen:**
   ```bash
   curl -sS http://localhost:8000/.well-known/did.json
   ```
   → Liefert ein W3C-DID-Dokument (`did:web:...`) mit `kty: "OKP"`, `crv: "Ed25519"`.
2. **Ausweis für aktives Mitglied ausstellen & verifizieren:**
   ```bash
   SD_JWT=$(curl -sS -X POST http://localhost:8000/api/v1/member-card/issue \
     -H "Authorization: Bearer $MEMBER_TOKEN" | python3 -c "import sys,json; print(json.load(sys.stdin)['sd_jwt'])")

   curl -sS -X POST http://localhost:8000/api/v1/member-card/verify \
     -H "Content-Type: application/json" \
     -d "{\"sd_jwt\":\"$SD_JWT\"}"
   ```
   → Liefert `"valid": true` samt offengelegter Claims (`display_name`, `divisions`, `membership_status`).
3. **Sperrliste nach Offboarding prüfen:**
   * Deaktiviere das Testmitglied im Admin-UI (*Sperren / Austritt*).
   * Prüfe `http://localhost:8000/.well-known/member-card-revocations.json` → enthält sofort die opake `member_id` (ohne Klarnamen/E-Mail) mit Ed25519-Signatur.
   * Eine erneute Prüfung desselben `$SD_JWT` über `/api/v1/member-card/verify` liefert sofort `"valid": false` (*revoked*).

---

## Schritt 6: Flutter-App (`app/`) starten & durchtesten

### App lokal starten

* **Als native Desktop-App (empfohlen auf Linux/Steam Deck – kein Browser-CORS nötig):**
  ```bash
  cd app
  flutter pub get
  flutter run -d linux
  ```
* **Oder als Web-PWA im Browser:**
  ```bash
  cd app
  flutter run -d chrome --web-port 8080
  ```
  > **CORS-Hinweis für lokalen Browser-Dev-Test:** Das FastAPI-Backend liefert im Produktivbetrieb hinter einem Reverse-Proxy alles unter derselben Origin aus (`NO_CORS_MIDDLEWARE`). Wenn `flutter run -d chrome` lokal auf einem abweichenden Port (`:8080` → `:8000`) läuft, blockiert Chrome Cross-Origin-Requests ohne Proxy. Für reine lokale UI-Tests nutze daher **`flutter run -d linux`** (oder einen Android-Emulator) bzw. die automatisierten Widget-Tests (`flutter test`).

### Durchklick-Szenario in der App

1. **Onboarding:** Füge die Server-URL `http://localhost:8000` und den persönlichen Einladungs-Token aus Schritt 1 (`scripts/seed.py --reset`) ein, bestätige die DSGVO-Einwilligung und aktiviere das Konto.
2. **Trainings & Mängelmelder (Tab *Trainings*):**
   * Tippe auf **Zusagen / Absagen / Vielleicht** und prüfe die Live-Zähler im Admin-UI (`/admin/trainings`).
   * Öffne an einer Sportstätte **„Mangel melden“** → Meldung erscheint unmittelbar im Admin-UI unter `/admin/facility-issues`.
3. **Matrix-Chat (Tab *Chat*):**
   * Prüfe den getrennten Bereich für Ankündigungen (Read-only für normale Mitglieder) und Team-Chats.
4. **Digitaler Vereinsausweis (Tab *Ausweis*):**
   * Prüfe Club-Branding, dein im Admin-UI angepasstes `card_template.json`, den SD-JWT-QR-Code und den Schalter **„Datensparsame Anzeige (Selective Disclosure)“**.
5. **Konto, Geräte & Desktop-QR-Login (Tab *Konto*):**
   * Starte im Admin-UI unter `/admin/login` einen **QR-Login**, gib den Token im Tab *Konto* frei und beobachte den sofortigen Login im Browser.
   * Prüfe die Liste verbundener Geräte (`/api/v1/auth/devices`) und teste den Widerruf.

---

## Schritt 7: Whitelabel-Pipeline & komplette automatisierte Test-Suite

Abschließend alle automatisierten Checks (identisch zur GitHub-Actions-CI) lokal gegen den laufenden Stack ausführen:

```bash
# 1. Whitelabel-Drift prüfen
python3 scripts/apply_branding.py --check

# 2. Backend Lint & vollständige Pytest-Suite (104 Tests inkl. Live-Postgres, Push, Ed25519/SD-JWT, Whitelabel)
backend/.venv/bin/ruff check backend scripts/apply_branding.py sim/mock-push-gateway/app.py
cd backend && .venv/bin/pytest && cd ..

# 3. E2E-Vertical-Slice-Suite
backend/.venv/bin/pytest tests/e2e/test_phase1_flow.py

# 4. Admin-UI Typecheck, Vitest (39 Tests) & Produktions-Build
cd admin-ui && npm run typecheck && npm run test -- --run && npm run build && cd ..

# 5. Flutter Analyse, Tests (20 Tests) & Web-PWA-Build
cd app && flutter analyze --fatal-infos && flutter test && flutter build web --release && cd ..

# 6. Compose-Konfigurationen validieren
podman compose -f docker-compose.dev.yml config --quiet
podman compose -f docker-compose.yml config --quiet
```

---

## Abnahme-Checkliste vor dem Merge nach `main`

- [ ] Dev-Stack (`postgres`, `continuwuity`, `mailpit`, `mock-push-gateway`, `companion-backend`) startet sauber
- [ ] Admin-UI Login (Magic-Link & QR), 4-Stufen-RBAC, Mängelmelder und Ausweis-Template-Editor funktionieren
- [ ] Mock-Push-Gateway (`http://127.0.0.1:5005/`) zeigt `ZERO-PAYLOAD OK` bei echten Pushes und `422 VIOLATION BLOCKED` bei Klartext
- [ ] `/.well-known/did.json`, SD-JWT-Ausstellung/Prüfung und Revocation nach Offboarding funktionieren
- [ ] Flutter-App startet, aktiviert Einladung und zeigt Trainings, Chat, Vereinsausweis & Geräte
- [ ] Alle automatisierten Tests (`pytest`, E2E, `vitest`, `flutter test`, `apply_branding.py --check`) sind grün

---

*Zurück zur [Übersicht](../index.md) · Zum technischen [Lokalen Entwicklungs- & E2E-Setup](local-e2e-setup.md)*
