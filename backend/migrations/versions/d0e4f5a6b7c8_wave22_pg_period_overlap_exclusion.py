"""Wave 22 (CAL-F12): PostgreSQL EXCLUDE USING gist constraint against concurrent period overlap."""

from alembic import op
import sqlalchemy as sa

revision = "d0e4f5a6b7c8"
down_revision = "c9d3e4f5a6b7"
branch_labels = None
depends_on = None


def _is_offline() -> bool:
    try:
        return bool(op.get_context().as_sql)
    except AttributeError:
        return False


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        if _is_offline():
            op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
        else:
            # Check extension before CREATE EXTENSION so least-privilege roles succeed when pre-installed.
            has_ext = bind.execute(
                sa.text("SELECT 1 FROM pg_extension WHERE extname = 'btree_gist'")
            ).scalar()
            if not has_ext:
                try:
                    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
                except Exception as exc:
                    raise RuntimeError(
                        "Wave 22 migration requires PostgreSQL extension 'btree_gist'. "
                        "Have a DB owner/superuser run: CREATE EXTENSION IF NOT EXISTS btree_gist;"
                    ) from exc

            # Preflight inverted/zero-length periods before building tsrange exclusion index.
            bad_bounds = bind.execute(
                sa.text(
                    "SELECT period_id, calendar_id FROM periods "
                    "WHERE end_datetime <= start_datetime"
                )
            ).fetchall()
            if bad_bounds:
                sample = [(r[0], r[1]) for r in bad_bounds[:10]]
                raise RuntimeError(
                    f"Wave 22 preflight failed: {len(bad_bounds)} period(s) have "
                    f"end_datetime <= start_datetime (sample: {sample})."
                )

            overlaps = bind.execute(
                sa.text(
                    "SELECT a.period_id, b.period_id, a.calendar_id "
                    "FROM periods a JOIN periods b "
                    "ON a.calendar_id = b.calendar_id AND a.period_id < b.period_id "
                    "AND a.start_datetime < b.end_datetime AND b.start_datetime < a.end_datetime"
                )
            ).fetchall()
            if overlaps:
                sample = [(r[0], r[1], r[2]) for r in overlaps[:10]]
                raise RuntimeError(
                    f"Wave 22 preflight failed: {len(overlaps)} overlapping period pair(s) found "
                    f"(sample: {sample}). Resolve overlaps before applying excl_periods_no_overlap."
                )

        op.execute(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint WHERE conname = 'excl_periods_no_overlap'
                ) THEN
                    ALTER TABLE periods
                    ADD CONSTRAINT excl_periods_no_overlap
                    EXCLUDE USING gist (
                        calendar_id WITH =,
                        tsrange(start_datetime, end_datetime, '[)') WITH &&
                    );
                END IF;
            END
            $$;
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE periods DROP CONSTRAINT IF EXISTS excl_periods_no_overlap;")
