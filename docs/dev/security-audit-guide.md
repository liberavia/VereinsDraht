# Security-Design & Audit-Leitfaden

Dieser Leitfaden richtet sich an Entwickler und Sicherheitsprüfer. Alle sicherheitskritischen Mechanismen sind bewusst im Modul [backend/app/security/](../../backend/app/security/) sowie in gekapselten Services (`otp.py`, `onboarding_activate.py`, `membership_sync.py`) konzentriert.

---

## 1. Token-Architektur & kryptografische Speicherung

Implementierung: [backend/app/security/tokens.py](../../backend/app/security/tokens.py) & [backend/app/security/auth.py](../../backend/app/security/auth.py).

* **Entropie:** Alle Session-, Magic-Link-, QR-Login- und Invite-Tokens werden über `secrets.token_urlsafe(32)` (256 Bit CSPRNG-Entropie) erzeugt.
* **Kein Klartext in der DB:** Gespeichert wird ausschließlich der Kleinbuchstaben-SHA-256-Hex-Digest (`hash_token(raw_token)`).
* **Constant-Time-Vergleich:** Jeder Token-Lookup verifiziert zusätzlich über `hmac.compare_digest(computed, expected_hash)`, um Timing-Seitenkanäle auszuschließen.
* **Single-Use & Race-Condition-Schutz:** Einmal-Tokens (`MAGIC_LINK`, `INVITE_QR`, beanspruchter `QR_LOGIN`) werden unter PostgreSQL mit `SELECT ... FOR UPDATE` (`lock_for_update=True`) gesperrt und beim Einlösen atomar durch Setzen von `revoked_at` invalidiert. Beim `QR_LOGIN` wird das zwischengespeicherte `session_token` beim ersten erfolgreichen Poll (`poll_qr_login`) aus den Metadaten entfernt (`pop`) und die Challenge sofort widerrufen.
* **Gültigkeitsdauern (TTLs):**
  * `MAGIC_LINK_TTL`: 15 Minuten (Single-Use)
  * `QR_LOGIN_TTL`: 5 Minuten (Single-Claim)
  * `INVITE_QR_TTL`: 7 Tage (persönliche Einladung, Single-Use)
  * `SESSION_TTL`: 7 Tage (Bearer-Session; sofort widerrufbar über `/api/v1/auth/logout` oder Deaktivierung)

---

## 2. `Cache-Control: no-store` auf Token-Antworten

Alle Endpunkte, die rohe Bearer-Session-Tokens, QR-Login-Challenges oder Einladungs-Tokens ausgeben, setzen explizit den HTTP-Response-Header `Cache-Control: no-store`:

* `POST /api/v1/auth/magic-link/verify`
* `POST /api/v1/auth/qr/start` und `GET /api/v1/auth/qr/status/{qr_token}`
* `POST /api/v1/onboarding/activate`
* `POST /api/v1/divisions/{division_id}/join-qr`
* `POST /api/v1/members/{member_id}/approve`

Dadurch werden Token-Payloads weder in Browser-Caches noch in vorgelagerten Reverse-Proxys zwischengespeichert. Zudem liefert `POST /api/v1/auth/magic-link` unabhängig von der Existenz der E-Mail-Adresse stets `HTTP 202`, um Account-Enumeration zu verhindern.

---

## 3. OTP-Bruteforce- & Rate-Limit-Schutz

Implementierung: [backend/app/services/otp.py](../../backend/app/services/otp.py).

* **Kryptografische Generierung & Hashing:** 6-stellige Codes (`secrets.randbelow(10**6)`) werden nicht als Roh-Token, sondern mit einem pro Challenge generierten Salt als `SHA-256("join_otp:{salt}:{otp_code}")` gespeichert und mit `hmac.compare_digest` geprüft.
* **Kurze Lebensdauer:** `OTP_TTL = 10 Minuten`.
* **Request-Rate-Limit:** Maximal `OTP_RATE_LIMIT_MAX_REQUESTS = 5` Anfragen innerhalb von `OTP_RATE_LIMIT_WINDOW = 15 Minuten` pro E-Mail-Adresse (`HTTP 429`).
* **Fehlversuchs-Lockout:** Maximal `OTP_MAX_ATTEMPTS = 5` Verifizierungsversuche pro Challenge (`HTTP 429` bei Überschreitung).
* **Keine Verwechselbarkeit von QR-Typen:** `validate_division_join_code()` akzeptiert nur `INVITE_QR`-Tokens mit `member_id is None` und `metadata.kind == "division_join_qr"`; `/api/v1/onboarding/activate` lehnt umgekehrt jeden Token ohne `member_id` oder mit `kind == "division_join_qr"` ab (`HTTP 401`).

---

## 4. RBAC- & Eskalationsschutz (Coach vs. Board vs. Admin)

Implementierung: [backend/app/security/rbac.py](../../backend/app/security/rbac.py) und [backend/app/api/v1/members.py](../../backend/app/api/v1/members.py).

* **Status-Prüfung bei jedem Request:** `get_current_member()` prüft nicht nur das Session-Token, sondern erzwingt bei jedem Aufruf `member.status == MemberStatus.ACTIVE` (`HTTP 401` bei `SUSPENDED`/`LEFT`/`PENDING_APPROVAL`).
* **Strikte Scope-Grenzen für Trainer (`coach`):**
  * `_ensure_coach_target_access()` beschränkt Lese-, Invite-, Approve-/Reject- und Update-Zugriffe auf Mitglieder, die mindestens einer vom Trainer gecoachten Abteilung angehören.
  * `_ensure_coach_division_assignments()` verhindert Privilegieneskalation: Trainer dürfen ausschließlich Abteilungen zuweisen, in denen sie selbst `COACH` sind, und ausschließlich die Rolle `member` vergeben (`coach` oder `board` werden mit `HTTP 403` abgelehnt).
  * Trainer dürfen keine Konten von Vorständen (`board`) oder System-Admins bearbeiten und keine Mitgliedschaften in fremden Abteilungen entfernen.
  * Abteilungs-CRUD (`/api/v1/divisions`), Bulk-CSV-Import (`/api/v1/members/import-csv`), Deaktivierung (`/deactivate`), Matrix-Resync (`/onboarding/sync/{member_id}`), Branding (`PUT /settings/branding`) und Audit-Logs (`/audit-logs*`) erfordern mindestens `board` oder `is_system_admin`.
* **System-Status & Deaktivierung:** `PATCH /api/v1/members/{member_id}` verbietet explizit das Setzen von `SUSPENDED`/`LEFT` (`HTTP 400`), sodass jedes Offboarding zwingend den vollständigen Revocation- und Matrix-Kick-Pfad über `POST /deactivate` durchläuft.

---

## 5. Path-Traversal-Schutz auf `/admin`

Implementierung: `serve_admin_ui()` in [backend/app/main.py](../../backend/app/main.py).

Beim Ausliefern statischer Assets unter `/admin/{full_path:path}` werden `dist_dir` und der Zielpfad `(dist_dir / cleaned).resolve()` kanonisiert. Nur wenn `candidate.is_relative_to(dist_dir)` wahr ist und eine reguläre Datei vorliegt, wird `FileResponse(candidate)` ausgeliefert; Pfadausbrüche (`../`) werden mit `HTTP 404` abgewiesen.

---

## 6. Hash-Chain-Verifikation & SBOM-/CVE-Pipeline

* **Audit-Chain-Integrität:** [backend/app/security/audit.py](../../backend/app/security/audit.py) verkettet jeden Eintrag per SHA-256 (`prev_hash` → `entry_hash`) mit `FOR UPDATE`-Serialisierung unter PostgreSQL. Prüfbarkeit über `verify_audit_chain()` bzw. `GET /api/v1/audit-logs/verify`.
* **Automatisierte Supply-Chain-Prüfung ([.github/workflows/security-sbom.yml](../../.github/workflows/security-sbom.yml)):**
  * Backend: `cyclonedx-py requirements backend/requirements.lock` + `pip-audit -r backend/requirements.lock --no-deps --disable-pip`
  * Admin-UI: `npx --yes @cyclonedx/cyclonedx-npm` + `npm audit --audit-level=high`
  * Läuft bei jedem Push/PR auf `main`/`milestone/**` sowie wöchentlich montags um `04:00 UTC`.

---

*Zurück zur [Übersicht](../index.md) · Weiter zum [Lokalen Entwicklungs- & E2E-Setup](local-e2e-setup.md)*
