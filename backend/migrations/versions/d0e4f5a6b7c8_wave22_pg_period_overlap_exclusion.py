"""Wave 22 (CAL-F12): PostgreSQL EXCLUDE USING gist constraint against concurrent period overlap."""

from alembic import op

revision = "d0e4f5a6b7c8"
down_revision = "c9d3e4f5a6b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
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
