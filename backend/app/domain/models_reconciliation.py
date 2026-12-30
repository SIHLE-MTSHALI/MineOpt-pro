"""
Reconciliation & Operational Actuals Domain Models (Phase 7).

Stores field survey depletion, weighbridge haulage actuals, plant feed actuals,
lab quality assays, and persisted planned-vs-actual reconciliation snapshots (F1/F2/F3).
"""

import datetime
import uuid
from sqlalchemy import Column, DateTime, Float, ForeignKey, Index, JSON, String, Text

from ..database import Base


class ActualProductionRecord(Base):
    """Operational actual production, survey depletion, weighbridge, or lab record."""

    __tablename__ = "actual_production_records"
    __table_args__ = (
        Index("ix_actual_prod_record_ts_utc", "record_timestamp_utc"),
    )

    record_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False, index=True)
    period_id = Column(String, ForeignKey("periods.period_id"), nullable=True, index=True)
    source_type = Column(String, nullable=False, default="weighbridge")  # survey | weighbridge | plant_feed | lab_assay
    record_date = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)
    record_timestamp_utc = Column(DateTime, nullable=True)
    area_id = Column(String, ForeignKey("activity_areas.area_id"), nullable=True)
    node_id = Column(String, ForeignKey("flow_nodes.node_id"), nullable=True)
    actual_tonnes = Column(Float, nullable=False, default=0.0)
    actual_quality_vector = Column(JSON, default=dict)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class ReconciliationSnapshot(Base):
    """Persisted planned-vs-actual mine-to-mill reconciliation (F1/F2/F3) snapshot."""

    __tablename__ = "reconciliation_snapshots"

    snapshot_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False, index=True)
    schedule_version_id = Column(String, ForeignKey("schedule_versions.version_id"), nullable=True)
    period_id = Column(String, ForeignKey("periods.period_id"), nullable=True)
    planned_tonnes = Column(Float, nullable=False, default=0.0)
    surveyed_tonnes = Column(Float, nullable=False, default=0.0)
    plant_tonnes = Column(Float, nullable=False, default=0.0)
    f1_model_to_mine = Column(Float, nullable=True)
    f2_mine_to_plant = Column(Float, nullable=True)
    f3_model_to_plant = Column(Float, nullable=True)
    spatial_compliance_pct = Column(Float, nullable=True)
    summary = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
