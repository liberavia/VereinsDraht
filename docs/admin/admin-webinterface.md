# Admin-Webinterface (`/admin`)

Das Admin- und Manager-Webinterface ist eine **Vue-3-Single-Page-Application (PWA)**, die im Produktiv-Build direkt vom FastAPI-Backend unter `/admin` ausgeliefert wird. Es benötigt keinen separaten Web-Container und übernimmt automatisch Name, Farben, Logo und Favicon des Vereins aus `/.well-known/vereinsdraht.json`.

---

## 1. Anmeldung (passwortlos)

Unter `/admin/login` stehen zwei passwortlose Anmeldeverfahren zur Verfügung:

1. **Magic-Link per E-Mail:**
   * E-Mail-Adresse eingeben und auf *„Magic-Link anfordern“* klicken (`POST /api/v1/auth/magic-link`).
   * Aus Sicherheitsgründen erscheint stets eine neutrale Bestätigung (keine Konten-Enumeration).
   * Der Link in der E-Mail ist **15 Minuten gültig** und einmalig verwendbar. Er leitet auf `/admin/auth/callback?token=...` weiter, tauscht den Token ein und speichert die 7-Tage-Session im Browser.
2. **QR-Login (Freigabe über die VereinsDraht-App):**
   * Im Tab *„QR-Login“* wird eine zeitlich begrenzte Challenge gestartet (`POST /api/v1/auth/qr/start`, **5 Minuten TTL**, Payload `vereinsdraht://qr-login?token=...`).
   * Die per Biometrie entsperrte VereinsDraht-App bestätigt die Challenge im Reiter **Konto** (`POST /api/v1/auth/qr/approve`), während das Webinterface automatisch über `GET /api/v1/auth/qr/status/{qr_token}` die Session einmalig übernimmt.

---

## 2. Rollenbasierte Navigation (RBAC)

Die Seitenleiste blendet automatisch nur die Bereiche ein, für die das angemeldete Konto berechtigt ist (Router-Guards in [admin-ui/src/router/index.ts](../../admin-ui/src/router/index.ts), Hierarchie `System-Admin` > `Vorstand` > `Abteilungsleiter` > `Trainer` > `Mitglied`):

| Menüpunkt | Pfad | Mindestrolle | Aufgaben im Überblick |
| :--- | :--- | :--- | :--- |
| **Dashboard** | `/admin/` | `Trainer` (`coach`) | Übersicht über aktive Bereiche, eigene Rolle und nächste Schritte |
| **Mitglieder & Onboarding** | `/admin/members` | `Trainer` (`coach`) | Mitglieder anlegen/bearbeiten, Rollen hierarchisch anpassen, persönliche Einladungs-QR erzeugen, offene Beitrittsanfragen prüfen, Konten sperren/reaktivieren, Abteilungs-QR & CSV-Import |
| **Abteilungen** | `/admin/divisions` | `Vorstand` (`board`) | Abteilungen anlegen/umbenennen, Matrix-Space/Räume verknüpfen, Abteilungs-Aushang-QR erzeugen |
| **Sportstätten** | `/admin/facilities` | `Trainer` (`coach`) | Sportstätten mit Adresse, Hallenteil, Geo-Koordinaten, Maps-Link und Hinweisen pflegen |
| **Mängelmelder** | `/admin/facility-issues` | `Trainer` (`coach`) | Schäden & Mängel an Sportstätten erfassen (inkl. Foto mit automatischem EXIF-Stripping), Status pflegen und Sportamt-CSV exportieren |
| **Trainings & Zu-/Absagen** | `/admin/trainings` | `Trainer` (`coach`) | Wiederkehrende Trainingsserien anlegen, Termine generieren und Live-Zu-/Absagen einsehen |
| **Audit-Log** | `/admin/audit-logs` | `Vorstand` (`board`) | Einträge filtern, kryptografische Hash-Chain prüfen und JSON/CSV exportieren |
| **Branding & Rechtstexte** | `/admin/branding` | `Vorstand` (`board`) | Vereinsname, Farben, Logo/Favicon sowie `imprint_url`, `privacy_url` und DSGVO-Hinweis pflegen |
| **Vereinsausweis** | `/admin/member-card-template` | `Vorstand` (`board`) | Layout & Felder des digitalen SD-JWT-Vereinsausweises (`card_template.json`) mit Live-Vorschau konfigurieren |
| **System-Status** | `/admin/system` | `System-Admin` | Live-Status von Backend-Version und PostgreSQL-Verbindung (`/healthz`) sowie Update-Hinweise |
| **Über VereinsDraht** | `/admin/about` | `Trainer` (`coach`) | Einsatzzweck, Funktionsumfang, Abgrenzung, GPLv3-Lizenz und Vereinsinfos |

> **Hinweis:** Reguläre Mitglieder (`member`) ohne Trainer-, Abteilungsleitungs-, Vorstands- oder Admin-Rolle haben keinen Zugriff auf die Verwaltungsansichten.

---

## 3. Wichtige Arbeitsabläufe im Alltag

### DIN-A4-QR-Aushang drucken

Sowohl für persönliche Einladungen (*„Einladungs-QR“*) als auch für Abteilungs-Beitritts-QRs (*„Abteilungs-Beitritts-QR“* in *Mitglieder & Onboarding* bzw. *„Beitritts-QR erstellen (Aushang)“* unter *Abteilungen*) öffnet das Admin-UI ein **druckoptimiertes DIN-A4-QR-Poster-Modal** (scroll- und desktop-optimiert) mit Vereinsbranding, Ablaufzeitpunkt und Scan-Anleitung – direkt über die Druckfunktion des Browsers (`Strg+P` / Drucken-Button) für den Hallenaushang geeignet.

### 2-Schritt-CSV-Import (*Mitglieder & Onboarding* → *CSV-Import*)

Nur sichtbar für **Vorstand** und **System-Admin**:
1. CSV-Datei auswählen oder Text einfügen (Spalten `display_name;email;divisions;role`, optional `external_id`, `status`; `;` oder `,`).
2. **Vorschau (Dry-Run)** ausführen: Zeigt präzise an, wie viele Zeilen neu angelegt, aktualisiert oder übersprungen würden und listet eventuelle Zeilenfehler vorab auf.
3. Nach Prüfung auf **Import verbindlich durchführen** klicken.

### Trainingsplanung & Live-Zu-/Absagen (*Trainings & Zu-/Absagen*)

* **Trainingsserien verwalten:** Wochentag, Uhrzeit, Sportstätte (`facility_id`), Vorlaufzeit (`lead_time_hours`) und Aktiv-Status definieren (inkl. kontextbezogener Tooltips).
* **Termine generieren:** Über einen Klick werden aus aktiven Serien kommende Einzeltermine für den gewünschten Zeitraum (`horizon_days`, z. B. 14 Tage) idempotent erzeugt.
* **Live-Zu-/Absagen:** Zu jedem Termin zeigt die UI die aggregierten Zähler (`YES`, `NO`, `MAYBE`) sowie die konkrete Teilnehmerliste inkl. optionaler Notiz und erlaubt den eigenen Rückmelde-Test.

### Sportstätten-Mängelmelder (*Mängelmelder*)

* **Mangel melden:** Kategorie (`LIGHTING`, `FLOOR`, `LOCK`, `CLEANLINESS`, `SAFETY`, `OTHER`), Titel, Beschreibung und optionales Beweisfoto (JPEG/PNG bis 2 MiB; EXIF-/GPS-Metadaten werden serverseitig entfernt).
* **Status-Workflow & Matrix-Weiterleitung:** Neue Meldungen werden automatisch (Best-Effort) im Raum `#vd_hallenwart-meldungen` geteilt und im Board über `OPEN` → `IN_PROGRESS` → `REPORTED_TO_CITY` (inkl. Sportamt-Aktenzeichen) → `RESOLVED` (mit Auflösungsnotiz) verfolgt.
* **Sportamt-Export:** Gefilterte Mängelliste lässt sich direkt als Excel-kompatible UTF-8-BOM-CSV herunterladen (`GET /api/v1/facility-issues/export?format=csv`).

### Vereinsausweis-Template (*Vereinsausweis*)

Vorstände und Admins pflegen unter `/admin/member-card-template` das Layout (`card_template.json`): Akzentfarbe (`#RRGGBB`), Untertitel, Gültigkeitshinweis sowie Sichtbarkeit von Abteilungen, Ausweis-ID und Status-Badge. Die Live-Vorschau zeigt unmittelbar das Erscheinungsbild in der Flutter-App (Details: [Wake-Up-Push & Digitaler Vereinsausweis](../dev/push-und-ausweis.md)).

### Desktop-PWA installieren

Da die Web-App mit `vite-plugin-pwa` ausgeliefert wird (`scope: /admin/`, `start_url: /admin/`), bieten Chromium-/Edge-/Firefox-PWA-fähige Browser in der Adressleiste die Installation als eigenständige Desktop- oder Tablet-App an.

---

*Zurück zur [Übersicht](../index.md) · Weiter zum [Fork- & Whitelabeling-Leitfaden](fork-und-whitelabeling.md)*
