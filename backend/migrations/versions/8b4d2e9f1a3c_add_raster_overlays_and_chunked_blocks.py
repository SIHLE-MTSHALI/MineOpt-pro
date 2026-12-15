"""add_raster_overlays_and_chunked_blocks

Revision ID: 8b4d2e9f1a3c
Revises: 4a25315c58f6
Create Date: 2026-12-15 22:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8b4d2e9f1a3c'
down_revision: Union[str, None] = '4a25315c58f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add raster_overlays table and scalable block model metadata columns."""
    op.create_table(
        'raster_overlays',
        sa.Column('raster_id', sa.String(), nullable=False),
        sa.Column('site_id', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('source_format', sa.String(), nullable=True),
        sa.Column('file_path', sa.String(), nullable=False),
        sa.Column('preview_path', sa.String(), nullable=True),
        sa.Column('crs_epsg', sa.Integer(), nullable=True),
        sa.Column('width', sa.Integer(), nullable=True),
        sa.Column('height', sa.Integer(), nullable=True),
        sa.Column('band_count', sa.Integer(), nullable=True),
        sa.Column('min_x', sa.Float(), nullable=False),
        sa.Column('min_y', sa.Float(), nullable=False),
        sa.Column('max_x', sa.Float(), nullable=False),
        sa.Column('max_y', sa.Float(), nullable=False),
        sa.Column('is_dem', sa.Boolean(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['site_id'], ['sites.site_id']),
        sa.PrimaryKeyConstraint('raster_id'),
    )
    with op.batch_alter_table('raster_overlays', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_raster_overlays_site_id'), ['site_id'], unique=False)

    with op.batch_alter_table('block_model_definitions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('storage_mode', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('chunk_file_path', sa.String(), nullable=True))
        batch_op.add_column(sa.Column('subblocked', sa.Boolean(), nullable=True))


def downgrade() -> None:
    """Revert raster_overlays table and block_model_definitions columns."""
    with op.batch_alter_table('block_model_definitions', schema=None) as batch_op:
        batch_op.drop_column('subblocked')
        batch_op.drop_column('chunk_file_path')
        batch_op.drop_column('storage_mode')

    with op.batch_alter_table('raster_overlays', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_raster_overlays_site_id'))
    op.drop_table('raster_overlays')
