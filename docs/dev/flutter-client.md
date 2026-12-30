# Flutter-Client & Web-PWA (`app/`)

Die mobile VereinsDraht-App unter [`app/`](../../app/) ist ein datensparsamer **Thin Client** auf Basis von **Flutter 3.50.4 / Dart 3.14.4** (Android, iOS und Web-PWA).

> **Wichtiger Hinweis zu Flutter 3.50.4:** Das Projekt importiert durchgängig `package:material_ui/material_ui.dart` (statt dem in Flutter 3.50 als deprecated markierten `package:flutter/material.dart`), sodass `flutter analyze --fatal-infos` fehlerfrei durchläuft.

---

## Funktionsübersicht (Phase 2)

| Bereich | Dateien in `app/lib/` | Kernfunktionen |
| :--- | :--- | :--- |
| **Dynamic Discovery & Theme** | `core/theme/club_theme.dart`, `core/config/brand_config.dart` | Lädt Vereinsname, Farben & Rechtstexte live aus `/.well-known/vereinsdraht.json` (Fallback aus `WhitelabelBrandConfig`). |
| **QR-Onboarding & Biometrie** | `core/qr/qr_link_parser.dart`, `core/security/session_store.dart`, `features/onboarding/` | Persönlicher Einladungs-QR (`/api/v1/onboarding/activate`), Abteilungs-Beitritts-QR + 6-stelliges E-Mail-OTP, DSGVO-Consent-Gate, biometrischer App-Lock (`BiometricGate`). |
| **Silent Refresh-Token-Rotation** | `core/api/api_client.dart` | Automatisches Abfangen von HTTP `401` mit atomarer Refresh-Token-Rotation (`POST /api/v1/auth/refresh`) und sofortiger Abmeldung bei Token-Widerruf (`#36`). |
| **Trainings, Live-RSVP & Mängelmelder** | `features/trainings/`, `features/issues/facility_issue_sheet.dart` | Kommende Trainingstermine nach Abteilungen, 1-Tap-RSVP (`YES`/`NO`/`MAYBE`), direkte Sportstätten-Mängelmeldung (`POST /api/v1/facility-issues`). |
| **Matrix-Chat (Passwortlos)** | `features/chat/` | Direkte Nutzung des beim Onboarding ausgestellten `matrix_access_token` + `matrix_device_id` (`#37`), getrennte Bereiche für Read-Only-Ankündigungen und Team-Chats. |
| **Digitaler Vereinsausweis** | `features/card/` | Lädt den Ed25519-signierten SD-JWT (`POST /api/v1/member-card/issue`), cached ihn lokal für den Offline-Betrieb, rendert den QR-Code (`QrMatrixWidget`) und unterstützt datensparsame Selective-Disclosure-Ansicht. |
| **Wake-Up-Push** | `features/push/wakeup_push_service.dart` | Registriert anonyme `pushkey`s, löst `event_id` direkt per TLS vom Vereinsserver auf und verarbeitet `[Ja]`/`[Nein]`-Direktaktionen gegen die Trainings-API. |
| **Konto, Geräte & Admin-QR-Login** | `features/account/account_devices_screen.dart` | Anzeige & Widerruf verbundener Geräte (`/api/v1/auth/devices`), Bestätigung von Desktop-Admin-Logins per QR-Scan (`POST /api/v1/auth/qr/approve`). |

---

## Lokale Entwicklung & Tests

```bash
cd app

# Abhängigkeiten laden
flutter pub get

# Statische Analyse (strict, identisch zur CI)
flutter analyze --fatal-infos

# Alle Unit- & Widget-Tests ausführen
flutter test

# Produktions-Web-PWA bauen (app/build/web/)
flutter build web --release
```

### Passwortloser Matrix-Dev-Bootstrap

Für das lokale Durchspielen von Matrix-Chat & Appservice gegen den Dev-Stack (`docker-compose.dev.yml`):

```bash
backend/.venv/bin/python scripts/bootstrap_dev_matrix.py
```

Das Skript prüft Continuwuity, registriert den VereinsDraht-Appservice falls nötig und bestätigt die Funktionsfähigkeit des passwortlosen `m.login.application_service`-Logins.

---

## Architekturprinzipien

* **Minimale Abhängigkeiten (Supply-Chain-Hygiene):** `app/pubspec.yaml` verzichtet bewusst auf große Drittanbieter-SDKs und nutzt klare Schnittstellen (`SecureSessionStore`, `BiometricGate`, `LocalNotificationPresenter`, `MemberCardCache`), die sich plattformspezifisch anbinden und deterministisch testen lassen.
* **Kein Passwort für Mitglieder:** Nach dem einmaligen QR-Scan bleibt das Mitglied über 180-Tage-Refresh-Tokens (gesichert durch Replay-Detection & Biometrie) dauerhaft angemeldet, bis es sich abmeldet oder vom Vorstand deaktiviert wird.
