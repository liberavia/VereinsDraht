# Mitgliederverwaltung & Onboarding

VereinsDraht arbeitet nach dem **Standalone-First-Prinzip**: Die komplette Benutzer-, Rollen- und Abteilungsverwaltung läuft eigenständig im Companion-Backend ohne externe Pflicht-Software. Öffentliche Matrix-Selbstregistrierung ist deaktiviert (`allow_registration = false`); Konten werden ausschließlich über die drei nachstehenden Wege angelegt und aktiviert.

---

## 1. Rollenmodell (4 Stufen) & Abteilungs-Scoping

Jedes Mitglied besitzt einen Status (`ACTIVE`, `PENDING_APPROVAL`, `SUSPENDED`, `LEFT`) sowie abteilungsbezogene Rollen in `member_divisions`:

| Rolle | API-/DB-Wert | Berechtigungen & Matrix Power-Level |
| :--- | :--- | :--- |
| **System-Admin** | `is_system_admin = true` | Vereinsweiter Vollzugriff auf alle Abteilungen, Mitglieder, Rollenwechsel, Branding, Ausweis-Template, Audit-Log und `/admin/system`; Matrix Power-Level `75` |
| **Vorstand** | `board` | Vereinsweite Verwaltung von Mitgliedern (inkl. Rollenwechsel bis `board`, Sperren/Reaktivieren), Abteilungen, CSV-Import, Audit-Log, Branding, Rechtstexten & Ausweis-Template; Matrix Power-Level `75` |
| **Abteilungsleiter** | `division_head` | Abteilungs-Scope: verwaltet Mitglieder der **eigenen** Abteilung(en), darf dort neue Mitglieder anlegen/bearbeiten, Beitrittsanfragen freigeben, Trainer (`coach`) & Mitglieder (`member`) zuweisen/ändern sowie Trainings & Mängelmelder nutzen (kein `board`, kein globales Sperren); Matrix Power-Level `75` |
| **Trainer** | `coach` | Abteilungs-Scope: sieht Mitglieder der **eigenen** Abteilungen, kann Beitritts-QRs erzeugen, Beitrittsanfragen freigeben, Sportstätten/Mängelmelder und Trainingsserien & Zu-/Absagen verwalten; kann neue Mitglieder nur als `member` anlegen; Matrix Power-Level `50` |
| **Mitglied** | `member` | Nutzung der Flutter-App (Trainings/Zu-/Absagen, Mängel-Schnellmeldung, Vereinsausweis, Lesen in `#ankündigungen`, Schreiben in `#team-chat` mit E2EE); kein Zugriff auf Verwaltungs-Endpunkte; Matrix Power-Level `0` |

> **Sicherheitshinweis zur Rollen-Eskalation:** Rollenänderungen (`PATCH /api/v1/members/{member_id}`) sind streng hierarchisch geschützt: Trainer (`coach`) dürfen keine Rollen verändern, Abteilungsleiter (`division_head`) nur `member`/`coach` innerhalb ihrer eigenen Abteilung(en), und nur Vorstand (`board`) bzw. System-Admin dürfen `division_head` oder `board` vergeben oder ändern (`HTTP 403` bei Eskalationsversuch).

---

## 2. Die drei Onboarding-Wege

### Weg A: Direkt-Anlage + persönlicher Einladungs-QR (Standard)

Geeignet für bekannte Neumitglieder durch Vorstand, Abteilungsleitung oder Trainer.

1. **Mitglied anlegen:** Über `/admin/members` oder `POST /api/v1/members` mit `display_name`, `email`, `status: "ACTIVE"` und `divisions: [{ division_id, role }]`.
2. **Einladungs-QR erzeugen:** Über `POST /api/v1/members/{member_id}/invite` (optional mit `send_email: true`).
   * Erzeugt einen persönlichen `INVITE_QR`-Token (`INVITE_QR_TTL = 7 Tage`), der in der Datenbank ausschließlich als SHA-256-Hash gespeichert wird.
   * Liefert `invite_token` und `join_url` (`https://<CLUB_DOMAIN>/join?server=<CLUB_DOMAIN>&token=<raw_token>`).
3. **Aktivierung durch das Mitglied:** Die Flutter-App sendet den Token an `POST /api/v1/onboarding/activate`.
   * Der Einladungs-Token wird einmalig verbraucht (`revoked_at` gesetzt).
   * Das Backend legt über die Matrix-Appservice-API den Account `@vd_<slug>_<8hex>:<server_name>` an, fügt ihn in den Vereins-Space (`#vd_verein`) und alle zugewiesenen Abteilungs-Räume mit passendem Power-Level ein und führt direkt den passwortlosen Matrix-Login (`m.login.application_service`) aus.
   * Liefert `access_token` (1 h Mobile-Session), `refresh_token` (180 Tage mit atomarer Rotation & Replay-Erkennung), `device_id` sowie `matrix_access_token` und `matrix_device_id` mit `Cache-Control: no-store`.

---

### Weg B: Self-Service-Abteilungs-QR mit OTP & Freigabe-Gate (Probetraining / Aushang)

Ideal für den Hallenaushang (als DIN-A4-QR-Plakat aus dem Admin-UI druckbar) oder Probetrainings.

1. **Abteilungs-QR generieren:** Trainer, Abteilungsleitung (für eigene Abteilung) oder Vorstand/Admin erstellen über `/admin` oder `POST /api/v1/divisions/{division_id}/join-qr` einen wiederverwendbaren Abteilungs-Beitritts-QR (`ttl_hours` standardmäßig `72`, maximal `168` Stunden / 7 Tage, optional mit `label`).
   * Ergibt `join_code` und `join_url` (`https://<CLUB_DOMAIN>/join?server=<CLUB_DOMAIN>&code=<raw_code>`).
2. **E-Mail-OTP anfordern:** Das Neumitglied scannt den QR-Code und sendet `join_code`, `email` und `display_name` an `POST /api/v1/join/request-otp`.
   * Generiert ein kryptografisch zufälliges **6-stelliges numerisches OTP** (`OTP_LENGTH = 6`).
   * **Gültigkeit:** **10 Minuten** (`OTP_TTL = 10 min`).
   * **Rate-Limit:** Maximal **5 OTP-Anfragen pro 15 Minuten** pro E-Mail-Adresse (`HTTP 429` bei Überschreitung).
   * Das OTP wird per SMTP versendet und gesalzen mit SHA-256 gehasht gespeichert (`join_otp:{salt}:{otp}`).
3. **OTP verifizieren:** Das Neumitglied bestätigt den Code über `POST /api/v1/join/verify-otp`.
   * **Bruteforce-Schutz:** Maximal **5 Fehlversuche** pro OTP-Challenge (`HTTP 429`).
   * Bei Erfolg wird das Mitglied mit Status `PENDING_APPROVAL` und Rolle `member` für die gewählte Abteilung angelegt.
4. **1-Klick-Freigabe oder Ablehnung:**
   * Trainer, Abteilungsleitung (abteilungsbezogen) oder Vorstand/Admin sehen offene Anfragen unter `GET /api/v1/members/pending` bzw. im Reiter *Offene Beitrittsanfragen* in `/admin/members`.
   * **Freigabe** (`POST /api/v1/members/{member_id}/approve`): Setzt Status auf `ACTIVE` und erzeugt automatisch einen persönlichen 7-Tage-Aktivierungs-QR (`invite_token` / `join_url`, optional per E-Mail).
   * **Ablehnung** (`POST /api/v1/members/{member_id}/reject`): Setzt Status auf `LEFT`, widerruft alle eventuell vorhandenen Tokens und schreibt einen Audit-Log-Eintrag.

---

### Weg C: CSV-Bulk-Import (2-Schritt: Dry-Run → Commit)

Nur für **Vorstand (`board`)** und **System-Admin**. Ermöglicht die Übernahme bestehender Mitgliederlisten (z. B. aus Excel) über `/admin/members` oder `POST /api/v1/members/import-csv`.

* **Encoding & Trennzeichen:** UTF-8 (mit oder ohne UTF-8-BOM `\ufeff`), automatische Erkennung von deutschem Excel-Semikolon `;` und Komma `,`; maximale Dateigröße **5 MiB**.
* **Pflichtspalten (Header):** `display_name`, `email`, `divisions`, `role`
* **Optionale Spalten:** `external_id`, `status` (`ACTIVE` | `PENDING_APPROVAL` | `SUSPENDED` | `LEFT`)
* **Mehrere Abteilungen pro Zeile:** In der Spalte `divisions` per `|` oder `,` trennen (z. B. `basketball|turnen`).

Beispiel-CSV (Semikolon-getrennt):

```csv
display_name;email;divisions;role;external_id
Carla Import;carla.import@tsv-musterstadt.de;basketball;member;CSV-001
Karin Leitung;karin.leitung@tsv-musterstadt.de;basketball;division_head;CSV-002
Timo Import;timo.import@tsv-musterstadt.de;turnen;coach;CSV-003
```

**Verpflichtender 2-Schritt-Ablauf:**
1. **Schritt 1 – Dry-Run (`?dry_run=true`):** Validiert Struktur, E-Mail-Format, bekannte Abteilungs-Slugs, Rollen (`board`, `division_head`, `coach`, `member`) und Duplikate, ohne Datenbankänderungen durchzuführen.
2. **Schritt 2 – Commit (`?dry_run=false`):** Erst nach fehlerfreier Vorschau wird der Import festgeschrieben und im Audit-Log dokumentiert.

---

## 3. Matrix-Synchronisierung, Offboarding & Reaktivierung

### Nachträgliche Matrix-Synchronisierung

Ändert sich die Abteilungszuordnung oder Rolle eines aktiven Mitglieds, lässt sich der Matrix-Bestand über `POST /api/v1/onboarding/sync/{member_id}` (Board/Admin) abgleichen: Fehlende Räume werden beigetreten, entfernte Abteilungen gekickt und Power-Levels aktualisiert.

### Sofortiges Offboarding (`SUSPENDED` / `LEFT`)

Tritt ein Mitglied aus oder wird gesperrt, erfolgt dies ausschließlich über Vorstand/Admin (`POST /api/v1/members/{member_id}/deactivate` mit `status: "SUSPENDED"` oder `"LEFT"` und optionalem `reason`; ein direktes Setzen über `PATCH` wird mit `HTTP 400` abgelehnt):

1. **Statusänderung** auf `SUSPENDED` oder `LEFT`.
2. **Sofortige Token-Revocation:** `revoke_all_member_tokens()` widerruft alle unrevoked Session-, Refresh-, Magic-Link- und Invite-Tokens des Mitglieds transaktional (`FOR UPDATE`); laufende App- & Web-Sessions liefern sofort `HTTP 401`.
3. **Sofortige Push-Löschung:** `delete_member_push_subscriptions()` entfernt sämtliche registrierten `PushSubscription`-Einträge des Mitglieds sofort aus PostgreSQL.
4. **Sofortige Ausweis-Sperrung:** Das Mitglied erhält bei `POST /api/v1/member-card/issue` sofort `HTTP 403` und erscheint automatisch mit seiner opaken `member_id` auf der Ed25519-signierten Sperrliste (`GET /.well-known/member-card-revocations.json`).
5. **Sofortiger Matrix-Room-Kick & Device-Logout:** `offboard_member_matrix()` entfernt den Matrix-User `@vd_...` aus allen Abteilungs-`team-chat`- und `ankündigungen`-Räumen, dem Raum `#vd_hallenwart-meldungen`, allen Abteilungs-Spaces und dem Vereins-Root-Space und meldet Matrix-Sessions ab.
6. **Lückenlose Protokollierung:** Token-Widerruf, Push-Löschung, Raum-Kicks und Gesamtoffboarding (`member.deactivated`) werden manipulationssicher im Audit-Log erfasst.

### Reaktivierung (`POST /api/v1/members/{member_id}/reactivate`)

Vorstand und System-Admin können gesperrte (`SUSPENDED`) oder ausgetretene (`LEFT`) Konten im Admin-UI oder über `POST /api/v1/members/{member_id}/reactivate` (optional mit `reason`) wieder auf `ACTIVE` setzen. Dabei werden die Matrix-Räume per Best-Effort neu synchronisiert (`matrix_synced`) und ein Audit-Log-Eintrag (`member.reactivated`) geschrieben. Alte Sessions bleiben widerrufen; das Mitglied erhält einfach einen neuen Einladungs-QR oder Magic-Link.

---

*Zurück zur [Übersicht](../index.md) · Weiter zum [Admin-Webinterface](admin-webinterface.md)*
