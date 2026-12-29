# Audit-Log & DSGVO

VereinsDraht setzt auf **Datensparsamkeit**, **dezentrale Datenhaltung** beim Verein selbst und eine **manipulationssichere Nachvollziehbarkeit** aller sicherheits- und datenschutzrelevanten Änderungen.

---

## 1. Manipulationssicheres Audit-Log (`audit_logs`)

Sämtliche sicherheits-, berechtigungs- und verwaltungsrelevanten Aktionen werden append-only in der Tabelle `audit_logs` ([backend/app/security/audit.py](../../backend/app/security/audit.py)) protokolliert.

### Wie funktioniert die SHA-256-Hash-Chain?

* Jeder Eintrag enthält `id`, `timestamp` (UTC mit Mikrosekunden), `actor_id`, `actor_type` (`user` | `admin` | `mcp_token` | `webhook` | `system`), `action`, `target_resource`, `metadata_diff`, `prev_hash` und `entry_hash`.
* Der erste Eintrag (Genesis) verweist auf `GENESIS_HASH` (`64 × "0"`).
* Jeder nachfolgende Eintrag berechnet seinen `entry_hash` deterministisch als `SHA-256` über das kanonische JSON (`sort_keys=True`, `separators=(",", ":")`) aus `prev_hash`, `timestamp`, `actor_id`, `actor_type`, `action`, `target_resource` und `metadata_diff`.
* Unter PostgreSQL sichert `SELECT ... FOR UPDATE` beim Anhängen neuer Einträge eine lineare, konkurrenzfreie Kette.
* Nachträgliche Manipulationen oder Löschungen einzelner Zeilen brechen sofort die Hash-Kette.

### API-Endpunkte & Auswertung (Vorstand & System-Admin)

Der Zugriff auf `/api/v1/audit-logs*` ist strikt auf **Vorstand (`board`)** und **System-Admin** beschränkt (`require_board_or_admin`):

* **Abfragen & Filtern:** `GET /api/v1/audit-logs` (Parameter: `action`, `actor_type`, `from`, `to`, `limit` 1–500, `offset`)
* **Integritätsprüfung:** `GET /api/v1/audit-logs/verify` – Rechnet die komplette Hash-Kette ab dem Genesis-Eintrag nach und meldet `{ "valid": true|false, "checked_entries": ..., "broken_entry_id": ..., "reason": ... }`.
* **Export (DSGVO-Auskunft / Vorstands-Audit):**
  * `GET /api/v1/audit-logs/export?format=json` → Download als `audit-logs.json`
  * `GET /api/v1/audit-logs/export?format=csv` → Download als RFC-4180-CSV (`audit-logs.csv`) mit exakt denselben Filterparametern (`action`, `actor_type`, `from`, `to`).

---

## 2. Was wird protokolliert – und was bewusst NICHT?

### Protokollierte Ereignisse

* **Authentifizierung:** Magic-Link-Anforderung und -Login (`auth.magic_link.requested`, `auth.login.magic_link`), QR-Login-Freigabe (`auth.login.qr_approved`), Logout (`auth.logout`), Token-Widerruf (`auth.tokens.revoked`)
* **Mitglieder & Onboarding:** Anlage, Bearbeitung, Bulk-CSV-Import-Zusammenfassung, persönliche Einladungen, Abteilungs-Beitritts-QR-Erstellung, OTP-Anfragen/Verifizierung, Freigaben, Ablehnungen, Deaktivierung (`member.deactivated`)
* **Matrix-Sync & Offboarding:** Benutzer-Provisionierung (`matrix.user_provisioned`), Raum-Synchronisierung (`matrix.rooms_synced`), einzelne Raum-Kicks (`matrix.room_kicked`), Gesamtoffboarding (`matrix.member_offboarded`)
* **Stammdaten & Einstellungen:** Abteilungen (`division.created`/`updated`), Hallen (`facility.created`/`updated`/`deleted`), Trainingsserien & RSVPs, Änderungen an Branding und Rechtstexten (`settings.branding.updated`)

### Bewusst NICHT protokolliert (Datensparsamkeit & Vertraulichkeit)

* **Keine Klartext-Tokens oder OTPs:** Session-Tokens, Magic-Link-Tokens, Einladungs-Tokens und 6-stellige E-Mail-OTPs werden niemals im Klartext im Audit-Log (oder in der Datenbank) abgelegt – protokolliert werden nur Token-UUIDs oder Hash-Metadaten bzw. Fehlversuchszähler.
* **Keine E2EE-Chat-Inhalte:** Inhalte privater 1:1-Chats und Megolm-verschlüsselter `#team-chat`-Räume werden weder im Companion-Backend verarbeitet noch im Audit-Log gespeichert.

---

## 3. DSGVO-Rechtstexte & Discovery (`/.well-known/vereinsdraht.json`)

Über die Tabelle `club_settings` (pflegbar im Admin-UI unter **Branding & Rechtstexte** bzw. via `PUT /api/v1/settings/branding`) veröffentlicht jeder Vereins-Server unter `GET /.well-known/vereinsdraht.json` die verbindlichen Betreiberangaben:

* `club_name`, `logo_url`, `primary_color`, `secondary_color`
* `matrix_homeserver_url`, `companion_api_url`
* **`imprint_url`**: Link zum Vereins-Impressum
* **`privacy_url`**: Link zur Datenschutzerklärung des Vereins
* **`gdpr_controller_notice`**: Verantwortlicher im Sinne der DSGVO (z. B. `TSV Musterstadt e.V., Vereinsstraße 1, 12345 Musterstadt`)

Dadurch erkennt jeder Client vor dem Login eindeutig, dass ausschließlich der jeweilige Verein (und kein zentraler SaaS-Anbieter) Verantwortlicher der Datenverarbeitung ist.

---

## 4. Datenminimierung & sofortiger Zugriffsentzug

* **Minimales Mitgliederprofil:** VereinsDraht speichert in Phase 1 nur `display_name`, `email`, optionale `external_id`, `status`, Abteilungszuordnung und `matrix_user_id` – keine unnötigen Ausweiskopien oder zentralen Bewegungsprofile.
* **Keine öffentliche Matrix-Registrierung:** `allow_registration = false` und `allow_federation = false` verhindern unkontrollierten Datenabfluss oder Fremdzugriffe.
* **Sofortiges Offboarding bei Austritt/Sperrung:** Beim Wechsel auf `SUSPENDED` oder `LEFT` werden alle aktiven Tokens des Mitglieds unverzüglich widerrufen und der Matrix-Account aus allen Räumen und Spaces entfernt (Details siehe [Mitgliederverwaltung & Onboarding](mitglieder-und-onboarding.md#sofortiges-offboarding-suspended--left)).

---

*Zurück zur [Übersicht](../index.md) · Weiter zum [Admin-Webinterface](admin-webinterface.md)*
