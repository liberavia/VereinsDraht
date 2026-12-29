"""Create divisions, members, member_divisions, and auth_tokens tables.

Revision ID: 0002_members_divisions_auth
Revises: 0001_audit_logs
Create Date: 2026-12-29 03:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_members_divisions_auth"
down_revision: str | None = "0001_audit_logs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create divisions, members, member_divisions, and auth_tokens tables."""
    op.create_table(
        "divisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("matrix_space_id", sa.String(length=255), nullable=True),
        sa.Column("announcements_room_id", sa.String(length=255), nullable=True),
        sa.Column("team_chat_room_id", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_divisions"),
    )
    op.create_index("ix_divisions_slug", "divisions", ["slug"], unique=True)

    op.create_table(
        "members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("matrix_user_id", sa.String(length=255), nullable=True),
        sa.Column("is_system_admin", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_members"),
        sa.UniqueConstraint("external_id", name="uq_members_external_id"),
        sa.UniqueConstraint("matrix_user_id", name="uq_members_matrix_user_id"),
    )
    op.create_index("ix_members_email", "members", ["email"], unique=True)
    op.create_index("ix_members_status", "members", ["status"], unique=False)

    op.create_table(
        "member_divisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("division_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["division_id"],
            ["divisions.id"],
            name="fk_member_divisions_division_id_divisions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name="fk_member_divisions_member_id_members",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_member_divisions"),
        sa.UniqueConstraint(
            "member_id",
            "division_id",
            name="uq_member_divisions_member_id_division_id",
        ),
    )
    op.create_index(
        "ix_member_divisions_division_id",
        "member_divisions",
        ["division_id"],
        unique=False,
    )
    op.create_index(
        "ix_member_divisions_member_id",
        "member_divisions",
        ["member_id"],
        unique=False,
    )

    op.create_table(
        "auth_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_type", sa.String(length=32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "metadata",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name="fk_auth_tokens_member_id_members",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_auth_tokens"),
    )
    op.create_index("ix_auth_tokens_expires_at", "auth_tokens", ["expires_at"], unique=False)
    op.create_index("ix_auth_tokens_member_id", "auth_tokens", ["member_id"], unique=False)
    op.create_index("ix_auth_tokens_token_hash", "auth_tokens", ["token_hash"], unique=True)
    op.create_index("ix_auth_tokens_token_type", "auth_tokens", ["token_type"], unique=False)


def downgrade() -> None:
    """Drop auth_tokens, member_divisions, members, and divisions tables."""
    op.drop_index("ix_auth_tokens_token_type", table_name="auth_tokens")
    op.drop_index("ix_auth_tokens_token_hash", table_name="auth_tokens")
    op.drop_index("ix_auth_tokens_member_id", table_name="auth_tokens")
    op.drop_index("ix_auth_tokens_expires_at", table_name="auth_tokens")
    op.drop_table("auth_tokens")

    op.drop_index("ix_member_divisions_member_id", table_name="member_divisions")
    op.drop_index("ix_member_divisions_division_id", table_name="member_divisions")
    op.drop_table("member_divisions")

    op.drop_index("ix_members_status", table_name="members")
    op.drop_index("ix_members_email", table_name="members")
    op.drop_table("members")

    op.drop_index("ix_divisions_slug", table_name="divisions")
    op.drop_table("divisions")
