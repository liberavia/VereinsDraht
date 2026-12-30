"""Pydantic v2 schemas for sports facility defect reports (Mängelmelder)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.facility_issue import FacilityIssueCategory, FacilityIssueStatus


class FacilityIssueCreateRequest(BaseModel):
    """Request payload for reporting a new sports facility defect."""

    facility_id: uuid.UUID
    category: FacilityIssueCategory = FacilityIssueCategory.OTHER
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=4000)
    photo_mime_type: str | None = Field(default=None, max_length=64)
    photo_base64: str | None = Field(default=None, max_length=3_000_000)

    @field_validator("title", "description")
    @classmethod
    def strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < 3:
            raise ValueError("must contain at least 3 non-whitespace characters")
        return stripped

    @model_validator(mode="after")
    def validate_photo_pair(self) -> FacilityIssueCreateRequest:
        has_mime = bool(self.photo_mime_type and self.photo_mime_type.strip())
        has_data = bool(self.photo_base64 and self.photo_base64.strip())
        if has_mime != has_data:
            raise ValueError("photo_mime_type and photo_base64 must both be provided together")
        return self


class FacilityIssueUpdateRequest(BaseModel):
    """Request payload for updating defect status or municipality tracking metadata."""

    status: FacilityIssueStatus | None = None
    category: FacilityIssueCategory | None = None
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, min_length=3, max_length=4000)
    municipality_reference: str | None = Field(default=None, max_length=120)
    resolution_note: str | None = Field(default=None, max_length=2000)

    @field_validator("title", "description")
    @classmethod
    def strip_optional_required(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if len(stripped) < 3:
            raise ValueError("must contain at least 3 non-whitespace characters")
        return stripped

    @field_validator("municipality_reference", "resolution_note")
    @classmethod
    def normalize_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class FacilityIssueRead(BaseModel):
    """Response payload for a single sports facility defect report."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    facility_id: uuid.UUID
    facility_name: str
    facility_hall_section: str | None = None
    reported_by_member_id: uuid.UUID | None = None
    reported_by_name: str | None = None
    category: FacilityIssueCategory
    title: str
    description: str
    status: FacilityIssueStatus
    municipality_reference: str | None = None
    resolution_note: str | None = None
    has_photo: bool = False
    photo_mime_type: str | None = None
    photo_base64: str | None = None
    matrix_event_id: str | None = None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None
