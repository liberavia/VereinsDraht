# VereinsDraht – Dokumentation (Phase 1 & Phase 2)

**VereinsDraht** ist eine freie, selbsthostbare Whitelabel-Kommunikations- und Organisationsplattform für Vereine auf Basis des **Matrix-Protokolls** (`Continuwuity`), eines **Python/FastAPI Companion-Backends**, eines **Vue-3-Admin-Webinterfaces** (`/admin`) und einer **Flutter-App / Web-PWA** (`app/`).

## Überblick der umgesetzten Phasen

### Phase 1 – Core MVP (abgeschlossen)
* **Self-Hosting & Container-Stack:** Dual-kompatibles OCI-Compose (`docker-compose.yml` / `docker-compose.dev.yml`) für rootless **Podman (`podman compose`)** und **Docker (`docker compose`)** mit PostgreSQL 17, Continuwuity und dem FastAPI-Backend.
* **Passwortloses Onboarding & 4-Stufen-RBAC:** Direkt-Anlage mit persönlichem Einladungs-QR, Self-Service-Abteilungs-QR mit 6-stelligem E-Mail-OTP und Freigabe-Gate, 2-Schritt-CSV-Bulk-Import sowie hierarchisches Rollenmodell (`System-Admin`, `Vorstand`, `Abteilungsleiter`, `Trainer`, `Mitglied`).
* **Matrix-Appservice & Hybrid-E2EE:** Automatische Provisionierung von `@vd_*`-Konten, Vereins-Space (`#vd_verein`), Abteilungs-Sub-Spaces (`#vd_<slug>`), servergemanagtem Ankündigungs- und Hallenwart-Raum sowie Megolm-E2EE-verschlüsselten `#team-chat`-Räumen.
* **Sportstätten, Trainings & Live-Zu-/Absagen:** Stammdaten für Sportstätten, wiederkehrende Trainingsserien, Termin-Generierung (`lead_time_hours`, `horizon_days`) und REST-Zu-/Absagen (`YES` / `NO` / `MAYBE`).
* **Sicherheit & Auditierbarkeit:** Hash-verkettetes SHA-256-Audit-Log (`/api/v1/audit-logs`), sofortiges Offboarding (Token-Widerruf + Matrix-Room-Kick), gepinnte Lockfiles (`--require-hashes`, `npm ci`) sowie automatische `pg_dump`-Backups vor Datenbank-Migrationen.

### Phase 2 – Client & Alltag (abgeschlossen)
* **Dauerhafter Mobile-Login & Passwortloses Matrix:** Atomare Refresh-Token-Rotation mit Replay-Schutz (`POST /api/v1/auth/refresh`, `/api/v1/auth/devices`) und passwortloser Matrix-Login (`m.login.application_service`) direkt beim Aktivieren.
* **Flutter-Thin-Client & Web-PWA (`app/`):** Dynamic `.well-known`-Branding, QR-Onboarding, biometrischer App-Lock, Trainings & 1-Tap-RSVP, Matrix-Chat, Geräteverwaltung & Desktop-Admin-QR-Login.
* **Sportstätten-Mängelmelder:** Backend (`FacilityIssue`, Alembic `0005`, EXIF-Stripping, Matrix-Bridge `#vd_hallenwart-meldungen`, Sportamt-CSV-Export), Admin-UI-Board (`/facility-issues`) und Schnellmeldung in der Flutter-App.
* **Zero-Payload Wake-Up-Push:** Lokaler Strict-Mode-Inspector (`sim/mock-push-gateway/`), Sygnal-Produktionsvorlage (`infra/sygnal/`), `PushSubscription`/`PushEvent` (Alembic `0006`) mit sofortiger Offboarding-Löschung sowie Flutter-Event-Auflösung mit `[Ja]`/`[Nein]`-Direktaktionen.
* **Offline-prüfbarer Digitaler Vereinsausweis (`SD-JWT` / `did:web`):** Pure-Python RFC-8032-Ed25519, `/.well-known/did.json`, signierte Sperrliste (`/.well-known/member-card-revocations.json`), Admin-UI-Template-Editor (`card_template.json`, Alembic `0007`) und offline-fähiger Ausweis-Tab in der Flutter-App.
* **Whitelabel-Fork-Pipeline:** Zentrales [`whitelabel/brand.json`](../whitelabel/brand.json), JSON-Schema, Demo-Assets, idempotentes [`scripts/apply_branding.py`](../scripts/apply_branding.py) (`--apply` / `--check`) und VS-Code-Task.

---

## Navigation

### Für Vereins-Admins & Vorstand

1. [Installation & Self-Hosting (Podman & Docker)](admin/installation-docker.md) – Produktivbetrieb, `.env`, Continuwuity, Appservice-Registrierung, Reverse-Proxy & `/healthz`
2. [Mitgliederverwaltung & Onboarding](admin/mitglieder-und-onboarding.md) – Alle 3 Onboarding-Wege, 4-Stufen-Rollenmodell und Offboarding
3. [Admin-Webinterface (`/admin`)](admin/admin-webinterface.md) – Bedienung der Vue-3-PWA, Login (Magic-Link/QR), DIN-A4-QR-Aushänge, CSV-Import, Mängelmelder & Ausweis-Template-Editor
4. [Fork- & Whitelabeling-Leitfaden](admin/fork-und-whitelabeling.md) – Konfliktarme Fork-Personalisierung mit `whitelabel/brand.json` & `scripts/apply_branding.py`
5. [Updates, Backups & Patching](admin/updates-und-patching.md) – Backup-First mit `scripts/update.sh`, Rollbacks, `scripts/migrate.py` und CVE-/SBOM-Prüfungen
6. [Audit-Log & DSGVO](admin/audit-und-dsgvo.md) – Manipulationssichere Hash-Chain, Verifikation/Export, Rechtstexte (`/.well-known/vereinsdraht.json`) & Datensparsamkeit

### Für Entwickler & Sicherheitsprüfer

7. [Technische Architektur](dev/architecture.md) – Stack, Datenbank-Migrationen (`0001`–`0007`), Matrix-Appservice, Hybrid-E2EE-Grenze & Supply-Chain-Pinning
8. [Flutter-Client & Web-PWA (`app/`)](dev/flutter-client.md) – Flutter 3.50.4 / Dart 3.14.4, `material_ui`, Silent-Refresh, Chat, Mängelmelder & Ausweis-Tab
9. [Wake-Up-Push & Digitaler Vereinsausweis](dev/push-und-ausweis.md) – Zero-Payload-Push (`mock-push-gateway`, Sygnal), RFC-8032-Ed25519, `did:web`, SD-JWT & Sperrliste
10. [Security-Design & Audit-Leitfaden](dev/security-audit-guide.md) – Token-Hashing, `FOR UPDATE`, OTP-Schutz, RBAC-Eskalationsschutz, EXIF-Stripping & SBOM-Pipeline
11. [Lokales Entwicklungs- & E2E-Setup](dev/local-e2e-setup.md) – Dev-Stack (`docker-compose.dev.yml`), Seeder (`scripts/seed.py`), Mailpit, `.http`-Suite & Test-Kommandos
12. [End-to-End Test-Leitfaden (Step-by-Step)](dev/e2e-testing-walkthrough.md) – Geführter Durchstich für Phase 1 & Phase 2 mit VS Code (`REST Client`), Admin-UI, Mock-Push-Gateway, SD-JWT & Flutter-App

---

## Lizenz & App-Store-Hinweis

VereinsDraht steht unter der **GNU General Public License v3.0 (GPLv3)** – siehe [LICENSE](../LICENSE).

> **Hinweis für iOS-/App-Store-Distribution:** Da die GPLv3 weitergehende Beschränkungen Dritter untersagt, müssen bei einer Veröffentlichung der mobilen Flutter-App (`app/`) über den Apple App Store die Lizenzbedingungen und ggf. erforderliche App-Store-Ausnahmen bzw. Signing-Vorgaben des jeweiligen Vereins-Developer-Accounts rechtlich geprüft werden. Die Web-PWA lässt sich jederzeit direkt über die Vereins-Domain ausliefern.

---

## Schnellstart (Lokal / Entwicklung)

Für eine vollständige lokale Testumgebung mit PostgreSQL, Continuwuity, Mailpit, Mock-Push-Gateway und Demodaten (*TSV Musterstadt*):

```bash
# 1. Umgebungsvariablen anlegen
cp .env.example .env

# 2. Dev-Stack starten (Podman oder Docker)
podman compose -f docker-compose.dev.yml up -d
# Alternativ: docker compose -f docker-compose.dev.yml up -d

# 3. Datenbank migrieren (inkl. pg_dump-Backup) und Demodaten seeden
backend/.venv/bin/python scripts/migrate.py
backend/.venv/bin/python scripts/seed.py --reset
```

Alle Details zur Einrichtung der Python-`.venv`, des Admin-UIs, der Flutter-App und der E2E-Tests stehen im [Leitfaden zum lokalen Entwicklungs- & E2E-Setup](dev/local-e2e-setup.md).
