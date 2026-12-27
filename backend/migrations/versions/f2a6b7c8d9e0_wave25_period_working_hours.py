"""wave25_period_working_hours

Revision ID: f2a6b7c8d9e0
Revises: e1f5a6b7c8d9
Create Date: 2026-12-27 23:59:00.000000

Sixth Deep Audit Wave 25 (v2.36.0):
- SIX-16: Add nullable working_hours column on periods so coarse periods
  (Week/Fortnight/Month/Quarter/SemiAnnual/Year) record exact working hours
  separately from nominal elapsed duration_hours.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f2a6b7c8d9e0"
down_revision: Union[str, None] = "e1f5a6b7c8d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_col(bind: sa.Connection, table_name: str, col_name: str) -> bool:
    if op.get_context().as_sql:
        return False
    insp = sa.inspect(bind)
    return any(c.get("name") == col_name for c in insp.get_columns(table_name))


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_col(bind, "periods", "working_hours"):
        with op.batch_alter_table("periods") as batch_op:
            batch_op.add_column(sa.Column("working_hours", sa.Float(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if op.get_context().as_sql:
        op.drop_column("periods", "working_hours")
        return
    if _has_col(bind, "periods", "working_hours"):
        with op.batch_alter_table("periods") as batch_op:
            batch_op.drop_column("working_hours")
