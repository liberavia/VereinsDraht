"""Pydantic v2 schemas for audit log API responses and export options."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.audit_log import ActorType


class AuditExportFormat(StrEnum):
    """Supported export formats for audit log downloads."""

    JSON = "json"
    CSV = "csv"


class AuditLogRead(BaseModel):
    """Serialized representation of a single audit log entry."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    actor_id: str
    actor_type: ActorType
    action: str
    target_resource: str
    metadata_diff: dict[str, Any]
    prev_hash: str
    entry_hash: str


class AuditLogListResponse(BaseModel):
    """Paginated list of audit log entries."""

    items: list[AuditLogRead]
    total: int
    limit: int
    offset: int


class AuditVerificationResponse(BaseModel):
    """Response model for audit hash-chain integrity verification."""

    model_config = ConfigDict(from_attributes=True)

    valid: bool
    checked_entries: int
    broken_entry_id: int | None = None
    reason: str | None = None
