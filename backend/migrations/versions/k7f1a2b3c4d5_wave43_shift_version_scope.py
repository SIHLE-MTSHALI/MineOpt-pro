"""wave43_shift_version_scope

Revision ID: k7f1a2b3c4d5
Revises: j6e0f1a2b3c4
Create Date: 2026-12-30 01:00:00.000000

Eighth Deep Audit Wave 43 (v2.54.0) — EXP-8-04 (Option A):
Add nullable `shift_assignments.schedule_version_id` FK (`schedule_versions.version_id`,
ON DELETE CASCADE), index `ix_shift_assignments_schedule_version_id`, and split
`ix_shift_assignments_unique_person_period` into version-scoped + legacy-untagged
partial unique indexes so two schedule versions can independently roster the same
operator in the same period without IntegrityError.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "k7f1a2b3c4d5"
down_revision: Union[str, None] = "j6e0f1a2b3c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _get_columns(bind: sa.Connection, table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {col["name"] for col in sa.inspect(bind).get_columns(table_name)}


def _get_indexes(bind: sa.Connection, table_name: str) -> set[str]:
    if op.get_context().as_sql:
        return set()
    return {idx["name"] for idx in sa.inspect(bind).get_indexes(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    is_offline = op.get_context().as_sql
    cols = _get_columns(bind, "shift_assignments")
    idxs = _get_indexes(bind, "shift_assignments")

    if bind.dialect.name == "sqlite":
        if not is_offline:
            op.execute("DROP INDEX IF EXISTS ix_shift_assignments_unique_person_period")
            if "schedule_version_id" not in cols:
                with op.batch_alter_table("shift_assignments") as batch_op:
                    batch_op.add_column(sa.Column("schedule_version_id", sa.String(), nullable=True))
                    batch_op.create_foreign_key(
                        "fk_shift_assignments_schedule_version_id",
                        "schedule_versions",
                        ["schedule_version_id"],
                        ["version_id"],
                        ondelete="CASCADE",
                    )
        else:
            # SQLite does not support ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY in offline --sql mode.
            op.execute("DROP INDEX IF EXISTS ix_shift_assignments_unique_person_period")
            op.add_column("shift_assignments", sa.Column("schedule_version_id", sa.String(), nullable=True))
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_shift_assign_ver_person_period "
            "ON shift_assignments (schedule_version_id, period_id, personnel_id) "
            "WHERE personnel_id IS NOT NULL AND schedule_version_id IS NOT NULL"
        )
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_shift_assign_legacy_person_period "
            "ON shift_assignments (period_id, personnel_id) "
            "WHERE personnel_id IS NOT NULL AND schedule_version_id IS NULL"
        )
    else:
        if is_offline or "schedule_version_id" not in cols:
            op.add_column(
                "shift_assignments",
                sa.Column("schedule_version_id", sa.String(), nullable=True),
            )
            op.create_foreign_key(
                "fk_shift_assignments_schedule_version_id",
                "shift_assignments",
                "schedule_versions",
                ["schedule_version_id"],
                ["version_id"],
                ondelete="CASCADE",
            )
        op.execute("DROP INDEX IF EXISTS ix_shift_assignments_unique_person_period")
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_shift_assign_ver_person_period "
            "ON shift_assignments (schedule_version_id, period_id, personnel_id) "
            "WHERE personnel_id IS NOT NULL AND schedule_version_id IS NOT NULL"
        )
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_shift_assign_legacy_person_period "
            "ON shift_assignments (period_id, personnel_id) "
            "WHERE personnel_id IS NOT NULL AND schedule_version_id IS NULL"
        )

    if is_offline or "ix_shift_assignments_schedule_version_id" not in idxs:
        op.create_index(
            "ix_shift_assignments_schedule_version_id",
            "shift_assignments",
            ["schedule_version_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_offline = op.get_context().as_sql
    cols = _get_columns(bind, "shift_assignments")
    idxs = _get_indexes(bind, "shift_assignments")

    if not is_offline:
        dup_rows = bind.execute(
            sa.text(
                "SELECT period_id, personnel_id, COUNT(*) AS cnt "
                "FROM shift_assignments "
                "WHERE personnel_id IS NOT NULL "
                "GROUP BY period_id, personnel_id "
                "HAVING COUNT(*) > 1 LIMIT 5"
            )
        ).fetchall()
        if dup_rows:
            sample = [(r[0], r[1], r[2]) for r in dup_rows]
            raise RuntimeError(
                "Cannot downgrade k7f1a2b3c4d5: duplicate (period_id, personnel_id) rows "
                f"exist across schedule versions: {sample}. Deduplicate before downgrading."
            )

    if is_offline or "ix_shift_assignments_schedule_version_id" in idxs:
        op.drop_index("ix_shift_assignments_schedule_version_id", table_name="shift_assignments")

    op.execute("DROP INDEX IF EXISTS uq_shift_assign_ver_person_period")
    op.execute("DROP INDEX IF EXISTS uq_shift_assign_legacy_person_period")

    if bind.dialect.name == "sqlite":
        if not is_offline and "schedule_version_id" in cols:
            existing_fks = {
                fk.get("name")
                for fk in sa.inspect(bind).get_foreign_keys("shift_assignments")
                if fk.get("name")
            }
            with op.batch_alter_table("shift_assignments") as batch_op:
                if "fk_shift_assignments_schedule_version_id" in existing_fks:
                    batch_op.drop_constraint("fk_shift_assignments_schedule_version_id", type_="foreignkey")
                batch_op.drop_column("schedule_version_id")
        elif is_offline:
            op.drop_column("shift_assignments", "schedule_version_id")
    else:
        if is_offline or "schedule_version_id" in cols:
            op.drop_constraint("fk_shift_assignments_schedule_version_id", "shift_assignments", type_="foreignkey")
            op.drop_column("shift_assignments", "schedule_version_id")

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_shift_assignments_unique_person_period "
        "ON shift_assignments (period_id, personnel_id) WHERE personnel_id IS NOT NULL"
    )
