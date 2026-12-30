"""Pydantic v2 schemas for division/member CRUD, personal invites, and deactivation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.division import DivisionRole
from app.models.member import MemberStatus
from app.schemas.member import _normalize_and_validate_email


def _strip_non_blank(value: str, field_name: str) -> str:
    """Trim surrounding whitespace and reject blank strings."""
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be blank")
    return stripped


def _validate_unique_divisions(
    divisions: list[MemberDivisionAssignment],
) -> list[MemberDivisionAssignment]:
    """Reject duplicate division_id assignments in a single request payload."""
    seen: set[uuid.UUID] = set()
    for item in divisions:
        if item.division_id in seen:
            raise ValueError("divisions must not contain duplicate division_id values")
        seen.add(item.division_id)
    return divisions


class DivisionUpdateRequest(BaseModel):
    """Partial update payload for a club division."""

    name: str | None = Field(default=None, max_length=200)
    matrix_space_id: str | None = Field(default=None, max_length=255)
    announcements_room_id: str | None = Field(default=None, max_length=255)
    team_chat_room_id: str | None = Field(default=None, max_length=255)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Trim surrounding whitespace and reject blank division names."""
        if value is None:
            return None
        return _strip_non_blank(value, "name")


class MemberDivisionAssignment(BaseModel):
    """Division assignment by division ID and division-scoped role."""

    division_id: uuid.UUID
    role: DivisionRole = DivisionRole.MEMBER


class MemberDirectCreateRequest(BaseModel):
    """Request payload for directly creating an internal club member."""

    display_name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    external_id: str | None = Field(default=None, max_length=128)
    status: MemberStatus = MemberStatus.ACTIVE
    divisions: list[MemberDivisionAssignment] = Field(default_factory=list)

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank display names."""
        return _strip_non_blank(value, "display_name")

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        """Normalize and validate member email address."""
        return _normalize_and_validate_email(value)

    @field_validator("divisions")
    @classmethod
    def validate_divisions(
        cls,
        value: list[MemberDivisionAssignment],
    ) -> list[MemberDivisionAssignment]:
        """Ensure each division appears at most once in the assignment list."""
        return _validate_unique_divisions(value)


class MemberUpdateRequest(BaseModel):
    """Partial update payload for an existing club member."""

    display_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    external_id: str | None = Field(default=None, max_length=128)
    status: MemberStatus | None = None
    divisions: list[MemberDivisionAssignment] | None = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str | None) -> str | None:
        """Trim surrounding whitespace and reject blank display names."""
        if value is None:
            return None
        return _strip_non_blank(value, "display_name")

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        """Normalize and validate member email address when provided."""
        if value is None:
            return None
        return _normalize_and_validate_email(value)

    @field_validator("divisions")
    @classmethod
    def validate_divisions(
        cls,
        value: list[MemberDivisionAssignment] | None,
    ) -> list[MemberDivisionAssignment] | None:
        """Ensure each division appears at most once when division assignments are updated."""
        if value is None:
            return None
        return _validate_unique_divisions(value)


class MemberDivisionDetail(BaseModel):
    """Division membership summary returned inside MemberDetailResponse."""

    model_config = ConfigDict(from_attributes=True)

    division_id: uuid.UUID
    slug: str
    name: str
    role: DivisionRole


class MemberDetailResponse(BaseModel):
    """Detailed member profile with division memberships and lifecycle metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    external_id: str | None = None
    display_name: str
    email: str
    matrix_user_id: str | None = None
    is_system_admin: bool
    status: MemberStatus
    divisions: list[MemberDivisionDetail] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class MemberInviteRequest(BaseModel):
    """Request payload for issuing a personal onboarding invite QR token."""

    send_email: bool = False


class MemberInviteResponse(BaseModel):
    """Response containing the personal invite token, join URL, and delivery status."""

    member_id: uuid.UUID
    invite_token: str
    join_url: str
    expires_at: datetime
    email_sent: bool


class MemberDeactivateRequest(BaseModel):
    """Request payload for suspending or offboarding a member."""

    status: Literal[MemberStatus.SUSPENDED, MemberStatus.LEFT] = MemberStatus.SUSPENDED
    reason: str | None = Field(default=None, max_length=500)


class MemberDeactivateResponse(BaseModel):
    """Response returned after deactivating a member and revoking active tokens."""

    member: MemberDetailResponse
    revoked_tokens_count: int


class MemberReactivateRequest(BaseModel):
    """Request payload for reactivating a suspended or offboarded member."""

    reason: str | None = Field(default=None, max_length=500)


class MemberReactivateResponse(BaseModel):
    """Response returned after reactivating a member and syncing Matrix rooms."""

    member: MemberDetailResponse
    matrix_synced: bool = False
    matrix_sync_warning: str | None = None
