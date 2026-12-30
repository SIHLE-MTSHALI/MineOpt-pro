"""Wave 51 (v2.062.000): Add generalized processing_circuits table.

Revision ID: n0c4d5e6f7a8
Revises: m9b3c4d5e6f7
Create Date: 2026-12-30 16:45:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "n0c4d5e6f7a8"
down_revision = "m9b3c4d5e6f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "processing_circuits",
        sa.Column("circuit_id", sa.String(), nullable=False),
        sa.Column("site_id", sa.String(), nullable=False),
        sa.Column("node_id", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("circuit_type", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["site_id"], ["sites.site_id"]),
        sa.ForeignKeyConstraint(["node_id"], ["flow_nodes.node_id"]),
        sa.PrimaryKeyConstraint("circuit_id"),
    )
    op.create_index(
        "ix_processing_circuits_site_id",
        "processing_circuits",
        ["site_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_processing_circuits_site_id", table_name="processing_circuits")
    op.drop_table("processing_circuits")
