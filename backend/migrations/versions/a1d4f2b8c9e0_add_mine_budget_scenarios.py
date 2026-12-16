"""add_mine_budget_scenarios

Revision ID: a1d4f2b8c9e0
Revises: 9c5e3f1a2b4d
Create Date: 2026-12-16 14:55:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1d4f2b8c9e0'
down_revision: Union[str, None] = '9c5e3f1a2b4d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create mine_budget_scenarios table."""
    op.create_table(
        'mine_budget_scenarios',
        sa.Column('scenario_id', sa.String(), nullable=False),
        sa.Column('site_id', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('currency', sa.String(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('schedule_version_id', sa.String(), nullable=True),
        sa.Column('export_price_per_t', sa.Float(), nullable=False),
        sa.Column('domestic_price_per_t', sa.Float(), nullable=False),
        sa.Column('export_split_pct', sa.Float(), nullable=False),
        sa.Column('royalty_pct', sa.Float(), nullable=False),
        sa.Column('waste_mining_cost_per_bcm', sa.Float(), nullable=False),
        sa.Column('coal_mining_cost_per_t', sa.Float(), nullable=False),
        sa.Column('drill_blast_cost_per_bcm', sa.Float(), nullable=False),
        sa.Column('haulage_cost_per_t_km', sa.Float(), nullable=False),
        sa.Column('avg_haul_distance_km', sa.Float(), nullable=False),
        sa.Column('chpp_processing_cost_per_t', sa.Float(), nullable=False),
        sa.Column('chpp_yield_pct', sa.Float(), nullable=False),
        sa.Column('rehab_closure_cost_per_bcm', sa.Float(), nullable=False),
        sa.Column('fixed_overhead_per_period', sa.Float(), nullable=False),
        sa.Column('labor_cost_per_shift_hour', sa.Float(), nullable=False),
        sa.Column('discount_rate_pct', sa.Float(), nullable=False),
        sa.Column('corporate_tax_pct', sa.Float(), nullable=False),
        sa.Column('periods_per_year', sa.Float(), nullable=False),
        sa.Column('capex_items', sa.JSON(), nullable=False),
        sa.Column('last_eval_summary', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['schedule_version_id'], ['schedule_versions.version_id']),
        sa.ForeignKeyConstraint(['site_id'], ['sites.site_id']),
        sa.PrimaryKeyConstraint('scenario_id'),
    )
    with op.batch_alter_table('mine_budget_scenarios', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_mine_budget_scenarios_site_id'), ['site_id'], unique=False)


def downgrade() -> None:
    """Drop mine_budget_scenarios table."""
    with op.batch_alter_table('mine_budget_scenarios', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_mine_budget_scenarios_site_id'))
    op.drop_table('mine_budget_scenarios')
