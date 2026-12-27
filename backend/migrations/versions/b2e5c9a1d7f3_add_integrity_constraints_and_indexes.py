"""add_integrity_constraints_and_indexes

Revision ID: b2e5c9a1d7f3
Revises: a1d4f2b8c9e0
Create Date: 2026-12-23 00:35:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b2e5c9a1d7f3"
down_revision: Union[str, None] = "a1d4f2b8c9e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _preflight_integrity(bind: sa.Connection) -> None:
    """Fail with actionable diagnostics before adding unique/check constraints."""
    checks = [
        (
            "uq_blocks_model_ijk",
            "SELECT model_id, i, j, k, COUNT(*) FROM blocks "
            "GROUP BY model_id, i, j, k HAVING COUNT(*) > 1",
        ),
        (
            "uq_pers_qual_pair",
            "SELECT personnel_id, qualification_id, COUNT(*) FROM personnel_qualifications "
            "GROUP BY personnel_id, qualification_id HAVING COUNT(*) > 1",
        ),
        (
            "uq_equip_site_unit_code",
            "SELECT site_id, unit_code, COUNT(*) FROM equipment_units "
            "GROUP BY site_id, unit_code HAVING COUNT(*) > 1",
        ),
        (
            "ck_leave_window_target_type",
            "SELECT window_id, target_type FROM leave_maintenance_windows "
            "WHERE target_type NOT IN ('personnel', 'equipment') OR target_type IS NULL",
        ),
        (
            "ck_shift_assign_hours_nonneg",
            "SELECT assignment_id, planned_productive_hours FROM shift_assignments "
            "WHERE planned_productive_hours < 0",
        ),
    ]
    errors = []
    for name, sql in checks:
        rows = bind.execute(sa.text(sql)).fetchall()
        if rows:
            errors.append(f"{name}: {len(rows)} offending row/group(s), sample={rows[:5]}")
    if errors:
        raise RuntimeError(
            "Migration b2e5c9a1d7f3 preflight failed; clean invalid/duplicate rows first: "
            + "; ".join(errors)
        )


def upgrade() -> None:
    """Add composite uniqueness constraints, lookup indexes, and integrity check constraints."""
    if not op.get_context().as_sql:
        _preflight_integrity(op.get_bind())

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
