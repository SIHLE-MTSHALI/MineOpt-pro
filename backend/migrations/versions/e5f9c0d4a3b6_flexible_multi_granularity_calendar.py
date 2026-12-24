"""flexible_multi_granularity_calendar

Revision ID: e5f9c0d4a3b6
Revises: d4e8b9c3f2a5
Create Date: 2026-12-24 18:20:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e5f9c0d4a3b6"
down_revision: Union[str, None] = "d4e8b9c3f2a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add flexible multi-granularity calendar and period grouping columns."""
    with op.batch_alter_table("calendars") as batch_op:
        batch_op.add_column(
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(
            sa.Column("fiscal_year_start_month", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(
            sa.Column("week_start_day", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("timezone", sa.String(), nullable=False, server_default="UTC")
        )
        batch_op.add_column(sa.Column("calendar_config", sa.JSON(), nullable=True))

    with op.batch_alter_table("periods") as batch_op:
        batch_op.add_column(sa.Column("group_quarter", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("group_year", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("period_granularity", sa.String(), nullable=True))


def downgrade() -> None:
    """Remove flexible multi-granularity calendar and period grouping columns."""
    with op.batch_alter_table("periods") as batch_op:
        batch_op.drop_column("period_granularity")
        batch_op.drop_column("group_year")
        batch_op.drop_column("group_quarter")

    with op.batch_alter_table("calendars") as batch_op:
        batch_op.drop_column("calendar_config")
        batch_op.drop_column("timezone")
        batch_op.drop_column("week_start_day")
        batch_op.drop_column("fiscal_year_start_month")
        batch_op.drop_column("is_default")
