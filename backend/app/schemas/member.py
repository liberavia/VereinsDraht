"""Pydantic v2 schemas for divisions and members."""

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.division import DivisionRole
from app.models.member import MemberStatus

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_slug(value: str) -> str:
    """Ensure division slugs match the lowercase alphanumeric/hyphen format."""
    if not SLUG_PATTERN.fullmatch(value):
        raise ValueError("slug must match ^[a-z0-9]+(?:-[a-z0-9]+)*$")
    return value


def _normalize_and_validate_email(value: str) -> str:
    """Normalize email to trimmed lowercase and verify basic email structure."""
    normalized = value.strip().lower()
    if not EMAIL_PATTERN.fullmatch(normalized):
        raise ValueError("email must be a valid email address")
    return normalized


class DivisionMembershipSchema(BaseModel):
    """Division assignment with a division-scoped role."""

    model_config = ConfigDict(from_attributes=True)

    slug: str = Field(min_length=1, max_length=100)
    role: DivisionRole = DivisionRole.MEMBER

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        """Validate lowercase alphanumeric/hyphen division slug."""
        return _validate_slug(value)


class DivisionCreate(BaseModel):
    """Schema for creating a club division."""

    slug: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    matrix_space_id: str | None = Field(default=None, max_length=255)
    announcements_room_id: str | None = Field(default=None, max_length=255)
    team_chat_room_id: str | None = Field(default=None, max_length=255)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        """Validate lowercase alphanumeric/hyphen division slug."""
        return _validate_slug(value)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank names."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped


class DivisionRead(BaseModel):
    """Schema for reading a club division."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    matrix_space_id: str | None = None
    announcements_room_id: str | None = None
    team_chat_room_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class MemberCreate(BaseModel):
    """Schema for creating or importing an internal club member."""

    external_id: str | None = Field(default=None, max_length=128)
    display_name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    matrix_user_id: str | None = Field(default=None, max_length=255)
    is_system_admin: bool = False
    status: MemberStatus = MemberStatus.PENDING_APPROVAL
    divisions: list[DivisionMembershipSchema] = Field(default_factory=list)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        """Normalize and validate member email address."""
        return _normalize_and_validate_email(value)

    @field_validator("display_name")
    @classmethod
    def strip_display_name(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank display names."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("display_name must not be blank")
        return stripped


class MemberRead(BaseModel):
    """Schema for reading an internal club member and division memberships."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    external_id: str | None = None
    display_name: str
    email: str
    matrix_user_id: str | None = None
    is_system_admin: bool = False
    status: MemberStatus
    divisions: list[DivisionMembershipSchema] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        """Normalize email address to lowercase."""
        return _normalize_and_validate_email(value)
