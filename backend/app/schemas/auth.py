"""Pydantic v2 schemas for passwordless authentication endpoints."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.division import DivisionRole
from app.models.member import MemberStatus

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class MagicLinkRequest(BaseModel):
    """Request payload for initiating a passwordless Magic-Link login."""

    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        """Trim, lowercase, and verify basic email format."""
        normalized = value.strip().lower()
        if not EMAIL_PATTERN.fullmatch(normalized):
            raise ValueError("email must be a valid email address")
        return normalized


class MagicLinkAcceptedResponse(BaseModel):
    """Enumeration-safe response returned for all syntactically valid Magic-Link requests."""

    detail: str = (
        "If an active account exists for this email address, a magic login link has been sent."
    )


class MagicLinkVerifyRequest(BaseModel):
    """Request payload for exchanging a single-use magic-link token for a session."""

    token: str = Field(min_length=16, max_length=512)


class TokenResponse(BaseModel):
    """Bearer session token response."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int


class RefreshTokenRequest(BaseModel):
    """Request payload for rotating a long-lived mobile refresh token."""

    refresh_token: str = Field(min_length=16, max_length=512)


class RefreshTokenResponse(BaseModel):
    """Response returned after atomic refresh-token rotation."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    expires_at: datetime
    refresh_token: str
    refresh_expires_in: int
    refresh_expires_at: datetime
    device_id: str


class DeviceSessionItem(BaseModel):
    """Active mobile device session summary for the authenticated member."""

    device_id: str
    device_name: str | None = None
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    current: bool = False


class QrLoginStartResponse(BaseModel):
    """Response payload when starting a QR-code login challenge."""

    challenge_id: str
    qr_token: str
    qr_payload: str
    expires_at: datetime


class QrLoginApproveRequest(BaseModel):
    """Request payload for approving a scanned QR login token."""

    qr_token: str = Field(min_length=16, max_length=512)


class QrLoginApproveResponse(BaseModel):
    """Confirmation payload after approving a QR login challenge."""

    status: Literal["approved"] = "approved"


class QrLoginStatusResponse(BaseModel):
    """Polling status payload for a QR login challenge."""

    status: Literal["pending", "approved", "expired"]
    access_token: str | None = None
    token_type: str | None = None
    expires_at: datetime | None = None


class AuthMeDivision(BaseModel):
    """Division membership entry returned by ``GET /auth/me``."""

    model_config = ConfigDict(from_attributes=True)

    division_id: uuid.UUID
    slug: str
    name: str
    role: DivisionRole


class AuthMeResponse(BaseModel):
    """Authenticated member profile and division role bindings."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    display_name: str
    email: str
    matrix_user_id: str | None = None
    is_system_admin: bool
    status: MemberStatus
    divisions: list[AuthMeDivision] = Field(default_factory=list)
