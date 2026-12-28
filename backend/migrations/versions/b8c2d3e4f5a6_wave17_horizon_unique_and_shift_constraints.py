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

import logging
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


_logger = logging.getLogger("alembic.migration.wave17")

revision: str = "b8c2d3e4f5a6"
down_revision: Union[str, None] = "a7b1c2d3e4f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _dedupe_horizon_targets_portable(bind: sa.Connection, allow_destructive: bool = False) -> int:
    """Portable deduplication of (horizon_id, period_id) rows with no SQLite-only rowid."""
    rows = bind.execute(
        sa.text(
            "SELECT target_id, horizon_id, period_id FROM horizon_targets "
            "WHERE period_id IS NOT NULL "
            "ORDER BY horizon_id, period_id, target_id"
        )
    ).fetchall()
    groups: dict[tuple[str, str], list[str]] = {}
    for target_id, horizon_id, period_id in rows:
        groups.setdefault((horizon_id, period_id), []).append(target_id)

    delete_ids: list[str] = []
    dup_keys: list[tuple[str, str, int]] = []
    for key, ids in groups.items():
        if len(ids) > 1:
            # Keep the deterministically highest target_id (mirrors prior MAX retention intent).
            delete_ids.extend(ids[:-1])
            dup_keys.append((key[0], key[1], len(ids)))

    if delete_ids:
        if not allow_destructive:
            raise RuntimeError(
                f"Wave 17 preflight: found {len(dup_keys)} duplicate (horizon_id, period_id) group(s) "
                f"in horizon_targets ({len(delete_ids)} row(s) would be deleted; sample keys: {dup_keys[:10]}, "
                f"sample target_ids: {delete_ids[:10]}). Deduplicate manually or explicitly set "
                "MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true (or MINEOPT_MIGRATION_QUARANTINE=true)."
            )
        _logger.warning(
            "Wave 17 preflight: deduplicating %d duplicate horizon_targets row(s) "
            "(sample removed target_ids: %s).",
            len(delete_ids),
            delete_ids[:10],
        )
        for tid in delete_ids:
            bind.execute(
                sa.text("DELETE FROM horizon_targets WHERE target_id = :tid"),
                {"tid": tid},
            )
    return len(delete_ids)


def upgrade() -> None:
    bind = op.get_bind()
    allow_destructive = (
        os.environ.get("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", "false").lower() == "true"
        or os.environ.get("MINEOPT_MIGRATION_QUARANTINE", "false").lower() == "true"
        or os.environ.get("MINEOPT_MIGRATION_STRICT", "true").lower() == "false"
    )

    if not op.get_context().as_sql:
        # SIX-01/SIX-08: Fail closed by default; portable dedupe requires explicit opt-in.
        _dedupe_horizon_targets_portable(bind, allow_destructive=allow_destructive)

    with op.batch_alter_table("horizon_targets") as batch_op:
        batch_op.create_unique_constraint(
            "uq_horizon_target_horizon_period", ["horizon_id", "period_id"]
        )

    if not op.get_context().as_sql:
        # SIX-08: Preflight invalid leave_maintenance_windows before adding check constraint.
        bad_windows = [
            r[0]
            for r in bind.execute(
                sa.text(
                    "SELECT window_id FROM leave_maintenance_windows "
                    "WHERE end_datetime <= start_datetime"
                )
            ).fetchall()
        ]
        if bad_windows:
            msg = (
                f"Wave 17 preflight: found {len(bad_windows)} leave_maintenance_windows row(s) "
                f"with end_datetime <= start_datetime (sample: {bad_windows[:10]})."
            )
            if not allow_destructive:
                raise RuntimeError(
                    f"{msg} Fix invalid rows or set MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true "
                    "(or MINEOPT_MIGRATION_QUARANTINE=true) to remove them."
                )
            _logger.warning("%s Removing invalid rows under explicit destructive migration opt-in.", msg)
            for wid in bad_windows:
                bind.execute(
                    sa.text("DELETE FROM leave_maintenance_windows WHERE window_id = :wid"),
                    {"wid": wid},
                )

    with op.batch_alter_table("leave_maintenance_windows") as batch_op:
        batch_op.create_check_constraint(
            "ck_leave_window_valid_range", "end_datetime > start_datetime"
        )

    if not op.get_context().as_sql:
        # SIX-08: Preflight duplicate shift_assignments(period_id, personnel_id).
        dup_pairs = bind.execute(
            sa.text(
                "SELECT period_id, personnel_id, COUNT(*) AS cnt FROM shift_assignments "
                "WHERE personnel_id IS NOT NULL "
                "GROUP BY period_id, personnel_id HAVING COUNT(*) > 1"
            )
        ).fetchall()
        if dup_pairs:
            sample = [(r[0], r[1], r[2]) for r in dup_pairs[:10]]
            msg = (
                f"Wave 17 preflight: found {len(dup_pairs)} duplicate (period_id, personnel_id) "
                f"group(s) in shift_assignments (sample: {sample})."
            )
            if not allow_destructive:
                raise RuntimeError(
                    f"{msg} Resolve duplicate assignments or set MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true "
                    "(or MINEOPT_MIGRATION_QUARANTINE=true)."
                )
            _logger.warning("%s Deduplicating shift_assignments under explicit destructive migration opt-in.", msg)
            for pid, pers_id, _cnt in dup_pairs:
                aids = [
                    r[0]
                    for r in bind.execute(
                        sa.text(
                            "SELECT assignment_id FROM shift_assignments "
                            "WHERE period_id = :pid AND personnel_id = :pers_id "
                            "ORDER BY assignment_id"
                        ),
                        {"pid": pid, "pers_id": pers_id},
                    ).fetchall()
                ]
                for aid in aids[:-1]:
                    bind.execute(
                        sa.text("DELETE FROM shift_assignments WHERE assignment_id = :aid"),
                        {"aid": aid},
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
