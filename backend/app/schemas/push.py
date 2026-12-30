"""Pydantic schemas for wake-up push subscriptions, dispatch, and event resolution."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.push import PushEventType, PushPlatform


class PushSubscriptionCreate(BaseModel):
    """Request payload for registering an anonymous device pushkey."""

    pushkey: str = Field(min_length=4, max_length=255, pattern=r"^[A-Za-z0-9_.:!$@-]+$")
    app_id: str = Field(
        default="org.vereinsdraht.app",
        min_length=3,
        max_length=128,
        pattern=r"^[A-Za-z0-9_.-]+$",
    )
    platform: PushPlatform = PushPlatform.FCM
    device_label: str | None = Field(default=None, max_length=120)


class PushSubscriptionRead(BaseModel):
    """Serialized push subscription returned to the owning member."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    member_id: uuid.UUID
    pushkey: str
    app_id: str
    platform: PushPlatform
    device_label: str | None
    created_at: datetime
    updated_at: datetime


class PushEventRead(BaseModel):
    """Full notification details resolved over TLS directly from the club server."""

    model_config = ConfigDict(from_attributes=True)

    event_id: str
    event_type: PushEventType
    division_id: uuid.UUID | None
    training_session_id: uuid.UUID | None
    title: str
    body: str
    actions: list[str]
    created_at: datetime


class TrainingWakeupDispatchRequest(BaseModel):
    """Optional parameters when dispatching a wake-up push for a training session."""

    event_type: PushEventType = PushEventType.TRAINING_REMINDER
    note: str | None = Field(default=None, max_length=300)


class PushWakeupDispatchResponse(BaseModel):
    """Result summary for an outgoing zero-payload wake-up push dispatch."""

    event_id: str
    event_type: PushEventType
    recipients_count: int
    delivered_count: int
    rejected_pushkeys: list[str]
    gateway_skipped: bool
