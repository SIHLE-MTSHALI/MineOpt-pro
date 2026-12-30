"""Generalized multi-commodity ProcessingCircuit ORM model (Wave 51, v2.062.000).

Supports:
- ``gravity_dms_tromp``: Whiten/Tromp partition curve over density fractions
  (float product for coal, OR ``invert_partition=True`` sink product for
  chromite / manganese / iron ore DMS).
- ``grade_recovery_curve``: Piecewise-linear mass-pull & recovery curve for
  flotation, magnetic separation, or chemical upgrading.
- ``size_fraction_split``: Multi-stream screening / lump-fines classification
  with exact mass conservation.
- ``direct_shipping_blend``: DSO crushing/blending with dust loss & moisture delta.
"""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy import Column, DateTime, ForeignKey, JSON, String, Text
from sqlalchemy.orm import relationship

from ..database import Base


VALID_CIRCUIT_TYPES = (
    "gravity_dms_tromp",
    "grade_recovery_curve",
    "size_fraction_split",
    "direct_shipping_blend",
)


class ProcessingCircuit(Base):
    """Reusable beneficiation / processing circuit definition bound to a site."""

    __tablename__ = "processing_circuits"

    circuit_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False, index=True)
    node_id = Column(String, ForeignKey("flow_nodes.node_id"), nullable=True)
    name = Column(String, nullable=False)
    circuit_type = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    parameters = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=datetime.datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, nullable=True)

    site = relationship("Site")
    node = relationship("FlowNode")

    def __repr__(self) -> str:
        return f"<ProcessingCircuit {self.name} ({self.circuit_type})>"
