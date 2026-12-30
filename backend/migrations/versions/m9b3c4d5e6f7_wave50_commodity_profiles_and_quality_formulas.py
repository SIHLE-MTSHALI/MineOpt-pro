"""Wave 50 (v2.061.000): Add multi-commodity profiles, terminology overrides, and dynamic QualityField formula metadata.

Revision ID: m9b3c4d5e6f7
Revises: l8a2b3c4d5e6
Create Date: 2026-12-30 16:30:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "m9b3c4d5e6f7"
down_revision = "l8a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    # Sites: commodity profile & per-project terminology overrides
    with op.batch_alter_table("sites", recreate="auto" if not is_sqlite else "always") as batch_op:
        batch_op.add_column(
            sa.Column(
                "commodity_profile",
                sa.String(),
                nullable=False,
                server_default="coal",
            )
        )
        batch_op.add_column(
            sa.Column("terminology_overrides", sa.JSON(), nullable=True)
        )

    # Quality fields: dynamic base/derived formulas, key grade flag, precision & ordering
    with op.batch_alter_table("quality_fields", recreate="auto" if not is_sqlite else "always") as batch_op:
        batch_op.add_column(
            sa.Column(
                "field_type",
                sa.String(),
                nullable=False,
                server_default="base",
            )
        )
        batch_op.add_column(
            sa.Column("formula_expression", sa.String(), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "is_key_grade",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "display_precision",
                sa.Integer(),
                nullable=False,
                server_default="2",
            )
        )
        batch_op.add_column(
            sa.Column(
                "display_order",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    with op.batch_alter_table("quality_fields", recreate="auto" if not is_sqlite else "always") as batch_op:
        batch_op.drop_column("display_order")
        batch_op.drop_column("display_precision")
        batch_op.drop_column("is_key_grade")
        batch_op.drop_column("formula_expression")
        batch_op.drop_column("field_type")

    with op.batch_alter_table("sites", recreate="auto" if not is_sqlite else "always") as batch_op:
        batch_op.drop_column("terminology_overrides")
        batch_op.drop_column("commodity_profile")
