"""Create push_subscriptions and push_events tables for zero-payload wake-up push.

Revision ID: 0006_push_subscriptions
Revises: 0005_facility_issues
Create Date: 2026-12-30 19:25:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006_push_subscriptions"
down_revision: str | None = "0005_facility_issues"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create push_subscriptions and push_events tables and indexes."""
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("pushkey", sa.String(length=255), nullable=False),
        sa.Column("app_id", sa.String(length=128), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("device_label", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name="fk_push_subscriptions_member_id_members",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_push_subscriptions"),
        sa.UniqueConstraint("pushkey", name="uq_push_subscriptions_pushkey"),
    )
    op.create_index("ix_push_subscriptions_member_id", "push_subscriptions", ["member_id"])
    op.create_index("ix_push_subscriptions_pushkey", "push_subscriptions", ["pushkey"])

    op.create_table(
        "push_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("division_id", sa.Uuid(), nullable=True),
        sa.Column("training_session_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("actions", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["division_id"],
            ["divisions.id"],
            name="fk_push_events_division_id_divisions",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["training_session_id"],
            ["training_sessions.id"],
            name="fk_push_events_training_session_id_training_sessions",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_push_events"),
        sa.UniqueConstraint("event_id", name="uq_push_events_event_id"),
    )
    op.create_index("ix_push_events_event_id", "push_events", ["event_id"])
    op.create_index("ix_push_events_division_id", "push_events", ["division_id"])
    op.create_index("ix_push_events_training_session_id", "push_events", ["training_session_id"])
    op.create_index("ix_push_events_created_at", "push_events", ["created_at"])


def downgrade() -> None:
    """Drop push_events and push_subscriptions tables and indexes."""
    op.drop_index("ix_push_events_created_at", table_name="push_events")
    op.drop_index("ix_push_events_training_session_id", table_name="push_events")
    op.drop_index("ix_push_events_division_id", table_name="push_events")
    op.drop_index("ix_push_events_event_id", table_name="push_events")
    op.drop_table("push_events")

    op.drop_index("ix_push_subscriptions_pushkey", table_name="push_subscriptions")
    op.drop_index("ix_push_subscriptions_member_id", table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
