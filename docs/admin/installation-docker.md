# Installation & Self-Hosting (Podman & Docker)

Diese Anleitung beschreibt das produktive Self-Hosting von VereinsDraht mit [docker-compose.yml](../../docker-compose.yml). Die Compose-Definition folgt der OCI-Spezifikation und ist **gleichwertig** für **rootless Podman (`podman compose`)** und **Docker (`docker compose`)** ausgelegt.

---

## 1. Voraussetzungen & Container-Runtime

* **Linux-Host** (x86_64 oder ARM64) mit öffentlich erreichbarer Domain (z. B. `verein.example.org`)
* **TLS-Reverse-Proxy** (z. B. Caddy oder Nginx) vor `127.0.0.1:8000` und `127.0.0.1:8008`
* **Container-Runtime** (eine der beiden Optionen):
  * **Podman (rootless empfohlen):** `podman` + `podman compose` (mit `podman-compose` oder `docker-compose` als Provider)
  * **Docker:** Docker Engine + Docker Compose Plugin (`docker compose`)

### Hinweise für rootless Podman (Linux, SteamOS, NixOS)

Die Produktions-Services laufen ohne privilegierte Ports (`127.0.0.1:8000` und `127.0.0.1:8008`) und mit `security_opt: ["no-new-privileges:true"]`. Das `companion-backend`-Image läuft unter dem unprivilegierten User `appuser` (UID/GID `10001`).

* **Rootless-UIDs / Subuid-Mapping:** Stellen Sie sicher, dass für Ihren Benutzer Einträge in `/etc/subuid` und `/etc/subgid` existieren (`usermod --add-subuids 100000-165535 --add-subgids 100000-165535 <user>`).
* **Host-Verzeichnisse (`./backups`, `./infra/continuwuity`):** Im rootless-Betrieb werden Container-UIDs in Ihren Benutzer-Namespace gemappt. Das Verzeichnis `./backups` auf dem Host muss für den gemappten `appuser` (`10001`) beschreibbar sein (bei Bedarf `podman unshare chown 10001:10001 ./backups` ausführen).
* **SELinux (Fedora, RHEL, openSUSE/MicroOS):** Falls SELinux im Enforcing-Modus aktiv ist, benötigen Bind-Mounts (`./infra/continuwuity/continuwuity.prod.toml` und `./backups`) das Mount-Label `:Z` bzw. passende SELinux-Kontexte, sofern der Container sonst `Permission denied` beim Lesen/Schreiben meldet.
* **SteamOS / Image-basierte Systeme (Silverblue, MicroOS) / NixOS:** Auf unveränderlichen Systemen mit vorinstalliertem `podman` ohne Compose-Provider lässt sich das statische Compose-Plugin update-sicher ohne Root-Rechte nach `~/.docker/cli-plugins/docker-compose` installieren und mit `systemctl --user enable --now podman.socket` aktivieren (Schritt-für-Schritt-Befehle siehe [Lokales Entwicklungs- & E2E-Setup](../dev/local-e2e-setup.md)). Persistente Daten sollten unterhalb des Benutzerverzeichnisses (z. B. `/home/deck/...`) liegen. Auf **NixOS** lassen sich rootless Podman und Compose deklarativ über `virtualisation.podman.enable = true` und `virtualisation.podman.dockerCompat = true` aktivieren.

---

## 2. Umgebungsvariablen konfigurieren (`.env`)

Kopieren Sie [.env.example](../../.env.example) nach `.env` und passen Sie alle Platzhalter und Secrets für Ihren Verein an:

```bash
cp .env.example .env
chmod 600 .env
```

Alle relevanten Variablen im Überblick:

| Variable | Bedeutung & Produktiv-Hinweis |
| :--- | :--- |
| `CLUB_DOMAIN` | Öffentliche Domain des Vereins-Servers (z. B. `verein.example.org`) |
| `CLUB_NAME` | Anzeigename des Vereins (z. B. `TSV Musterstadt`) |
| `APP_ENV` | In [docker-compose.yml](../../docker-compose.yml) fest auf `production` gesetzt |
| `APP_VERSION` | Release-Label für `/healthz` und Backup-Dateinamen (z. B. `0.1.0`) |
| `APP_SECRET_KEY` | Pflicht in Prod (`:?`); kryptografischer Zufallswert (mind. 32 Zeichen, z. B. `openssl rand -hex 32`) |
| `ADMIN_UI_URL` | Öffentliche URL des Admin-Portals (z. B. `https://verein.example.org/admin`) |
| `POSTGRES_DB` | Name der PostgreSQL-Datenbank (Standard: `vereinsdraht`) |
| `POSTGRES_USER` | PostgreSQL-Benutzername (Standard: `vereinsdraht`) |
| `POSTGRES_PASSWORD` | Pflicht in Prod (`:?`); starkes Zufallspasswort generieren |
| `DATABASE_URL` | Host-DSN für `scripts/migrate.py` (z. B. `postgresql+asyncpg://...`); im Compose-Backend automatisch auf `@postgres:5432` verdrahtet |
| `BACKUP_DIR` | Host-Backup-Verzeichnis (Standard: `backups`, im Backend-Container `/app/backups`) |
| `CONTINUWUITY_SERVER_NAME` | Matrix-Servername, muss exakt zu `server_name` in `continuwuity.prod.toml` passen |
| `CONTINUWUITY_URL` | Lokale URL für Host-Skripte (im Compose-Backend fest `http://continuwuity:6167`) |
| `APPSERVICE_ID` | Appservice-ID (Standard: `vereinsdraht`) |
| `APPSERVICE_AS_TOKEN` | Pflicht in Prod (`:?`); langes Zufalls-Secret (`openssl rand -hex 32`) |
| `APPSERVICE_HS_TOKEN` | Pflicht in Prod (`:?`); separates langes Zufalls-Secret (`openssl rand -hex 32`) |
| `SMTP_HOST` | Produktiver SMTP-Relay für Magic-Links und OTP-Codes |
| `SMTP_PORT` | SMTP-Port (Standard in Prod-Compose: `587`) |
| `SMTP_FROM` | Absenderadresse (z. B. `noreply@verein.example.org`) |

> **Wichtig:** `docker-compose.yml` bricht bewusst mit einer Fehlermeldung ab, wenn `POSTGRES_PASSWORD`, `APP_SECRET_KEY`, `APPSERVICE_AS_TOKEN` oder `APPSERVICE_HS_TOKEN` fehlen.

---

## 3. Continuwuity-Konfiguration anlegen

Kopieren Sie die Beispielkonfiguration [continuwuity.prod.toml.example](../../infra/continuwuity/continuwuity.prod.toml.example) und tragen Sie Ihre Domain bei `server_name` ein:

```bash
cp infra/continuwuity/continuwuity.prod.toml.example infra/continuwuity/continuwuity.prod.toml
```

In `infra/continuwuity/continuwuity.prod.toml` prüfen:

* `server_name = "verein.example.org"` (identisch zu `CONTINUWUITY_SERVER_NAME`)
* `allow_registration = false` (Pflicht: öffentliche Registrierung bleibt deaktiviert; Konten entstehen ausschließlich über VereinsDraht)
* `allow_federation = false` (Standard für isolierte Vereinsserver; nur bei gewünschter Föderation aktivieren)
* `allow_encryption = true` (erforderlich für Megolm-E2EE in `#team-chat` und 1:1-DMs)

---

## 4. Stack starten & Initial-Migration ausführen

Starten Sie zunächst Datenbank und Homeserver sowie das Companion-Backend:

**Mit rootless Podman:**
```bash
podman compose up -d --build
```

**Mit Docker:**
```bash
docker compose up -d --build
```

### Initiale Datenbank-Migration (`scripts/migrate.py`)

Das Skript [scripts/migrate.py](../../scripts/migrate.py) erstellt vor dem Alembic-Upgrade (`upgrade head`) automatisch einen `pg_dump`-Snapshot. Da im Produktions-Container nur `app/` und `requirements.lock` kopiert sind (siehe [backend/Dockerfile](../../backend/Dockerfile)), stehen zwei Wege zur Verfügung:

* **Option A (über Host-Venv gegen laufenden Postgres-Container, sofern `pg_dump` und Port-Forward/Netzwerk erreichbar sind):**
  ```bash
  backend/.venv/bin/python scripts/migrate.py --skip-backup \
    --database-url "postgresql+asyncpg://vereinsdraht:<PASSWORT>@127.0.0.1:5432/vereinsdraht"
  ```
  *(Hinweis: Im Produktiv-Compose ist Port `5432` bewusst nicht auf den Host gebunden. Nutzen Sie für den Erststart im Produktivnetzwerk Option B oder `scripts/update.sh`.)*

* **Option B (Migrations-Lauf über Compose / `alembic` im gleichen Compose-Netzwerk `vereinsdraht_prod`):**
  Führen Sie das automatisierte Update-/Migrations-Skript aus, das sowohl das Backup über `exec -T postgres pg_dump` als auch die Alembic-Migration orchestriert:
  ```bash
  ./scripts/update.sh
  ```
  Details dazu finden Sie unter [Updates, Backups & Patching](updates-und-patching.md).

---

## 5. Matrix Appservice registrieren (`!admin appservices register`)

Continuwuity lädt Application Services **dynamisch über den Matrix-Admin-Raum** statt über eine statische Liste in der `.toml`-Datei.

1. Erstellen Sie eine lokale Registrierungs-YAML analog zu [appservice-registration.dev.yaml](../../infra/continuwuity/appservice-registration.dev.yaml), aber mit Ihren **produktiven Secrets** (`APPSERVICE_AS_TOKEN`, `APPSERVICE_HS_TOKEN`) und Ihrer **produktiven Domain**:
   ```yaml
   id: vereinsdraht
   url: http://companion-backend:8000/api/v1/matrix/appservice
   as_token: "<IHR_APPSERVICE_AS_TOKEN>"
   hs_token: "<IHR_APPSERVICE_HS_TOKEN>"
   sender_localpart: vereinsdraht_bot
   rate_limited: false
   namespaces:
     users:
       - exclusive: true
         regex: '@vd_.*:verein\.example\.org'
     aliases:
       - exclusive: true
         regex: '#vd_.*:verein\.example\.org'
     rooms: []
   ```
2. Melden Sie sich als Server-Admin im Continuwuity-Admin-Raum an und registrieren Sie den Appservice:
   ```text
   !admin appservices register
   ```yaml
   <Inhalt der produktiven Appservice-YAML>
   ```
   ```
3. Prüfen Sie die Registrierung:
   ```text
   !admin appservices list
   ```

---

## 6. Reverse Proxy & TLS einrichten

Beide Container binden ausschließlich an `127.0.0.1`:
* `127.0.0.1:8000` → Companion-Backend (`/api/*`, `/admin`, `/healthz`, `/.well-known/vereinsdraht.json`)
* `127.0.0.1:8008` → Continuwuity Matrix Client-Server-API (`/_matrix/*`)

Beispiel für **Caddy** (`/etc/caddy/Caddyfile`):

```caddyfile
verein.example.org {
    handle /_matrix/* {
        reverse_proxy 127.0.0.1:8008
    }

    handle {
        reverse_proxy 127.0.0.1:8000
    }
}
```

Alternativ leiten Sie unter Nginx `/_matrix/` an `http://127.0.0.1:8008` und alle übrigen Pfade (inkl. `/admin`, `/api/`, `/healthz`, `/.well-known/vereinsdraht.json`) an `http://127.0.0.1:8000` mit gesetzten `X-Forwarded-Proto` / `X-Forwarded-For` Headern weiter.

---

## 7. Funktionsprüfung (`/healthz` & `/.well-known/vereinsdraht.json`)

Prüfen Sie nach dem Start des Stacks und des Reverse-Proxys die Erreichbarkeit:

```bash
# Liveness & PostgreSQL-Readiness
curl -fsS https://verein.example.org/healthz
# Erwartet HTTP 200: {"status":"ok","version":"0.1.0","database":"ok"}

# Öffentliche Discovery- und Branding-Metadaten
curl -fsS https://verein.example.org/.well-known/vereinsdraht.json
```

Im Anschluss können Sie den ersten System-Admin anlegen (oder über das Admin-UI unter `https://verein.example.org/admin` anmelden).

---

*Zurück zur [Übersicht](../index.md) · Weiter zu [Mitgliederverwaltung & Onboarding](mitglieder-und-onboarding.md)*
