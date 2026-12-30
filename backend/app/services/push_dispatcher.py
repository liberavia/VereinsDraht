"""Privacy-preserving zero-payload wake-up push dispatcher service.

Guarantees that outgoing HTTP requests to external push gateways (Sygnal / FCM / APNs /
UnifiedPush / Mock-Push-Gateway) contain ONLY opaque identifiers (`pushkey`, `event_id`,
`type`, `app_id`, `counts`) and NEVER personal data, message contents, titles, or venues.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.member import Member, MemberDivision, MemberStatus
from app.models.push import PushEvent, PushEventType, PushSubscription

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushDispatchResult:
    """Summary returned after storing a PushEvent and dispatching wake-up signals."""

    event: PushEvent
    recipients_count: int
    delivered_count: int
    rejected_pushkeys: list[str]
    gateway_skipped: bool


def build_zero_payload_envelope(
    *,
    event_id: str,
    event_type: PushEventType,
    subscriptions: list[PushSubscription],
) -> dict[str, Any]:
    """Build a strictly zero-payload Sygnal-compatible wake-up notification envelope."""
    return {
        "notification": {
            "event_id": event_id,
            "type": event_type.value,
            "counts": {"unread": 1},
            "devices": [
                {
                    "app_id": sub.app_id,
                    "pushkey": sub.pushkey,
                }
                for sub in subscriptions
            ],
        }
    }


async def delete_member_push_subscriptions(
    session: AsyncSession,
    member_id: uuid.UUID,
) -> int:
    """Delete all registered push subscriptions for a member (e.g. during offboarding)."""
    result = await session.execute(
        delete(PushSubscription).where(PushSubscription.member_id == member_id)
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def dispatch_wakeup_push(
    session: AsyncSession,
    *,
    event_type: PushEventType,
    title: str,
    body: str,
    division_id: uuid.UUID | None = None,
    training_session_id: uuid.UUID | None = None,
    actions: list[str] | None = None,
    gateway_url: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> PushDispatchResult:
    """Store full event payload on the club server and dispatch zero-payload wake-up pushes."""
    event = PushEvent(
        event_id=f"evt_{secrets.token_hex(12)}",
        event_type=event_type,
        division_id=division_id,
        training_session_id=training_session_id,
        title=title.strip(),
        body=body.strip(),
        actions=list(actions or []),
    )
    session.add(event)
    await session.flush()

    stmt = (
        select(PushSubscription)
        .join(Member, Member.id == PushSubscription.member_id)
        .where(Member.status == MemberStatus.ACTIVE)
    )
    if division_id is not None:
        stmt = stmt.join(
            MemberDivision,
            MemberDivision.member_id == Member.id,
        ).where(MemberDivision.division_id == division_id)

    subscriptions = list((await session.execute(stmt)).scalars().unique().all())
    if not subscriptions:
        return PushDispatchResult(
            event=event,
            recipients_count=0,
            delivered_count=0,
            rejected_pushkeys=[],
            gateway_skipped=True,
        )

    effective_gateway = gateway_url if gateway_url is not None else get_settings().push_gateway_url
    if not effective_gateway or not effective_gateway.strip():
        return PushDispatchResult(
            event=event,
            recipients_count=len(subscriptions),
            delivered_count=0,
            rejected_pushkeys=[],
            gateway_skipped=True,
        )

    envelope = build_zero_payload_envelope(
        event_id=event.event_id,
        event_type=event_type,
        subscriptions=subscriptions,
    )

    rejected_pushkeys: list[str] = []
    delivered_count = 0
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=5.0)
    try:
        response = await client.post(effective_gateway.strip(), json=envelope)
        response.raise_for_status()
        resp_json = response.json() if response.content else {}
        if isinstance(resp_json, dict) and isinstance(resp_json.get("rejected"), list):
            rejected_pushkeys = [str(pk) for pk in resp_json["rejected"]]
        rejected_set = set(rejected_pushkeys)
        delivered_count = sum(1 for sub in subscriptions if sub.pushkey not in rejected_set)
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(
            "Wake-up push gateway dispatch failed for event %s: %s",
            event.event_id,
            exc,
        )
        return PushDispatchResult(
            event=event,
            recipients_count=len(subscriptions),
            delivered_count=0,
            rejected_pushkeys=[],
            gateway_skipped=False,
        )
    finally:
        if owns_client:
            await client.aclose()

    if rejected_pushkeys:
        await session.execute(
            delete(PushSubscription).where(PushSubscription.pushkey.in_(rejected_pushkeys))
        )

    return PushDispatchResult(
        event=event,
        recipients_count=len(subscriptions),
        delivered_count=delivered_count,
        rejected_pushkeys=rejected_pushkeys,
        gateway_skipped=False,
    )
