"""Facility issue / defect report domain model (Mängelmelder)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, String, Text, Uuid
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.member import Member
from app.models.training import Facility


class FacilityIssueStatus(StrEnum):
    """Lifecycle status of a reported sports facility defect."""

    OPEN = "OPEN"
    REPORTED_TO_MUNICIPALITY = "REPORTED_TO_MUNICIPALITY"
    RESOLVED = "RESOLVED"


class FacilityIssueCategory(StrEnum):
    """Structured defect categories for sports facilities."""

    EQUIPMENT = "EQUIPMENT"
    CLEANLINESS = "CLEANLINESS"
    SAFETY = "SAFETY"
    LIGHTING_HEATING = "LIGHTING_HEATING"
    ACCESS = "ACCESS"
    OTHER = "OTHER"


class FacilityIssue(Base):
    """Persistent sports facility defect report with Sportamt workflow tracking."""

    __tablename__ = "facility_issues"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    facility_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("facilities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reported_by_member_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("members.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    category: Mapped[FacilityIssueCategory] = mapped_column(
        SAEnum(
            FacilityIssueCategory,
            name="facility_issue_category",
            native_enum=False,
            length=32,
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
        default=FacilityIssueCategory.OTHER,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[FacilityIssueStatus] = mapped_column(
        SAEnum(
            FacilityIssueStatus,
            name="facility_issue_status",
            native_enum=False,
            length=32,
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
        default=FacilityIssueStatus.OPEN,
        index=True,
    )
    municipality_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    photo_mime_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    photo_base64: Mapped[str | None] = mapped_column(Text, nullable=True)
    matrix_event_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    facility: Mapped[Facility] = relationship()
    reported_by: Mapped[Member | None] = relationship()
