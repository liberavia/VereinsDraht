"""Create facility_issues table for sports facility defect reports (Mängelmelder).

Revision ID: 0005_facility_issues
Revises: 0004_facilities_trainings_rsvp
Create Date: 2026-12-30 18:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005_facility_issues"
down_revision: str | None = "0004_facilities_trainings_rsvp"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create facility_issues table and indexes."""
    op.create_table(
        "facility_issues",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("facility_id", sa.Uuid(), nullable=False),
        sa.Column("reported_by_member_id", sa.Uuid(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("municipality_reference", sa.String(length=120), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("photo_mime_type", sa.String(length=64), nullable=True),
        sa.Column("photo_base64", sa.Text(), nullable=True),
        sa.Column("matrix_event_id", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["facilities.id"],
            name="fk_facility_issues_facility_id_facilities",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reported_by_member_id"],
            ["members.id"],
            name="fk_facility_issues_reported_by_member_id_members",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_facility_issues"),
    )
    op.create_index("ix_facility_issues_facility_id", "facility_issues", ["facility_id"])
    op.create_index(
        "ix_facility_issues_reported_by_member_id",
        "facility_issues",
        ["reported_by_member_id"],
    )
    op.create_index("ix_facility_issues_category", "facility_issues", ["category"])
    op.create_index("ix_facility_issues_status", "facility_issues", ["status"])
    op.create_index("ix_facility_issues_created_at", "facility_issues", ["created_at"])


def downgrade() -> None:
    """Drop facility_issues table and indexes."""
    op.drop_index("ix_facility_issues_created_at", table_name="facility_issues")
    op.drop_index("ix_facility_issues_status", table_name="facility_issues")
    op.drop_index("ix_facility_issues_category", table_name="facility_issues")
    op.drop_index("ix_facility_issues_reported_by_member_id", table_name="facility_issues")
    op.drop_index("ix_facility_issues_facility_id", table_name="facility_issues")
    op.drop_table("facility_issues")
