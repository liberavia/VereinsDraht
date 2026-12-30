# VereinsDraht

**VereinsDraht** ist eine freie, selbsthostbare (FOSS) Whitelabel-Kommunikations-, Organisations- und Zutrittslösung für Vereine (Fokus: Sportvereine, übertragbar auf Kultur-, Musik- und Fördervereine) – aufgebaut auf dem Matrix-Protokoll (`Continuwuity`), DSGVO-freundlich, standalone-first und mit minimalem Betriebsaufwand.

## Projektstatus

Die Umsetzung ist in 3 Phasen auf dem GitHub Board **[Board Vereinsdraht](https://github.com/users/liberavia/projects/3)** organisiert:

* **Phase 1 – Core MVP: Abgeschlossen (24/24 Tickets `Done`)**
  Das komplette Fundament für den eigenständigen Vereinsbetrieb ist implementiert, durchgängig automatisiert getestet (Backend- & Live-PostgreSQL-Suite, Phase-1-E2E-Durchstich, Admin-UI-Vitest-Suite, CI & CycloneDX-SBOM/CVE-Scans) und unter [docs/](./docs/index.md) dokumentiert.
* **Phase 2 – Client & Alltag: Geplant**
  Flutter-App (Thin Client, `.well-known`-Branding, QR-Join, Chat & RSVP), Stateless Wake-Up Push, Hallen-Mängelmelder, In-App-Vereinsausweis (`SD-JWT`) & Whitelabel-Branding-Pipeline.
* **Phase 3 – Integrationen & Hardware: Geplant**
  Pluggable Adapter (`campai` & öffentliche/OSINT-Datenquellen), mobile Schlüsseltresore (`LockProvider`), `d-you` Wallet (`OpenID4VC`), authentifizierter MCP-Server & Store-Deployment-Pipeline.

## Umgesetzter Funktionsumfang (Phase 1 – Core MVP)

* **Self-Hosting & Backup-First-Betrieb:** Dual-kompatibles rootless OCI-Compose ([docker-compose.yml](./docker-compose.yml) / [docker-compose.dev.yml](./docker-compose.dev.yml)) für **Podman** & **Docker**, automatische `pg_dump`-Snapshots vor Migrationen ([scripts/migrate.py](./scripts/migrate.py)) sowie Update- & Rollback-Skript ([scripts/update.sh](./scripts/update.sh)).
* **Passwortlose Authentifizierung & RBAC:** Magic-Link- & QR-Login mit abteilungs-gescoptem Rollenmodell (`System-Admin`, `Vorstand`, `Trainer`, `Mitglied`).
* **3 Standalone-Onboarding-Wege:**
  1. Direkt-Anlage mit persönlichem Einladungs-QR (`/api/v1/members`, `/invite`, `/api/v1/onboarding/activate`)
  2. Self-Service-Abteilungs-QR (Aushang) → 6-stelliges E-Mail-OTP (Rate-Limit & Bruteforce-Lockout) → `PENDING_APPROVAL`-Freigabe
  3. 2-Schritt-CSV-Bulk-Import (UTF-8-BOM, Excel-`;`/`,`-Erkennung, verpflichtender Dry-Run vor Commit)
* **Matrix-Appservice & Hybrid-E2EE:** Automatische Provisionierung von `@vd_*`-Konten, Vereins-/Abteilungs-Spaces (`#vd_*`), servergemanagten Ankündigungs-/Hallenwart-Räumen, Megolm-E2EE-verschlüsselten `#team-chat`-Räumen sowie sofortigem Offboarding (Token-Widerruf + Matrix-Room-Kick).
* **Hallen, Trainings & Live-RSVP:** Hallen-Stammdaten, wiederkehrende Trainingsserien, idempotente Termin-Generierung und Live-RSVP (`YES` / `NO` / `MAYBE`).
* **Audit-Log & Whitelabel-Discovery:** Manipulationssichere SHA-256-Hash-Chain (`/api/v1/audit-logs`, `/verify`, JSON/CSV-Export) und öffentliches Vereins-Branding & Rechtstexte über `/.well-known/vereinsdraht.json`.
* **Admin-Webinterface (`/admin`):** Installierbare Vue-3-PWA mit RBAC-Navigation, Mitglieder-/Abteilungsverwaltung, DIN-A4-QR-Aushang-Druck, 2-Schritt-CSV-Import, Trainings-/Live-RSVP-Übersicht, Audit-Log-Viewer, Branding-Editor und System-Status.

## Tech-Stack

| Komponente | Technologie | Status |
| :--- | :--- | :--- |
| **Matrix Homeserver** | Continuwuity `v26.11.1` (Rust, RocksDB, Sliding Sync, Appservice) | Umgesetzt (Phase 1) |
| **Companion-Backend** | Python 3.14 + FastAPI, SQLAlchemy 2 (async), Alembic (`0001`–`0004`, `--require-hashes`) | Umgesetzt (Phase 1) |
| **Datenbank** | PostgreSQL `17.2-alpine` (inkl. automatischem `pg_dump`-Pre-Migration-Backup) | Umgesetzt (Phase 1) |
| **Admin- & Manager-UI** | Vue 3 + Vite 6 + TypeScript + Tailwind CSS v4 (PWA, Node.js 24 LTS, unter `/admin`) | Umgesetzt (Phase 1) |
| **Container-Runtime** | OCI-Compose – dual-kompatibel für **Podman (`podman compose`, rootless)** & **Docker (`docker compose`)** | Umgesetzt (Phase 1) |
| **CI & Supply-Chain** | GitHub Actions (`@v7` / Node 24), Ruff, Pytest + Live-PostgreSQL, Vitest, CycloneDX-SBOM, `pip-audit` & `npm audit` | Umgesetzt (Phase 1) |
| **Mobile Client** | Flutter (Dart, NFC/BLE, Whitelabel-Flavors & Web-PWA) | Geplant (Phase 2) |

## Repository-Struktur

```text
.
├── backend/              # FastAPI Companion-Backend, SQLAlchemy-Modelle, Alembic-Migrationen & Pytest-Suite
├── admin-ui/             # Vue-3-Admin-PWA (/admin), Tailwind v4, Pinia & Vitest-Suite
├── infra/continuwuity/   # Continuwuity-Konfigurationen (Dev/Prod) & Appservice-Registrierung
├── scripts/              # migrate.py (Backup+Alembic), update.sh (Update/Rollback), seed.py (TSV Musterstadt)
├── tests/                # VS-Code-.http-Requests (tests/http/) & Phase-1-E2E-Suite (tests/e2e/)
├── docs/                 # Vollständige Admin-, Betriebs-, Architektur- & Sicherheitsdokumentation
└── .github/workflows/    # CI-Pipeline & CycloneDX-SBOM-/CVE-Security-Scans
```

## Schnellstart (Lokal / Entwicklung)

```bash
# 1. Lokale Umgebungsvariablen anlegen
cp .env.example .env

# 2. Dev-Stack starten (PostgreSQL, Continuwuity, Mailpit, Backend)
podman compose -f docker-compose.dev.yml up -d
# Alternativ mit Docker:
# docker compose -f docker-compose.dev.yml up -d
```

> **Hinweis für SteamOS & Image-basierte Systeme (Silverblue, MicroOS, Bazzite):** Falls `podman compose` mit `looking up compose provider failed` abbricht, genügt das statische Compose-Plugin im Home-Verzeichnis (`~/.docker/cli-plugins/docker-compose`) plus `systemctl --user enable --now podman.socket` – komplett update-fest ohne Root-Eingriff (siehe [docs/dev/local-e2e-setup.md](./docs/dev/local-e2e-setup.md)).

```bash
# 3. Datenbank migrieren & Demo-Verein "TSV Musterstadt" deterministisch seeden
backend/.venv/bin/python scripts/migrate.py
backend/.venv/bin/python scripts/seed.py --reset

# 4. Automatisierte Tests ausführen
cd backend && .venv/bin/ruff check . && .venv/bin/pytest && cd ..
backend/.venv/bin/pytest tests/e2e/test_phase1_flow.py
cd admin-ui && npm run typecheck && npm run test -- --run && npm run build && cd ..
```

Die vollständige Einrichtung (inkl. `.venv`-Erstellung mit `--require-hashes`, Mailpit unter `http://localhost:8025` und VS-Code-`.http`-Suite) steht in [docs/dev/local-e2e-setup.md](./docs/dev/local-e2e-setup.md).

## Dokumentation

Einstiegsportal: **[docs/index.md](./docs/index.md)**

### Für Vereins-Admins & Vorstand

* [Installation & Self-Hosting (Podman & Docker)](./docs/admin/installation-docker.md) – Produktivbetrieb, `.env`, Continuwuity, Appservice-Registrierung, Reverse-Proxy & `/healthz`
* [Mitgliederverwaltung & Onboarding](./docs/admin/mitglieder-und-onboarding.md) – Direkt-Anlage, Self-Service-QR + OTP, CSV-Import, Rollenmodell & Offboarding
* [Admin-Webinterface (`/admin`)](./docs/admin/admin-webinterface.md) – Bedienung der Vue-3-PWA, Magic-Link/QR-Login, DIN-A4-QR-Aushänge & Live-RSVP
* [Updates, Backups & Patching](./docs/admin/updates-und-patching.md) – Backup-First mit `scripts/update.sh`, Rollback, `scripts/migrate.py` & SBOM/CVE-Scans
* [Audit-Log & DSGVO](./docs/admin/audit-und-dsgvo.md) – SHA-256-Hash-Chain, Verifikation/Export, Rechtstexte (`/.well-known/vereinsdraht.json`) & Datensparsamkeit

### Für Entwickler & Sicherheitsprüfer

* [Technische Architektur (Phase 1)](./docs/dev/architecture.md) – Stack, Alembic-Migrationen (`0001`–`0004`), Matrix-Appservice, Hybrid-E2EE-Grenze & Supply-Chain-Pinning
* [Security-Design & Audit-Leitfaden](./docs/dev/security-audit-guide.md) – Token-Hashing, OTP-Schutz, RBAC-Eskalationsschutz, Path-Traversal-Schutz & SBOM-Pipeline
* [Lokales Entwicklungs- & E2E-Setup](./docs/dev/local-e2e-setup.md) – Dev-Compose, Demo-Seeder (`scripts/seed.py --reset`), Mailpit, `.http`-Suite & Test-Kommandos

### Projekt & Planung

* Vollständige Zielarchitektur, Sicherheits- & Roadmap-Spezifikation: [ARCHITECTURE.md](./ARCHITECTURE.md)
* Aufgaben- & Ticket-Board: [Board Vereinsdraht](https://github.com/users/liberavia/projects/3)

## Lizenz

Dieses Projekt steht unter der **GNU General Public License v3.0 (GPLv3)** – siehe [LICENSE](./LICENSE).
