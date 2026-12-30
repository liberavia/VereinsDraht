"""Tests for the Whitelabel-Fork Branding Pipeline (whitelabel/ & scripts/apply_branding.py)."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "apply_branding.py"

_spec = importlib.util.spec_from_file_location("apply_branding_script", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
brand_mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = brand_mod
_spec.loader.exec_module(brand_mod)


def test_repo_whitelabel_brand_and_schema_are_valid_and_in_sync() -> None:
    """Verify whitelabel/brand.json, schema, VS-Code task, and zero drift in repo."""
    brand_file = REPO_ROOT / "whitelabel" / "brand.json"
    schema_file = REPO_ROOT / "whitelabel" / "brand.schema.json"
    tasks_file = REPO_ROOT / ".vscode" / "tasks.json"

    assert brand_file.is_file()
    assert schema_file.is_file()
    assert tasks_file.is_file()

    brand_data = json.loads(brand_file.read_text(encoding="utf-8"))
    validated = brand_mod.validate_brand_config(brand_data)
    assert validated["club_name"] == "TSV Musterstadt"

    tasks_json = json.loads(tasks_file.read_text(encoding="utf-8"))
    labels = [task["label"] for task in tasks_json["tasks"]]
    assert "Whitelabel: Apply Demo-Verein Branding" in labels

    # --check against real repository must exit 0 (no drift)
    assert brand_mod.main(["--check", "--root", str(REPO_ROOT)]) == 0


def test_apply_branding_is_idempotent_in_isolated_fork_copy(tmp_path: Path) -> None:
    """Simulate a club fork changing whitelabel/brand.json and prove idempotent apply/check."""
    fork_root = tmp_path / "fork"
    shutil.copytree(REPO_ROOT / "whitelabel", fork_root / "whitelabel")
    (fork_root / "app" / "web").mkdir(parents=True)
    (fork_root / "admin-ui" / "public").mkdir(parents=True)

    shutil.copy2(
        REPO_ROOT / "app" / "web" / "manifest.json",
        fork_root / "app" / "web" / "manifest.json",
    )
    shutil.copy2(REPO_ROOT / "app" / "web" / "index.html", fork_root / "app" / "web" / "index.html")
    shutil.copy2(REPO_ROOT / "admin-ui" / "index.html", fork_root / "admin-ui" / "index.html")

    # Customize fork's brand.json
    custom_brand = {
        "club_name": "SC Testdorf 1920",
        "short_name": "SC Testdorf",
        "description": "Vereins-App des SC Testdorf 1920.",
        "bundle_id": "de.sctestdorf.app",
        "deep_link_scheme": "sctestdorf",
        "server_domain": "app.sc-testdorf.de",
        "server_url": "https://app.sc-testdorf.de",
        "primary_color": "#0F766E",
        "secondary_color": "#111827",
        "background_color": "#F8FAFC",
        "logo_svg": "assets/logo.svg",
    }
    (fork_root / "whitelabel" / "brand.json").write_text(
        json.dumps(custom_brand, indent=2),
        encoding="utf-8",
    )

    # 1. --check detects drift before --apply
    assert brand_mod.main(["--check", "--root", str(fork_root)]) == 1

    # 2. --apply updates all targets cleanly
    assert brand_mod.main(["--apply", "--root", str(fork_root)]) == 0

    dart_cfg = (fork_root / "app" / "lib" / "core" / "config" / "brand_config.dart").read_text(
        encoding="utf-8"
    )
    assert "SC Testdorf 1920" in dart_cfg
    assert "de.sctestdorf.app" in dart_cfg
    assert "sctestdorf" in dart_cfg

    manifest = json.loads(
        (fork_root / "app" / "web" / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["name"] == "SC Testdorf 1920"
    assert manifest["theme_color"] == "#0F766E"

    admin_html = (fork_root / "admin-ui" / "index.html").read_text(encoding="utf-8")
    assert "<title>SC Testdorf 1920 – Admin</title>" in admin_html
    assert (fork_root / "admin-ui" / "public" / "favicon.svg").is_file()

    # 3. --check now returns 0 and second --apply produces zero changes (idempotent!)
    assert brand_mod.main(["--check", "--root", str(fork_root)]) == 0
    changed_second, _ = brand_mod.run_branding_pipeline(
        fork_root,
        fork_root / "whitelabel" / "brand.json",
        apply_changes=True,
    )
    assert changed_second == []


def test_validate_brand_config_rejects_invalid_colors_and_bundle_id() -> None:
    """Invalid colors or bundle IDs fail fast with BrandConfigError."""
    bad = {
        "club_name": "Bad Club",
        "short_name": "Bad",
        "bundle_id": "INVALID BUNDLE",
        "deep_link_scheme": "bad",
        "server_domain": "bad.example",
        "server_url": "https://bad.example",
        "primary_color": "blue",
        "secondary_color": "#000000",
        "background_color": "#FFFFFF",
    }
    with pytest.raises(brand_mod.BrandConfigError):
        brand_mod.validate_brand_config(bad)
