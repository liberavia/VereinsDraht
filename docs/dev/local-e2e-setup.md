# Lokales Entwicklungs- & E2E-Setup

Diese Anleitung beschreibt das vollständige lokale Setup für Entwicklung, Seeding, manuelle API- & Push-Tests (Mailpit, Mock-Push-Gateway, `.http`-Suite), Admin-UI, Flutter-Client sowie alle automatisierten Test-Suites. Alle Compose-Schritte funktionieren gleichwertig mit **rootless Podman (`podman compose`)** und **Docker (`docker compose`)**.

---

## 1. Voraussetzungen

* **Python 3.14** (bzw. mindestens Python 3.12+ gemäß [backend/pyproject.toml](../../backend/pyproject.toml); CI und Container nutzen Python 3.14)
* **Node.js 24 LTS** (mind. 22+) + `npm` (für `admin-ui/`; CI nutzt Node.js 24)
* **Flutter 3.50.4 / Dart 3.14.4** (für `app/`; CI nutzt Flutter `3.50.4` stable)
* **`podman compose`** (rootless) **oder** **`docker compose`**
* **`pg_dump` (PostgreSQL Client Tools)** auf dem Host, falls `scripts/migrate.py` mit Pre-Migration-Backup lokal ausgeführt wird (ohne `pg_dump` hilft `--skip-backup` in lokalen Dev-Umgebungen)

### Hinweis für SteamOS & Image-basierte Linux-Systeme (Silverblue, MicroOS, Bazzite)

Auf unveränderlichen (immutable) Systemen wie **SteamOS** ist `podman` oft vorinstalliert, aber kein Compose-Provider (`Error: looking up compose provider failed`). Ohne das Root-Dateisystem beschreibbar zu machen, lässt sich das offizielle statische Compose-Plugin update-sicher im Benutzerverzeichnis installieren:

```bash
# 1. Statisches Compose-Plugin (x86_64) im Home-Verzeichnis ablegen
mkdir -p ~/.docker/cli-plugins
curl -fsSL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64" \
  -o ~/.docker/cli-plugins/docker-compose
chmod +x ~/.docker/cli-plugins/docker-compose

# 2. Rootless Podman-User-Socket aktivieren
systemctl --user enable --now podman.socket

# 3. Verifizieren
podman compose version
```

*(Für ARM64-Hosts entsprechend `docker-compose-linux-aarch64` verwenden. Da alles unter `~/.docker/` und `~/.config/systemd/user/` liegt, überlebt diese Einrichtung OS-Image-Updates.)*

---

## 2. Umgebungsvariablen & Dev-Container starten

Legen Sie zunächst die lokale `.env` aus der Vorlage an:

```bash
cp .env.example .env
```

Starten Sie den lokalen Entwicklungs-Stack über [docker-compose.dev.yml](../../docker-compose.dev.yml) (`postgres`, `continuwuity`, `mailpit`, `mock-push-gateway`, `companion-backend`):

**Mit rootless Podman:**
```bash
podman compose -f docker-compose.dev.yml up -d --build
```

**Mit Docker:**
```bash
docker compose -f docker-compose.dev.yml up -d --build
```

Exponierte lokale Dienste (alle ausschließlich auf `127.0.0.1`):
* **Companion-Backend & Admin-UI:** `http://localhost:8000` (Swagger/OpenAPI unter `/docs`, `/healthz`, `/admin`, `/.well-known/vereinsdraht.json`, `/.well-known/did.json`)
* **Continuwuity Matrix Homeserver:** `http://localhost:8008`
* **PostgreSQL 17:** `localhost:5432`
* **Mailpit Web-UI (abgefangene E-Mails inkl. Magic-Links & OTPs):** `http://localhost:8025` (SMTP auf `localhost:1025`)
* **Mock-Push-Gateway (Zero-Payload Strict-Mode Inspector):** `http://127.0.0.1:5005/` (Sygnal-kompatibler Endpunkt `POST /_matrix/push/v1/notify`, JSON-Events unter `/api/events`)

---

## 3. Python-`.venv`, Admin-UI & Flutter-Client einrichten

### Backend-Virtualenv mit `--require-hashes`

```bash
cd backend
python -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install --require-hashes -r requirements.lock -r requirements-dev.lock
cd ..
```

### Admin-UI-Abhängigkeiten & Build (für `/admin`)

```bash
cd admin-ui
npm ci
npm run build
cd ..
```

*(Für Live-HMR während der UI-Entwicklung kann zusätzlich `cd admin-ui && npm run dev` unter `http://localhost:5173/admin/` gestartet werden; [admin-ui/vite.config.ts](../../admin-ui/vite.config.ts) leitet `/api`, `/.well-known` und `/healthz` automatisch an `http://localhost:8000` weiter.)*

### Flutter-Client & Web-PWA (`app/`)

```bash
cd app
flutter pub get
# Web-PWA lokal starten (Chrome/Browser) oder Produktions-Bundle bauen:
flutter build web --release
cd ..
```

Weitere Details zum Flutter-Client stehen in [Flutter-Client & Web-PWA](flutter-client.md).

---

## 4. Migration, Seeding & Matrix-Bootstrap

```bash
# 1. Pre-Migration-Backup + Alembic upgrade head (0001–0007)
backend/.venv/bin/python scripts/migrate.py
# Ohne lokales pg_dump auf Dev-Systemen (z. B. SteamOS):
# backend/.venv/bin/python scripts/migrate.py --skip-backup

# 2. Deterministischer Demo-Datensatz ("TSV Musterstadt")
backend/.venv/bin/python scripts/seed.py --reset

# 3. Einmaliger Continuwuity-Dev-Bootstrap (registriert Appservice idempotent)
backend/.venv/bin/python scripts/bootstrap_dev_matrix.py

# 4. Whitelabel-Branding prüfen (oder via --apply synchronisieren)
python3 scripts/apply_branding.py --check
```

Der Seeder [scripts/seed.py](../../scripts/seed.py) legt deterministisch an:
* **2 Abteilungen:** `basketball` (`Basketball`), `turnen` (`Turnen`)
* **7 Mitglieder über alle Rollen:** `admin@tsv-musterstadt.de` (`System-Admin`), `vorstand@tsv-musterstadt.de` (`board`), `leitung.basketball@tsv-musterstadt.de` (`division_head`), `trainer.basketball@tsv-musterstadt.de` (`coach`), `trainer.turnen@tsv-musterstadt.de` (`coach`), `max.basketball@tsv-musterstadt.de` (`member`), `anna.turnen@tsv-musterstadt.de` (`member`)
* **2 Sportstätten, 2 Trainingsserien, kommende Termine & 5 Beispiel-Zu-/Absagen**
* **1 gültigen Genesis-Audit-Log-Eintrag (`seed.completed`)**
* Gibt auf `stdout` direkt einen **Admin-Magic-Link** (nutzt `ADMIN_UI_URL`), eine **Abteilungs-Beitritts-QR-URL** und einen **persönlichen Einladungs-Link** aus (optional als JSON mit `--json`).

### Backend lokal (alternativ zum Compose-Service) starten

Falls Sie das Backend direkt aus der Host-`.venv` (z. B. für Debugger/Breakpoints) gegen die Compose-Dienste betreiben möchten:

```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

---

## 5. Manuelle API- & Push-Tests mit Mailpit, Mock-Push-Gateway & `.http`-Suite

1. Stellen Sie sicher, dass Stack, Migration (`0001`–`0007`) und `backend/.venv/bin/python scripts/seed.py --reset` gelaufen sind.
2. Öffnen Sie [tests/http/phase1_onboarding_and_rsvp.http](../../tests/http/phase1_onboarding_and_rsvp.http) in VS Code (mit der Extension *REST Client*).
3. Testen Sie interaktiv:
   * Discovery (`/.well-known/vereinsdraht.json`, `/.well-known/did.json`), `/healthz` und Magic-Link-Login (Link erscheint in **Mailpit** unter `http://localhost:8025`)
   * Alle 3 Onboarding-Wege, Matrix-Aktivierung (`/api/v1/onboarding/activate`), Live-Zu-/Absagen, Sportstätten-Mängelmelder (`/api/v1/facility-issues`), Vereinsausweis (`/api/v1/member-card/issue`) und Audit-Log-Export
   * Wake-Up-Push-Versand (`/api/v1/push/dispatch/training/{session_id}`) und Zero-Payload-Prüfung live im **Mock-Push-Gateway** unter `http://127.0.0.1:5005/`.

---

## 6. Automatisierte Tests & Linting

Alle in CI ([.github/workflows/ci.yml](../../.github/workflows/ci.yml)) und [.vscode/tasks.json](../../.vscode/tasks.json) definierten Prüfungen im Überblick:

```bash
# 1. Backend Linter (Ruff) & Unit-/Integrationstests (inkl. Mock-Push, Crypto/SD-JWT & Whitelabel)
backend/.venv/bin/ruff check backend scripts/apply_branding.py sim/mock-push-gateway/app.py
cd backend && .venv/bin/pytest && cd ..

# 2. E2E Vertical-Slice-Suite (inkl. FakeContinuwuityServer & optionalem Live-Postgres)
backend/.venv/bin/pytest tests/e2e/test_phase1_flow.py

# 3. Admin-UI Typecheck, Vitest-Suite & Produktions-Build
cd admin-ui && npm run typecheck && npm run test -- --run && npm run build && cd ..

# 4. Flutter App Analyse, Unit-/Widget-Tests & Web-PWA-Build
cd app && flutter analyze --fatal-infos && flutter test && flutter build web --release && cd ..

# 5. Whitelabel-Drift & Compose-Dateien validieren
python3 scripts/apply_branding.py --check
podman compose -f docker-compose.dev.yml config --quiet
podman compose -f docker-compose.yml config --quiet
```

---

*Zurück zur [Übersicht](../index.md) · Weiter zum [End-to-End Test-Leitfaden (Step-by-Step)](e2e-testing-walkthrough.md) oder zur [Technischen Architektur](architecture.md)*
