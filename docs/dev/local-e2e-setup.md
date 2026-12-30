# Lokales Entwicklungs- & E2E-Setup

Diese Anleitung beschreibt das vollständige lokale Setup für Entwicklung, Seeding, manuelle API-Tests (Mailpit + `.http`-Suite) sowie automatisierte Backend-, E2E- und Frontend-Tests. Alle Compose-Schritte funktionieren gleichwertig mit **rootless Podman (`podman compose`)** und **Docker (`docker compose`)**.

---

## 1. Voraussetzungen

* **Python 3.14** (bzw. mindestens Python 3.12+ gemäß [backend/pyproject.toml](../../backend/pyproject.toml); CI und Container nutzen Python 3.14)
* **Node.js 24 LTS** (mind. 22+) + `npm` (für `admin-ui/`; CI nutzt Node.js 24)
* **`podman compose`** (rootless) **oder** **`docker compose`**
* **`pg_dump` (PostgreSQL Client Tools)** auf dem Host, falls `scripts/migrate.py` mit Pre-Migration-Backup lokal ausgeführt wird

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

Starten Sie den lokalen Entwicklungs-Stack über [docker-compose.dev.yml](../../docker-compose.dev.yml) (`postgres`, `continuwuity`, `mailpit`, `companion-backend`):

**Mit rootless Podman:**
```bash
podman compose -f docker-compose.dev.yml up -d
```

**Mit Docker:**
```bash
docker compose -f docker-compose.dev.yml up -d
```

*(Mit `--build` wird das Backend-Image bei Bedarf lokal neu gebaut.)*

Exponierte lokale Dienste (alle ausschließlich auf `127.0.0.1`):
* Companion-Backend & Admin-UI: `http://localhost:8000` (Swagger/OpenAPI unter `/docs`, `/healthz`, `/admin`)
* Continuwuity Matrix Homeserver: `http://localhost:8008`
* PostgreSQL 17: `localhost:5432`
* **Mailpit Web-UI (abgefangene E-Mails inkl. Magic-Links & OTPs):** `http://localhost:8025` (SMTP auf `localhost:1025`)

---

## 3. Python-`.venv` einrichten (hash-gepinnt) & Admin-UI bauen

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

*(Für Live-HMR während der UI-Entwicklung kann zusätzlich `cd admin-ui && npm run dev` gestartet werden; [admin-ui/vite.config.ts](../../admin-ui/vite.config.ts) leitet `/api`, `/.well-known` und `/healthz` automatisch an `http://localhost:8000` weiter.)*

---

## 4. Migration, Seeding & lokaler Start

### Datenbank migrieren & Demo-Verein seeden

```bash
# Pre-Migration-Backup + Alembic upgrade head
backend/.venv/bin/python scripts/migrate.py

# Deterministischer Demo-Datensatz ("TSV Musterstadt")
backend/.venv/bin/python scripts/seed.py --reset

# Einmaliger Continuwuity-Dev-Bootstrap (registriert Appservice idempotent)
python3 scripts/bootstrap_dev_matrix.py
```

Der Seeder [scripts/seed.py](../../scripts/seed.py) legt deterministisch an:
* **2 Abteilungen:** `basketball` (`Basketball`), `turnen` (`Turnen`)
* **7 Mitglieder über alle Rollen:** `admin@tsv-musterstadt.de` (`System-Admin`), `vorstand@tsv-musterstadt.de` (`board`), `leitung.basketball@tsv-musterstadt.de` (`division_head`), `trainer.basketball@tsv-musterstadt.de` (`coach`), `trainer.turnen@tsv-musterstadt.de` (`coach`), `max.basketball@tsv-musterstadt.de` (`member`), `anna.turnen@tsv-musterstadt.de` (`member`)
* **2 Hallen, 2 Trainingsserien, kommende Termine & 5 Beispiel-RSVPs**
* **1 gültigen Genesis-Audit-Log-Eintrag (`seed.completed`)**
* Gibt auf `stdout` direkt einen **Admin-Magic-Link**, eine **Abteilungs-Beitritts-QR-URL** und einen **persönlichen Einladungs-Link** aus (optional als JSON mit `--json`).

### Backend lokal (alternativ zum Compose-Service) starten

Falls Sie das Backend direkt aus der Host-`.venv` (z. B. für Debugger/Breakpoints) gegen `postgres`, `continuwuity` und `mailpit` aus Compose betreiben möchten:

```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

---

## 5. Manuelle API- & E2E-Tests mit Mailpit & VS Code `.http`-Suite

1. Stellen Sie sicher, dass Stack, Migration und `backend/.venv/bin/python scripts/seed.py --reset` gelaufen sind.
2. Öffnen Sie [tests/http/phase1_onboarding_and_rsvp.http](../../tests/http/phase1_onboarding_and_rsvp.http) in VS Code (mit der Extension *REST Client*).
3. Arbeiten Sie die Sektionen 1–8 der Reihe nach durch:
   * Discovery & `/healthz`
   * Magic-Link-Login (E-Mail-Link erscheint sofort in **Mailpit** unter `http://localhost:8025`)
   * Abteilungen, Hallen, Trainingsserien & Termin-Generierung
   * Alle 3 Onboarding-Wege (Direkt-Anlage, Self-Service-QR + 6-stelliges OTP aus Mailpit + Freigabe, CSV-Import Dry-Run/Commit)
   * Matrix-Aktivierung (`/api/v1/onboarding/activate`), Live-RSVP, Offboarding (`/deactivate`) und Audit-Log-Verifikation/CSV-Export.

---

## 6. Automatisierte Tests & Linting

Alle in CI ([.github/workflows/ci.yml](../../.github/workflows/ci.yml)) und [.vscode/tasks.json](../../.vscode/tasks.json) definierten Prüfungen im Überblick:

```bash
# 1. Backend Linter (Ruff) & Unit-/Integrationstests
cd backend && .venv/bin/ruff check .
cd backend && .venv/bin/pytest

# 2. Phase-1 E2E Vertical-Slice-Suite (inkl. FakeContinuwuityServer & optionalem Live-Postgres)
backend/.venv/bin/pytest tests/e2e/test_phase1_flow.py

# 3. Admin-UI Typecheck, Vitest-Suite & Produktions-Build
cd admin-ui && npm run typecheck
cd admin-ui && npm run test -- --run
cd admin-ui && npm run build

# 4. Compose-Dateien validieren
docker compose -f docker-compose.dev.yml config --quiet
docker compose -f docker-compose.yml config --quiet
```

> **Hinweis zu `tests/e2e/test_phase1_flow.py`:** Die Suite testet sowohl den deterministischen Seeder als auch den kompletten Phase-1-Flow gegen die echte FastAPI-App (`ASGITransport`) und einen In-Memory-`FakeContinuwuityServer`. Sofern eine laufende PostgreSQL-Instanz unter `DATABASE_URL` erreichbar ist, prüft die Suite zusätzlich das echte Alembic-Schema und den Live-Postgres-E2E-Pfad.

---

*Zurück zur [Übersicht](../index.md) · Weiter zur [Technischen Architektur](architecture.md)*
