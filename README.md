# VereinsDraht

**VereinsDraht** ist eine freie, selbsthostbare (FOSS) Whitelabel-Kommunikations-, Organisations- und Zutrittslösung für Vereine (Fokus: Sportvereine, übertragbar auf Kultur-, Musik- und Fördervereine) – aufgebaut auf dem Matrix-Protokoll (`Continuwuity`), DSGVO-freundlich, standalone-first und mit minimalem Betriebsaufwand.

## Projektstatus

Das Initial-Briefing und die Architekturspezifikation sind abgeschlossen. Die operative Umsetzung ist in 3 Phasen auf dem GitHub Board **[Board Vereinsdraht](https://github.com/users/liberavia/projects/3)** organisiert:

* **Phase 1 – Core MVP:** Rootless Podman/Docker Compose (`PostgreSQL`, `Continuwuity`, `Mailpit`, `FastAPI`), Tamper-Evident Audit-Log, passwortloses Standalone-Onboarding, Matrix-Appservice, Trainings/RSVP & Vue-3-Admin-UI (`/admin`)
* **Phase 2 – Client & Alltag:** Flutter-App (Thin Client, `.well-known`-Branding, QR-Join, Chat & RSVP), Stateless Wake-Up Push, Hallen-Mängelmelder, In-App Vereinsausweis (`SD-JWT`) & Whitelabel-Branding-Pipeline
* **Phase 3 – Integrationen & Hardware:** Pluggable Adapter (`campai` & öffentliche/OSINT-Datenquellen), mobile Schlüsseltresore (`LockProvider`), `d-you` Wallet (`OpenID4VC`), authentifizierter MCP-Server & Store-Deployment-Pipeline

## Finaler Tech-Stack

| Komponente | Technologie |
| :--- | :--- |
| **Matrix Homeserver** | Continuwuity (Rust, RocksDB, Sliding Sync, Appservice) |
| **Companion-Backend** | Python 3.14 + FastAPI, SQLAlchemy 2 (async), Alembic (`venv` + `pip` + `requirements.lock`) |
| **Datenbank** | PostgreSQL (inkl. automatischem `pg_dump`-Pre-Migration-Backup) |
| **Admin- & Manager-UI** | Vue 3 + Vite + TypeScript + Tailwind CSS (PWA, Node.js 24 LTS, ausgeliefert unter `/admin`) |
| **Mobile Client** | Flutter (Dart, NFC/BLE, Whitelabel-Flavors & Web-PWA) |
| **Container-Runtime** | OCI-Compose – dual-kompatibel für **Podman (`podman compose`, rootless)** & **Docker (`docker compose`)** |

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
