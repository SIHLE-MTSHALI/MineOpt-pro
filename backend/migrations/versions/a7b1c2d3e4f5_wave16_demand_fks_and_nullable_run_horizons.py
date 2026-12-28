"""wave16_demand_fks_and_nullable_run_horizons

Revision ID: a7b1c2d3e4f5
Revises: f6a0d1e5b4c7
Create Date: 2026-12-25 22:50:00.000000

Fifth Deep Audit Wave 16 (v2.28.0):
- H-02: Add ForeignKeys to periods.period_id on demand_schedules and
  demand_fulfillments (plus schedule_versions.version_id on demand_fulfillments)
  so assert_periods_unused and DB integrity block orphaning demand rows.
- H-01: Make schedule_run_requests.horizon_start_period and horizon_end_period
  nullable so failed preflight runs never persist empty-string foreign keys.
"""

import logging
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


_logger = logging.getLogger("alembic.migration.wave16")

revision: str = "a7b1c2d3e4f5"
down_revision: Union[str, None] = "f6a0d1e5b4c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    allow_destructive = (
        os.environ.get("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", "false").lower() == "true"
        or os.environ.get("MINEOPT_MIGRATION_STRICT", "true").lower() == "false"
    )
    strict = not allow_destructive

    if not op.get_context().as_sql:
        orphan_schedules = [
            r[0]
            for r in bind.execute(
                sa.text(
                    "SELECT demand_id FROM demand_schedules "
                    "WHERE period_id IS NOT NULL AND period_id NOT IN (SELECT period_id FROM periods)"
                )
            ).fetchall()
        ]
        if orphan_schedules:
            sample = orphan_schedules[:10]
            msg = (
                f"Wave 16 preflight: found {len(orphan_schedules)} demand_schedules row(s) "
                f"with orphaned period_id (sample: {sample})."
            )
            if strict:
                raise RuntimeError(
                    f"{msg} Clean orphan rows or set MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true "
                    "(or MINEOPT_MIGRATION_STRICT=false) before upgrading."
                )
            _logger.warning("%s Nulling period_id to preserve rows as global rules.", msg)
            bind.execute(
                sa.text(
                    "UPDATE demand_schedules SET period_id = NULL "
                    "WHERE period_id IS NOT NULL AND period_id NOT IN (SELECT period_id FROM periods)"
                )
            )

        orphan_fulfillments = [
            r[0]
            for r in bind.execute(
                sa.text(
                    "SELECT fulfillment_id FROM demand_fulfillments "
                    "WHERE period_id NOT IN (SELECT period_id FROM periods) "
                    "OR schedule_version_id NOT IN (SELECT version_id FROM schedule_versions)"
                )
            ).fetchall()
        ]
        if orphan_fulfillments:
            sample = orphan_fulfillments[:10]
            msg = (
                f"Wave 16 preflight: found {len(orphan_fulfillments)} orphaned demand_fulfillments "
                f"row(s) (sample: {sample})."
            )
            if strict:
                raise RuntimeError(
                    f"{msg} Clean orphan rows or set MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true "
                    "(or MINEOPT_MIGRATION_STRICT=false) before upgrading."
                )
            _logger.warning("%s Deleting orphaned demand_fulfillments rows before FK enforcement.", msg)
            bind.execute(
                sa.text(
                    "DELETE FROM demand_fulfillments "
                    "WHERE period_id NOT IN (SELECT period_id FROM periods) "
                    "OR schedule_version_id NOT IN (SELECT version_id FROM schedule_versions)"
                )
            )

    with op.batch_alter_table("demand_schedules") as batch_op:
        batch_op.create_foreign_key(
            "fk_demand_schedules_period_id", "periods", ["period_id"], ["period_id"]
        )

    with op.batch_alter_table("demand_fulfillments") as batch_op:
        batch_op.create_foreign_key(
            "fk_demand_fulfillments_period_id", "periods", ["period_id"], ["period_id"]
        )
        batch_op.create_foreign_key(
            "fk_demand_fulfillments_schedule_version_id",
            "schedule_versions",
            ["schedule_version_id"],
            ["version_id"],
        )

    with op.batch_alter_table("schedule_run_requests") as batch_op:
        batch_op.alter_column("horizon_start_period", existing_type=sa.String(), nullable=True)
        batch_op.alter_column("horizon_end_period", existing_type=sa.String(), nullable=True)


def downgrade() -> None:
    if not op.get_context().as_sql:
        bind = op.get_bind()
        allow_destructive = (
            os.environ.get("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", "false").lower() == "true"
            or os.environ.get("MINEOPT_MIGRATION_STRICT", "true").lower() == "false"
        )
        null_req_count = (
            bind.execute(
                sa.text(
                    "SELECT COUNT(*) FROM schedule_run_requests "
                    "WHERE horizon_start_period IS NULL OR horizon_end_period IS NULL"
                )
            ).scalar()
            or 0
        )
        if null_req_count:
            msg = (
                f"Wave 16 downgrade: found {null_req_count} schedule_run_requests row(s) with NULL "
                "horizon bounds that violate NOT NULL."
            )
            if not allow_destructive:
                raise RuntimeError(
                    f"{msg} Clean or backfill rows, or explicitly set "
                    "MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true before downgrading."
                )
            _logger.warning("%s Deleting rows under explicit destructive migration opt-in.", msg)
            bind.execute(
                sa.text(
                    "DELETE FROM schedule_run_requests "
                    "WHERE horizon_start_period IS NULL OR horizon_end_period IS NULL"
                )
            )

    with op.batch_alter_table("schedule_run_requests") as batch_op:
        batch_op.alter_column("horizon_start_period", existing_type=sa.String(), nullable=False)
        batch_op.alter_column("horizon_end_period", existing_type=sa.String(), nullable=False)

    with op.batch_alter_table("demand_fulfillments") as batch_op:
        batch_op.drop_constraint("fk_demand_fulfillments_schedule_version_id", type_="foreignkey")
        batch_op.drop_constraint("fk_demand_fulfillments_period_id", type_="foreignkey")

    with op.batch_alter_table("demand_schedules") as batch_op:
        batch_op.drop_constraint("fk_demand_schedules_period_id", type_="foreignkey")
