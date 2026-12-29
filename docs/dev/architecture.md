# Technische Architektur (Phase 1 – Core MVP)

Dieses Dokument beschreibt den realisierten technischen Stack von VereinsDraht Phase 1, die Datenbank- und Matrix-Struktur, die Hybrid-E2EE-Sicherheitsgrenze sowie das Supply-Chain-Modell.

---

## 1. Systemüberblick & Stack

```text
  Browser / PWA (/admin)                     Matrix-Clients / REST-Clients
            │                                          │
            │ HTTPS (/admin, /api/v1, /.well-known)    │ HTTPS (/_matrix/*)
            ▼                                          ▼
  ┌──────────────────────────────────┐       ┌──────────────────────────────────┐
  │ Companion-Backend (FastAPI)      │◄─────►│ Continuwuity (Matrix Homeserver) │
  │ - Python 3.14, SQLAlchemy 2 async│ AS-API│ - Rust + RocksDB                 │
  │ - Alembic (0001–0004)            │       │ - allow_registration = false     │
  │ - Static Vue 3 SPA (/admin)      │       │ - allow_encryption = true        │
  └────────────────┬─────────────────┘       └──────────────────────────────────┘
                   │ asyncpg
                   ▼
  ┌──────────────────────────────────┐
  │ PostgreSQL 17 (17.2-alpine)      │
  │ - Single Source of Truth         │
  └──────────────────────────────────┘
```

### Realisierte Komponenten im Detail

* **Companion-Backend ([backend/](../../backend/)):**
  * **Python 3.14** (`python:3.14.6-slim` im [backend/Dockerfile](../../backend/Dockerfile), non-root `appuser` UID/GID `10001`) + **FastAPI** + **Pydantic v2 / pydantic-settings**.
  * **SQLAlchemy 2 (async)** mit `asyncpg` und **PostgreSQL 17** (`docker.io/library/postgres:17.2-alpine`).
  * **Alembic-Migrationen (`backend/alembic/versions/`):**
    * `0001_audit_logs.py` – Append-only Hash-Chain-Audit-Log (`audit_logs`)
    * `0002_members_divisions_auth.py` – `divisions`, `members`, `member_divisions`, `auth_tokens`
    * `0003_club_settings.py` – Singleton-Tabelle `club_settings` (`id=1`) für Branding & DSGVO-Links
    * `0004_facilities_trainings_rsvp.py` – `facilities`, `training_series`, `training_sessions`, `training_rsvps`
* **Matrix Homeserver (`Continuwuity`):**
  * Gepinntes Image `forgejo.ellis.link/continuwuation/continuwuity:v26.11.1` mit eingebetteter RocksDB.
  * Exklusive Appservice-Namespaces: `@vd_.*:<server_name>` für virtuelle Vereinsmitglieder und `#vd_.*:<server_name>` für Vereins-/Abteilungsräume.
* **Admin- & Manager-UI ([admin-ui/](../../admin-ui/)):**
  * **Vue 3** (`^3.5.13`) + **Vite 6** (`^6.2.0`) + **TypeScript** + **Tailwind CSS v4** + **Pinia** + **Vue Router** + **vite-plugin-pwa**.
  * Im Build nach `admin-ui/dist/` kompiliert und direkt vom FastAPI-Backend unter `/admin` (mit SPA-Fallback auf `index.html`) ausgeliefert.

---

## 2. Montierte API-Endpunkte ([backend/app/main.py](../../backend/app/main.py))

| Pfad-Präfix / Route | Zweck |
| :--- | :--- |
| `GET /healthz` | Liveness & PostgreSQL-Readiness (`SELECT 1`) |
| `GET /.well-known/vereinsdraht.json` | Öffentliches Club-Branding, Endpunkte & DSGVO-Rechtstexte |
| `GET /admin`, `GET /admin/{full_path:path}` | Statische Auslieferung der Vue-3-Admin-PWA |
| `/api/v1/auth/*` | Magic-Link (`request`/`verify`), QR-Login (`start`/`approve`/`status`), `logout`, `me` |
| `/api/v1/divisions/*` | Abteilungs-CRUD (`GET`, `POST`, `PATCH`) & Abteilungs-Beitritts-QR (`POST /{id}/join-qr`) |
| `/api/v1/join/*` | Öffentlicher Self-Join via Abteilungs-QR (`request-otp`, `verify-otp`) |
| `/api/v1/members/*` | Mitglieder-CRUD, `/invite`, `/pending`, `/approve`, `/reject`, `/deactivate`, `/import-csv` |
| `/api/v1/onboarding/*` | Einladungs-Aktivierung (`POST /activate`) & Matrix-Resync (`POST /sync/{member_id}`) |
| `/api/v1/facilities/*` | Sportstätten-Stammdaten (`GET`, `POST`, `PATCH`, `DELETE`) |
| `/api/v1/trainings/*` | Trainingsserien (`series`, `series/generate`), Termine (`sessions`) & Live-RSVP (`rsvp`, `rsvps`) |
| `/api/v1/settings/branding` | Lesen (`GET`) und Aktualisieren (`PUT`) der `ClubSettings` |
| `/api/v1/audit-logs/*` | Abfrage (`GET`), Hash-Chain-Verifikation (`/verify`) und Export (`/export?format=json|csv`) |

---

## 3. Matrix-Struktur & Hybrid-E2EE-Sicherheitsgrenze

Die Raum- und Space-Provisionierung liegt gekapselt in [backend/app/matrix/provisioning.py](../../backend/app/matrix/provisioning.py) und [backend/app/matrix/membership_sync.py](../../backend/app/matrix/membership_sync.py):

### Raum-Hierarchie (`#vd_*`)

* **Vereins-Root-Space:** `#vd_verein:<server_name>` (`type: m.space`)
* **Vereinsweiter Hallenwart-Raum:** `#vd_hallenwart-meldungen:<server_name>` (nur für `coach`, `board`, `system_admin` zugänglich)
* **Pro Abteilung (`<slug>`):**
  * **Abteilungs-Sub-Space:** `#vd_<slug>:<server_name>` (`type: m.space`)
  * **Ankündigungen:** `#vd_<slug>_ankuendigungen:<server_name>` – Power-Level `events_default = 50` (Read-only für `member` mit PL `0`; Schreibrechte für `coach` PL `50` / `board` PL `75` / Bot PL `100`)
  * **Team-Chat:** `#vd_<slug>_team-chat:<server_name>` – mit `m.room.encryption` (`m.megolm.v1.aes-sha2`) initialisiert

### Hybrid-E2EE-Sicherheitsgrenze

| Bereich | Verschlüsselung & Source of Truth | Begründung |
| :--- | :--- | :--- |
| **Trainings, Hallen, RSVPs & Mitglieder** | **Companion-Backend (PostgreSQL + REST-API)** | *Single Source of Truth*: Kein fragiler E2EE-Bot nötig; App, Admin-UI und spätere MCP-Tools lesen denselben konsistenten Datenstand. |
| **`#vd_<slug>_ankuendigungen` & `#vd_hallenwart-meldungen`** | **TLS-only (server-gemanagt, ohne E2EE)** | Erlaubt zuverlässige automatisierte Ausspielung von Ankündigungen und Mängeltickets durch den Appservice. |
| **`#vd_<slug>_team-chat` & 1:1-Direktnachrichten** | **Strikte Megolm-E2EE (`m.megolm.v1.aes-sha2`)** | Maximale Vertraulichkeit der Mitglieder-Kommunikation; Inhalte sind technisch weder vom Companion-Backend noch im Audit-Log einsehbar. |

---

## 4. GPLv3 & Supply-Chain-Pinning

* **Lizenz:** Alle Eigenentwicklungen stehen unter der **GNU GPLv3** ([LICENSE](../../LICENSE)).
* **Deterministisches Dependency-Pinning:**
  * **Python:** `backend/requirements.lock` und `backend/requirements-dev.lock` enthalten SHA-256-Hashes aller Transitiv-Abhängigkeiten. Installationen in CI und Container erfolgen ausschließlich mit `pip install --require-hashes`.
  * **Frontend:** `admin-ui/package-lock.json` erzwingt exakte Paketversionen via `npm ci`.
  * **Container-Images:** Alle Images in `docker-compose.yml` und `docker-compose.dev.yml` verwenden exakte SemVer-Tags (`postgres:17.2-alpine`, `continuwuity:v26.11.1`, `mailpit:v1.35.1`, `python:3.14.6-slim`).

---

*Zurück zur [Übersicht](../index.md) · Weiter zum [Security-Design & Audit-Leitfaden](security-audit-guide.md)*
