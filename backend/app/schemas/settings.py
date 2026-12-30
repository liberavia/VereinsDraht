"""Pydantic v2 schemas for runtime club discovery and branding settings."""

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

HEX_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")


def _validate_hex_color(value: str) -> str:
    """Validate that a color string uses 6-digit hexadecimal #RRGGBB format."""
    stripped = value.strip()
    if not HEX_COLOR_PATTERN.fullmatch(stripped):
        raise ValueError("color must match ^#[0-9a-fA-F]{6}$")
    return stripped


def _strip_optional_text(value: str | None) -> str | None:
    """Trim optional strings and normalize empty strings to None."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class WellKnownResponse(BaseModel):
    """Public club branding, endpoints, and legal metadata for /.well-known/vereinsdraht.json."""

    model_config = ConfigDict(from_attributes=True)

    club_name: str
    logo_url: str | None = None
    primary_color: str
    secondary_color: str
    matrix_homeserver_url: str
    companion_api_url: str
    imprint_url: str | None = None
    privacy_url: str | None = None
    gdpr_controller_notice: str | None = None
    enabled_modules: list[str] = Field(default_factory=list)


class BrandingUpdateRequest(BaseModel):
    """Validated payload for updating singleton club branding and discovery settings."""

    club_name: str = Field(min_length=1, max_length=200)
    logo_url: str | None = Field(default=None, max_length=500)
    primary_color: str = Field(default="#1e40af", min_length=7, max_length=7)
    secondary_color: str = Field(default="#0f172a", min_length=7, max_length=7)
    matrix_homeserver_url: str | None = Field(default=None, max_length=500)
    companion_api_url: str | None = Field(default=None, max_length=500)
    imprint_url: str | None = Field(default=None, max_length=500)
    privacy_url: str | None = Field(default=None, max_length=500)
    gdpr_controller_notice: str | None = None
    enabled_modules: list[str] = Field(default_factory=list)

    @field_validator("club_name")
    @classmethod
    def validate_club_name(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank club names."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("club_name must not be blank")
        return stripped

    @field_validator("primary_color", "secondary_color")
    @classmethod
    def validate_color(cls, value: str) -> str:
        """Validate 6-digit hex color format."""
        return _validate_hex_color(value)

    @field_validator("logo_url", "imprint_url", "privacy_url", "gdpr_controller_notice")
    @classmethod
    def normalize_optional_fields(cls, value: str | None) -> str | None:
        """Normalize optional text and URL fields."""
        return _strip_optional_text(value)

    @field_validator("matrix_homeserver_url", "companion_api_url")
    @classmethod
    def validate_optional_url(cls, value: str | None) -> str | None:
        """Reject blank URLs when explicitly supplied."""
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("URL must not be blank when provided")
        return stripped

    @field_validator("enabled_modules")
    @classmethod
    def validate_enabled_modules(cls, value: list[str]) -> list[str]:
        """Strip module identifiers and reject blank entries."""
        normalized: list[str] = []
        for item in value:
            stripped = item.strip()
            if not stripped:
                raise ValueError("enabled_modules entries must not be blank")
            normalized.append(stripped)
        return normalized
