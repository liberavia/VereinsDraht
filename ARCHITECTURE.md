# VereinsDraht – Architektur- & Projektspezifikation (Briefing)

## 0. Arbeitsmodus & Ergebnis des Initial-Briefings (Abgenommen am 21.12.2026)

Das strukturierte Initial-Briefing wurde abgeschlossen. Alle zentralen Architektur-, Stack-, Lizenz- und Workflow-Entscheidungen sind verbindlich festgelegt:

| Bereich | Verbindliche Entscheidung |
| :--- | :--- |
| **Companion-Backend** | **Python 3.14 + FastAPI** (Pydantic v2, SQLAlchemy 2 async, Alembic) |
| **Python-Tooling & Skripte** | Klassisches `venv` + `pip` + `pip-compile` / `requirements.lock` (für deterministische SBOM/CVE-Scans); Skripte unter `scripts/` einheitlich in Python (`apply_branding.py`, `seed.py`) + Shell (`update.sh`) |
| **Datenbank** | **PostgreSQL** als Standard-Datenbank in Dev- und Prod-Compose (SemVer-gepinnt, automatisches `pg_dump`-Pre-Migration-Backup) |
| **Admin- & Manager-Web-UI** | **Vue 3 + Vite + TypeScript + Tailwind CSS** (PWA-fähig, als statisches Bundle vom FastAPI-Backend unter `/admin` ausgeliefert) |
| **Mobile Client (`app/`)** | **Flutter (Dart)** (native NFC/BLE-Anbindung, Whitelabel-Flavors & Web-PWA-Option) |
| **Container-Runtime** | Dual-kompatibel für **Podman (`podman compose`) & Docker (`docker compose`)** (rootless-sicher, keine privilegierten Ports; kompatibel mit SteamOS & NixOS) |
| **Matrix E2EE & Source of Truth** | **Hybrid-Modell:** Companion-Backend (PostgreSQL + REST-API) ist *Single Source of Truth* für Trainings, RSVPs und Hallen-Mängel. `#ankündigungen` & `#hallenwart-meldungen` sind server-gemanagt (TLS), `#team-chat` und 1:1-DMs sind E2EE-fähig (kein Crypto-Bot nötig) |
| **Externe Integrationen** | **100 % Mock/Spec-first** über lokale Simulatoren in `sim/` (Standalone-First; später über austauschbare Adapter für Vereinssoftware wie `campai` sowie optionale öffentliche/OSINT-Datenquellen erweiterbar) |
| **Lizenz** | **GPLv3** *(Hinweis für Phase 2/3: Bei Distribution der Flutter-App im Apple App Store rechtliche Kompatibilität / ggf. App-Store-Exception für `app/` prüfen und in der Store-Doku festhalten)* |
| **Phasen & Ticket-Workflow** | **3-Phasen-Schnitt** (Phase 1 Core MVP → Phase 2 Client & Alltag → Phase 3 Integrationen & Hardware). Atomare, *Agent-Ready* Tickets für Phase 1 auf `Board Vereinsdraht` (Projekt `#3`), ausgelegt für token-sparsame Abarbeitung durch lokale Coding-Agenten (z. B. **Qwen2.5-Coder** auf NixOS/6-GB-GPU) mit Frontier-Review. **Kein Code/Scaffolding vor explizitem Go.** |

---

## 1. Projektvision & Kernprinzipien
**VereinsDraht** ist eine freie, selbsthostbare (FOSS) Whitelabel-Kommunikations-, Organisations- und Zutrittslösung für deutsche Vereine (Fokus: Sportvereine, übertragbar auf Kultur-, Musik- und Fördervereine).

### Leitprinzipien
1. **DSGVO- & Behörden-Standard:** Aufbau auf dem Matrix-Protokoll (E2EE-fähig, dezentral, datensparsam). Keine Abhängigkeit von US-Cloud-Messengern.
2. **Standalone-First (Keine externen Pflicht-Systeme):** VereinsDraht funktioniert komplett eigenständig ohne externe Vereinssoftware; Synchronisations-Adapter (z. B. campai) sind rein optionale Erweiterungen.
3. **Zero-Knowledge-Betreibermodell (Haftungs- & Kostenschutz):** Die zentrale *VereinsDraht*-Container-App agiert als reiner „Thin Client“. Der Projektbetreiber speichert **keinerlei Vereins- oder Mitgliederdaten**; der gesamte Datenverkehr läuft direkt zwischen App und dem selbstgehosteten Vereins-Server.
4. **Auditierbarkeit & einfache Patchbarkeit (Security-by-Design):**
   * *Code- & Supply-Chain-Auditierbarkeit:* Minimaler Dependency-Footprint, strikt gekapselte Sicherheitsmodule (Auth, Appservice, Crypto/SD-JWT, MCP-Scopes), gepinnte Lockfiles, automatisierte **SBOM-Generierung** (CycloneDX) und CVE-Scans in der CI-Pipeline.
   * *Laufzeit-Auditierbarkeit:* Lückenloses, manipulationssicheres **Audit-Log** für alle sicherheits- und datenschutzrelevanten Vorgänge.
   * *Schmerzfreie Patchbarkeit:* SemVer-gepinnte Container-Images, automatische Pre-Patch-Backups vor Schema-Migrationen, sichere Rollback-Fähigkeit und minimale Merge-Konflikte für Vereins-Forks.
5. **Low-Footprint Self-Hosting:** Komplettes Deployment über ein schlankes `docker-compose.yml` ohne schwere Enterprise-Dependencies (kein Keycloak, kein Synapse-Overhead).
6. **Flexibles Whitelabel-Modell (Runtime + Dedicated Store Builds):** Unterstützt sowohl eine zentrale Container-App mit dynamischem Runtime-Branding (`/.well-known/vereinsdraht.json`) als auch eigene, per Fork & CI-Pipeline gebrandete Store-Apps pro Verein.
7. **Zero-Dependency Dev & E2E-Simulation:** Sämtliche externen Systeme (campai-API, Push-Gateways, mobile NFC-/BLE-Schlüsseltresore, `d-you` EUDI-Wallet-Sandbox) müssen lokal simulierbar bzw. im Dev-Stack anbindbar und end-to-end testbar sein.
8. **Docs-as-Code:** Vollständige Markdown-Dokumentation (`docs/`) für Entwickler, Vereins-Admins (inkl. Update-/Patch-, Audit-, Fork- & App-Store-Guides) und Endanwender als verbindlicher Teil jeder Feature-Abnahme.

---

## 2. Systemarchitektur & Tech-Stack

    +-----------------------------------+   +-----------------------------------+
    | VereinsDraht Client (Mobile/PWA)  |   | Admin- & Manager-Webinterface     |
    | - Thin Client (Zero Central Data) |   | - PWA-fähig (Win/Linux/macOS)     |
    | - Dynamic Branding (.well-known)  |   | - RBAC (Admin/Vorstand/Trainer)   |
    | - Matrix Sliding Sync & Events    |   | - QR-Login via VereinsDraht-App   |
    | - Local Push Assembly ("Ja/Nein") |   | - Standalone User- & QR-Manager   |
    | - Keybox Unlock (NFC/BLE/HCE)     |   | - Audit-Log Viewer & Patch-Status |
    | - Vereinsausweis & d-you Links    |   | - Hallen, Trainings, Tickets, Keys|
    +-----------------+-----------------+   +-----------------+-----------------+
                      |                                       |
          Direkte Matrix Client-API               Direkte Companion REST/MCP API
                      |                                       |
                      v                                       v
    +-------------------------------+   +-------------------------------+
    |    Continuwuity (Matrix Core) |<->| VereinsDraht Companion-Backend|
    |  - Rust Homeserver + RocksDB  |   |  - Bundled Admin Web-UI       |
    |  - Spaces = Verein/Abteilung  |   |  - Matrix Appservice (AS-API)  |
    |  - Rooms = Teams/Ankündigung  |   |  - Immutable Audit-Log Engine |
    |  - Sliding Sync (MSC4186)     |   |  - Auto-Backup & Safe Migrate |
    +---------------+---------------+   |  - Standalone Auth & QR-Gate  |
                    |                   |  - Optional Adapters (campai) |
                    v                   |  - Trainings & RSVP Scheduler |
    +-------------------------------+   |  - Hallen-Mängelmelder        |
    |  Stateless Wake-Up Push Relay |   |  - LockProvider (Mobile Keys) |
    |  (Sygnal - Zero Payload/Logs) |   |  - MCP-Server (Scoped Tools)  |
    +-------------------------------+   |  - OpenID4VC / d-you Bridge   |
                                        +---------------+---------------+
                                                        |
                                                        v
                                        +-------------------------------+
                                        | Optionale Adapter & Hardware  |
                                        | - campai API & Webhooks (opt.)|
                                        | - Igloohome Keybox 3 / ESP32  |
                                        | - d-you Wallet (OpenID4VC)    |
                                        +-------------------------------+

### Finaler Tech-Stack (festgelegt im Initial-Briefing)
* **Lizenz:** **GPLv3** (mit dokumentiertem Hinweis zu Apple-App-Store-Anforderungen für `app/` in `docs/admin/app-store-deployment.md`).
* **Container-Orchestrierung:** OCI-konformes Compose (`docker-compose.yml` & `docker-compose.dev.yml`), vollständig dual-kompatibel für **Podman (`podman compose`, rootless)** und **Docker (`docker compose`)** ohne privilegierte Ports.
* **Matrix Homeserver:** `Continuwuity` (Rust, eingebettete RocksDB, native Sliding Sync Unterstützung, stabiler Appservice-Support, ~100–200 MB RAM).
* **Push-Gateway:** `Sygnal` (konfiguriert als zustandsloser *Content-less Wake-Up Relay* ohne Payload-Speicherung für die zentrale Container-App; bei dedizierten Vereins-Apps mit eigenen APNs/FCM-Keys im Vereins-Stack).
* **Companion-Backend (`backend/`):** **Python 3.14 + FastAPI** (Pydantic v2, SQLAlchemy 2 async, Alembic, offizielles Python-MCP-SDK). Deterministisches Dependency-Management über klassisches `venv` + `pip` + `pip-compile` (`requirements.lock`) für schlanke Security-Audits und SBOM-Generierung.
* **Companion-Datenbank:** **PostgreSQL** (SemVer-gepinnt, Standard in Dev- & Prod-Compose; automatisches `pg_dump`-Pre-Migration-Backup vor jedem Schema-Upgrade).
* **Admin- & Manager-Webinterface (`admin-ui/`):** **Vue 3 + Vite + TypeScript + Tailwind CSS** (mit PWA-Manifest), wird im Produktions-Build direkt als statisches Asset-Bundle vom FastAPI-Backend unter `/admin` ausgeliefert (kein zusätzlicher Container nötig).
* **Mobile App (`app/`):** **Flutter (Dart)** mit nativem Zugriff auf CoreNFC/Android NFC, BLE-SDKs, Background-Fetch/Local-Notifications für Wake-Up-Pushs, sauberer Flavor-Trennung für Whitelabel-Store-Builds sowie Web-PWA-Option.
* **Automatisierungs-Skripte (`scripts/`):** Einheitlich in **Python** (`apply_branding.py`, `seed.py`) plus Shell (`update.sh`).

---

## 3. Funktionale Module & Workflows

### 3.1 Auditierbarkeit, Revisionssicherheit & Patch-Management
* **Strukturiertes Audit-Log (`AuditLog`):**
  * Jede sicherheits-, berechtigungs- oder datenschutzrelevante Aktion wird unveränderlich mit Hash-Verkettung (Tamper-Evident) protokolliert: `timestamp`, `actor_id`, `actor_type` (`user` | `admin` | `mcp_token` | `webhook` | `system`), `action`, `target_resource`, `metadata_diff`.
  * Erfasste Ereignisse: Mitglieder-Anlage/Freigabe/Sync & Austritte, QR-Onboarding & Token-Widerruf, Rollen-/Space-Änderungen, Schlüsseltresor-Freigaben & -Öffnungen, `d-you`-Verifikationen, MCP-Schreibzugriffe sowie Änderungen an Rechtstexten/Branding.
  * Exportierbar als JSON/CSV im Admin-Webinterface für DSGVO-Auskünfte und Vorstands-Audits.
* **Deterministische Patchbarkeit & Rollback:**
  * Alle Container in `docker-compose.yml` nutzen strikt gepinnte SemVer-Tags (keine `:latest`-Tags) und laufen rootless-kompatibel unter `podman compose` wie `docker compose`.
  * Vor jeder Alembic-Datenbank-Migration erzeugt das Companion-Backend/Update-Skript automatisch einen konsistenten PostgreSQL-Dump (`backups/pre-migrate-<timestamp>-<version>.sql`).
  * Das Admin-Webinterface zeigt installierte Versionen, anstehende Sicherheits-Patches (inkl. Changelog-Link) und bietet einen einheitlichen Update-/Rollback-Pfad (`scripts/update.sh`).
  * Klare modulare Trennung von Sicherheits-Kern (`backend/app/security/`, `backend/app/crypto/`) und Fachlogik zur Erleichterung externer Security-Reviews.

### 3.2 Zero-Knowledge-Client & Wake-Up-Push-Architektur (Betreiberschutz)
Um den Herausgeber der zentralen *VereinsDraht*-Container-App rechtlich (keine Auftragsverarbeitung / AVV für Vereinsdaten) und finanziell (minimale Serverkosten) abzusichern:
* **Kein zentrales Vereins-Verzeichnis:** Es existiert kein zentraler Discovery-Server. Die App erfährt die Vereins-Server-URL ausschließlich durch den QR-Scan (`https://vereinsdraht.app/join?server=<domain>&token=<otp>`) oder manuelle Eingabe.
* **Dynamisches Branding & Rechtshinweis (`/.well-known/vereinsdraht.json`):** Vor dem ersten Login lädt die App Branding (Name, Logo, Farben), Server-Endpunkte sowie **Impressum und Datenschutzerklärung des Vereins** und holt die explizite Bestätigung des Nutzers ein, dass ausschließlich der jeweilige Verein Verantwortlicher im Sinne der DSGVO ist.
* **Content-less Wake-Up Push:** Der zentrale Sygnal-Push-Relay erhält vom Vereins-Server **ausschließlich** den anonymen `pushkey` und eine abstrakte `event_id` (keine Namen, keine Nachrichtentexte, keine Hallenorte) und speichert keinerlei Logs. Die App empfängt den stummen Weck-Push, lädt die Event-Daten **direkt verschlüsselt vom Vereins-Server** und erzeugt erst lokal auf dem Endgerät die interaktive Notification (`[Ja]` / `[Nein]`).

### 3.3 Admin- & Manager-Webinterface (`/admin`)
* **Zero-Install & Desktop-PWA:** Läuft auf allen Plattformen (Windows, Linux, macOS, Tablet) im Browser und ist als Desktop-PWA installierbar; übernimmt automatisch das Vereins-Branding (`/.well-known/vereinsdraht.json`).
* **Passwortloser Login:** Anmeldung via Magic-Link-E-Mail oder **QR-Scan mit der eigenen VereinsDraht-Mobile-App** (analog zu Signal/WhatsApp Web).
* **Rollenbasierte Arbeitsbereiche (RBAC):**
  * *System-Admin:* Server-Health, Versions- & Patch-Status, Audit-Log-Viewer, optionale Adapter-Keys (campai) & Webhook-Status, `d-you` Trust-Anchors, MCP-Token-Verwaltung, Whitelabel-Branding-Editor & Pflicht-Rechtstexte.
  * *Vorstand / Geschäftsstelle:* Eigenständige Mitglieder- & Abteilungsverwaltung (inkl. CSV-Import & Beitritts-Freigaben), Einladungs-QR-Code-Generator (inkl. Druck-PDF-Aushang für die Halle), Vereinsausweis-Template, Hallenwart-Mängelboard & Sportamt-Export.
  * *Abteilungsleiter / Trainer (Abteilungs-Scope):* Abteilungs-Beitritts-QR-Codes generieren & Neumitglieder freigeben, Pflege wiederkehrender Trainingszeiten & Hallen-Stammdaten, Live-RSVP-Übersicht, Vergabe zeitlicher Schlüsseltresor-Berechtigungen (`LockProvider`) & Einsicht in Zugriffslogs.

### 3.4 Struktur-Mapping in Matrix & Hybrid-E2EE-Grenze
* **Verein:** Root Matrix Space (`#verein:domain.de`)
* **Abteilungen (z. B. Basketball, Turnen):** Sub-Spaces
* **Kanäle pro Abteilung:**
  * `#ankündigungen` (Read-only für normale Mitglieder; Schreibrechte via Power-Levels nur für `coach` / `board`; server-gemanagt / TLS ohne E2EE, damit Appservice & MCP Ankündigungen zuverlässig ausspielen können)
  * `#team-chat` (Gruppenchat, **E2EE-fähig**; Trainings-/RSVP-Interaktionen nutzen das Companion-Backend als *Single Source of Truth* per REST-API)
* **Private 1:1-Chats:** Strikte **E2EE** (technisch weder durch das Companion-Backend noch über MCP einsehbar).
* **Vorstand & Hallenwart:** Geschützter Raum `#hallenwart-meldungen` (server-gemanagt / TLS) für Mängeltickets.

### 3.5 Eigenständige Benutzerverwaltung & Passwortloses Onboarding (Standalone-First)
VereinsDraht benötigt **keine** externe Vereinssoftware als Voraussetzung. Das Companion-Backend fungiert als eigenständige Benutzer- und Rollenverwaltung (*Single Source of Truth*), während externe Sync-Adapter rein optional sind. Öffentliche Matrix-Registrierung ist deaktiviert; das Backend agiert als **Matrix Application Service**.

* **Drei eigenständige Onboarding-Wege (ohne externen Adapter):**
  1. **Direkt-Anlage im Admin-Webinterface (Standard):** Vorstand oder Abteilungsleiter legt Mitglieder direkt unter `/admin` an (Name, E-Mail, Abteilungen, Rolle `board` | `division_head` | `coach` | `member`) und generiert einen persönlichen Einladungs-QR-Code oder verschickt einen Magic-Link.
  2. **Self-Service-QR-Code mit Freigabe-Gate (Probetraining / Hallenaushang):** Trainer generiert einen zeitlich begrenzten Abteilungs-Beitritts-QR-Code. Das Neumitglied scannt ihn, verifiziert seine E-Mail per 6-stelligem OTP (oder über die staatliche Wallet `d-you`) und landet in einer Warteschlange (`PENDING_APPROVAL`), bis Trainer/Vorstand den Beitritt im Admin-UI (oder auf einer Matrix-Freigabekarte) mit einem Klick freigeben.
  3. **CSV-Bulk-Import:** Einfacher Import bestehender Excel-/Mitgliederlisten über `/admin` für Vereine ohne API-fähige Vereinssoftware.
* **Account-Aktivierung:** Nach Verifizierung (und ggf. Freigabe) erstellt das Backend per Appservice-API den Matrix-Account, generiert einen kryptografischen High-Entropy-Token, weist den User allen zugehörigen Abteilungs-Spaces/Räumen zu und liefert das `access_token` an die App (Speicherung im Hardware-Keystore).
* **Austritt / Sperrung:** Manuelle Deaktivierung im Admin-Webinterface (oder automatisch über optionalen Sync-Adapter) entzieht sofort das `access_token`, entfernt den User aus allen Räumen und sperrt Vereinsausweis & Schlüsselzutritt (inkl. Audit-Log-Eintrag).

### 3.6 Optionale Sync- & Daten-Adapter (Anti-Corruption Layer)
Falls ein Verein externe Vereinsverwaltung oder öffentliche Datenquellen anbinden möchte, lassen sich Systeme optional über einheitliche Provider-Interfaces (`MemberSyncProvider` / `ExternalDataProvider`) andocken (Default: `StandaloneProvider` ohne externen Sync; Entwicklung 100 % Mock/Spec-first):
* **Internes Zielmodell (Mitglieder):** `external_id`, `display_name`, `email`, `status` (`ACTIVE` | `PENDING_APPROVAL` | `SUSPENDED` | `LEFT`), `divisions` (`[{ slug, role: "board" | "coach" | "member" }]`).
* **Optionaler Adapter (`CampaiAdapter`):**
  * Authentifizierung via `X-API-Key` gegen `/{organizationId}/{mandateId}/...` (OpenAPI-Client-Generierung).
  * Synchronisation von Kontakten (`crm/contacts/list`), Abteilungen/Gruppen (`departments`, `crm/groups`) und optional Hallenbuchungen (*Events and spaces*).
  * **Echtzeit-Updates:** Empfang und Verifikation signierter `HMAC-SHA512`-Webhooks von campai + nächtlicher Full-Sync als Fallback.
* **Optionale öffentliche / OSINT-Datenadapter (`PublicDataAdapter`):**
  * Erweiterungspunkt für öffentliche Feeds (z. B. kommunale Hallensperrungen, Ferienkalender, Spielpläne/Tabellen oder Vereins-Webseiten-Feeds), die strukturiert ins interne Hallen-/Trainingsmodell eingespeist werden können.

### 3.7 Trainings-Scheduler, Hallenorte & "Ja / Nein" RSVP
* Verwaltung von Hallen-Stammdaten (Name, Adresse, Geo-Koordinaten/Maps-Link, Hallenteil) und wiederkehrenden Trainingszeiten im Admin-Webinterface (gespeichert in PostgreSQL als *Single Source of Truth*).
* Automatisches Erzeugen von Trainings-Instanzen X Stunden vor Beginn inkl. Benachrichtigungs-Trigger und optionaler Ankündigung in `#ankündigungen` (bzw. strukturierter Anzeige in der App).
* **Wake-Up Push + Lokale Rich-Notification:** App holt nach stummem Wecksignal die Trainingsdaten direkt per authentifizierter Companion-API vom Vereins-Server und zeigt lokal auf dem Sperrbildschirm *"Heute 19:30 Training in Sporthalle Süd – Bist du dabei?"* mit Action-Buttons **[Ja]** / **[Nein]**.
* Antworten werden direkt über die Companion-REST-API (`POST /api/v1/trainings/{id}/rsvp`) verbucht; App, Admin-Dashboard und MCP lesen denselben konsistenten Datenstand ohne E2EE-Bot-Entschlüsselung.

### 3.8 Hallen-Feedback & Mängelmelder
* Kontextbezogener Button **„Hallenzustand melden“** direkt auf Trainings-Karten und im Schlüssel-Check-Out-Screen.
* Vorausgefüllter Kontext (Halle, Hallenteil, Zeitstempel), Kategorie (*Sauberkeit*, *Technik/Heizung/Licht*, *Sportgeräte*, *Schließanlage*, *Sonstiges*), Dringlichkeit (*Info*, *Mangel*, *Kritisch/Unbespielbar*) und Foto-Upload (als verschlüsseltes Matrix-Media).
* **Dualer Output:**
  1. Persistentes `FacilityIssue`-Ticket im Companion-Backend (`OPEN` -> `REPORTED_TO_MUNICIPALITY` -> `RESOLVED`), verwaltbar im Admin-Webinterface.
  2. Cross-Post in `#hallenwart-meldungen` (inkl. Export-Generator für Mängel-E-Mail an Sportamt/Hausmeister) + automatisches Warn-Banner auf Trainings-Karten der betroffenen Halle bei kritischen Mängeln.

### 3.9 Mobile Schlüsseltresore & NFC/BLE-Zutrittslogik (`LockProvider`)
Da Schlüsseltresore mobil an wechselnden Sporthallen eingesetzt werden (oft ohne WLAN-Infrastruktur vor Ort), muss das Zutrittsmodul **offline-fähig**, **batteriebetrieben** und **Whitelabel-App-kompatibel** ausgelegt sein. Alle Hardware-Systeme werden im Backend über ein einheitliches `LockProvider`-Interface abstrahiert:

* **Strategische Kompatibilität (3-Säulen-Modell):**
  1. **`IgloohomeLockProvider` (Kommerzieller Mobil-Tresor – Empfehlung für sofortigen Einsatz):**
     * Hardware: *Igloohome Smart Keybox 3* (wetterfester mobiler Bügeltresor, ~12 Monate Batterielaufzeit, funktioniert ohne WLAN in der Halle).
     * Integration: Companion-Backend generiert über die Igloohome Developer API zeitbegrenzte kryptografische `algoPIN`-Codes oder verschlüsselte Bluetooth-Keys passend zum Trainingszeitfenster.
     * NFC-Tap-UX: Ein auf die Keybox geklebter passiver **NTAG424 DNA NFC-Sticker** dient als App-Trigger – beim Ranhalten des Smartphones öffnet sich direkt der Schlüssel-Screen der VereinsDraht-App und entriegelt die Box über das Igloohome Mobile SDK (BLE) oder zeigt den Offline-PIN an.
  2. **`VereinsDrahtOpenLockProvider` (Offene FOSS-Hardware-Referenz):**
     * Hardware: Wetterfestes Metallgehäuse + *ESP32-C6* + *PN532 NFC-Reader* + Getriebemotor/Hubmagnet + LiFePO4-Akku + RTC.
     * Integration: Offline-fähiger kryptografischer Handshake – das Backend signiert vorab ein zeitbegrenztes Zutritts-Token (JWT/CBOR), das die App in der Halle per **NFC Host Card Emulation (HCE)** oder BLE an den ESP32 überträgt. Der ESP32 prüft Signatur + Zeitfenster lokal, entriegelt und synchronisiert Zugriffslogs beim nächsten Kontakt zurück.
  3. **`NukiLockProvider` (Optional für stationäre Vereinshaus-Türen / Kästen):**
     * Anbindung über Nuki REST-API / Webhooks / BLE inkl. Tap-to-Unlock via NFC-Tag.
* **Check-Out-Workflow:** Nach dem Abschließen/Zurücklegen des Schlüssels fragt die App optional: *"Alles in Ordnung in der Halle?"* (`Alles top` / `Mangel melden`).

### 3.10 Digitaler Vereinsausweis & `d-you` EUDI-Wallet Integration
* **In-App Vereinsausweis:** Whitelabel-Ausweis-Tab (`card_template.json`) mit dynamischem, offline-prüfbarem **SD-JWT QR-Code** (signiert durch den Vereins-Key `did:web:<vereins-domain>`).
* **Integrationspfad für die staatliche Wallet `d-you` (inkl. `d-you`-Sandbox):**
  Die Anbindung erfolgt über einen modularen `WalletProvider` auf Basis von **OpenID4VC (OpenID4VP & OpenID4VCI)** und **SD-JWT**, der bereits während der Entwicklung gegen die **offizielle `d-you` Sandbox** getestet wird:
  1. **Verifikation beim Onboarding & Altersnachweis (`OpenID4VP`):**
     * VereinsDraht agiert als *Relying Party / Verifier*. Beim Onboarding oder für Jugend-/Ü18-Mannschaften triggert die App einen Deep-Link (`openid4vp://...`) zur `d-you`-App.
     * `d-you` liefert eine kryptografisch signierte Verifiable Presentation (z. B. Bestätigung der Volljährigkeit oder Identitätsabgleich ohne Speicherung von Ausweiskopien).
  2. **Ausstellung des Vereinsausweises in `d-you` (`OpenID4VCI`):**
     * VereinsDraht agiert als *Credential Issuer* und stellt den digitalen Vereinsausweis als Electronic Attestation of Attributes (EAA / SD-JWT) über einen QR-Code / Credential-Offer-Link aus, sodass Mitglieder ihren Ausweis direkt in ihrer `d-you`-Wallet speichern können.
  3. **Sandbox-Integration im Dev-Stack:**
     * Konfigurierbarer `DYouSandboxProvider` (hinterlegt mit den Sandbox-Trust-Anchors und Metadaten-Endpunkten von `d-you`) + automatisierte Test-Flows in `tests/http/`.

### 3.11 MCP-Schnittstelle (Model Context Protocol)
* Das Companion-Backend exponiert einen authentifizierten MCP-Server (Streamable HTTP/SSE + `stdio`) für lokale (z. B. Ollama) und externe KI-Agenten.
* **Permission-Scoped Tokens:** MCP-Aufrufe erben exakt die Rollen- und Abteilungsrechte des jeweiligen Users (kein Zugriff auf private E2EE-1:1-Chats); jeder Schreibaufruf wird im `AuditLog` protokolliert.
* **Beispiele für MCP-Tools:** `list_trainings`, `get_rsvp_stats`, `create_announcement` (mit Human-in-the-Loop-Vorschau), `list_facility_issues`, `draft_municipality_report`, `get_lock_access_logs`.

---

## 4. Whitelabel-Migration, Fork-Workflow & App-Store-Deployment

Da Apple Sideloading auf normalen Mitglieder-Geräten nicht erlaubt und Store-Klone unter einem zentralen Developer-Account wegen Apple Guideline 4.3 ablehnt, sieht *VereinsDraht* einen klaren **Fork- & Personalisierungs-Workflow** sowie drei Deployment-Pfade vor:

### 4.1 Fork- & Personalisierungs-Pipeline für Vereine (`whitelabel/`)
Ein Verein, der *VereinsDraht* forkt und unter eigener Marke betreiben möchte, pflegt ausschließlich ein zentrales Verzeichnis `whitelabel/` (dadurch bleiben Upstream-Updates und Security-Patches per `git merge` / `rebase` konfliktfrei einspielbar):
* `whitelabel/brand.json`: App-Name (z. B. *„TSV Musterstadt“*), Bundle-ID (`de.tsvmusterstadt.app`), Primär-/Sekundärfarben, Server-URL, Impressum, Datenschutz-URL, aktivierte Module (`nfc_locks`, `dyou_wallet`, `facility_feedback`).
* `whitelabel/assets/`: `icon.png` (1024x1024), `adaptive_icon.png`, `splash.png`, `logo_header.svg`.
* **Automatisierte Build-Skripte (`scripts/apply_branding.py` + GitHub Actions / Fastlane):** Injecten Icons, App-Namen, Bundle-IDs, Deep-Link-Schemes und Push-Zertifikate (APNs `.p8` / FCM `google-services.json`) vollautomatisch in die Android- und iOS-Builds sowie in das Admin-Webinterface.

### 4.2 Die drei App-Deployment-Pfade & Kostenübersicht (für Vereinsvorstände)
1. **Pfad 1 – Zentrale Community-Container-App (Empfohlener Standard / Zero-Cost für Vereine):**
   * *Ablauf:* Mitglieder laden die offizielle *VereinsDraht*-App aus dem Store und scannen den Vereins-QR-Code. Das Branding wird komplett zur Laufzeit über `/.well-known/vereinsdraht.json` geladen; Pushs laufen inhaltsleer über den zentralen Stateless Wake-Up Relay.
   * *Kosten:* 0 € Store-Gebühren für den Verein, sofortiger Start ohne Review-Wartezeiten; Finanzierung des zentralen Relays über Community-Spenden.
2. **Pfad 2 – Eigene gebrandete Store-App (Volles Whitelabeling im App Store & Google Play):**
   * *Ablauf:* Verein forkt das Repo, legt eigene Developer-Accounts unter der Rechtsform des Vereins (`e. V.`) an, hinterlegt Signing-Keys als GitHub Secrets und veröffentlicht die eigene App über die mitgelieferte Fastlane-Pipeline.
   * *Kosten & Voraussetzungen:*
     * **Apple Developer Program:** 99 USD/Jahr (erfordert D-U-N-S-Nummer des Vereins; Hinweis in Doku auf das *Apple Developer Program Fee Waiver* für gemeinnützige Organisationen).
     * **Google Play Console:** 25 USD einmalig (erfordert Organisations-Verifizierung + D-U-N-S-Nummer).
     * **Push-Infrastruktur:** Eigener Sygnal-Container im Vereins-Docker-Compose, verknüpft mit den vereinseigenen APNs/FCM-Keys.
3. **Pfad 3 – Self-Hosted PWA (Progressive Web App):**
   * *Ablauf:* Auslieferung über `app.mein-verein.de` als installierbare Web-App (Homescreen-Icon + Web-Push). Ideal für Desktop/iPad und als Zero-Store-Fallback (Nutzung von PIN-Fallback statt nativem NFC/BLE am Schlüsseltresor).

---

## 5. Entwicklungs- & Testumgebung (VS Code & E2E Simulation)

Das Repository muss so eingerichtet werden, dass ein Entwickler ohne externe Accounts sofort den gesamten Stack starten, debuggen und end-to-end testen kann.

### 5.1 `docker-compose.dev.yml` (Simulations-Stack – Podman & Docker kompatibel)
* `postgres`: PostgreSQL-Datenbank (SemVer-gepinnt, rootless-kompatibel) für das Companion-Backend.
* `continuwuity`: Echter Matrix-Homeserver mit Dev-Konfiguration.
* `companion-backend`: FastAPI mit Hot-Reload, integriertem Admin-Web-UI-Dev-Proxy (Vue 3 / Vite) und aktivierten Dev-Simulations-Endpunkten.
* `mock-campai`: Optionaler OpenAPI-konformer Stub-Server mit Seed-Daten (Abteilungen, Trainer, Spieler) und Trigger-UI/CLI für signierte `HMAC-SHA512`-Webhooks (umschaltbar zwischen `standalone` und `campai`).
* `mock-push-gateway`: Simuliert den zustandslosen Wake-Up-Push-Relay und zeigt im lokalen Web-Inspector an, dass **keine** Klartext-Payloads übertragen werden, während die App lokal die Rich-Notification (`[Ja]`/`[Nein]`) zusammenbaut.
* `mailpit`: Lokaler SMTP-Server zur Anzeige von Onboarding-Magic-Links und Mängelberichten.
* `virtual-lock-twin`: Simuliert sowohl NTAG424/HCE-Challenges (ESP32-Profil) als auch Igloohome-Keybox-3-Sessions (BLE/algoPIN-Profil) und zeigt den Live-Schaltstatus sowie das Zugriffslog an.
* `openid4vc-sandbox-bridge`: Lokaler Mock-Verifier/Issuer + vorkonfigurierte Anbindung an die offizielle **`d-you`-Sandbox** für E2E-Wallet-Tests.

### 5.2 Vorkonfiguriertes VS Code Setup (`.vscode/`)
* **`.vscode/tasks.json`:**
  * `Dev: Start Full E2E Stack` (`docker-compose.dev.yml`)
  * `Dev: Reset & Seed Vereins-Szenario (Standalone & campai)` (deterministischer Reset + Ausgabe von Test-QR-Codes & Admin-Login-Link)
  * `Whitelabel: Apply Demo-Verein Branding` (testet die Fork-Personalisierungs-Pipeline lokal)
  * `Sim: Fire campai Webhook (New Member / Leave)`
  * `Sim: Trigger Keybox Unlock & Check-Out`
  * `Security: Generate SBOM & Run Audit Checks`
  * `Test: Run Full E2E Suite`
* **`.vscode/launch.json`:**
  * Compound-Debug-Konfiguration (`Fullstack E2E Debug`) für gleichzeitiges Debugging von Companion-Backend, Admin-Web-UI und App-Client.
* **`tests/http/`:** Vorkonfigurierte `.http`-Requests für VS Code REST Client (Standalone-Onboarding, MCP-Tool-Calls, campai-Webhooks, LockProvider-Challenges, `d-you`/SD-JWT-Verifikation, Audit-Log-Abfragen).

---

## 6. Repository- & Dokumentationsstruktur

    vereinsdraht/
    ├── .vscode/                         # Tasks, Launch-Configs, Extensions, Settings
    ├── .github/workflows/               # CI-Tests, SBOM/CVE-Scans & Whitelabel-Fastlane-Builds
    ├── whitelabel/                      # Konfliktarmes Vereins-Branding-Verzeichnis (für Forks)
    │   ├── brand.json
    │   └── assets/
    ├── scripts/                         # Branding-Injector, Update/Rollback-Skripte, Seeder
    ├── docker-compose.yml               # Produktives Self-Hosting Bundle (gepinnte Tags)
    ├── docker-compose.dev.yml           # Vollständige E2E-Simulationsumgebung
    ├── backend/                         # Companion-Backend (Appservice, AuditLog, Adapter, MCP, VC)
    ├── admin-ui/                        # Webinterface für Admins, Vorstand & Trainer (PWA-fähig)
    ├── app/                             # Cross-Platform Client (Thin Client, Whitelabel, NFC/BLE)
    ├── sim/                             # Mock-campai, Wake-Up-Push-Inspector, Virtual-Lock-Twin
    ├── tests/                           # Backend-Integrationstests, E2E-Flows, .http-Files
    └── docs/                            # Markdown-Dokumentation (Docs-as-Code)
        ├── index.md
        ├── admin/                       # Self-Hosting, Patching, Audit, Fork-Migration, Hardware
        │   ├── installation-docker.md
        │   ├── mitglieder-und-onboarding.md # Standalone-Verwaltung, QR-Aushänge & CSV-Import
        │   ├── updates-und-patching.md  # SemVer-Upgrades, Auto-Backups, Rollbacks & Security-Patches
        │   ├── audit-und-dsgvo.md       # Tamper-Evident Audit-Log, AVV-Abgrenzung & Auskunfts-Export
        │   ├── admin-webinterface.md    # Verwaltung von Rollen, Hallen, Trainings & Ausweisen
        │   ├── fork-und-whitelabeling.md # Repo forken, Updates mergen, brand.json & Assets
        │   ├── app-store-deployment.md  # Apple/Google Developer Accounts, D-U-N-S, Kosten, Fastlane
        │   ├── campai-integration.md    # Optionaler Sync-Adapter für campai
        │   ├── mobile-keybox-setup.md   # Einrichtung Igloohome Keybox 3 + NFC-Tag & ESP32-Option
        │   └── dyou-wallet-setup.md     # Anbindung der staatlichen Wallet d-you (Sandbox & Prod)
        ├── dev/                         # Architektur, E2E-Setup, Security-Audit, Adapter/Lock-SDK
        │   ├── architecture.md
        │   ├── security-audit-guide.md  # Code-Struktur für Audits, SBOM, Kryptografie-Grenzen
        │   ├── local-e2e-setup.md
        │   ├── adapter-development.md
        │   ├── lock-provider-sdk.md     # Spezifikation für Igloohome, ESP32-HCE & Nuki Adapter
        │   ├── mcp-server.md
        │   └── dyou-openid4vc.md        # Technischer Integrationspfad für d-you & SD-JWT
        └── user/                        # Endanwender-Guides (in-App renderbar, einfache Sprache)
            ├── onboarding-qr.md
            ├── training-rsvp.md
            ├── hallen-feedback.md
            ├── vereinsausweis.md        # Ausweis in App & Übernahme in d-you Wallet
            └── schluessel-oeffnen.md    # Schritt-für-Schritt für Trainer am mobilen Schlüsseltresor

---

## 7. Umsetzungs-Roadmap, Agenten-Orchestrierung & Board-Workflow

Die operative Planung liegt auf dem GitHub Board **`Board Vereinsdraht`** (Projekt `#3` im Repo `liberavia/VereinsDraht`).

### 7.1 3-Phasen-Roadmap
* **Phase 1 – Core MVP (atomar auf dem Board geschnitten):**
  * Repo-Fundament (GPLv3-Lizenz, CI/SBOM, rootless Podman/Docker Compose mit PostgreSQL, Continuwuity & Mailpit, VS-Code-Tasks)
  * FastAPI-Kern (Config, PostgreSQL/Alembic + automatisches `pg_dump`-Pre-Migration-Backup, Tamper-Evident `AuditLog`, Security-Modul, RBAC-Auth mit Magic-Link & QR-Login)
  * Matrix-Appservice (Verein-Space, Abteilungs-Sub-Spaces, `#ankündigungen`, `#team-chat`, `#hallenwart-meldungen`, User-Provisionierung & Deaktivierung)
  * Standalone-Onboarding (Direkt-Anlage, Self-Service-QR + OTP + Freigabe-Gate, CSV-Bulk-Import)
  * Trainings-Scheduler, Hallen-Stammdaten & REST-RSVP (inkl. `/.well-known/vereinsdraht.json`)
  * Vue-3-Admin-UI (`/admin`, PWA, Branding-Editor, Mitglieder/Onboarding, Hallen/Trainings/RSVP, Audit-Log-Viewer)
  * Kern-Dokumentation (`docs/`) & E2E-Tests (`pytest`, `vitest`, `tests/http/`)
* **Phase 2 – Client & Vereinsalltag (als Epics angelegt, Feinschnitt nach Phase 1):**
  * Flutter-App (Thin Client, `.well-known`-Branding, QR-Join, Matrix-Chat, Trainings & RSVP)
  * Stateless Wake-Up Push (`Sygnal` + `mock-push-gateway` + lokale Rich-Notifications)
  * Hallen-Mängelmelder (`FacilityIssue` + `#hallenwart-meldungen` + Sportamt-Export)
  * In-App Vereinsausweis (SD-JWT + `did:web` + `card_template.json`)
  * Whitelabel-Branding-Pipeline (`whitelabel/`, `scripts/apply_branding.py`)
* **Phase 3 – Integrationen, Hardware & Store-Distribution (als Epics angelegt, Feinschnitt nach Phase 2):**
  * Adapter-Layer (`CampaiAdapter` + `mock-campai` sowie generischer `PublicDataAdapter` / OSINT)
  * Mobile Schlüsseltresore (`LockProvider`: Igloohome Keybox 3, ESP32-C6 HCE, Nuki + `virtual-lock-twin`)
  * Staatliche Wallet `d-you` (`OpenID4VP` / `OpenID4VCI` + `openid4vc-sandbox-bridge`)
  * Authentifizierter MCP-Server (Streamable HTTP/SSE + `stdio`, Permission-Scoped Tools)
  * Fastlane Store-Deployment-Pipeline (inkl. GPLv3/App-Store-Prüfung) & vollständige Endanwender-/Admin-Doku

### 7.2 Token-sparsame Multi-Agenten- & Qwen2.5-Coder-Strategie
* **Strikte Ticket-Verträge:** Jedes Phase-1-Ticket definiert genau **ein** atomares Ziel, eine explizite **Datei-Allowlist**, feste **Schema-/API-Verträge**, klare **Abhängigkeiten (`Blocked by`)** und einen **deterministischen Test-Befehl** (`pytest`, `npm run test`, `podman compose config`).
* **Zwei Modell-Tiers:**
  * `tier:small-agent` (z. B. lokaler **Qwen2.5-Coder** auf NixOS/6-GB-GPU): Isolierte CRUD-Endpunkte, Pydantic-Schemas, Alembic-Migrationen, Vue-Views, Unit-Tests, Seeder, Markdown-Docs.
  * `tier:frontier` (Architektur-/Security-Review & Orchestrierung): Sicherheitskritische Module (`security/`, `crypto/`, Hash-Chain-Audit-Log, Auth/OTP/Token-Widerruf, Matrix-Appservice-Sync), Schnittstellen-Verträge sowie PR-Reviews der Small-Agent-Ergebnisse.
* **Go-Signal:** Code- und Scaffolding-Erstellung beginnt erst nach expliziter Freigabe durch den Projektleiter.

