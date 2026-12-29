"""Division domain model and role enum."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import DateTime, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DivisionRole(StrEnum):
    """Role of a member within a club division."""

    BOARD = "board"
    DIVISION_HEAD = "division_head"
    COACH = "coach"
    MEMBER = "member"


class Division(Base):
    """Club division (Abteilung) mapped to a Matrix space and standard rooms."""

    __tablename__ = "divisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    matrix_space_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    announcements_room_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    team_chat_room_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
