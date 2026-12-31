# Technische Architektur (Phase 1 & Phase 2)

Dieses Dokument beschreibt den realisierten technischen Stack von VereinsDraht (Phase 1 Core MVP + Phase 2 Client & Alltag), die Datenbank- und Matrix-Struktur, die Hybrid-E2EE-Sicherheitsgrenze, das Zero-Payload-Push- und SD-JWT-Konzept sowie das Supply-Chain-Modell.

---

## 1. Systemüberblick & Stack

```text
  Admin-Browser / PWA (/admin)      Flutter App / PWA (app/)         Matrix (Continuwuity)
             │                                 │                               │
             │ HTTPS (/admin, /api/v1)         │ HTTPS (/api/v1, /.well-known) │ HTTPS (/_matrix/*)
             └───────────────┬─────────────────┘                               │
                             ▼                                                 ▼
                   ┌──────────────────────────────────┐       ┌──────────────────────────────────┐
                   │ Companion-Backend (FastAPI)      │◄─────►│ Continuwuity (Matrix Homeserver) │
                   │ - Python 3.14, SQLAlchemy 2 async│ AS-API│ - Rust + RocksDB                 │
                   │ - Alembic (0001–0007)            │       │ - allow_registration = false     │
                   │ - Pure-Python Ed25519 / SD-JWT   │       │ - allow_encryption = true        │
                   │ - Static Vue 3 SPA (/admin)      │       └──────────────────────────────────┘
                   └────────┬────────────────┬────────┘
                            │ asyncpg        │ Zero-Payload Wake-Up ({event_id, pushkey})
                            ▼                ▼
                   ┌──────────────────┐  ┌──────────────────────────────────┐
                   │ PostgreSQL 17    │  │ Push-Gateway                     │
                   │ (Single Source   │  │ - Dev: sim/mock-push-gateway     │
                   │  of Truth)       │  │ - Prod: Sygnal (FCM v1 / APNs)   │
                   └──────────────────┘  └──────────────────────────────────┘
```

### Realisierte Komponenten im Detail

* **Companion-Backend ([backend/](../../backend/)):**
  * **Python 3.14** (`python:3.14.6-slim` im [backend/Dockerfile](../../backend/Dockerfile), non-root `appuser` UID/GID `10001`) + **FastAPI** + **Pydantic v2 / pydantic-settings**.
  * **Kryptografie ohne native Drittanbieter-Deps ([backend/app/crypto/](../../backend/app/crypto/)):** Pure-Python RFC-8032 Ed25519, W3C `did:web` (`/.well-known/did.json`) und IETF SD-JWT (`vc+sd-jwt`) mit Selective Disclosure & signierter Sperrliste.
  * **SQLAlchemy 2 (async)** mit `asyncpg` und **PostgreSQL 17** (`docker.io/library/postgres:17.2-alpine`).
  * **Alembic-Migrationen (`backend/alembic/versions/`):**
    * `0001_audit_logs.py` – Append-only Hash-Chain-Audit-Log (`audit_logs`)
    * `0002_members_divisions_auth.py` – `divisions`, `members`, `member_divisions`, `auth_tokens`
    * `0003_club_settings.py` – Singleton-Tabelle `club_settings` (`id=1`) für Branding & DSGVO-Links
    * `0004_facilities_trainings_rsvp.py` – `facilities`, `training_series`, `training_sessions`, `training_rsvps`
    * `0005_facility_issues.py` – `facility_issues` (Sportstätten-Mängelmelder inkl. bereinigter Foto-Anhänge)
    * `0006_push_subscriptions_and_events.py` – `push_subscriptions` & `push_events` (Zero-Payload Wake-Up-Push)
    * `0007_card_template.py` – `club_settings.card_template` (`JSONB`, Layout-Konfiguration für den digitalen Vereinsausweis)
* **Matrix Homeserver (`Continuwuity`):**
  * Gepinntes Image `forgejo.ellis.link/continuwuation/continuwuity:v26.11.1` mit eingebetteter RocksDB.
  * Exklusive Appservice-Namespaces: `@vd_.*:<server_name>` für virtuelle Vereinsmitglieder und `#vd_.*:<server_name>` für Vereins-/Abteilungsräume.
  * Passwortloser Client-Login über `m.login.application_service` beim Aktivieren des Einladungs-QRs.
* **Admin- & Manager-UI ([admin-ui/](../../admin-ui/)):**
  * **Vue 3** + **Vite 6** + **TypeScript** + **Tailwind CSS v4** + **Pinia** + **Vue Router** + **vite-plugin-pwa** (Node.js 24 LTS).
  * Im Build nach `admin-ui/dist/` kompiliert und direkt vom FastAPI-Backend unter `/admin` (mit SPA-Fallback auf `index.html`) ausgeliefert.
* **Mobile Client & Web-PWA ([app/](../../app/)):**
  * **Flutter 3.50.4 / Dart 3.14.4** mit `package:material_ui/material_ui.dart` (Details: [Flutter-Client & Web-PWA](flutter-client.md)).
* **Zero-Payload Push-Infrastruktur ([sim/mock-push-gateway/](../../sim/mock-push-gateway/) & [infra/sygnal/](../../infra/sygnal/)):**
  * Lokaler Python-Stdlib-Simulator mit Strict-Mode-Inspector (`http://127.0.0.1:5005/`) und dokumentierte Sygnal-Vorlage für Produktion (Details: [Wake-Up-Push & Digitaler Vereinsausweis](push-und-ausweis.md)).
* **Whitelabel-Fork-Pipeline ([whitelabel/](../../whitelabel/) & [scripts/apply_branding.py](../../scripts/apply_branding.py)):**
  * Zentrale `brand.json`, JSON-Schema und idempotentes Branding-Skript für konfliktfreie Vereins-Forks (Details: [Fork- & Whitelabeling-Leitfaden](../admin/fork-und-whitelabeling.md)).

---

## 2. Montierte API-Endpunkte ([backend/app/main.py](../../backend/app/main.py))

| Pfad-Präfix / Route | Zweck |
| :--- | :--- |
| `GET /healthz` | Liveness & PostgreSQL-Readiness (`SELECT 1`) |
| `GET /.well-known/vereinsdraht.json` | Öffentliches Club-Branding, Endpunkte & DSGVO-Rechtstexte |
| `GET /.well-known/did.json` | Öffentliches W3C-`did:web`-Dokument mit Ed25519 Public JWK |
| `GET /.well-known/member-card-revocations.json` | Ed25519-signierte Sperrliste gesperrter/ausgetretener Mitglieder (nur opake UUIDs) |
| `GET /admin`, `GET /admin/{full_path:path}` | Statische Auslieferung der Vue-3-Admin-PWA |
| `/api/v1/auth/*` | Magic-Link (`request`/`verify`), QR-Login (`start`/`approve`/`status`), Refresh-Token-Rotation (`refresh`), Geräteverwaltung (`devices`), `logout`, `me` |
| `/api/v1/divisions/*` | Abteilungs-CRUD (`GET`, `POST`, `PATCH`) & Abteilungs-Beitritts-QR (`POST /{id}/join-qr`) |
| `/api/v1/join/*` | Öffentlicher Self-Join via Abteilungs-QR (`request-otp`, `verify-otp`) |
| `/api/v1/members/*` | Mitglieder-CRUD (inkl. hierarchischer Rollenänderung), `/invite`, `/pending`, `/approve`, `/reject`, `/deactivate`, `/reactivate`, `/import-csv` |
| `/api/v1/onboarding/*` | Einladungs-Aktivierung (`POST /activate` inkl. Refresh- & Matrix-Token) & Matrix-Resync (`POST /sync/{member_id}`) |
| `/api/v1/facilities/*` | Sportstätten-Stammdaten (`GET`, `POST`, `PATCH`, `DELETE`) |
| `/api/v1/facility-issues/*` | Sportstätten-Mängelmelder (`GET`, `POST` inkl. EXIF-Stripping, `PATCH`, `/export?format=csv|json`) |
| `/api/v1/trainings/*` | Trainingsserien (`series`, `series/generate`), Termine (`sessions`) & Live-Zu-/Absagen (`rsvp`, `rsvps`) |
| `/api/v1/push/*` | Anonyme `PushSubscription`-Verwaltung (`/subscriptions`), Wake-Up-Dispatch (`/dispatch/training/{id}`), TLS-Event-Auflösung (`/events/{event_id}`) |
| `/api/v1/member-card/*` | SD-JWT-Ausstellung (`POST /issue`), Online-Prüfung (`POST /verify`), Ausweis-Template (`GET`/`PUT /template`) |
| `/api/v1/settings/branding` | Lesen (`GET`) und Aktualisieren (`PUT`) der `ClubSettings` |
| `/api/v1/audit-logs/*` | Abfrage (`GET`), Hash-Chain-Verifikation (`/verify`) und Export (`/export?format=json|csv`) |

---

## 3. Matrix-Struktur & Hybrid-E2EE-Sicherheitsgrenze

Die Raum- und Space-Provisionierung liegt gekapselt in [backend/app/matrix/provisioning.py](../../backend/app/matrix/provisioning.py) und [backend/app/matrix/membership_sync.py](../../backend/app/matrix/membership_sync.py):

### Raum-Hierarchie (`#vd_*`)

* **Vereins-Root-Space:** `#vd_verein:<server_name>` (`type: m.space`)
* **Vereinsweiter Hallenwart-Raum:** `#vd_hallenwart-meldungen:<server_name>` (nur für `coach`, `division_head`, `board`, `system_admin` zugänglich)
* **Pro Abteilung (`<slug>`):**
  * **Abteilungs-Sub-Space:** `#vd_<slug>:<server_name>` (`type: m.space`)
  * **Ankündigungen:** `#vd_<slug>_ankuendigungen:<server_name>` – Power-Level `events_default = 50` (Read-only für `member` PL `0`; Schreibrechte für `coach` PL `50` / `division_head` & `board` PL `75` / Bot PL `100`)
  * **Team-Chat:** `#vd_<slug>_team-chat:<server_name>` – mit `m.room.encryption` (`m.megolm.v1.aes-sha2`) initialisiert

### Hybrid-E2EE-Sicherheitsgrenze

| Bereich | Verschlüsselung & Source of Truth | Begründung |
| :--- | :--- | :--- |
| **Trainings, Sportstätten, Mängel, Zu-/Absagen & Mitglieder** | **Companion-Backend (PostgreSQL + REST-API)** | *Single Source of Truth*: Kein fragiler E2EE-Bot nötig; Flutter-App, Admin-UI und spätere MCP-Tools lesen denselben konsistenten Datenstand. |
| **`#vd_<slug>_ankuendigungen` & `#vd_hallenwart-meldungen`** | **TLS-only (server-gemanagt, ohne E2EE)** | Erlaubt zuverlässige automatisierte Ausspielung von Ankündigungen und Mängeltickets durch den Appservice. |
| **`#vd_<slug>_team-chat` & 1:1-Direktnachrichten** | **Strikte Megolm-E2EE (`m.megolm.v1.aes-sha2`)** | Maximale Vertraulichkeit der Mitglieder-Kommunikation; Inhalte sind technisch weder vom Companion-Backend noch im Audit-Log einsehbar. |
| **Externe Push-Gateways (FCM / APNs / Sygnal)** | **Zero-Payload (nur opake `event_id` + `pushkey`)** | Klartext-Details werden erst nach dem Aufwachen direkt per TLS vom Vereinsserver abgerufen. |

---

## 4. GPLv3 & Supply-Chain-Pinning

* **Lizenz:** Alle Eigenentwicklungen stehen unter der **GNU GPLv3** ([LICENSE](../../LICENSE)).
* **Deterministisches Dependency-Pinning:**
  * **Python:** `backend/requirements.lock` und `backend/requirements-dev.lock` enthalten SHA-256-Hashes aller Transitiv-Abhängigkeiten. Installationen in CI und Container erfolgen ausschließlich mit `pip install --require-hashes`.
  * **Frontend:** `admin-ui/package-lock.json` erzwingt exakte Paketversionen via `npm ci`.
  * **Flutter:** `app/pubspec.lock` pinnt alle Dart/Flutter-Pakete bei minimaler Abhängigkeitsliste (`material_ui`, `cupertino_icons`, `http`, `flutter_lints`).
  * **Container-Images:** Alle Images in `docker-compose.yml` und `docker-compose.dev.yml` verwenden exakte SemVer-Tags (`postgres:17.2-alpine`, `continuwuity:v26.11.1`, `mailpit:v1.35.1`, `python:3.14.6-slim`).

---

*Zurück zur [Übersicht](../index.md) · Weiter zum [Flutter-Client & Web-PWA](flutter-client.md)*
