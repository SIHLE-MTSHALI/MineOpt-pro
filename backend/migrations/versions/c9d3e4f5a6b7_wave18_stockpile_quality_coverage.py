"""wave18_stockpile_quality_coverage

Revision ID: c9d3e4f5a6b7
Revises: b8c2d3e4f5a6
Create Date: 2026-12-25 23:20:00.000000

Fifth Deep Audit Wave 18 (v2.30.0):
- H-04: Persist per-analyte assay coverage on stockpile_configs and inventory_balances.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c9d3e4f5a6b7"
down_revision: Union[str, None] = "b8c2d3e4f5a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("stockpile_configs") as batch_op:
        batch_op.add_column(sa.Column("current_quality_coverage", sa.JSON(), nullable=True))

    with op.batch_alter_table("inventory_balances") as batch_op:
        batch_op.add_column(sa.Column("additions_quality_coverage", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("closing_quality_coverage", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("inventory_balances") as batch_op:
        batch_op.drop_column("closing_quality_coverage")
        batch_op.drop_column("additions_quality_coverage")

    with op.batch_alter_table("stockpile_configs") as batch_op:
        batch_op.drop_column("current_quality_coverage")
