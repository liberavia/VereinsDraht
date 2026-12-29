# Updates, Backups & Patching

VereinsDraht verfolgt das **Backup-First-Prinzip**: Vor jeder Datenbank-Migration und jedem Container-Update wird automatisch ein konsistenter PostgreSQL-Dump erstellt. Sämtliche Container-Images in [docker-compose.yml](../../docker-compose.yml) nutzen strikt gepinnte SemVer-Tags (keine `:latest`-Tags).

---

## 1. Update- & Migrations-Werkzeuge im Überblick

| Werkzeug | Zweck | Wann einsetzen? |
| :--- | :--- | :--- |
| [scripts/update.sh](../../scripts/update.sh) | Vollständiges Backup-First-Update & Rollback für Compose-Deployments (`podman compose` & `docker compose`) | Produktive Updates & Notfall-Rollbacks |
| [scripts/migrate.py](../../scripts/migrate.py) | Eigenständiger Pre-Migration-`pg_dump` + `alembic upgrade head` (Python Stdlib) | Lokale Entwicklung, CI oder direkte Host-Migration |

---

## 2. Schritt-für-Schritt-Update mit `scripts/update.sh`

Das Skript [scripts/update.sh](../../scripts/update.sh) erkennt automatisch `docker compose` oder `podman compose` (übersteuerbar per Umgebungsvariable `COMPOSE_CMD`, z. B. `COMPOSE_CMD="podman compose"`).

### Unterstützte CLI-Flags von `scripts/update.sh`

```text
Usage: scripts/update.sh [OPTIONS]

Options:
  --dry-run                Print every planned step without modifying state
  --version <ver>          Version label for pre-migration backup filename
                           (defaults to APP_VERSION in .env, or 0.1.0)
  --rollback <backup.sql>  Validate backup file, restore into postgres via psql,
                           and restart companion-backend
  --compose-file <path>    Compose file path (default: docker-compose.yml)
  -h, --help               Show this help message
```

### Empfohlener Update-Ablauf

1. **Neuen Release-Stand holen** (z. B. `git fetch --tags && git checkout <tag>` oder `git pull`).
2. **Trockenlauf prüfen (`--dry-run`):**
   ```bash
   ./scripts/update.sh --dry-run --version 0.1.1
   ```
   Prüfen Sie den angezeigten Compose-Befehl, den Backup-Dateipfad und die geplanten Schritte.
3. **Produktives Update ausführen:**
   ```bash
   ./scripts/update.sh --version 0.1.1
   ```
   Das Skript führt dabei strikt in dieser Reihenfolge aus:
   1. Prüft, ob `.env` vorhanden ist (bricht sonst ab).
   2. Wartet auf `pg_isready` und erstellt ein konsistentes Backup via `compose exec -T postgres pg_dump --clean --if-exists --no-owner --no-privileges` nach `./backups/pre-migrate-<YYYYMMDDTHHMMSSZ>-<version>.sql`. Ist der Dump leer oder schlägt fehl, bricht das Update **vor** jedem Pull oder Schema-Eingriff ab.
   3. Lädt gepinnte Basis-Images (`compose pull --ignore-buildable`) und baut `companion-backend` neu (`compose build companion-backend`).
   4. Führt `alembic -c alembic.ini upgrade head` aus (im `companion-backend`-Container falls `/app/alembic.ini` vorhanden ist, sonst über den Host-Fallback `backend/.venv/bin/python scripts/migrate.py --skip-backup`).
   5. Startet den aktualisierten Stack (`compose up -d --remove-orphans`) und gibt den Status via `compose ps` aus.
4. **Abschlussprüfung:** Kontrollieren Sie `/healthz` sowie das Admin-Webinterface unter `/admin/system`.

---

## 3. Direkte Datenbank-Migration mit `scripts/migrate.py`

Für Host-Setups (oder falls Sie Backups/Migrationen unabhängig vom Compose-Rebuild ausführen möchten) steht [scripts/migrate.py](../../scripts/migrate.py) bereit:

```bash
# Trockenlauf
backend/.venv/bin/python scripts/migrate.py --dry-run

# Produktiver Lauf: erstellt Backup in BACKUP_DIR und führt alembic upgrade head aus
backend/.venv/bin/python scripts/migrate.py --version 0.1.1
```

Relevante Flags:
* `--dry-run` – Validiert Konfiguration und gibt geplante Aktionen ohne Ausführung aus.
* `--skip-backup` – Überspringt den `pg_dump`-Schritt (nur verwenden, wenn bereits ein frisches Backup erstellt wurde).
* `--backup-dir <pfad>` – Zielverzeichnis für SQL-Dumps (Standard: `BACKUP_DIR` aus Umgebung/`.env` bzw. `backups`).
* `--version <ver>` – Versionslabel im Dateinamen `pre-migrate-<UTC>-<version>.sql` (Standard: `APP_VERSION` oder `0.1.0`).
* `--target <rev>` – Alembic-Zielrevision (Standard: `head`).
* `--database-url <url>` – Überschreibt `DATABASE_URL` (akzeptiert `postgresql+asyncpg://`, wird intern sicher für `pg_dump` normalisiert).
* `--alembic-ini <pfad>` – Pfad zur `alembic.ini` (Standard: `backend/alembic.ini`).

---

## 4. Rollback-Prozedur

Schlägt ein Update fehl oder treten nach einem Release Probleme auf, können Sie den Datenbankzustand direkt auf den Pre-Migration-Dump zurückrollen:

```bash
# 1. Geplante Rollback-Schritte prüfen
./scripts/update.sh --dry-run --rollback backups/pre-migrate-20261229T100000Z-0.1.1.sql

# 2. Rollback ausführen
./scripts/update.sh --rollback backups/pre-migrate-20261229T100000Z-0.1.1.sql
```

Dabei validiert `scripts/update.sh`, dass die angegebene SQL-Datei existiert und nicht leer ist (`> 0 Bytes`), spielt den Dump über `psql -v ON_ERROR_STOP=1` in PostgreSQL ein und startet `companion-backend` neu. Falls für die vorherige Version auch ein älterer Code-/Image-Stand benötigt wird, wechseln Sie zusätzlich im Git-Repository auf das vorherige Release-Tag und bauen `companion-backend` mit `compose up -d --build` neu.

> **Wichtiger Hinweis zu Continuwuity:** Sichern Sie zusätzlich das Volume `continuwuity_data` (RocksDB unter `/var/lib/continuwuity`), bevor Sie größere Continuwuity-Upgrades einspielen.

---

## 5. Supply-Chain-Transparenz: CycloneDX-SBOM & CVE-Prüfung

Jeder Push/PR auf `main` sowie ein wöchentlicher Cronjob (Montag, 04:00 UTC) führen im Workflow [security-sbom.yml](../../.github/workflows/security-sbom.yml) automatische Software-Stücklisten (SBOMs) und Schwachstellen-Scans aus:

* **Backend (Python):**
  * Abhängigkeiten sind kryptografisch mit Hashes in `backend/requirements.lock` gepinnt (`pip install --require-hashes`).
  * CI erzeugt `sbom-backend.cdx.json` via `cyclonedx-py requirements` und prüft mit `pip-audit -r backend/requirements.lock --no-deps --disable-pip` auf bekannte CVEs.
* **Admin-UI (Node/Vue):**
  * Abhängigkeiten sind in `admin-ui/package-lock.json` fixiert (`npm ci`).
  * CI erzeugt `sbom-admin-ui.cdx.json` via `@cyclonedx/cyclonedx-npm` und prüft mit `npm audit --audit-level=high` auf kritische/hohe Sicherheitslücken.

Beide CycloneDX-SBOMs stehen in den GitHub Actions als Build-Artefakte (`sbom-backend`, `sbom-admin-ui`, 30 Tage Aufbewahrung) für Vorstands- und Sicherheits-Audits zur Verfügung.

---

*Zurück zur [Übersicht](../index.md) · Weiter zu [Audit-Log & DSGVO](audit-und-dsgvo.md)*
