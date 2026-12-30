"""Add card_template JSONB column to club_settings for Vereinsausweis layout (#57).

Revision ID: 0007_card_template
Revises: 0006_push_subscriptions
Create Date: 2026-12-30 21:25:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007_card_template"
down_revision: str | None = "0006_push_subscriptions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add nullable card_template JSON/JSONB column to club_settings."""
    op.add_column(
        "club_settings",
        sa.Column(
            "card_template",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    """Drop card_template column from club_settings."""
    op.drop_column("club_settings", "card_template")
