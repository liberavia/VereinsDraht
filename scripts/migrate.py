#!/usr/bin/env python3
"""Pre-migration pg_dump backup and Alembic upgrade runner for VereinsDraht.

Uses only the Python standard library so it can run on hosts or in containers
before activating application dependencies.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ALEMBIC_INI = REPO_ROOT / "backend" / "alembic.ini"
DEFAULT_BACKUP_DIR = Path("backups")
DEFAULT_VERSION = "0.1.0"
DEFAULT_DATABASE_URL = (
    "postgresql+asyncpg://vereinsdraht:"
    "change-me-dev-postgres-password@localhost:5432/vereinsdraht"
)

_CREDENTIALS_RE = re.compile(r"(://)[^@\s]+@")
_SAFE_VERSION_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _redact_credentials(text: str) -> str:
    """Mask embedded credentials in URLs before logging or raising errors."""
    return _CREDENTIALS_RE.sub(r"\1***@", text)


def _read_dotenv(dotenv_path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE pairs from an optional .env file."""
    values: dict[str, str] = {}
    if not dotenv_path.is_file():
        return values

    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key:
            values[key] = value
    return values


def _resolve_setting(name: str, default: str, dotenv_values: dict[str, str]) -> str:
    """Resolve a configuration value from environment, .env, or fallback default."""
    return os.environ.get(name) or dotenv_values.get(name) or default


def normalize_pg_dump_dsn(database_url: str) -> str:
    """Convert an async/SQLAlchemy PostgreSQL URL into a pg_dump-compatible DSN.

    Converts ``postgresql+asyncpg://``, ``postgresql+<driver>://``, or
    ``postgres://`` URLs to ``postgresql://``. Raises ``ValueError`` for
    non-PostgreSQL or malformed URLs.
    """
    cleaned = database_url.strip()
    if not cleaned:
        raise ValueError("Database URL must not be empty.")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if not (scheme == "postgresql" or scheme == "postgres" or scheme.startswith("postgresql+")):
        raise ValueError(
            f"Unsupported database scheme '{parsed.scheme or 'none'}': "
            "PostgreSQL is required for pg_dump."
        )

    if not parsed.netloc or not parsed.path.lstrip("/"):
        raise ValueError("PostgreSQL DSN must include a host and database name.")

    return urlunsplit(("postgresql", parsed.netloc, parsed.path, parsed.query, parsed.fragment))


def build_backup_path(
    backup_dir: Path,
    version: str,
    timestamp: datetime | None = None,
) -> Path:
    """Build a deterministic UTC pre-migration backup file path."""
    if timestamp is None:
        utc_ts = datetime.now(UTC)
    elif timestamp.tzinfo is None:
        utc_ts = timestamp.replace(tzinfo=UTC)
    else:
        utc_ts = timestamp.astimezone(UTC)

    formatted_ts = utc_ts.strftime("%Y%m%dT%H%M%SZ")
    safe_version = _SAFE_VERSION_RE.sub("_", version.strip()).strip("._-") or "unknown"
    return backup_dir / f"pre-migrate-{formatted_ts}-{safe_version}.sql"


def create_pre_migration_backup(
    database_url: str,
    backup_dir: Path,
    version: str,
    dry_run: bool = False,
) -> Path:
    """Create a non-empty SQL backup via pg_dump before schema migrations."""
    dsn = normalize_pg_dump_dsn(database_url)
    backup_path = build_backup_path(backup_dir, version)

    if dry_run:
        print(
            f"[dry-run] Would create PostgreSQL backup at {backup_path} "
            f"(pg_dump --no-owner --no-privileges --file {backup_path} <redacted-dsn>)"
        )
        return backup_path

    pg_dump_bin = shutil.which("pg_dump")
    if pg_dump_bin is None:
        raise RuntimeError("pg_dump executable not found in PATH.")

    backup_dir.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            pg_dump_bin,
            "--no-owner",
            "--no-privileges",
            "--file",
            str(backup_path),
            dsn,
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        detail = _redact_credentials((result.stderr or "").strip())
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"pg_dump failed with exit code {result.returncode}{suffix}")

    if not backup_path.is_file() or backup_path.stat().st_size == 0:
        raise RuntimeError(f"Pre-migration backup file is missing or empty: {backup_path}")

    print(f"Created pre-migration backup: {backup_path}")
    return backup_path


def _resolve_alembic_binary(alembic_ini: Path) -> str | None:
    """Locate the alembic CLI in the backend virtualenv or system PATH."""
    venv_alembic = alembic_ini.resolve().parent / ".venv" / "bin" / "alembic"
    if venv_alembic.is_file():
        return str(venv_alembic)
    return shutil.which("alembic")


def run_alembic_upgrade(
    alembic_ini: Path,
    target: str = "head",
    dry_run: bool = False,
    database_url: str | None = None,
) -> None:
    """Run ``alembic -c <ini> upgrade <target>``."""
    alembic_bin = _resolve_alembic_binary(alembic_ini)

    if dry_run:
        binary_label = alembic_bin or "alembic"
        print(f"[dry-run] Would run: {binary_label} -c {alembic_ini} upgrade {target}")
        return

    if alembic_bin is None:
        raise RuntimeError("alembic executable not found in backend/.venv/bin or PATH.")

    env = os.environ.copy()
    if database_url:
        env["DATABASE_URL"] = database_url

    result = subprocess.run(
        [alembic_bin, "-c", str(alembic_ini), "upgrade", target],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    if result.returncode != 0:
        detail = _redact_credentials((result.stderr or result.stdout or "").strip())
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"alembic upgrade failed with exit code {result.returncode}{suffix}")

    if result.stdout.strip():
        print(result.stdout.strip())


def migrate(
    *,
    database_url: str,
    backup_dir: Path,
    version: str,
    alembic_ini: Path = DEFAULT_ALEMBIC_INI,
    target: str = "head",
    dry_run: bool = False,
    skip_backup: bool = False,
) -> Path | None:
    """Create a pre-migration backup (unless skipped) and run Alembic upgrade."""
    backup_path: Path | None = None
    if not skip_backup:
        backup_path = create_pre_migration_backup(
            database_url=database_url,
            backup_dir=backup_dir,
            version=version,
            dry_run=dry_run,
        )

    run_alembic_upgrade(
        alembic_ini=alembic_ini,
        target=target,
        dry_run=dry_run,
        database_url=database_url,
    )
    return backup_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the migration runner."""
    dotenv_values = _read_dotenv(REPO_ROOT / ".env")
    default_backup_dir = Path(
        _resolve_setting("BACKUP_DIR", str(DEFAULT_BACKUP_DIR), dotenv_values)
    )
    default_version = _resolve_setting("APP_VERSION", DEFAULT_VERSION, dotenv_values)
    default_database_url = _resolve_setting(
        "DATABASE_URL", DEFAULT_DATABASE_URL, dotenv_values
    )

    parser = argparse.ArgumentParser(
        description="Run a pre-migration pg_dump backup followed by Alembic upgrade."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration and print planned actions without executing them.",
    )
    parser.add_argument(
        "--skip-backup",
        action="store_true",
        help="Skip the mandatory pre-migration pg_dump backup (not recommended in production).",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=default_backup_dir,
        help=f"Directory where SQL backups are stored (default: {default_backup_dir}).",
    )
    parser.add_argument(
        "--version",
        default=default_version,
        help=(
            "Release/app version label embedded in the backup filename "
            f"(default: {default_version})."
        ),
    )
    parser.add_argument(
        "--target",
        default="head",
        help="Alembic migration revision target (default: head).",
    )
    parser.add_argument(
        "--database-url",
        default=default_database_url,
        help="PostgreSQL connection URL (defaults to DATABASE_URL env var or .env).",
    )
    parser.add_argument(
        "--alembic-ini",
        type=Path,
        default=DEFAULT_ALEMBIC_INI,
        help=f"Path to alembic.ini (default: {DEFAULT_ALEMBIC_INI}).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    args = parse_args(argv)
    try:
        migrate(
            database_url=args.database_url,
            backup_dir=args.backup_dir,
            version=args.version,
            alembic_ini=args.alembic_ini,
            target=args.target,
            dry_run=args.dry_run,
            skip_backup=args.skip_backup,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
