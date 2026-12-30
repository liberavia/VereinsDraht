"""Version 1 API endpoints for anonymous push subscriptions and wake-up event resolution."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models.push import PushEvent, PushEventType, PushSubscription
from app.models.training import Facility, TrainingSession
from app.schemas.push import (
    PushEventRead,
    PushSubscriptionCreate,
    PushSubscriptionRead,
    PushWakeupDispatchResponse,
    TrainingWakeupDispatchRequest,
)
from app.security.audit import append_audit_log
from app.security.rbac import (
    DIVISION_MANAGEMENT_ROLES,
    AuthenticatedMember,
    get_current_member,
)
from app.services.onboarding import actor_type_for_authenticated
from app.services.push_dispatcher import dispatch_wakeup_push

router = APIRouter(prefix="/push", tags=["push"])


def _is_admin_or_board(current: AuthenticatedMember) -> bool:
    return current.member.is_system_admin or current.is_board_anywhere()


@router.get("/subscriptions", response_model=list[PushSubscriptionRead])
async def list_my_push_subscriptions(
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[PushSubscriptionRead]:
    """List the authenticated member's registered anonymous push subscriptions."""
    stmt = (
        select(PushSubscription)
        .where(PushSubscription.member_id == current.member.id)
        .order_by(PushSubscription.created_at.desc())
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return [PushSubscriptionRead.model_validate(row) for row in rows]


@router.post(
    "/subscriptions",
    status_code=status.HTTP_201_CREATED,
    response_model=PushSubscriptionRead,
)
async def register_push_subscription(
    payload: PushSubscriptionCreate,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PushSubscriptionRead:
    """Register or idempotently update an anonymous device pushkey for the current member."""
    existing = (
        await session.execute(
            select(PushSubscription).where(PushSubscription.pushkey == payload.pushkey)
        )
    ).scalar_one_or_none()

    now = datetime.now(UTC)
    if existing is not None:
        if existing.member_id != current.member.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Pushkey is already registered to another member",
            )
        existing.app_id = payload.app_id
        existing.platform = payload.platform
        existing.device_label = payload.device_label
        existing.updated_at = now
        await session.commit()
        return PushSubscriptionRead.model_validate(existing)

    subscription = PushSubscription(
        member_id=current.member.id,
        pushkey=payload.pushkey,
        app_id=payload.app_id,
        platform=payload.platform,
        device_label=payload.device_label,
        created_at=now,
        updated_at=now,
    )
    session.add(subscription)
    await session.commit()
    return PushSubscriptionRead.model_validate(subscription)


@router.delete(
    "/subscriptions/{pushkey}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_push_subscription(
    pushkey: str,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Delete one of the authenticated member's push subscriptions."""
    existing = (
        await session.execute(
            select(PushSubscription).where(
                PushSubscription.pushkey == pushkey,
                PushSubscription.member_id == current.member.id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Push subscription not found",
        )

    await session.delete(existing)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/dispatch/training/{session_id}",
    status_code=status.HTTP_200_OK,
    response_model=PushWakeupDispatchResponse,
)
async def dispatch_training_wakeup(
    session_id: uuid.UUID,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    payload: TrainingWakeupDispatchRequest | None = None,
) -> PushWakeupDispatchResponse:
    """Dispatch a zero-payload wake-up push for a training session to division subscribers."""
    training = await session.get(TrainingSession, session_id)
    if training is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Training session not found",
        )

    if not _is_admin_or_board(current) and not current.has_division_role(
        training.division_id, DIVISION_MANAGEMENT_ROLES
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Coach, division head, board, or admin privileges required",
        )

    req = payload or TrainingWakeupDispatchRequest()
    facility_name: str | None = None
    if training.facility_id is not None:
        facility = await session.get(Facility, training.facility_id)
        if facility is not None:
            facility_name = facility.name

    start_label = training.starts_at.astimezone(UTC).strftime("%d.%m.%Y %H:%M UTC")
    if req.event_type == PushEventType.TRAINING_CANCELLED:
        title = f"Training abgesagt: {training.title}"
        body = req.note or f"Der Termin am {start_label} wurde abgesagt."
        actions: list[str] = []
    elif req.event_type == PushEventType.TRAINING_UPDATED:
        title = f"Training aktualisiert: {training.title}"
        location_suffix = f" ({facility_name})" if facility_name else ""
        body = req.note or f"Änderung für {start_label}{location_suffix}. Bitte Rückmeldung prüfen."
        actions = ["rsvp_yes", "rsvp_no"]
    else:
        title = f"Trainingserinnerung: {training.title}"
        location_suffix = f" in {facility_name}" if facility_name else ""
        body = req.note or f"Start: {start_label}{location_suffix}. Bist du dabei?"
        actions = ["rsvp_yes", "rsvp_no"]

    result = await dispatch_wakeup_push(
        session,
        event_type=req.event_type,
        title=title,
        body=body,
        division_id=training.division_id,
        training_session_id=training.id,
        actions=actions,
    )

    await append_audit_log(
        session,
        actor_id=str(current.member.id),
        actor_type=actor_type_for_authenticated(current),
        action="push.wakeup_dispatched",
        target_resource=f"training_session:{training.id}",
        metadata_diff={
            "event_id": result.event.event_id,
            "event_type": result.event.event_type.value,
            "recipients_count": result.recipients_count,
            "delivered_count": result.delivered_count,
            "gateway_skipped": result.gateway_skipped,
        },
    )
    await session.commit()

    return PushWakeupDispatchResponse(
        event_id=result.event.event_id,
        event_type=result.event.event_type,
        recipients_count=result.recipients_count,
        delivered_count=result.delivered_count,
        rejected_pushkeys=result.rejected_pushkeys,
        gateway_skipped=result.gateway_skipped,
    )


@router.get("/events/{event_id}", response_model=PushEventRead)
async def resolve_push_event(
    event_id: str,
    current: Annotated[AuthenticatedMember, Depends(get_current_member)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PushEventRead:
    """Resolve an opaque wake-up event_id directly from the club server over TLS."""
    event = (
        await session.execute(select(PushEvent).where(PushEvent.event_id == event_id))
    ).scalar_one_or_none()
    if event is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Push event not found",
        )

    if (
        event.division_id is not None
        and not _is_admin_or_board(current)
        and event.division_id not in current.division_roles
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to read push events for this division",
        )

    return PushEventRead.model_validate(event)
