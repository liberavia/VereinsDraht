"""Pydantic v2 schemas for facilities, training series, sessions, and RSVPs."""

from __future__ import annotations

import uuid
from datetime import datetime, time

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.training import RsvpStatus


def _strip_required_text(value: str, field_name: str) -> str:
    """Strip surrounding whitespace and reject blank required text."""
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be blank")
    return stripped


def _strip_optional_text(value: str | None) -> str | None:
    """Strip optional text fields and normalize empty strings to None."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _compare_times_valid(start: time, end: time) -> bool:
    """Return True if end time is strictly after start time."""
    return end.replace(tzinfo=None) > start.replace(tzinfo=None)


class FacilityCreate(BaseModel):
    """Request schema for creating a training facility."""

    name: str = Field(min_length=1, max_length=200)
    address: str = Field(min_length=1, max_length=300)
    hall_section: str | None = Field(default=None, max_length=100)
    geo_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    geo_lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    maps_url: str | None = Field(default=None, max_length=500)
    notes: str | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank facility names."""
        return _strip_required_text(value, "name")

    @field_validator("address")
    @classmethod
    def validate_address(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank facility addresses."""
        return _strip_required_text(value, "address")

    @field_validator("hall_section", "maps_url", "notes")
    @classmethod
    def normalize_optional_fields(cls, value: str | None) -> str | None:
        """Trim optional string fields."""
        return _strip_optional_text(value)


class FacilityUpdate(BaseModel):
    """Request schema for partially updating a training facility."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    address: str | None = Field(default=None, min_length=1, max_length=300)
    hall_section: str | None = Field(default=None, max_length=100)
    geo_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    geo_lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    maps_url: str | None = Field(default=None, max_length=500)
    notes: str | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Trim facility name when provided."""
        if value is None:
            return None
        return _strip_required_text(value, "name")

    @field_validator("address")
    @classmethod
    def validate_address(cls, value: str | None) -> str | None:
        """Trim facility address when provided."""
        if value is None:
            return None
        return _strip_required_text(value, "address")

    @field_validator("hall_section", "maps_url", "notes")
    @classmethod
    def normalize_optional_fields(cls, value: str | None) -> str | None:
        """Trim optional string fields."""
        return _strip_optional_text(value)


class FacilityRead(BaseModel):
    """Response schema for a training facility."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    address: str
    hall_section: str | None = None
    geo_lat: float | None = None
    geo_lng: float | None = None
    maps_url: str | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class TrainingSeriesCreate(BaseModel):
    """Request schema for creating a recurring weekly training series."""

    division_id: uuid.UUID
    facility_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=200)
    weekday: int = Field(ge=0, le=6)
    start_time: time
    end_time: time
    lead_time_hours: int = Field(default=24, ge=0)
    active: bool = True

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank titles."""
        return _strip_required_text(value, "title")

    @model_validator(mode="after")
    def validate_time_window(self) -> TrainingSeriesCreate:
        """Ensure end_time is strictly after start_time."""
        if not _compare_times_valid(self.start_time, self.end_time):
            raise ValueError("end_time must be after start_time")
        return self


class TrainingSeriesUpdate(BaseModel):
    """Request schema for updating a recurring training series."""

    facility_id: uuid.UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    weekday: int | None = Field(default=None, ge=0, le=6)
    start_time: time | None = None
    end_time: time | None = None
    lead_time_hours: int | None = Field(default=None, ge=0)
    active: bool | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        """Trim series title when provided."""
        if value is None:
            return None
        return _strip_required_text(value, "title")

    @model_validator(mode="after")
    def validate_time_window(self) -> TrainingSeriesUpdate:
        """Validate time ordering when both start_time and end_time are provided."""
        if (
            self.start_time is not None
            and self.end_time is not None
            and not _compare_times_valid(self.start_time, self.end_time)
        ):
            raise ValueError("end_time must be after start_time")
        return self


class TrainingSeriesRead(BaseModel):
    """Response schema for a recurring training series."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    division_id: uuid.UUID
    facility_id: uuid.UUID | None = None
    title: str
    weekday: int
    start_time: time
    end_time: time
    lead_time_hours: int
    active: bool
    created_at: datetime
    updated_at: datetime


class TrainingSessionGenerateRequest(BaseModel):
    """Optional request body for triggering upcoming training session generation."""

    horizon_days: int = Field(default=14, ge=1, le=365)
    division_id: uuid.UUID | None = None


class TrainingSessionRead(BaseModel):
    """Response schema for a materialized training session with live RSVP counts."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    series_id: uuid.UUID | None = None
    division_id: uuid.UUID
    facility_id: uuid.UUID | None = None
    title: str
    starts_at: datetime
    ends_at: datetime
    cancelled: bool
    yes_count: int = 0
    no_count: int = 0
    maybe_count: int = 0
    created_at: datetime
    updated_at: datetime


class TrainingSessionGenerateResponse(BaseModel):
    """Response schema for the training session generation endpoint."""

    created_count: int
    sessions: list[TrainingSessionRead]


class RsvpSubmitRequest(BaseModel):
    """Request schema for submitting or updating a member's training RSVP."""

    status: RsvpStatus
    note: str | None = Field(default=None, max_length=300)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str | None) -> str | None:
        """Trim optional RSVP note."""
        return _strip_optional_text(value)


class RsvpEntryRead(BaseModel):
    """Response schema for a single member RSVP entry."""

    member_id: uuid.UUID
    display_name: str
    status: RsvpStatus
    note: str | None = None
    updated_at: datetime


class SessionRsvpSummaryResponse(BaseModel):
    """Response schema aggregating counts and individual RSVPs for a session."""

    session_id: uuid.UUID
    title: str
    starts_at: datetime
    ends_at: datetime
    yes_count: int
    no_count: int
    maybe_count: int
    total_responses: int
    entries: list[RsvpEntryRead]
