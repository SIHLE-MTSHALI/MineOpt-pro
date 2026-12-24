"""add_roster_epoch_date

Revision ID: f6a0d1e5b4c7
Revises: e5f9c0d4a3b6
Create Date: 2026-12-24 18:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f6a0d1e5b4c7"
down_revision: Union[str, None] = "e5f9c0d4a3b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add nullable roster_epoch_date to roster_templates (SHIFT-05)."""
    with op.batch_alter_table("roster_templates") as batch_op:
        batch_op.add_column(sa.Column("roster_epoch_date", sa.Date(), nullable=True))


def downgrade() -> None:
    """Drop roster_epoch_date from roster_templates."""
    with op.batch_alter_table("roster_templates") as batch_op:
        batch_op.drop_column("roster_epoch_date")
