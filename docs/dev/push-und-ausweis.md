# Wake-Up-Push & Digitaler Vereinsausweis (`SD-JWT` / `did:web`)

Diese Dokumentation beschreibt die beiden zentralen Datenschutz- und Vertrauensbausteine aus Phase 2: **inhaltsleere Wake-Up-Push-Benachrichtigungen** (Epic `#26`) sowie den **offline-prüfbaren digitalen Vereinsausweis** auf Basis von Ed25519, `did:web` und IETF SD-JWT (Epic `#28`).

---

## 1. Datenschutzfreundlicher Wake-Up-Push (Zero-Payload)

### Grundprinzip

Externe Push-Dienste (Google FCM, Apple APNs, UnifiedPush) erhalten **niemals** Klarnamen, E-Mail-Adressen, Chat-Texte, Trainingstitel oder Sportstätten:

1. **Registrierung:** Die App registriert ein anonymes Geräte-Token über `POST /api/v1/push/subscriptions` (`pushkey`, `app_id`, `platform`).
2. **Server-seitiger Event-Speicher:** Bei einer Trainingserinnerung oder Terminänderung (`POST /api/v1/push/dispatch/training/{session_id}`) speichert das Companion-Backend den eigentlichen Inhalt ausschließlich lokal in der Tabelle `push_events` (Alembic `0006_push_subscriptions`).
3. **Inhaltsleerer Wake-Up:** An `PUSH_GATEWAY_URL` (lokal `sim/mock-push-gateway`, produktiv Sygnal) geht **ausschließlich** ein opaker Sygnal-Envelope:
   ```json
   {
     "notification": {
       "event_id": "evt_9d3a1f72b0c4...",
       "type": "training_reminder",
       "counts": { "unread": 1 },
       "devices": [{ "app_id": "org.vereinsdraht.app.android", "pushkey": "pk_..." }]
     }
   }
   ```
4. **TLS-Auflösung & lokale Aktion:** Die App wacht auf, ruft `GET /api/v1/push/events/{event_id}` mit ihrer Bearer-Session direkt vom Vereinsserver ab (inkl. Abteilungs-RBAC-Prüfung) und zeigt erst **lokal** eine Benachrichtigung mit `[Ja]` / `[Nein]`-Buttons an (`WakeupPushService`).
5. **Sofortige Offboarding-Löschung:** Beim Deaktivieren eines Mitglieds (`deactivate_member`) werden sämtliche `PushSubscription`-Einträge sofort aus PostgreSQL gelöscht und im Audit-Log protokolliert.

### Lokaler Simulator (`sim/mock-push-gateway/`) & Sygnal-Vorlage

* Im Dev-Stack (`docker-compose.dev.yml`) läuft der Zero-Payload-Inspector unter `http://127.0.0.1:5005/`.
* Im standardmäßig aktiven `STRICT_ZERO_PAYLOAD=true`-Modus lehnt `POST /_matrix/push/v1/notify` jeden Request mit **HTTP 422** ab, der Klartext- oder PII-Felder (`content`, `body`, `sender_display_name`, `room_name`, `title`, `email`, `facility` usw.) enthält.
* Für den Produktivbetrieb liegt die dokumentierte Sygnal-Konfigurationsvorlage unter [`infra/sygnal/sygnal.yaml.example`](../../infra/sygnal/sygnal.yaml.example) (Details in [`infra/sygnal/README.md`](../../infra/sygnal/README.md)).

---

## 2. Offline-prüfbarer Digitaler Vereinsausweis (`Ed25519`, `did:web`, `SD-JWT`)

### Kryptografische Basis (`backend/app/crypto/`)

* **Pure-Python RFC 8032 Ed25519** ([`backend/app/crypto/ed25519.py`](../../backend/app/crypto/ed25519.py)): Keine nativen Drittanbieter-Kryptopakete nötig; verifiziert gegen die offiziellen Testvektoren aus RFC 8032 Abschnitt 7.1.
* **Schlüsselherleitung:** Optional konfigurierbar über `CLUB_ED25519_SEED_HEX` (64 Hex-Zeichen / 32 Bytes) oder deterministisch per HMAC-SHA256 aus `APP_SECRET_KEY` + `CLUB_DOMAIN`.
* **Öffentliches DID-Dokument:** `GET /.well-known/did.json` liefert ein W3C-konformes `did:web:<club_domain>`-Dokument mit Ed25519-Public-JWK (`kty: "OKP"`, `crv: "Ed25519"`, `alg: "EdDSA"`).

### SD-JWT-Ausstellung, Selective Disclosure & Sperrliste

| Endpunkt | Zugriff | Funktion |
| :--- | :--- | :--- |
| `GET /.well-known/did.json` | Öffentlich | Öffentlicher Ed25519-Verifikationsschlüssel des Vereins (`did:web`) |
| `GET /.well-known/member-card-revocations.json` | Öffentlich | Ed25519-signierte Sperrliste mit ausschließlich opaken `member_id`-UUIDs gesperrter/ausgetretener Mitglieder (keine Namen/E-Mails) |
| `POST /api/v1/member-card/issue` | Aktives Mitglied | Stellt einen EdDSA-signierten `vc+sd-jwt`-Ausweis (30 Tage Gültigkeit) inkl. aktuellem `card_template` aus. Gesperrte/ausgetretene/nicht freigegebene Mitglieder erhalten `403 Forbidden`. |
| `POST /api/v1/member-card/verify` | Öffentlich / Kiosk | Optionaler Online-Prüfendpunkt gegen `did.json` und Live-Sperrliste |
| `GET /api/v1/member-card/template` | Authentifiziert | Liefert das konfigurierte `card_template.json` (Alembic `0007_card_template`) |
| `PUT /api/v1/member-card/template` | Vorstand / Admin | Speichert validiertes Ausweis-Layout (Akzentfarbe, Untertitel, Gültigkeitshinweis, Feld-Sichtbarkeit) inkl. Audit-Log |

### Offline-Verifikation & Selective Disclosure

Jeder ausgestellte Ausweis enthält selektiv offenlegbare Claims (`display_name`, `divisions`, `membership_status`, `club_name`) als SHA-256-Disclosures im `_sd`-Array (`backend/app/crypto/sd_jwt.py`):

* Ein Prüfgerät benötigt lediglich eine zuvor gecachte Kopie von `/.well-known/did.json` (und optional `/.well-known/member-card-revocations.json`), um Signatur, Ablaufdatum, Integrität der Disclosures und Sperrstatus **vollständig offline** zu prüfen (`verify_member_card_sd_jwt`).
* Über `create_selective_presentation` (sowie den Schalter **„Datensparsame Anzeige“** im Flutter-Ausweis-Tab) lassen sich gezielt einzelne Felder ausblenden, sodass z. B. nur die aktive Vereinsmitgliedschaft nachgewiesen wird.
