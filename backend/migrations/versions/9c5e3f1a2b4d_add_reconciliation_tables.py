"""add_reconciliation_tables

Revision ID: 9c5e3f1a2b4d
Revises: 8b4d2e9f1a3c
Create Date: 2026-12-15 23:10:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '9c5e3f1a2b4d'
down_revision: Union[str, None] = '8b4d2e9f1a3c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create actual_production_records and reconciliation_snapshots tables."""
    op.create_table(
        'actual_production_records',
        sa.Column('record_id', sa.String(), nullable=False),
        sa.Column('site_id', sa.String(), nullable=False),
        sa.Column('period_id', sa.String(), nullable=True),
        sa.Column('source_type', sa.String(), nullable=False),
        sa.Column('record_date', sa.DateTime(), nullable=False),
        sa.Column('area_id', sa.String(), nullable=True),
        sa.Column('node_id', sa.String(), nullable=True),
        sa.Column('actual_tonnes', sa.Float(), nullable=False),
        sa.Column('actual_quality_vector', sa.JSON(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['area_id'], ['activity_areas.area_id']),
        sa.ForeignKeyConstraint(['node_id'], ['flow_nodes.node_id']),
        sa.ForeignKeyConstraint(['period_id'], ['periods.period_id']),
        sa.ForeignKeyConstraint(['site_id'], ['sites.site_id']),
        sa.PrimaryKeyConstraint('record_id'),
    )
    with op.batch_alter_table('actual_production_records', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_actual_production_records_site_id'), ['site_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_actual_production_records_period_id'), ['period_id'], unique=False)

    op.create_table(
        'reconciliation_snapshots',
        sa.Column('snapshot_id', sa.String(), nullable=False),
        sa.Column('site_id', sa.String(), nullable=False),
        sa.Column('schedule_version_id', sa.String(), nullable=True),
        sa.Column('period_id', sa.String(), nullable=True),
        sa.Column('planned_tonnes', sa.Float(), nullable=False),
        sa.Column('surveyed_tonnes', sa.Float(), nullable=False),
        sa.Column('plant_tonnes', sa.Float(), nullable=False),
        sa.Column('f1_model_to_mine', sa.Float(), nullable=True),
        sa.Column('f2_mine_to_plant', sa.Float(), nullable=True),
        sa.Column('f3_model_to_plant', sa.Float(), nullable=True),
        sa.Column('spatial_compliance_pct', sa.Float(), nullable=True),
        sa.Column('summary', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['period_id'], ['periods.period_id']),
        sa.ForeignKeyConstraint(['schedule_version_id'], ['schedule_versions.version_id']),
        sa.ForeignKeyConstraint(['site_id'], ['sites.site_id']),
        sa.PrimaryKeyConstraint('snapshot_id'),
    )
    with op.batch_alter_table('reconciliation_snapshots', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_reconciliation_snapshots_site_id'), ['site_id'], unique=False)


def downgrade() -> None:
    """Drop reconciliation tables."""
    with op.batch_alter_table('reconciliation_snapshots', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_reconciliation_snapshots_site_id'))
    op.drop_table('reconciliation_snapshots')

    with op.batch_alter_table('actual_production_records', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_actual_production_records_period_id'))
        batch_op.drop_index(batch_op.f('ix_actual_production_records_site_id'))
    op.drop_table('actual_production_records')
