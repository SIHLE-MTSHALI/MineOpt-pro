"""wave23_period_bounds_tz_and_fk_indexes

Revision ID: e1f5a6b7c8d9
Revises: d0e4f5a6b7c8
Create Date: 2026-12-27 23:35:00.000000

Sixth Deep Audit Wave 23 (v2.34.0):
- NEW-07: Enforce CHECK (end_datetime > start_datetime) on periods so zero-duration
  periods cannot bypass PostgreSQL tsrange overlap exclusion.
- NEW-08: Convert auth_rate_limit_events.created_at to timezone-aware TIMESTAMP WITH TIME ZONE
  (UTC) to match aware UTC datetimes written by security.py.
- NEW-10: Add missing lookup indexes on high-cardinality foreign keys.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e1f5a6b7c8d9"
down_revision: Union[str, None] = "d0e4f5a6b7c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_FK_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_tasks_schedule_version_id", "tasks", ["schedule_version_id"]),
    ("ix_tasks_period_id", "tasks", ["period_id"]),
    ("ix_flow_results_schedule_version_id", "flow_results", ["schedule_version_id"]),
    ("ix_inventory_balances_schedule_version_id", "inventory_balances", ["schedule_version_id"]),
    ("ix_periods_calendar_id", "periods", ["calendar_id"]),
    ("ix_borehole_intervals_collar_id", "borehole_intervals", ["collar_id"]),
    ("ix_borehole_assays_interval_id", "borehole_assays", ["interval_id"]),
    ("ix_borehole_3d_traces_collar_id", "borehole_3d_traces", ["collar_id"]),
    ("ix_cad_strings_site_id", "cad_strings", ["site_id"]),
    ("ix_surfaces_site_id", "surfaces", ["site_id"]),
)


def _has_index(bind: sa.Connection, table_name: str, index_name: str) -> bool:
    if op.get_context().as_sql:
        return False
    insp = sa.inspect(bind)
    return any(idx.get("name") == index_name for idx in insp.get_indexes(table_name))


def _has_check(bind: sa.Connection, table_name: str, check_name: str) -> bool:
    if op.get_context().as_sql:
        return False
    insp = sa.inspect(bind)
    return any(ck.get("name") == check_name for ck in insp.get_check_constraints(table_name))


def upgrade() -> None:
    bind = op.get_bind()

    if not op.get_context().as_sql:
        # NEW-07: Preflight period bounds before adding CHECK (end_datetime > start_datetime).
        bad_periods = bind.execute(
            sa.text(
                "SELECT period_id, calendar_id FROM periods "
                "WHERE end_datetime <= start_datetime"
            )
        ).fetchall()
        if bad_periods:
            sample = [(r[0], r[1]) for r in bad_periods[:10]]
            raise RuntimeError(
                f"Wave 23 preflight failed: {len(bad_periods)} period(s) have "
                f"end_datetime <= start_datetime (sample: {sample})."
            )

    if not _has_check(bind, "periods", "ck_periods_valid_bounds"):
        with op.batch_alter_table("periods") as batch_op:
            batch_op.create_check_constraint(
                "ck_periods_valid_bounds", "end_datetime > start_datetime"
            )

    # NEW-08: Convert auth_rate_limit_events.created_at to timezone-aware UTC timestamp.
    if bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE auth_rate_limit_events "
            "ALTER COLUMN created_at TYPE TIMESTAMPTZ "
            "USING created_at AT TIME ZONE 'UTC'"
        )
    else:
        with op.batch_alter_table("auth_rate_limit_events") as batch_op:
            batch_op.alter_column(
                "created_at",
                existing_type=sa.DateTime(),
                type_=sa.DateTime(timezone=True),
                existing_nullable=False,
            )

    # NEW-10: Add missing high-cardinality FK lookup indexes (idempotent guard).
    for idx_name, tbl_name, cols in _FK_INDEXES:
        if not _has_index(bind, tbl_name, idx_name):
            op.create_index(idx_name, tbl_name, cols, unique=False)


def downgrade() -> None:
    bind = op.get_bind()

    as_sql = bool(op.get_context().as_sql)
    for idx_name, tbl_name, _cols in reversed(_FK_INDEXES):
        if as_sql or _has_index(bind, tbl_name, idx_name):
            op.drop_index(idx_name, table_name=tbl_name)

    if bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TABLE auth_rate_limit_events "
            "ALTER COLUMN created_at TYPE TIMESTAMP WITHOUT TIME ZONE "
            "USING created_at AT TIME ZONE 'UTC'"
        )
    else:
        with op.batch_alter_table("auth_rate_limit_events") as batch_op:
            batch_op.alter_column(
                "created_at",
                existing_type=sa.DateTime(timezone=True),
                type_=sa.DateTime(),
                existing_nullable=False,
            )

    if as_sql or _has_check(bind, "periods", "ck_periods_valid_bounds"):
        with op.batch_alter_table("periods") as batch_op:
            batch_op.drop_constraint("ck_periods_valid_bounds", type_="check")
