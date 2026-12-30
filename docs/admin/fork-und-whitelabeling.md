# Fork- & Whitelabeling-Leitfaden

VereinsDraht ist so aufgebaut, dass jeder Verein die komplette Plattform (Backend, Admin-Webinterface und Flutter-App/PWA) über einen eigenen Git-Fork personalisieren kann, **ohne bei Upstream-Updates Merge-Konflikte im Anwendungscode zu erzeugen**.

---

## Prinzip: Zentrale Konfiguration in `whitelabel/`

Sämtliche vereinsspezifischen Metadaten liegen zentral im Verzeichnis [`whitelabel/`](../../whitelabel/):

* [`whitelabel/brand.json`](../../whitelabel/brand.json) – Name, Kurzname, Beschreibung, Reverse-DNS-Bundle-ID, Deep-Link-Schema, Server-Domain/-URL und Hex-Farben (`#RRGGBB`)
* [`whitelabel/brand.schema.json`](../../whitelabel/brand.schema.json) – Formales JSON-Schema zur Validierung
* [`whitelabel/assets/logo.svg`](../../whitelabel/assets/logo.svg) – Vereinswappen / Favicon (SVG)

Die Standardkonfiguration im Upstream-Repository bildet den Demo-Verein **TSV Musterstadt** (`org.vereinsdraht.demo`, `verein.localhost`) ab.

---

## Schritt-für-Schritt-Anleitung für deinen Vereins-Fork

### 1. Repository forken und klonen

```bash
git clone git@github.com:<dein-verein>/VereinsDraht.git
cd VereinsDraht
git remote add upstream https://github.com/liberavia/VereinsDraht.git
```

### 2. `whitelabel/brand.json` und Wappen anpassen

Ersetze `whitelabel/assets/logo.svg` durch dein Vereinswappen und passe `whitelabel/brand.json` an:

```json
{
  "club_name": "SC Beispiel 1920 e.V.",
  "short_name": "SC Beispiel",
  "description": "Datenschutzfreundliche Vereins-App des SC Beispiel 1920.",
  "bundle_id": "de.scbeispiel.app",
  "deep_link_scheme": "scbeispiel",
  "server_domain": "app.sc-beispiel.de",
  "server_url": "https://app.sc-beispiel.de",
  "primary_color": "#0F766E",
  "secondary_color": "#111827",
  "background_color": "#FFFFFF",
  "logo_svg": "assets/logo.svg"
}
```

### 3. Branding idempotent anwenden (`scripts/apply_branding.py`)

Das Python-Skript [`scripts/apply_branding.py`](../../scripts/apply_branding.py) benötigt ausschließlich die Python-Standardbibliothek und synchronisiert alle Ziele in `app/` und `admin-ui/`:

```bash
# Änderungen anwenden
python3 scripts/apply_branding.py --apply

# Drift-Prüfung (z. B. in der eigenen Fork-CI; Exit-Code 0 = synchron, 1 = Drift)
python3 scripts/apply_branding.py --check
```

In VS Code steht dafür zusätzlich der vorgefertigte Task **`Whitelabel: Apply Demo-Verein Branding`** in [`.vscode/tasks.json`](../../.vscode/tasks.json) bereit.

#### Synchronisierte Ziel-Dateien

| Ziel-Datei | Zweck |
| :--- | :--- |
| `app/lib/core/config/brand_config.dart` | Compile-Time-Defaults für Flutter (Vereinsname, Bundle-ID, Deep-Link-Schema, Standard-Server, Farben) |
| `app/web/manifest.json` | Flutter-PWA-Manifest (`name`, `short_name`, `theme_color`, `background_color`, `description`) |
| `app/web/index.html` | HTML-Titel, iOS-PWA-Titel und Beschreibung |
| `admin-ui/public/brand.json` | Statische Fallback-Metadaten für das Admin-Webinterface |
| `admin-ui/public/favicon.svg` | Vereinswappen als Admin-Favicon (kopiert aus `whitelabel/assets/logo.svg`) |
| `admin-ui/index.html` | Browser-Tab-Titel (`<Vereinsname> – Admin`) |

### 4. Runtime-Branding & Vereinsausweis-Template im Admin-UI

Zusätzlich zum Build-Time-Branding im Fork pflegt der Vorstand zur Laufzeit ohne Neubau:

* **Branding & Rechtstexte** (`/admin/branding` → `/.well-known/vereinsdraht.json`): Vereinsname, Farben, Logo-URL, Impressum, Datenschutz und DSGVO-Verantwortlichen-Hinweis.
* **Vereinsausweis-Layout** (`/admin/member-card-template` → `GET/PUT /api/v1/member-card/template`): Akzentfarbe, Untertitel, Gültigkeitshinweis sowie Sichtbarkeit von Abteilungen, Ausweis-ID und Status-Badge.

### 5. Upstream-Updates konfliktfrei einspielen

```bash
git fetch upstream
git merge upstream/main
python3 scripts/apply_branding.py --apply
python3 scripts/apply_branding.py --check
```

---

## Lizenz- & App-Store-Hinweis

VereinsDraht steht unter der **GNU General Public License v3.0 (GPLv3)** ([LICENSE](../../LICENSE)). Bei der Veröffentlichung eines Vereins-Forks über den Apple App Store sind die Lizenzbedingungen der GPLv3 sowie die Signing-Vorgaben des jeweiligen Apple-Developer-Accounts eigenständig rechtlich zu prüfen. Die **Web-PWA** (`flutter build web --release`) lässt sich jederzeit ohne App-Store-Restriktionen direkt über die eigene Vereins-Domain ausliefern.
