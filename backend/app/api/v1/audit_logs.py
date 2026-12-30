"""Version 1 API endpoints for querying, verifying, and exporting tamper-evident audit logs."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models.audit_log import ActorType
from app.schemas.audit_log import (
    AuditExportFormat,
    AuditLogListResponse,
    AuditLogRead,
    AuditVerificationResponse,
)
from app.security.audit import (
    query_audit_logs,
    serialize_audit_logs_csv,
    verify_audit_chain,
)
from app.security.rbac import AuthenticatedMember, require_board_or_admin


async def require_audit_access(
    current: Annotated[AuthenticatedMember, Depends(require_board_or_admin)],
) -> AuthenticatedMember:
    """Require board or system administrator privileges for audit log endpoints."""
    return current


router = APIRouter(
    prefix="/audit-logs",
    tags=["audit-logs"],
    dependencies=[Depends(require_audit_access)],
)


@router.get("", response_model=AuditLogListResponse)
async def list_audit_logs(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    action: Annotated[str | None, Query()] = None,
    actor_type: Annotated[ActorType | None, Query()] = None,
    from_ts: Annotated[datetime | None, Query(alias="from")] = None,
    to_ts: Annotated[datetime | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditLogListResponse:
    """List audit log entries with optional filtering and pagination."""
    items, total = await query_audit_logs(
        session,
        action=action,
        actor_type=actor_type,
        from_ts=from_ts,
        to_ts=to_ts,
        limit=limit,
        offset=offset,
    )
    return AuditLogListResponse(
        items=[AuditLogRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/verify", response_model=AuditVerificationResponse)
async def verify_audit_logs(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuditVerificationResponse:
    """Verify cryptographic hash-chain integrity across all audit log entries."""
    result = await verify_audit_chain(session)
    return AuditVerificationResponse.model_validate(result)


@router.get("/export")
async def export_audit_logs(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    export_format: Annotated[AuditExportFormat, Query(alias="format")] = AuditExportFormat.JSON,
    action: Annotated[str | None, Query()] = None,
    actor_type: Annotated[ActorType | None, Query()] = None,
    from_ts: Annotated[datetime | None, Query(alias="from")] = None,
    to_ts: Annotated[datetime | None, Query(alias="to")] = None,
) -> Response:
    """Export filtered audit log entries as JSON or CSV."""
    items, _total = await query_audit_logs(
        session,
        action=action,
        actor_type=actor_type,
        from_ts=from_ts,
        to_ts=to_ts,
        limit=None,
        offset=0,
    )

    if export_format is AuditExportFormat.CSV:
        csv_body = serialize_audit_logs_csv(items)
        return Response(
            content=csv_body,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="audit-logs.csv"',
            },
        )

    json_items = [AuditLogRead.model_validate(item).model_dump(mode="json") for item in items]
    return JSONResponse(
        content=json_items,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="audit-logs.json"',
        },
    )
