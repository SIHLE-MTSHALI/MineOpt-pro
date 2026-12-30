"""wave42_utc_instant_columns

Revision ID: j6e0f1a2b3c4
Revises: i5d9e0f1a2b3
Create Date: 2026-12-30 00:30:00.000000

Eighth Deep Audit Wave 42 (v2.53.0) — FIN-8-01:
Add nullable UTC instant columns and indexes:
- `actual_production_records.record_timestamp_utc` (`ix_actual_prod_record_ts_utc`)
- `periods.start_utc`, `periods.end_utc` (`ix_periods_start_end_utc`)
with safe idempotent backfill so DST fall-back fold instants compare unambiguously.
"""

from datetime import timezone as _dt_tz
from typing import Sequence, Union
from zoneinfo import ZoneInfo

from alembic import op
import sqlalchemy as sa


revision: str = "j6e0f1a2b3c4"
down_revision: Union[str, None] = "i5d9e0f1a2b3"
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


def _to_utc_naive_safe(dt_val, tz_name: str):
    if dt_val is None:
        return None
    if isinstance(dt_val, str):
        from datetime import datetime as _dt
        try:
            dt_val = _dt.fromisoformat(dt_val.replace("Z", "+00:00"))
        except Exception:
            return None
    if getattr(dt_val, "tzinfo", None) is not None:
        return dt_val.astimezone(_dt_tz.utc).replace(tzinfo=None)
    try:
        tz = ZoneInfo((tz_name or "UTC").strip() or "UTC")
        return dt_val.replace(tzinfo=tz).astimezone(_dt_tz.utc).replace(tzinfo=None)
    except Exception:
        return None


def upgrade() -> None:
    bind = op.get_bind()
    is_offline = op.get_context().as_sql

    apr_cols = _get_columns(bind, "actual_production_records")
    apr_idxs = _get_indexes(bind, "actual_production_records")
    if is_offline or "record_timestamp_utc" not in apr_cols:
        op.add_column(
            "actual_production_records",
            sa.Column("record_timestamp_utc", sa.DateTime(), nullable=True),
        )
    if is_offline or "ix_actual_prod_record_ts_utc" not in apr_idxs:
        op.create_index(
            "ix_actual_prod_record_ts_utc",
            "actual_production_records",
            ["record_timestamp_utc"],
        )

    per_cols = _get_columns(bind, "periods")
    per_idxs = _get_indexes(bind, "periods")
    if is_offline or "start_utc" not in per_cols:
        op.add_column("periods", sa.Column("start_utc", sa.DateTime(), nullable=True))
    if is_offline or "end_utc" not in per_cols:
        op.add_column("periods", sa.Column("end_utc", sa.DateTime(), nullable=True))
    if is_offline or "ix_periods_start_end_utc" not in per_idxs:
        op.create_index("ix_periods_start_end_utc", "periods", ["start_utc", "end_utc"])

    if not is_offline:
        # Backfill UTC instants for existing periods and actuals safely.
        sites_tz = {
            row[0]: (row[1] or "UTC")
            for row in bind.execute(sa.text("SELECT site_id, time_zone FROM sites")).fetchall()
        }
        cals_info = {
            row[0]: (row[1], row[2] or sites_tz.get(row[1], "UTC"))
            for row in bind.execute(sa.text("SELECT calendar_id, site_id, timezone FROM calendars")).fetchall()
        }

        periods_rows = bind.execute(
            sa.text(
                "SELECT period_id, calendar_id, start_datetime, end_datetime "
                "FROM periods WHERE start_utc IS NULL OR end_utc IS NULL"
            )
        ).fetchall()
        per_tz_map: dict[str, str] = {}
        for pid, cid, s_dt, e_dt in periods_rows:
            tz_name = cals_info.get(cid, (None, "UTC"))[1]
            per_tz_map[pid] = tz_name
            s_utc = _to_utc_naive_safe(s_dt, tz_name)
            e_utc = _to_utc_naive_safe(e_dt, tz_name)
            bind.execute(
                sa.text(
                    "UPDATE periods SET start_utc = :s_utc, end_utc = :e_utc "
                    "WHERE period_id = :pid"
                ),
                {"s_utc": s_utc, "e_utc": e_utc, "pid": pid},
            )

        for pid, cid in bind.execute(sa.text("SELECT period_id, calendar_id FROM periods")).fetchall():
            per_tz_map[pid] = cals_info.get(cid, (None, "UTC"))[1]

        # Build default calendar timezone per site for pid-less actuals
        def_cal_tz: dict[str, str] = {}
        for cid, site_id, tz_name, is_def in bind.execute(
            sa.text("SELECT calendar_id, site_id, timezone, is_default FROM calendars ORDER BY created_at ASC")
        ).fetchall():
            if site_id not in def_cal_tz or is_def:
                def_cal_tz[site_id] = tz_name or sites_tz.get(site_id, "UTC")

        actuals_rows = bind.execute(
            sa.text(
                "SELECT record_id, site_id, period_id, record_date "
                "FROM actual_production_records WHERE record_timestamp_utc IS NULL"
            )
        ).fetchall()
        for rid, sid, pid, r_dt in actuals_rows:
            tz_name = per_tz_map.get(pid) if pid else None
            if not tz_name:
                tz_name = def_cal_tz.get(sid) or sites_tz.get(sid, "UTC")
            r_utc = _to_utc_naive_safe(r_dt, tz_name)
            bind.execute(
                sa.text(
                    "UPDATE actual_production_records SET record_timestamp_utc = :r_utc "
                    "WHERE record_id = :rid"
                ),
                {"r_utc": r_utc, "rid": rid},
            )


def downgrade() -> None:
    bind = op.get_bind()
    is_offline = op.get_context().as_sql

    per_cols = _get_columns(bind, "periods")
    per_idxs = _get_indexes(bind, "periods")
    if is_offline or "ix_periods_start_end_utc" in per_idxs:
        op.drop_index("ix_periods_start_end_utc", table_name="periods")
    if bind.dialect.name == "sqlite" and not is_offline:
        with op.batch_alter_table("periods") as batch_op:
            if "end_utc" in per_cols:
                batch_op.drop_column("end_utc")
            if "start_utc" in per_cols:
                batch_op.drop_column("start_utc")
    else:
        if is_offline or "end_utc" in per_cols:
            op.drop_column("periods", "end_utc")
        if is_offline or "start_utc" in per_cols:
            op.drop_column("periods", "start_utc")

    apr_cols = _get_columns(bind, "actual_production_records")
    apr_idxs = _get_indexes(bind, "actual_production_records")
    if is_offline or "ix_actual_prod_record_ts_utc" in apr_idxs:
        op.drop_index("ix_actual_prod_record_ts_utc", table_name="actual_production_records")
    if bind.dialect.name == "sqlite" and not is_offline:
        with op.batch_alter_table("actual_production_records") as batch_op:
            if "record_timestamp_utc" in apr_cols:
                batch_op.drop_column("record_timestamp_utc")
    else:
        if is_offline or "record_timestamp_utc" in apr_cols:
            op.drop_column("actual_production_records", "record_timestamp_utc")
