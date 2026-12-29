# VereinsDraht – Dokumentation (Phase 1: Core MVP)

**VereinsDraht** ist eine freie, selbsthostbare Whitelabel-Kommunikations- und Organisationsplattform für Vereine auf Basis des **Matrix-Protokolls** (`Continuwuity`), eines **Python/FastAPI Companion-Backends** und eines **Vue-3-Admin-Webinterfaces** (`/admin`).

## Überblick Phase 1 (Core MVP)

In Phase 1 bildet das Companion-Backend zusammen mit PostgreSQL und Continuwuity das vollständige Fundament für den eigenständigen Vereinsbetrieb (**Standalone-First**, ohne externe Pflicht-Systeme):

* **Self-Hosting & Container-Stack:** Dual-kompatibles OCI-Compose (`docker-compose.yml` / `docker-compose.dev.yml`) für rootless **Podman (`podman compose`)** und **Docker (`docker compose`)** mit PostgreSQL 17, Continuwuity und dem FastAPI-Backend.
* **Passwortloses Onboarding & RBAC:** Direkt-Anlage mit persönlichem Einladungs-QR, Self-Service-Abteilungs-QR mit 6-stelligem E-Mail-OTP und Freigabe-Gate sowie 2-Schritt-CSV-Bulk-Import (Dry-Run → Commit).
* **Matrix-Appservice & Hybrid-E2EE:** Automatische Provisionierung von `@vd_*`-Konten, Vereins-Space (`#vd_verein`), Abteilungs-Sub-Spaces (`#vd_<slug>`), servergemanagtem Ankündigungs- und Hallenwart-Raum sowie Megolm-E2EE-verschlüsselten `#team-chat`-Räumen.
* **Trainings, Hallen & Live-RSVP:** Stammdaten für Sportstätten, wiederkehrende Trainingsserien, Termin-Generierung (`lead_time_hours`, `horizon_days`) und REST-RSVP (`YES` / `NO` / `MAYBE`).
* **Sicherheit & Auditierbarkeit:** Hash-verkettetes SHA-256-Audit-Log (`/api/v1/audit-logs`), sofortiges Offboarding (Token-Widerruf + Matrix-Room-Kick), gepinnte Lockfiles (`--require-hashes`, `npm ci`) sowie automatische `pg_dump`-Backups vor Datenbank-Migrationen.

---

## Navigation

### Für Vereins-Admins & Vorstand

1. [Installation & Self-Hosting (Podman & Docker)](admin/installation-docker.md) – Produktivbetrieb, `.env`, Continuwuity, Appservice-Registrierung, Reverse-Proxy & `/healthz`
2. [Mitgliederverwaltung & Onboarding](admin/mitglieder-und-onboarding.md) – Alle 3 Onboarding-Wege, Rollenmodell (`System-Admin`, `Vorstand`, `Trainer`, `Mitglied`) und Offboarding
3. [Admin-Webinterface (`/admin`)](admin/admin-webinterface.md) – Bedienung der Vue-3-PWA, Login (Magic-Link/QR), DIN-A4-QR-Aushänge, CSV-Import & Live-RSVP
4. [Updates, Backups & Patching](admin/updates-und-patching.md) – Backup-First mit `scripts/update.sh`, Rollbacks, `scripts/migrate.py` und CVE-/SBOM-Prüfungen
5. [Audit-Log & DSGVO](admin/audit-und-dsgvo.md) – Manipulationssichere Hash-Chain, Verifikation/Export, Rechtstexte (`/.well-known/vereinsdraht.json`) & Datensparsamkeit

### Für Entwickler & Sicherheitsprüfer

6. [Technische Architektur (Phase 1)](dev/architecture.md) – Stack, Datenbank-Migrationen (`0001`–`0004`), Matrix-Appservice, Hybrid-E2EE-Grenze & Supply-Chain-Pinning
7. [Security-Design & Audit-Leitfaden](dev/security-audit-guide.md) – Token-Hashing, `FOR UPDATE`, OTP-Schutz, RBAC-Eskalationsschutz, Path-Traversal-Schutz & SBOM-Pipeline
8. [Lokales Entwicklungs- & E2E-Setup](dev/local-e2e-setup.md) – Dev-Stack (`docker-compose.dev.yml`), Seeder (`scripts/seed.py`), Mailpit, `.http`-Suite & Test-Kommandos

---

## Lizenz & App-Store-Hinweis

VereinsDraht steht unter der **GNU General Public License v3.0 (GPLv3)** – siehe [LICENSE](../LICENSE).

> **Hinweis für spätere iOS-/App-Store-Distribution (Phase 2/3):** Da die GPLv3 weitergehende Beschränkungen Dritter untersagt, müssen bei einer späteren Veröffentlichung der mobilen Flutter-App (`app/`) über den Apple App Store die Lizenzbedingungen und ggf. erforderliche App-Store-Ausnahmen bzw. Signing-Vorgaben des jeweiligen Vereins-Developer-Accounts rechtlich geprüft und berücksichtigt werden.

---

## Schnellstart (Lokal / Entwicklung)

Für eine vollständige lokale Testumgebung mit PostgreSQL, Continuwuity, Mailpit und Demodaten (*TSV Musterstadt*):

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

Alle Details zur Einrichtung der Python-`.venv`, des Admin-UIs und der E2E-Tests beschreibt der [Leitfaden zum lokalen Entwicklungs- & E2E-Setup](dev/local-e2e-setup.md).
