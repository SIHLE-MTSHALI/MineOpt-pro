"""add_integrity_constraints_and_indexes

Revision ID: b2e5c9a1d7f3
Revises: a1d4f2b8c9e0
Create Date: 2026-12-23 00:35:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = "b2e5c9a1d7f3"
down_revision: Union[str, None] = "a1d4f2b8c9e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add composite uniqueness constraints, lookup indexes, and integrity check constraints."""
    with op.batch_alter_table("blocks", schema=None) as batch_op:
        batch_op.create_unique_constraint("uq_blocks_model_ijk", ["model_id", "i", "j", "k"])
        batch_op.create_index("ix_blocks_model_id", ["model_id"], unique=False)

    with op.batch_alter_table("personnel_qualifications", schema=None) as batch_op:
        batch_op.create_unique_constraint("uq_pers_qual_pair", ["personnel_id", "qualification_id"])

    with op.batch_alter_table("equipment_units", schema=None) as batch_op:
        batch_op.create_unique_constraint("uq_equip_site_unit_code", ["site_id", "unit_code"])

    with op.batch_alter_table("leave_maintenance_windows", schema=None) as batch_op:
        batch_op.create_check_constraint(
            "ck_leave_window_target_type",
            "target_type IN ('personnel', 'equipment')",
        )

    with op.batch_alter_table("shift_assignments", schema=None) as batch_op:
        batch_op.create_index(
            "ix_shift_assign_site_period_unit",
            ["site_id", "period_id", "equipment_unit_id"],
            unique=False,
        )
        batch_op.create_check_constraint(
            "ck_shift_assign_hours_nonneg",
            "planned_productive_hours >= 0",
        )


def downgrade() -> None:
    """Drop integrity constraints and lookup indexes added in b2e5c9a1d7f3."""
    with op.batch_alter_table("shift_assignments", schema=None) as batch_op:
        batch_op.drop_constraint("ck_shift_assign_hours_nonneg", type_="check")
        batch_op.drop_index("ix_shift_assign_site_period_unit")

    with op.batch_alter_table("leave_maintenance_windows", schema=None) as batch_op:
        batch_op.drop_constraint("ck_leave_window_target_type", type_="check")

    with op.batch_alter_table("equipment_units", schema=None) as batch_op:
        batch_op.drop_constraint("uq_equip_site_unit_code", type_="unique")

    with op.batch_alter_table("personnel_qualifications", schema=None) as batch_op:
        batch_op.drop_constraint("uq_pers_qual_pair", type_="unique")

    with op.batch_alter_table("blocks", schema=None) as batch_op:
        batch_op.drop_index("ix_blocks_model_id")
        batch_op.drop_constraint("uq_blocks_model_ijk", type_="unique")
