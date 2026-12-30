"""Application settings loaded from environment variables and optional .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the VereinsDraht companion backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_version: str = "0.1.0"
    app_secret_key: str = "change-me-dev-secret-key-min-32-chars"
    club_domain: str = "verein.localhost"
    club_name: str = "TSV Musterstadt"
    admin_ui_url: str | None = None
    database_url: str = (
        "postgresql+asyncpg://vereinsdraht:"
        "change-me-dev-postgres-password@localhost:5432/vereinsdraht"
    )
    backup_dir: Path = Path("backups")
    continuwuity_server_name: str = "verein.localhost"
    continuwuity_url: str = "http://localhost:8008"
    appservice_id: str = "vereinsdraht"
    appservice_as_token: str = "change-me-dev-as-token"
    appservice_hs_token: str = "change-me-dev-hs-token"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_from: str = "noreply@verein.localhost"
    push_gateway_url: str | None = None
    push_app_id: str = "org.vereinsdraht.app"
    club_ed25519_seed_hex: str | None = None

    @property
    def effective_admin_ui_url(self) -> str:
        """Return configured ADMIN_UI_URL (trimmed) or fall back to https://{club_domain}/admin."""
        if self.admin_ui_url and self.admin_ui_url.strip():
            return self.admin_ui_url.strip().rstrip("/")
        return f"https://{self.club_domain}/admin"


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings instance."""
    return Settings()
