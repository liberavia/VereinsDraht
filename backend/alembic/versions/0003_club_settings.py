"""Create club_settings singleton table for runtime branding and Matrix room IDs.

Revision ID: 0003_club_settings
Revises: 0002_members_divisions_auth
Create Date: 2026-12-29 04:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_club_settings"
down_revision: str | None = "0002_members_divisions_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the club_settings table."""
    op.create_table(
        "club_settings",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("club_name", sa.String(length=200), nullable=False),
        sa.Column("logo_url", sa.String(length=500), nullable=True),
        sa.Column("primary_color", sa.String(length=7), nullable=False),
        sa.Column("secondary_color", sa.String(length=7), nullable=False),
        sa.Column("matrix_homeserver_url", sa.String(length=500), nullable=False),
        sa.Column("companion_api_url", sa.String(length=500), nullable=False),
        sa.Column("imprint_url", sa.String(length=500), nullable=True),
        sa.Column("privacy_url", sa.String(length=500), nullable=True),
        sa.Column("gdpr_controller_notice", sa.Text(), nullable=True),
        sa.Column(
            "enabled_modules",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("matrix_root_space_id", sa.String(length=255), nullable=True),
        sa.Column("matrix_facility_room_id", sa.String(length=255), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_club_settings"),
    )


def downgrade() -> None:
    """Drop the club_settings table."""
    op.drop_table("club_settings")
