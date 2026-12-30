"""SQLAlchemy ORM models for privacy-preserving wake-up push notifications."""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PushPlatform(enum.StrEnum):
    """Supported push transport channels for anonymous wake-up delivery."""

    FCM = "fcm"
    APNS = "apns"
    UNIFIEDPUSH = "unifiedpush"
    WEB = "web"


class PushEventType(enum.StrEnum):
    """Abstract event types allowed in zero-payload wake-up notifications."""

    TRAINING_REMINDER = "training_reminder"
    TRAINING_UPDATED = "training_updated"
    TRAINING_CANCELLED = "training_cancelled"
    FACILITY_ISSUE = "facility_issue"


class PushSubscription(Base):
    """Anonymous device pushkey owned by a member (deleted immediately on offboarding)."""

    __tablename__ = "push_subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    pushkey: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    app_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="org.vereinsdraht.app",
    )
    platform: Mapped[PushPlatform] = mapped_column(
        Enum(
            PushPlatform,
            name="push_platform",
            native_enum=False,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        default=PushPlatform.FCM,
    )
    device_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )


class PushEvent(Base):
    """Server-side notification payload resolved by clients over TLS using opaque event_id."""

    __tablename__ = "push_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    event_type: Mapped[PushEventType] = mapped_column(
        Enum(
            PushEventType,
            name="push_event_type",
            native_enum=False,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
    )
    division_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("divisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    training_session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("training_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    actions: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
        index=True,
    )
