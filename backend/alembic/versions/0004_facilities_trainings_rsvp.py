"""Create facilities, training_series, training_sessions, and training_rsvps tables.

Revision ID: 0004_facilities_trainings_rsvp
Revises: 0003_club_settings
Create Date: 2026-12-29 05:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_facilities_trainings_rsvp"
down_revision: str | None = "0003_club_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create facilities, training_series, training_sessions, and training_rsvps tables."""
    op.create_table(
        "facilities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("address", sa.String(length=300), nullable=False),
        sa.Column("hall_section", sa.String(length=100), nullable=True),
        sa.Column("geo_lat", sa.Float(), nullable=True),
        sa.Column("geo_lng", sa.Float(), nullable=True),
        sa.Column("maps_url", sa.String(length=500), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_facilities"),
    )

    op.create_table(
        "training_series",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("division_id", sa.Uuid(), nullable=False),
        sa.Column("facility_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("lead_time_hours", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["division_id"],
            ["divisions.id"],
            name="fk_training_series_division_id_divisions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name="fk_training_series_facility_id_facilities",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_training_series"),
    )
    op.create_index(
        "ix_training_series_division_id",
        "training_series",
        ["division_id"],
        unique=False,
    )
    op.create_index(
        "ix_training_series_facility_id",
        "training_series",
        ["facility_id"],
        unique=False,
    )

    op.create_table(
        "training_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("series_id", sa.Uuid(), nullable=True),
        sa.Column("division_id", sa.Uuid(), nullable=False),
        sa.Column("facility_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["division_id"],
            ["divisions.id"],
            name="fk_training_sessions_division_id_divisions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name="fk_training_sessions_facility_id_facilities",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["series_id"],
            ["training_series.id"],
            name="fk_training_sessions_series_id_training_series",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_training_sessions"),
        sa.UniqueConstraint(
            "series_id",
            "starts_at",
            name="uq_training_sessions_series_id_starts_at",
        ),
    )
    op.create_index(
        "ix_training_sessions_division_id",
        "training_sessions",
        ["division_id"],
        unique=False,
    )
    op.create_index(
        "ix_training_sessions_facility_id",
        "training_sessions",
        ["facility_id"],
        unique=False,
    )
    op.create_index(
        "ix_training_sessions_series_id",
        "training_sessions",
        ["series_id"],
        unique=False,
    )
    op.create_index(
        "ix_training_sessions_starts_at",
        "training_sessions",
        ["starts_at"],
        unique=False,
    )

    op.create_table(
        "training_rsvps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name="fk_training_rsvps_member_id_members",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["training_sessions.id"],
            name="fk_training_rsvps_session_id_training_sessions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_training_rsvps"),
        sa.UniqueConstraint(
            "session_id",
            "member_id",
            name="uq_training_rsvps_session_id_member_id",
        ),
    )
    op.create_index(
        "ix_training_rsvps_member_id",
        "training_rsvps",
        ["member_id"],
        unique=False,
    )
    op.create_index(
        "ix_training_rsvps_session_id",
        "training_rsvps",
        ["session_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop training_rsvps, training_sessions, training_series, and facilities tables."""
    op.drop_index("ix_training_rsvps_session_id", table_name="training_rsvps")
    op.drop_index("ix_training_rsvps_member_id", table_name="training_rsvps")
    op.drop_table("training_rsvps")

    op.drop_index("ix_training_sessions_starts_at", table_name="training_sessions")
    op.drop_index("ix_training_sessions_series_id", table_name="training_sessions")
    op.drop_index("ix_training_sessions_facility_id", table_name="training_sessions")
    op.drop_index("ix_training_sessions_division_id", table_name="training_sessions")
    op.drop_table("training_sessions")

    op.drop_index("ix_training_series_facility_id", table_name="training_series")
    op.drop_index("ix_training_series_division_id", table_name="training_series")
    op.drop_table("training_series")

    op.drop_table("facilities")
