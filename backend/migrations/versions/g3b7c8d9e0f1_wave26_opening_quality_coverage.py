"""wave26_opening_quality_coverage

Revision ID: g3b7c8d9e0f1
Revises: f2a6b7c8d9e0
Create Date: 2026-12-28 00:30:00.000000

Sixth Deep Audit Wave 26 (v2.37.0):
- SIX-03: Persist opening_quality_coverage on inventory_balances so repeated
  material-flow optimization runs restore exact opening assay coverage instead
  of synthesizing 1.0.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "g3b7c8d9e0f1"
down_revision: Union[str, None] = "f2a6b7c8d9e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_col(bind: sa.Connection, table_name: str, col_name: str) -> bool:
    if op.get_context().as_sql:
        return False
    insp = sa.inspect(bind)
    return any(c.get("name") == col_name for c in insp.get_columns(table_name))


def upgrade() -> None:
    bind = op.get_bind()
    if op.get_context().as_sql:
        op.add_column(
            "inventory_balances",
            sa.Column("opening_quality_coverage", sa.JSON(), nullable=True),
        )
        return
    if not _has_col(bind, "inventory_balances", "opening_quality_coverage"):
        with op.batch_alter_table("inventory_balances") as batch_op:
            batch_op.add_column(sa.Column("opening_quality_coverage", sa.JSON(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if op.get_context().as_sql:
        op.drop_column("inventory_balances", "opening_quality_coverage")
        return
    if _has_col(bind, "inventory_balances", "opening_quality_coverage"):
        with op.batch_alter_table("inventory_balances") as batch_op:
            batch_op.drop_column("opening_quality_coverage")
