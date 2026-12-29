"""Tests for settings, SQLAlchemy base conventions, migration script, and PostgreSQL/Alembic."""

from __future__ import annotations

import importlib.util
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.db.base import NAMING_CONVENTION, Base
from app.db.session import check_db_connection, create_engine_from_url

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
MIGRATE_SCRIPT_PATH = REPO_ROOT / "scripts" / "migrate.py"
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _load_migrate_module() -> ModuleType:
    """Load scripts/migrate.py dynamically as a Python module."""
    spec = importlib.util.spec_from_file_location("vereinsdraht_migrate", MIGRATE_SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_settings_defaults_and_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Settings defaults match .env.example and respect environment overrides."""
    for env_key in (
        "APP_ENV",
        "APP_VERSION",
        "APP_SECRET_KEY",
        "CLUB_DOMAIN",
        "CLUB_NAME",
        "DATABASE_URL",
        "BACKUP_DIR",
        "CONTINUWUITY_SERVER_NAME",
        "CONTINUWUITY_URL",
        "APPSERVICE_ID",
        "APPSERVICE_AS_TOKEN",
        "APPSERVICE_HS_TOKEN",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_FROM",
    ):
        monkeypatch.delenv(env_key, raising=False)

    defaults = Settings(_env_file=None)
    assert defaults.app_env == "development"
    assert defaults.app_version == "0.1.0"
    assert defaults.club_domain == "verein.localhost"
    assert defaults.club_name == "TSV Musterstadt"
    assert defaults.database_url == (
        "postgresql+asyncpg://vereinsdraht:"
        "change-me-dev-postgres-password@localhost:5432/vereinsdraht"
    )
    assert defaults.backup_dir == Path("backups")
    assert defaults.smtp_host == "localhost"
    assert defaults.smtp_port == 1025
    assert defaults.smtp_from == "noreply@verein.localhost"

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_VERSION", "1.2.3")
    monkeypatch.setenv("BACKUP_DIR", "/var/backups/vereinsdraht")
    monkeypatch.setenv("SMTP_PORT", "587")
    get_settings.cache_clear()
    try:
        overridden = get_settings()
        assert overridden.app_env == "production"
        assert overridden.app_version == "1.2.3"
        assert overridden.backup_dir == Path("/var/backups/vereinsdraht")
        assert overridden.smtp_port == 587
    finally:
        get_settings.cache_clear()


def test_base_metadata_naming_convention() -> None:
    """Verify Base.metadata defines deterministic naming conventions for all constraint types."""
    expected_keys = {"ix", "uq", "ck", "fk", "pk"}
    assert set(NAMING_CONVENTION.keys()) == expected_keys
    assert dict(Base.metadata.naming_convention) == NAMING_CONVENTION


def test_normalize_pg_dump_dsn() -> None:
    """Verify PostgreSQL DSN normalization and non-PostgreSQL rejection."""
    migrate_mod = _load_migrate_module()

    assert (
        migrate_mod.normalize_pg_dump_dsn(
            "postgresql+asyncpg://user:pw@db.local:5432/vereinsdraht"
        )
        == "postgresql://user:pw@db.local:5432/vereinsdraht"
    )
    assert (
        migrate_mod.normalize_pg_dump_dsn("postgres://user:pw@localhost/vereinsdraht?sslmode=prefer")
        == "postgresql://user:pw@localhost/vereinsdraht?sslmode=prefer"
    )
    assert (
        migrate_mod.normalize_pg_dump_dsn("postgresql://localhost:5432/vereinsdraht")
        == "postgresql://localhost:5432/vereinsdraht"
    )

    for invalid_url in (
        "",
        "sqlite:///tmp/test.db",
        "sqlite+aiosqlite:///tmp/test.db",
        "mysql://user:pw@localhost/db",
        "postgresql:///missing_host",
    ):
        with pytest.raises(ValueError):
            migrate_mod.normalize_pg_dump_dsn(invalid_url)


def test_build_backup_path_format(tmp_path: Path) -> None:
    """Verify backup filename uses UTC timestamp format and sanitizes version labels."""
    migrate_mod = _load_migrate_module()

    utc_time = datetime(2026, 3, 15, 9, 5, 42, tzinfo=UTC)
    backup_path = migrate_mod.build_backup_path(tmp_path, "0.1.0", timestamp=utc_time)
    assert backup_path == tmp_path / "pre-migrate-20260315T090542Z-0.1.0.sql"

    offset_time = datetime(2026, 3, 15, 11, 5, 42, tzinfo=timezone(timedelta(hours=2)))
    sanitized_path = migrate_mod.build_backup_path(
        tmp_path,
        " ../v0.2.0/rc 1 ",
        timestamp=offset_time,
    )
    assert sanitized_path == tmp_path / "pre-migrate-20260315T090542Z-v0.2.0_rc_1.sql"


def test_migrate_creates_backup_before_alembic_upgrade(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify migrate() writes a non-empty pg_dump backup strictly before running Alembic."""
    migrate_mod = _load_migrate_module()
    call_order: list[str] = []
    created_backup: list[Path] = []
    alembic_commands: list[list[str]] = []

    monkeypatch.setattr(
        migrate_mod.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in {"pg_dump", "alembic"} else None,
    )

    def _fake_run(
        cmd: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        assert check is False
        assert capture_output is True
        assert text is True

        executable = Path(cmd[0]).name
        if executable == "pg_dump":
            call_order.append("pg_dump")
            assert "--no-owner" in cmd
            assert "--no-privileges" in cmd
            file_flag_idx = cmd.index("--file")
            target_file = Path(cmd[file_flag_idx + 1])
            target_file.write_text("-- PostgreSQL database dump\nSELECT 1;\n", encoding="utf-8")
            created_backup.append(target_file)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        if executable == "alembic":
            call_order.append("alembic")
            alembic_commands.append(cmd)
            assert env is not None
            assert (
                env["DATABASE_URL"]
                == "postgresql+asyncpg://vereinsdraht:secret@localhost:5432/vereinsdraht"
            )
            assert len(created_backup) == 1
            assert created_backup[0].is_file()
            assert created_backup[0].stat().st_size > 0
            return subprocess.CompletedProcess(cmd, 0, stdout="Running upgrade -> head", stderr="")

        raise AssertionError(f"Unexpected command invoked: {cmd}")

    monkeypatch.setattr(migrate_mod.subprocess, "run", _fake_run)

    backup_dir = tmp_path / "backups"
    backup_path = migrate_mod.migrate(
        database_url="postgresql+asyncpg://vereinsdraht:secret@localhost:5432/vereinsdraht",
        backup_dir=backup_dir,
        version="0.1.0",
        alembic_ini=ALEMBIC_INI_PATH,
        target="head",
    )

    assert call_order == ["pg_dump", "alembic"]
    assert backup_path is not None
    assert backup_path.is_file()
    assert backup_path.stat().st_size > 0
    assert alembic_commands[0][1:] == ["-c", str(ALEMBIC_INI_PATH), "upgrade", "head"]


def test_migrate_aborts_if_pg_dump_fails_and_redacts_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Alembic is never called when pg_dump fails and credentials are redacted."""
    migrate_mod = _load_migrate_module()
    alembic_called = False

    monkeypatch.setattr(migrate_mod.shutil, "which", lambda name: f"/usr/bin/{name}")

    def _fake_run(
        cmd: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> subprocess.CompletedProcess[str]:
        nonlocal alembic_called
        executable = Path(cmd[0]).name
        if executable == "pg_dump":
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr=(
                    "pg_dump: error: connection to "
                    "postgresql://user:super-secret@localhost/db failed"
                ),
            )
        if executable == "alembic":
            alembic_called = True
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(migrate_mod.subprocess, "run", _fake_run)

    with pytest.raises(RuntimeError) as exc_info:
        migrate_mod.migrate(
            database_url="postgresql+asyncpg://user:super-secret@localhost:5432/db",
            backup_dir=tmp_path / "backups",
            version="0.1.0",
            alembic_ini=ALEMBIC_INI_PATH,
        )

    assert not alembic_called
    assert "super-secret" not in str(exc_info.value)


def test_migrate_aborts_if_backup_file_is_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Alembic is never called when pg_dump produces a 0-byte backup file."""
    migrate_mod = _load_migrate_module()
    alembic_called = False

    monkeypatch.setattr(migrate_mod.shutil, "which", lambda name: f"/usr/bin/{name}")

    def _fake_run(
        cmd: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> subprocess.CompletedProcess[str]:
        nonlocal alembic_called
        executable = Path(cmd[0]).name
        if executable == "pg_dump":
            target_file = Path(cmd[cmd.index("--file") + 1])
            target_file.write_text("", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if executable == "alembic":
            alembic_called = True
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(migrate_mod.subprocess, "run", _fake_run)

    with pytest.raises(RuntimeError, match="missing or empty"):
        migrate_mod.migrate(
            database_url="postgresql+asyncpg://vereinsdraht:secret@localhost:5432/vereinsdraht",
            backup_dir=tmp_path / "backups",
            version="0.1.0",
            alembic_ini=ALEMBIC_INI_PATH,
        )

    assert not alembic_called


def test_migrate_dry_run_skips_subprocesses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify --dry-run validates inputs without running pg_dump or alembic."""
    migrate_mod = _load_migrate_module()

    def _unexpected_run(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("subprocess.run must not be called in dry-run mode")

    monkeypatch.setattr(migrate_mod.subprocess, "run", _unexpected_run)

    backup_dir = tmp_path / "backups"
    planned_path = migrate_mod.migrate(
        database_url="postgresql+asyncpg://vereinsdraht:secret@localhost:5432/vereinsdraht",
        backup_dir=backup_dir,
        version="0.1.0",
        alembic_ini=ALEMBIC_INI_PATH,
        dry_run=True,
    )

    assert planned_path is not None
    assert planned_path.parent == backup_dir
    assert planned_path.name.startswith("pre-migrate-")
    assert planned_path.name.endswith("-0.1.0.sql")
    assert not backup_dir.exists()


async def test_live_postgres_connection_and_alembic_head() -> None:
    """Verify SELECT 1 and `alembic upgrade head` against a live PostgreSQL server."""
    settings = get_settings()
    engine = create_engine_from_url(settings.database_url)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        try:
            async with session_factory() as session:
                is_alive = await check_db_connection(session)
        except (OSError, TimeoutError) as exc:
            pytest.skip(f"PostgreSQL is not reachable at configured DATABASE_URL: {exc}")

        assert is_alive is True

        migrate_mod = _load_migrate_module()
        migrate_mod.run_alembic_upgrade(ALEMBIC_INI_PATH, target="head")
    finally:
        await engine.dispose()
