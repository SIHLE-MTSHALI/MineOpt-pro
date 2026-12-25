"""wave17_horizon_unique_and_shift_constraints

Revision ID: b8c2d3e4f5a6
Revises: a7b1c2d3e4f5
Create Date: 2026-12-25 23:10:00.000000

Fifth Deep Audit Wave 17 (v2.29.0):
- SOL-F04: UniqueConstraint(horizon_id, period_id) on horizon_targets.
- SOL-F02: Nullable fatigue_rule_set_id FK on shift_assignments.
- SOL-MINOR: Partial unique index on shift_assignments(period_id, personnel_id)
  and end_datetime > start_datetime check on leave_maintenance_windows.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b8c2d3e4f5a6"
down_revision: Union[str, None] = "a7b1c2d3e4f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    # Deduplicate any pre-existing duplicate (horizon_id, period_id) rows (keep latest rowid).
    bind.execute(
        sa.text(
            "DELETE FROM horizon_targets WHERE period_id IS NOT NULL AND rowid NOT IN ("
            "SELECT MAX(rowid) FROM horizon_targets WHERE period_id IS NOT NULL GROUP BY horizon_id, period_id"
            ") AND target_id NOT IN ("
            "SELECT target_id FROM horizon_targets WHERE period_id IS NULL"
            ")"
        )
    )
    with op.batch_alter_table("horizon_targets") as batch_op:
        batch_op.create_unique_constraint(
            "uq_horizon_target_horizon_period", ["horizon_id", "period_id"]
        )

    with op.batch_alter_table("leave_maintenance_windows") as batch_op:
        batch_op.create_check_constraint(
            "ck_leave_window_valid_range", "end_datetime > start_datetime"
        )

    with op.batch_alter_table("shift_assignments") as batch_op:
        batch_op.add_column(sa.Column("fatigue_rule_set_id", sa.String(), nullable=True))
        batch_op.create_foreign_key(
            "fk_shift_assignments_fatigue_rule_set_id",
            "fatigue_rule_sets",
            ["fatigue_rule_set_id"],
            ["rule_set_id"],
        )

    op.create_index(
        "ix_shift_assignments_unique_person_period",
        "shift_assignments",
        ["period_id", "personnel_id"],
        unique=True,
        sqlite_where=sa.text("personnel_id IS NOT NULL"),
        postgresql_where=sa.text("personnel_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_shift_assignments_unique_person_period", table_name="shift_assignments")

    with op.batch_alter_table("shift_assignments") as batch_op:
        batch_op.drop_constraint("fk_shift_assignments_fatigue_rule_set_id", type_="foreignkey")
        batch_op.drop_column("fatigue_rule_set_id")

    with op.batch_alter_table("leave_maintenance_windows") as batch_op:
        batch_op.drop_constraint("ck_leave_window_valid_range", type_="check")

    with op.batch_alter_table("horizon_targets") as batch_op:
        batch_op.drop_constraint("uq_horizon_target_horizon_period", type_="unique")
