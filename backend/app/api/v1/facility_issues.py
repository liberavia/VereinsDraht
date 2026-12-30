"""Version 1 API endpoints for sports facility defect reports (Mängelmelder)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import get_db_session
from app.models.division import DivisionRole
from app.models.facility_issue import (
    FacilityIssue,
    FacilityIssueCategory,
    FacilityIssueStatus,
)
from app.models.training import Facility
from app.schemas.facility_issue import (
    FacilityIssueCreateRequest,
    FacilityIssueRead,
    FacilityIssueUpdateRequest,
)
from app.security.audit import append_audit_log
from app.security.rbac import (
    DIVISION_MANAGEMENT_ROLES,
    AuthenticatedMember,
    get_current_member,
)
from app.services.facility_issues import (
    FacilityIssueNotifyHook,
    ImageValidationError,
    export_issues_csv,
    get_facility_issue_notify_hook,
    issue_to_read,
    notify_matrix_best_effort,
    sanitize_photo_attachment,
)
from app.services.onboarding import actor_type_for_authenticated

router = APIRouter(prefix="/facility-issues", tags=["facility-issues"])


async def require_issue_reporter(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
) -> AuthenticatedMember:
    """Allow coaches, division heads, board, and system admins to report and view issues."""
    if (
        current.member.is_system_admin
        or current.is_board_anywhere()
        or bool(current.division_ids_with_roles(DIVISION_MANAGEMENT_ROLES))
    ):
        return current
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Coach, division head, board, or system administrator privileges required",
    )


async def require_issue_manager(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
) -> AuthenticatedMember:
    """Allow division heads, board, and system admins to update status and export reports."""
    if (
        current.member.is_system_admin
        or current.is_board_anywhere()
        or current.is_division_head_anywhere()
        or bool(current.division_ids_with_roles({DivisionRole.DIVISION_HEAD}))
    ):
        return current
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Division head, board, or system administrator privileges required",
    )


async def _load_issue(session: AsyncSession, issue_id: uuid.UUID) -> FacilityIssue | None:
    stmt = (
        select(FacilityIssue)
        .options(selectinload(FacilityIssue.facility), selectinload(FacilityIssue.reported_by))
        .where(FacilityIssue.id == issue_id)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


@router.get("", response_model=list[FacilityIssueRead])
async def list_facility_issues(
    _current: Annotated[AuthenticatedMember, Depends(require_issue_reporter)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    facility_id: Annotated[uuid.UUID | None, Query()] = None,
    issue_status: Annotated[FacilityIssueStatus | None, Query(alias="status")] = None,
    category: Annotated[FacilityIssueCategory | None, Query()] = None,
) -> list[FacilityIssueRead]:
    """List sports facility defect reports ordered newest first."""
    stmt = (
        select(FacilityIssue)
        .options(selectinload(FacilityIssue.facility), selectinload(FacilityIssue.reported_by))
        .order_by(FacilityIssue.created_at.desc(), FacilityIssue.id.desc())
    )
    if facility_id is not None:
        stmt = stmt.where(FacilityIssue.facility_id == facility_id)
    if issue_status is not None:
        stmt = stmt.where(FacilityIssue.status == issue_status)
    if category is not None:
        stmt = stmt.where(FacilityIssue.category == category)

    issues = list((await session.execute(stmt)).scalars().all())
    return [issue_to_read(item) for item in issues]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=FacilityIssueRead)
async def create_facility_issue(
    payload: FacilityIssueCreateRequest,
    current: Annotated[AuthenticatedMember, Depends(require_issue_reporter)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    notify_hook: Annotated[FacilityIssueNotifyHook, Depends(get_facility_issue_notify_hook)],
) -> FacilityIssueRead:
    """Create a new facility defect report, strip EXIF from photos, and notify Matrix."""
    facility = await session.get(Facility, payload.facility_id)
    if facility is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Facility not found",
        )

    photo_mime: str | None = None
    photo_b64: str | None = None
    if payload.photo_mime_type and payload.photo_base64:
        try:
            photo_mime, photo_b64 = sanitize_photo_attachment(
                payload.photo_mime_type,
                payload.photo_base64,
            )
        except ImageValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    now = datetime.now(UTC)
    issue = FacilityIssue(
        facility_id=facility.id,
        reported_by_member_id=current.member.id,
        category=payload.category,
        title=payload.title,
        description=payload.description,
        status=FacilityIssueStatus.OPEN,
        photo_mime_type=photo_mime,
        photo_base64=photo_b64,
        created_at=now,
        updated_at=now,
    )
    issue.facility = facility
    issue.reported_by = current.member
    session.add(issue)
    await session.flush()

    event_id = await notify_matrix_best_effort(notify_hook, issue)
    if event_id:
        issue.matrix_event_id = event_id

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="facility_issue.created",
        target_resource=f"facility_issue:{issue.id}",
        metadata_diff={
            "facility_id": str(facility.id),
            "category": issue.category.value,
            "title": issue.title,
            "has_photo": bool(photo_b64),
            "matrix_event_id": issue.matrix_event_id,
        },
    )
    await session.commit()
    reloaded = await _load_issue(session, issue.id)
    return issue_to_read(reloaded or issue)


@router.get("/export")
async def export_facility_issues(
    current: Annotated[AuthenticatedMember, Depends(require_issue_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    export_format: Annotated[Literal["csv", "json"], Query(alias="format")] = "csv",
    facility_id: Annotated[uuid.UUID | None, Query()] = None,
    issue_status: Annotated[FacilityIssueStatus | None, Query(alias="status")] = None,
) -> Response:
    """Export facility defect reports for municipality / Sportamt reporting (CSV or JSON)."""
    stmt = (
        select(FacilityIssue)
        .options(selectinload(FacilityIssue.facility), selectinload(FacilityIssue.reported_by))
        .order_by(FacilityIssue.created_at.desc(), FacilityIssue.id.desc())
    )
    if facility_id is not None:
        stmt = stmt.where(FacilityIssue.facility_id == facility_id)
    if issue_status is not None:
        stmt = stmt.where(FacilityIssue.status == issue_status)

    issues = list((await session.execute(stmt)).scalars().all())

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="facility_issue.exported",
        target_resource="facility_issues",
        metadata_diff={
            "format": export_format,
            "count": len(issues),
            "facility_id": str(facility_id) if facility_id is not None else None,
            "status": issue_status.value if issue_status is not None else None,
        },
    )
    await session.commit()

    if export_format == "json":
        payload = [
            issue_to_read(item, include_photo=False).model_dump(mode="json")
            for item in issues
        ]
        return JSONResponse(
            content={"exported_at": datetime.now(UTC).isoformat(), "items": payload},
            headers={
                "Content-Disposition": 'attachment; filename="sportamt-maengelbericht.json"',
                "Cache-Control": "no-store",
            },
        )

    csv_body = export_issues_csv(issues)
    return Response(
        content=csv_body.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="sportamt-maengelbericht.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.patch("/{issue_id}", response_model=FacilityIssueRead)
async def update_facility_issue(
    issue_id: uuid.UUID,
    payload: FacilityIssueUpdateRequest,
    current: Annotated[AuthenticatedMember, Depends(require_issue_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FacilityIssueRead:
    """Update status, municipality reference, or resolution note on a facility issue."""
    issue = await _load_issue(session, issue_id)
    if issue is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Facility issue not found",
        )

    diff: dict[str, dict[str, Any]] = {}
    if payload.status is not None and payload.status != issue.status:
        diff["status"] = {"before": issue.status.value, "after": payload.status.value}
        issue.status = payload.status
        if payload.status == FacilityIssueStatus.RESOLVED:
            issue.resolved_at = datetime.now(UTC)
        else:
            issue.resolved_at = None

    if payload.category is not None and payload.category != issue.category:
        diff["category"] = {"before": issue.category.value, "after": payload.category.value}
        issue.category = payload.category

    if payload.title is not None and payload.title != issue.title:
        diff["title"] = {"before": issue.title, "after": payload.title}
        issue.title = payload.title

    if payload.description is not None and payload.description != issue.description:
        diff["description"] = {"before": issue.description, "after": payload.description}
        issue.description = payload.description

    if (
        "municipality_reference" in payload.model_fields_set
        and payload.municipality_reference != issue.municipality_reference
    ):
        diff["municipality_reference"] = {
            "before": issue.municipality_reference,
            "after": payload.municipality_reference,
        }
        issue.municipality_reference = payload.municipality_reference

    if (
        "resolution_note" in payload.model_fields_set
        and payload.resolution_note != issue.resolution_note
    ):
        diff["resolution_note"] = {
            "before": issue.resolution_note,
            "after": payload.resolution_note,
        }
        issue.resolution_note = payload.resolution_note

    if diff:
        issue.updated_at = datetime.now(UTC)

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="facility_issue.updated",
        target_resource=f"facility_issue:{issue.id}",
        metadata_diff=diff,
    )
    await session.commit()
    reloaded = await _load_issue(session, issue.id)
    return issue_to_read(reloaded or issue)
