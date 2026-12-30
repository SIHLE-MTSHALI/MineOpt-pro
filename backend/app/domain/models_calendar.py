"""
Calendar and Period Entities - Section 3.3 of Enterprise Specification

The calendar system provides the temporal backbone for scheduling:
- Calendar: Container for periods with site-specific configuration
- Period: Fixed scheduling time buckets (shifts, days, custom)

Periods support grouping for reporting (by shift, day, week, month).
"""

from sqlalchemy import CheckConstraint, Column, String, Integer, DateTime, ForeignKey, Boolean, Float, Index, Text, JSON
from sqlalchemy.orm import relationship
import uuid
from datetime import datetime
from ..database import Base


class Calendar(Base):
    """
    A calendar containing periods for a site.
    Sites may have multiple calendars (e.g., production, maintenance).
    """
    __tablename__ = "calendars"

    calendar_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    
    # Identification
    name = Column(String, nullable=False)  # e.g. "Production Roster 4 Panel"
    description = Column(String, nullable=True)
    
    # Period configuration
    # Shift, Day, Week, Fortnight, Month, Quarter, SemiAnnual, Year, Custom, Hybrid
    period_granularity_type = Column(String, default="Shift")

    # Default period duration (hours) for this calendar
    default_period_hours = Column(Float, default=12.0)

    # Flexible calendar metadata (Wave 4 / v2.16.0)
    is_default = Column(Boolean, default=False, nullable=False)
    fiscal_year_start_month = Column(Integer, default=1, nullable=False)
    week_start_day = Column(Integer, default=0, nullable=False)
    timezone = Column(String, default="UTC", nullable=False)
    calendar_config = Column(JSON, nullable=True)
    
    # Audit
    created_at = Column(DateTime, default=datetime.utcnow)
    created_by = Column(String, nullable=True)
    
    # Relationships
    site = relationship("Site")
    periods = relationship("Period", back_populates="calendar", order_by="Period.start_datetime")

    def __repr__(self):
        return f"<Calendar {self.name}>"


class Period(Base):
    """
    A fixed scheduling time bucket.
    The fundamental unit of time for production planning.
    """
    __tablename__ = "periods"
    __table_args__ = (
        CheckConstraint("end_datetime > start_datetime", name="ck_periods_valid_bounds"),
        Index("ix_periods_start_end_utc", "start_utc", "end_utc"),
    )

    period_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    calendar_id = Column(String, ForeignKey("calendars.calendar_id"), nullable=False)
    
    # Identification
    name = Column(String, nullable=False)  # "2026-01-01 Day Shift"
    
    # Time bounds (local wall-clock + exact UTC instants for DST fold-safe bucketing)
    start_datetime = Column(DateTime, nullable=False)
    end_datetime = Column(DateTime, nullable=False)
    start_utc = Column(DateTime, nullable=True)
    end_utc = Column(DateTime, nullable=True)
    
    # Duration (calculated or specified)
    duration_hours = Column(Float, nullable=True)
    # Effective working non-maintenance hours inside [start_datetime, end_datetime) (SIX-16)
    working_hours = Column(Float, nullable=True)
    
    # Grouping Metadata for Reporting
    group_shift = Column(String, nullable=True)  # "Day", "Night"
    group_day = Column(String, nullable=True)  # "2026-01-01" (date string)
    group_week = Column(String, nullable=True)  # "2026-W01" (ISO week)
    group_month = Column(String, nullable=True)  # "2026-01" (YYYY-MM)
    group_quarter = Column(String, nullable=True)  # "2026-Q1" or "FY2027-Q1"
    group_year = Column(String, nullable=True)  # "2026" or "FY2027"
    period_granularity = Column(String, nullable=True)  # Shift | Day | Week | ... | Custom
    
    # Working status
    is_working_period = Column(Boolean, default=True)
    
    # Notes and special conditions
    notes = Column(Text, nullable=True)
    
    # Special period flags
    is_maintenance_window = Column(Boolean, default=False)
    is_weather_affected = Column(Boolean, default=False)
    
    # Sequence for ordering (auto-assigned or manual)
    sequence = Column(Integer, nullable=True)
    
    # Relationships
    calendar = relationship("Calendar", back_populates="periods")

    def __repr__(self):
        return f"<Period {self.name}>"

    @property
    def calculated_duration_hours(self) -> float:
        """Calculate duration from UTC instants (DST-safe) or explicit duration_hours."""
        if self.start_utc is not None and self.end_utc is not None:
            return (self.end_utc - self.start_utc).total_seconds() / 3600.0
        if self.duration_hours is not None and self.duration_hours > 0:
            return float(self.duration_hours)
        if self.start_datetime and self.end_datetime:
            delta = self.end_datetime - self.start_datetime
            return delta.total_seconds() / 3600
        return 0.0

    @property
    def effective_working_hours(self) -> float:
        """Exact working capacity hours inside the period (SIX-16)."""
        if not self.is_working_period or self.is_maintenance_window:
            return 0.0
        dur = max(0.0, float(self.calculated_duration_hours))
        if self.working_hours is not None:
            return max(0.0, min(float(self.working_hours), dur))
        return dur

    def __init__(self, **kwargs):
        # Legacy aliases used by older tests/workflows
        if "sequence_number" in kwargs and "sequence" not in kwargs:
            kwargs["sequence"] = kwargs.pop("sequence_number")
        if "period_type" in kwargs and "group_shift" not in kwargs:
            kwargs["group_shift"] = kwargs.pop("period_type")
        if "name" not in kwargs:
            start_dt = kwargs.get("start_datetime")
            if start_dt is not None:
                kwargs["name"] = start_dt.isoformat()
            else:
                kwargs["name"] = "Period"
        super().__init__(**kwargs)

