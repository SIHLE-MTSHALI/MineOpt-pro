"""wave46_job_lease_backfill

Revision ID: l8a2b3c4d5e6
Revises: k7f1a2b3c4d5
Create Date: 2026-12-30 11:15:00.000000

Ninth Deep Audit Wave 46 (v2.057.000) — JOB-9-02:
Backfill legacy `optimization_jobs` rows left with `status = 'running'` and
`lease_expires_at IS NULL` so stale-lease reaping can recover them cleanly.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "l8a2b3c4d5e6"
down_revision: Union[str, None] = "k7f1a2b3c4d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Portable across both SQLite and PostgreSQL (online and --sql offline mode).
    op.execute(
        "UPDATE optimization_jobs "
        "SET lease_expires_at = COALESCE(heartbeat_at, started_at, created_at, '1970-01-01 00:00:00') "
        "WHERE status = 'running' AND lease_expires_at IS NULL"
    )


def downgrade() -> None:
    # Data backfill is intentionally a non-destructive no-op on downgrade.
    pass
