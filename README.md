# VereinsDraht

**VereinsDraht** ist eine freie, selbsthostbare (FOSS) Whitelabel-Kommunikations-, Organisations- und Zutrittslösung für Vereine (Fokus: Sportvereine, übertragbar auf Kultur-, Musik- und Fördervereine) – aufgebaut auf dem Matrix-Protokoll (`Continuwuity`), DSGVO-freundlich, standalone-first und mit minimalem Betriebsaufwand.

## Projektstatus

Die Umsetzung ist in 3 Phasen auf dem GitHub Board **[Board Vereinsdraht](https://github.com/users/liberavia/projects/3)** organisiert:

* **Phase 1 – Core MVP: Abgeschlossen**
  Vollständiges Fundament für den eigenständigen Vereinsbetrieb: Backend, PostgreSQL, Continuwuity-Appservice, 4-Stufen-RBAC (`System-Admin`, `Vorstand`, `Abteilungsleiter`, `Trainer`, `Mitglied`), 3 Onboarding-Wege, Admin-Webinterface (`/admin`), Audit-Log-Hash-Chain und Backup-/Update-Skripte.
* **Phase 2 – Client & Alltag: Abgeschlossen**
  Dauerhafter Mobile-Login mit Refresh-Token-Rotation & passwortlosem Matrix-Login, Flutter-Thin-Client & Web-PWA (`app/`), Sportstätten-Mängelmelder (EXIF-Stripping, `#hallenwart-meldungen`, Sportamt-CSV-Export), Zero-Payload Wake-Up-Push (`sim/mock-push-gateway/`, Sygnal), offline-prüfbarer digitaler Vereinsausweis (`Ed25519` / `did:web` / `SD-JWT` + Template-Editor) sowie Whitelabel-Fork-Pipeline (`whitelabel/brand.json` & `scripts/apply_branding.py`).
* **Phase 3 – Integrationen & Hardware: Geplant**
  Pluggable Adapter (`campai` & öffentliche/OSINT-Datenquellen), mobile Schlüsseltresore (`LockProvider`), `d-you` Wallet (`OpenID4VC`), authentifizierter MCP-Server & Store-Deployment-Pipeline.

## Umgesetzter Funktionsumfang (Phase 1 & Phase 2)

* **Self-Hosting & Backup-First-Betrieb:** Dual-kompatibles rootless OCI-Compose ([docker-compose.yml](./docker-compose.yml) / [docker-compose.dev.yml](./docker-compose.dev.yml)) für **Podman** & **Docker**, automatische `pg_dump`-Snapshots vor Migrationen ([scripts/migrate.py](./scripts/migrate.py)) sowie Update- & Rollback-Skript ([scripts/update.sh](./scripts/update.sh)).
* **Passwortlose Authentifizierung, Biometrie & 4-Stufen-RBAC:** Magic-Link-, Desktop-QR-Login und dauerhafter Mobile-Login per atomarer Refresh-Token-Rotation + Replay-Erkennung (`/api/v1/auth/refresh`, `/api/v1/auth/devices`) mit hierarchischem Rollenmodell (`System-Admin` > `Vorstand` > `Abteilungsleiter` > `Trainer` > `Mitglied`).
* **3 Standalone-Onboarding-Wege:**
  1. Direkt-Anlage mit persönlichem Einladungs-QR (`/api/v1/members`, `/invite`, `/api/v1/onboarding/activate`)
  2. Self-Service-Abteilungs-QR (Aushang) → 6-stelliges E-Mail-OTP (Rate-Limit & Bruteforce-Lockout) → `PENDING_APPROVAL`-Freigabe
  3. 2-Schritt-CSV-Bulk-Import (UTF-8-BOM, Excel-`;`/`,`-Erkennung, verpflichtender Dry-Run vor Commit)
* **Matrix-Appservice & Hybrid-E2EE:** Automatische Provisionierung von `@vd_*`-Konten, passwortloser Appservice-Login (`m.login.application_service`), Vereins-/Abteilungs-Spaces (`#vd_*`), servergemanagte Ankündigungs-/Hallenwart-Räume, Megolm-E2EE-verschlüsselte `#team-chat`-Räume sowie sofortiges Offboarding (Token-Widerruf, Push-Löschung & Matrix-Room-Kick).
* **Sportstätten, Trainings, Zu-/Absagen & Mängelmelder:** Sportstätten-Stammdaten, wiederkehrende Trainingsserien, Live-Zu-/Absagen (`YES` / `NO` / `MAYBE`) sowie Mängelmelder mit EXIF-Stripping, Matrix-Weiterleitung (`#vd_hallenwart-meldungen`) und Sportamt-CSV-Export.
* **Zero-Payload Wake-Up-Push:** Anonyme Geräte-`pushkey`-Verwaltung (`/api/v1/push/*`), lokaler Strict-Mode-Push-Inspector (`sim/mock-push-gateway/`), Sygnal-Vorlage (`infra/sygnal/`) und TLS-Event-Auflösung mit `[Ja]`/`[Nein]`-Direktaktionen in der Flutter-App.
* **Digitaler Vereinsausweis (`Ed25519` / `did:web` / `SD-JWT`):** Öffentliches `/.well-known/did.json`, Ed25519-signierte Sperrliste (`/.well-known/member-card-revocations.json`), offline-prüfbarer SD-JWT-Ausweis mit Selective Disclosure, Admin-UI-Template-Editor (`/admin/member-card-template`) und offline-fähiger Ausweis-Tab in der Flutter-App.
* **Whitelabel-Fork-Pipeline & Audit-Log:** Konfliktfreie Personalisierung über [`whitelabel/brand.json`](./whitelabel/brand.json) & [`scripts/apply_branding.py`](./scripts/apply_branding.py) (`--apply` / `--check`), manipulationssichere SHA-256-Hash-Chain (`/api/v1/audit-logs`) und öffentliches Discovery-Branding (`/.well-known/vereinsdraht.json`).

## Tech-Stack

| Komponente | Technologie | Status |
| :--- | :--- | :--- |
| **Matrix Homeserver** | Continuwuity `v26.11.1` (Rust, RocksDB, Sliding Sync, Appservice) | Umgesetzt |
| **Companion-Backend** | Python 3.14 + FastAPI, SQLAlchemy 2 (async), Alembic (`0001`–`0007`, `--require-hashes`), Pure-Python RFC-8032 Ed25519/SD-JWT | Umgesetzt |
| **Datenbank** | PostgreSQL `17.2-alpine` (inkl. automatischem `pg_dump`-Pre-Migration-Backup) | Umgesetzt |
| **Admin- & Manager-UI** | Vue 3 + Vite 6 + TypeScript + Tailwind CSS v4 (PWA, Node.js 24 LTS, unter `/admin`) | Umgesetzt |
| **Mobile Client & Web-PWA** | Flutter `3.50.4` / Dart `3.14.4` (`material_ui`, QR-Onboarding, Trainings/RSVP, Matrix-Chat, Mängelmelder, SD-JWT-Ausweis) | Umgesetzt |
| **Push-Infrastruktur** | `sim/mock-push-gateway/` (Zero-Payload Strict-Mode-Inspector) & `infra/sygnal/` (FCM v1 / APNs Vorlage) | Umgesetzt |
| **Container-Runtime** | OCI-Compose – dual-kompatibel für **Podman (`podman compose`, rootless)** & **Docker (`docker compose`)** | Umgesetzt |
| **CI & Supply-Chain** | GitHub Actions (`@v7` / Node 24 / Flutter 3.50.4), Ruff, Pytest + Live-PostgreSQL, Vitest, Flutter Test/Web-Build, CycloneDX-SBOM, `pip-audit` & `npm audit` | Umgesetzt |

## Repository-Struktur

```text
.
├── backend/              # FastAPI Companion-Backend, Crypto (Ed25519/SD-JWT), Alembic (0001–0007) & Pytest-Suite
├── admin-ui/             # Vue-3-Admin-PWA (/admin), Tailwind v4, Pinia & Vitest-Suite
├── app/                  # Flutter-Thin-Client & Web-PWA (Onboarding, Trainings, Chat, Ausweis, Wake-Up-Push)
├── sim/mock-push-gateway/# Lokaler Sygnal-kompatibler Zero-Payload-Push-Inspector (Port 5005)
├── whitelabel/           # Zentrale Fork-Konfiguration (brand.json, brand.schema.json, assets/logo.svg)
├── infra/                # Continuwuity-Konfigurationen (Dev/Prod) & Sygnal-Produktionsvorlage
├── scripts/              # migrate.py, update.sh, seed.py, bootstrap_dev_matrix.py, apply_branding.py
├── tests/                # VS-Code-.http-Requests (tests/http/) & E2E-Suite (tests/e2e/)
├── docs/                 # Vollständige Admin-, Whitelabel-, Client-, Architektur- & Sicherheitsdokumentation
└── .github/workflows/    # CI-Pipeline (Backend, Admin UI, Flutter App, Compose) & CycloneDX-SBOM-/CVE-Scans
```

## Schnellstart (Lokal / Entwicklung)

```bash
# 1. Lokale Umgebungsvariablen anlegen
cp .env.example .env

# 2. Dev-Stack starten (PostgreSQL, Continuwuity, Mailpit, Mock-Push-Gateway, Backend)
podman compose -f docker-compose.dev.yml up -d
# Alternativ mit Docker:
# docker compose -f docker-compose.dev.yml up -d
```

> **Hinweis für SteamOS & Image-basierte Systeme (Silverblue, MicroOS, Bazzite):** Falls `podman compose` mit `looking up compose provider failed` abbricht, genügt das statische Compose-Plugin im Home-Verzeichnis (`~/.docker/cli-plugins/docker-compose`) plus `systemctl --user enable --now podman.socket` – komplett update-fest ohne Root-Eingriff (siehe [docs/dev/local-e2e-setup.md](./docs/dev/local-e2e-setup.md)).

```bash
# 3. Datenbank migrieren & Demo-Verein "TSV Musterstadt" deterministisch seeden
backend/.venv/bin/python scripts/migrate.py
backend/.venv/bin/python scripts/seed.py --reset

# 4. Whitelabel-Branding prüfen / anwenden
python3 scripts/apply_branding.py --check

# 5. Alle automatisierten Prüfungen ausführen
cd backend && .venv/bin/ruff check . && .venv/bin/pytest && cd ..
backend/.venv/bin/pytest tests/e2e/test_phase1_flow.py
cd admin-ui && npm run typecheck && npm run test -- --run && npm run build && cd ..
cd app && flutter analyze --fatal-infos && flutter test && flutter build web --release && cd ..
```

Die vollständige Einrichtung (inkl. `.venv`-Erstellung mit `--require-hashes`, Mailpit unter `http://localhost:8025`, Mock-Push-Inspector unter `http://127.0.0.1:5005` und VS-Code-`.http`-Suite) steht in [docs/dev/local-e2e-setup.md](./docs/dev/local-e2e-setup.md).

## Dokumentation

Einstiegsportal: **[docs/index.md](./docs/index.md)**

### Für Vereins-Admins & Vorstand

* [Installation & Self-Hosting (Podman & Docker)](./docs/admin/installation-docker.md) – Produktivbetrieb, `.env`, Continuwuity, Appservice-Registrierung, Reverse-Proxy & `/healthz`
* [Mitgliederverwaltung & Onboarding](./docs/admin/mitglieder-und-onboarding.md) – Direkt-Anlage, Self-Service-QR + OTP, CSV-Import, 4-Stufen-Rollenmodell & Offboarding
* [Admin-Webinterface (`/admin`)](./docs/admin/admin-webinterface.md) – Bedienung der Vue-3-PWA, Magic-Link/QR-Login, DIN-A4-QR-Aushänge, Mängelmelder & Ausweis-Template-Editor
* [Fork- & Whitelabeling-Leitfaden](./docs/admin/fork-und-whitelabeling.md) – Konfliktarme Fork-Personalisierung mit `whitelabel/brand.json` & `scripts/apply_branding.py`
* [Updates, Backups & Patching](./docs/admin/updates-und-patching.md) – Backup-First mit `scripts/update.sh`, Rollback, `scripts/migrate.py` & SBOM/CVE-Scans
* [Audit-Log & DSGVO](./docs/admin/audit-und-dsgvo.md) – SHA-256-Hash-Chain, Verifikation/Export, Rechtstexte (`/.well-known/vereinsdraht.json`) & Datensparsamkeit

### Für Entwickler & Sicherheitsprüfer

* [Technische Architektur](./docs/dev/architecture.md) – Stack, Alembic-Migrationen (`0001`–`0007`), Matrix-Appservice, Hybrid-E2EE-Grenze & Supply-Chain-Pinning
* [Flutter-Client & Web-PWA (`app/`)](./docs/dev/flutter-client.md) – Flutter 3.50.4 / Dart 3.14.4, `material_ui`, Silent-Refresh, Chat, Mängelmelder & Ausweis-Tab
* [Wake-Up-Push & Digitaler Vereinsausweis](./docs/dev/push-und-ausweis.md) – Zero-Payload-Push (`mock-push-gateway`, Sygnal), RFC-8032-Ed25519, `did:web`, SD-JWT & Sperrliste
* [Security-Design & Audit-Leitfaden](./docs/dev/security-audit-guide.md) – Token-Hashing, `FOR UPDATE`, OTP-Schutz, RBAC-Eskalationsschutz, EXIF-Stripping & SBOM-Pipeline
* [Lokales Entwicklungs- & E2E-Setup](./docs/dev/local-e2e-setup.md) – Dev-Compose, Demo-Seeder (`scripts/seed.py --reset`), Mailpit, `.http`-Suite & Test-Kommandos
* [End-to-End Test-Leitfaden (Step-by-Step)](./docs/dev/e2e-testing-walkthrough.md) – Geführter Testdurchlauf für Phase 1 & Phase 2 (VS Code `REST Client`, Admin-UI, Mock-Push-Gateway, SD-JWT & Flutter-App)

### Projekt & Planung

* Vollständige Zielarchitektur, Sicherheits- & Roadmap-Spezifikation: [ARCHITECTURE.md](./ARCHITECTURE.md)
* Aufgaben- & Ticket-Board: [Board Vereinsdraht](https://github.com/users/liberavia/projects/3)

## Lizenz

Dieses Projekt steht unter der **GNU General Public License v3.0 (GPLv3)** – siehe [LICENSE](./LICENSE).
