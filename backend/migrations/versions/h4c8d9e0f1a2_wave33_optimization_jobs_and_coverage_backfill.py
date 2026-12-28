"""wave33_optimization_jobs_and_coverage_backfill

Revision ID: h4c8d9e0f1a2
Revises: g3b7c8d9e0f1
Create Date: 2026-12-28 10:00:00.000000

Seventh Deep Audit Wave 33 (v2.44.0):
- SOL-7-01/06: Add durable DB-backed `optimization_jobs` table for multi-worker
  safe async OR-Tools solves, idempotency deduplication, cancellation, and tenant isolation.
- FLOW-7-01: Backfill NULL `current_quality_coverage` / `opening_quality_coverage`
  to `{}` so legacy stockpiles/balances never fabricate 100% assay coverage.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "h4c8d9e0f1a2"
down_revision: Union[str, None] = "g3b7c8d9e0f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(bind: sa.Connection, table_name: str) -> bool:
    if op.get_context().as_sql:
        return False
    return sa.inspect(bind).has_table(table_name)


def upgrade() -> None:
    bind = op.get_bind()
    is_offline = op.get_context().as_sql
    if is_offline or not _has_table(bind, "optimization_jobs"):
        op.create_table(
            "optimization_jobs",
            sa.Column("job_id", sa.String(), nullable=False),
            sa.Column("site_id", sa.String(), nullable=False),
            sa.Column("schedule_version_id", sa.String(), nullable=False),
            sa.Column("job_type", sa.String(), nullable=False, server_default="production_full"),
            sa.Column("status", sa.String(), nullable=False, server_default="queued"),
            sa.Column("progress_pct", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("message", sa.Text(), nullable=False, server_default="Queued"),
            sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("idempotency_key", sa.String(), nullable=True),
            sa.Column("effective_params", sa.JSON(), nullable=True),
            sa.Column("result", sa.JSON(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("completed_at", sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(["site_id"], ["sites.site_id"]),
            sa.ForeignKeyConstraint(["schedule_version_id"], ["schedule_versions.version_id"]),
            sa.PrimaryKeyConstraint("job_id"),
        )
        op.create_index("ix_optimization_jobs_site_id", "optimization_jobs", ["site_id"])
        op.create_index(
            "ix_optimization_jobs_schedule_version_id",
            "optimization_jobs",
            ["schedule_version_id"],
        )
        op.create_index("ix_optimization_jobs_status", "optimization_jobs", ["status"])
        op.create_index(
            "ix_optimization_jobs_idempotency_key",
            "optimization_jobs",
            ["idempotency_key"],
        )
        op.execute(
            "CREATE UNIQUE INDEX uq_opt_jobs_active_version ON optimization_jobs (schedule_version_id) "
            "WHERE status IN ('queued', 'running')"
        )
        op.execute(
            "CREATE UNIQUE INDEX uq_opt_jobs_idempotency ON optimization_jobs "
            "(site_id, schedule_version_id, idempotency_key) WHERE idempotency_key IS NOT NULL"
        )

    # Backfill legacy NULL coverage columns to '{}' (empty dict = unknown/0% coverage).
    op.execute(
        "UPDATE stockpile_configs SET current_quality_coverage = '{}' "
        "WHERE current_quality_coverage IS NULL"
    )
    op.execute(
        "UPDATE inventory_balances SET opening_quality_coverage = '{}' "
        "WHERE opening_quality_coverage IS NULL"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if op.get_context().as_sql or _has_table(bind, "optimization_jobs"):
        op.execute("DROP INDEX IF EXISTS uq_opt_jobs_idempotency")
        op.execute("DROP INDEX IF EXISTS uq_opt_jobs_active_version")
        op.drop_index("ix_optimization_jobs_idempotency_key", table_name="optimization_jobs")
        op.drop_index("ix_optimization_jobs_status", table_name="optimization_jobs")
        op.drop_index("ix_optimization_jobs_schedule_version_id", table_name="optimization_jobs")
        op.drop_index("ix_optimization_jobs_site_id", table_name="optimization_jobs")
        op.drop_table("optimization_jobs")
