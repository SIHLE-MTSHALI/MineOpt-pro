"""wave41_durable_job_leases_and_fencing

Revision ID: i5d9e0f1a2b3
Revises: h4c8d9e0f1a2
Create Date: 2026-12-29 22:00:00.000000

Eighth Deep Audit Wave 41 (v2.52.0) — JOB-8-01 (Option A):
Add worker lease, heartbeat, fencing token, and timestamp columns plus
(status, lease_expires_at) index to `optimization_jobs` so crashed or split-brain
workers are automatically reaped and cannot overwrite newer job state.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "i5d9e0f1a2b3"
down_revision: Union[str, None] = "h4c8d9e0f1a2"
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
    cols = _get_columns(bind, "optimization_jobs")
    idxs = _get_indexes(bind, "optimization_jobs")

    new_cols = (
        ("worker_id", sa.Column("worker_id", sa.String(length=128), nullable=True)),
        ("fencing_token", sa.Column("fencing_token", sa.BigInteger(), nullable=False, server_default="0")),
        ("started_at", sa.Column("started_at", sa.DateTime(), nullable=True)),
        ("heartbeat_at", sa.Column("heartbeat_at", sa.DateTime(), nullable=True)),
        ("lease_expires_at", sa.Column("lease_expires_at", sa.DateTime(), nullable=True)),
        ("updated_at", sa.Column("updated_at", sa.DateTime(), nullable=True)),
    )
    for col_name, col_def in new_cols:
        if is_offline or col_name not in cols:
            op.add_column("optimization_jobs", col_def)

    if is_offline or "ix_optimization_jobs_status_lease" not in idxs:
        op.create_index(
            "ix_optimization_jobs_status_lease",
            "optimization_jobs",
            ["status", "lease_expires_at"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_offline = op.get_context().as_sql
    cols = _get_columns(bind, "optimization_jobs")
    idxs = _get_indexes(bind, "optimization_jobs")

    if is_offline or "ix_optimization_jobs_status_lease" in idxs:
        op.drop_index("ix_optimization_jobs_status_lease", table_name="optimization_jobs")

    drop_names = [
        "updated_at",
        "lease_expires_at",
        "heartbeat_at",
        "started_at",
        "fencing_token",
        "worker_id",
    ]
    if bind.dialect.name == "sqlite" and not is_offline:
        # SQLite batch_alter_table table-recreation can drop or strip WHERE clauses
        # from partial unique indexes; drop and re-create them explicitly.
        op.execute("DROP INDEX IF EXISTS uq_opt_jobs_idempotency")
        op.execute("DROP INDEX IF EXISTS uq_opt_jobs_active_version")
        with op.batch_alter_table("optimization_jobs") as batch_op:
            for col_name in drop_names:
                if col_name in cols:
                    batch_op.drop_column(col_name)
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_opt_jobs_active_version "
            "ON optimization_jobs (schedule_version_id) "
            "WHERE status IN ('queued', 'running')"
        )
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_opt_jobs_idempotency "
            "ON optimization_jobs (site_id, schedule_version_id, idempotency_key) "
            "WHERE idempotency_key IS NOT NULL"
        )
    else:
        for col_name in drop_names:
            if is_offline or col_name in cols:
                op.drop_column("optimization_jobs", col_name)
