"""add_auth_rate_limit_events

Revision ID: c3f7a8b2e1d4
Revises: b2e5c9a1d7f3
Create Date: 2026-12-23 22:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3f7a8b2e1d4"
down_revision: Union[str, None] = "b2e5c9a1d7f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create shared auth_rate_limit_events table for atomic multi-worker throttling."""
    op.create_table(
        "auth_rate_limit_events",
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("rate_key", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index(
        "ix_auth_rate_limit_events_rate_key",
        "auth_rate_limit_events",
        ["rate_key"],
        unique=False,
    )
    op.create_index(
        "ix_auth_rate_limit_events_created_at",
        "auth_rate_limit_events",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_rate_limit_key_created",
        "auth_rate_limit_events",
        ["rate_key", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop auth_rate_limit_events table and its indexes."""
    op.drop_index("ix_rate_limit_key_created", table_name="auth_rate_limit_events")
    op.drop_index("ix_auth_rate_limit_events_created_at", table_name="auth_rate_limit_events")
    op.drop_index("ix_auth_rate_limit_events_rate_key", table_name="auth_rate_limit_events")
    op.drop_table("auth_rate_limit_events")
