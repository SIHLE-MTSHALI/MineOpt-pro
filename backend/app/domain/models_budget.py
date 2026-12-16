"""Mine Budgeting & LOM Financial Economics Domain Model."""

import datetime
import uuid
from sqlalchemy import Column, DateTime, Float, ForeignKey, JSON, String, Text
from ..database import Base


class MineBudgetScenario(Base):
    """Persisted OPEX/CAPEX budget assumptions & economic evaluation parameters for a site."""

    __tablename__ = "mine_budget_scenarios"

    scenario_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False, index=True)
    name = Column(String, nullable=False, default="Base Case LOM Budget")
    description = Column(Text, nullable=True)
    currency = Column(String, nullable=False, default="USD")
    status = Column(String, nullable=False, default="Draft")  # Draft | Approved | Archived
    schedule_version_id = Column(String, ForeignKey("schedule_versions.version_id"), nullable=True)

    # Revenue & Marketing Deck
    export_price_per_t = Column(Float, nullable=False, default=92.0)
    domestic_price_per_t = Column(Float, nullable=False, default=46.0)
    export_split_pct = Column(Float, nullable=False, default=65.0)
    royalty_pct = Column(Float, nullable=False, default=5.0)

    # Unit Operating Cost Drivers
    waste_mining_cost_per_bcm = Column(Float, nullable=False, default=3.45)
    coal_mining_cost_per_t = Column(Float, nullable=False, default=4.80)
    drill_blast_cost_per_bcm = Column(Float, nullable=False, default=0.72)
    haulage_cost_per_t_km = Column(Float, nullable=False, default=0.28)
    avg_haul_distance_km = Column(Float, nullable=False, default=3.2)
    chpp_processing_cost_per_t = Column(Float, nullable=False, default=3.10)
    chpp_yield_pct = Column(Float, nullable=False, default=86.5)
    rehab_closure_cost_per_bcm = Column(Float, nullable=False, default=0.35)
    fixed_overhead_per_period = Column(Float, nullable=False, default=420000.0)
    labor_cost_per_shift_hour = Column(Float, nullable=False, default=85.0)

    # Financial & Tax Parameters
    discount_rate_pct = Column(Float, nullable=False, default=10.0)
    corporate_tax_pct = Column(Float, nullable=False, default=28.0)
    periods_per_year = Column(Float, nullable=False, default=4.0)

    # CAPEX Schedule JSON list: [{"item": "...", "period_index": 0, "amount": 4500000}, ...]
    capex_items = Column(JSON, nullable=False, default=list)
    last_eval_summary = Column(JSON, nullable=True)

    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)
