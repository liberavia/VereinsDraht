"""Singleton club settings and runtime branding ORM model."""

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ClubSettings(Base):
    """Singleton table (id=1) holding club branding, legal URLs, and Matrix room metadata."""

    __tablename__ = "club_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1, autoincrement=False)
    club_name: Mapped[str] = mapped_column(String(200), nullable=False)
    logo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    primary_color: Mapped[str] = mapped_column(String(7), nullable=False, default="#1e40af")
    secondary_color: Mapped[str] = mapped_column(String(7), nullable=False, default="#0f172a")
    matrix_homeserver_url: Mapped[str] = mapped_column(String(500), nullable=False)
    companion_api_url: Mapped[str] = mapped_column(String(500), nullable=False)
    imprint_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    privacy_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    gdpr_controller_notice: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled_modules: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=list,
    )
    matrix_root_space_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    matrix_facility_room_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    card_template: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=True,
        default=None,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
