"""add_cad_string_parent_hole_fk

Revision ID: d4e8b9c3f2a5
Revises: c3f7a8b2e1d4
Create Date: 2026-12-24 18:10:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4e8b9c3f2a5"
down_revision: Union[str, None] = "c3f7a8b2e1d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add nullable parent_string_id self-FK on cad_strings to link interior hole rings."""
    with op.batch_alter_table("cad_strings") as batch_op:
        batch_op.add_column(sa.Column("parent_string_id", sa.String(), nullable=True))
        batch_op.create_foreign_key(
            "fk_cad_strings_parent_string_id",
            "cad_strings",
            ["parent_string_id"],
            ["string_id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    """Remove parent_string_id FK and column from cad_strings."""
    with op.batch_alter_table("cad_strings") as batch_op:
        batch_op.drop_constraint("fk_cad_strings_parent_string_id", type_="foreignkey")
        batch_op.drop_column("parent_string_id")
