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
| **Admin- & Manager-UI** | Vue 3 + Vite + TypeScript + Tailwind CSS (PWA, ausgeliefert unter `/admin`) |
| **Mobile Client** | Flutter (Dart, NFC/BLE, Whitelabel-Flavors & Web-PWA) |
| **Container-Runtime** | OCI-Compose – dual-kompatibel für **Podman (`podman compose`, rootless)** & **Docker (`docker compose`)** |

## Dokumentation

* Vollständige Architektur-, Sicherheits- & Roadmap-Spezifikation: [ARCHITECTURE.md](./ARCHITECTURE.md)
* Aufgaben- & Ticket-Board: [Board Vereinsdraht](https://github.com/users/liberavia/projects/3)

## Lizenz

Dieses Projekt steht unter der **GNU General Public License v3.0 (GPLv3)** – siehe [LICENSE](./LICENSE).
