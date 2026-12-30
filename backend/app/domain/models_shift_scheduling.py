"""
Shift Scheduling & Workforce/Equipment Rostering Models — Milestone 4 (Pillar 4).

Supports arbitrary customizable mining shift rosters (e.g. 4-panel 2D/2N/4O,
7-on/7-off, 5/2), personnel qualifications & expiries, fatigue & rest rules,
leave and planned maintenance windows, individual equipment units, and shift
assignments that roll up manned productive capacity into ResourcePeriodParameters.
"""

from datetime import datetime
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from ..database import Base


class RosterTemplate(Base):
    """Customizable repeating shift roster pattern (arbitrary cycle length & tokens)."""

    __tablename__ = "roster_templates"

    template_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    cycle_length_days = Column(Integer, nullable=False, default=8)
    shift_duration_hours = Column(Float, nullable=False, default=12.0)
    changeover_loss_hours = Column(Float, nullable=False, default=0.5)
    pattern_json = Column(
        JSON,
        nullable=False,
        default=lambda: ["Day", "Day", "Night", "Night", "Off", "Off", "Off", "Off"],
    )
    is_active = Column(Boolean, default=True)
    roster_epoch_date = Column(Date, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    site = relationship("Site")
    crews = relationship("Crew", back_populates="roster_template")


class FatigueRuleSet(Base):
    """Fatigue & compliance constraints enforced by the CP-SAT shift solver."""

    __tablename__ = "fatigue_rule_sets"

    rule_set_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    name = Column(String, nullable=False)
    max_consecutive_shifts = Column(Integer, nullable=False, default=4)
    max_consecutive_nights = Column(Integer, nullable=False, default=2)
    min_rest_hours_between_shifts = Column(Float, nullable=False, default=12.0)
    max_hours_per_rolling_week = Column(Float, nullable=False, default=60.0)
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    site = relationship("Site")


class Qualification(Base):
    """Equipment/safety certification or ticket required to operate a unit."""

    __tablename__ = "qualifications"

    qualification_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    equipment_type = Column(String, nullable=True)
    requires_renewal = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    site = relationship("Site")
    personnel_links = relationship("PersonnelQualification", back_populates="qualification")


class Crew(Base):
    """Operational crew/panel assigned to a RosterTemplate at a cycle offset."""

    __tablename__ = "crews"

    crew_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    name = Column(String, nullable=False)
    roster_template_id = Column(
        String, ForeignKey("roster_templates.template_id"), nullable=True
    )
    cycle_offset_days = Column(Integer, nullable=False, default=0)
    shift_supervisor = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    site = relationship("Site")
    roster_template = relationship("RosterTemplate", back_populates="crews")
    members = relationship("Personnel", back_populates="crew")


class Personnel(Base):
    """Mine operator, maintainer, or supervisor eligible for shift assignments."""

    __tablename__ = "personnel"

    personnel_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    employee_code = Column(String, nullable=False)
    full_name = Column(String, nullable=False)
    role = Column(String, nullable=False, default="Operator")
    crew_id = Column(String, ForeignKey("crews.crew_id"), nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    site = relationship("Site")
    crew = relationship("Crew", back_populates="members")
    qualifications = relationship("PersonnelQualification", back_populates="personnel")
    assignments = relationship("ShiftAssignment", back_populates="personnel")


class PersonnelQualification(Base):
    """Certification held by a Personnel member with optional expiry tracking."""

    __tablename__ = "personnel_qualifications"
    __table_args__ = (
        UniqueConstraint("personnel_id", "qualification_id", name="uq_pers_qual_pair"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    personnel_id = Column(String, ForeignKey("personnel.personnel_id"), nullable=False)
    qualification_id = Column(
        String, ForeignKey("qualifications.qualification_id"), nullable=False
    )
    issued_date = Column(DateTime, nullable=True)
    expiry_date = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)

    personnel = relationship("Personnel", back_populates="qualifications")
    qualification = relationship("Qualification", back_populates="personnel_links")


class EquipmentUnit(Base):
    """Physical machine/unit linked to a Resource fleet for crew rostering."""

    __tablename__ = "equipment_units"
    __table_args__ = (
        UniqueConstraint("site_id", "unit_code", name="uq_equip_site_unit_code"),
    )

    unit_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    resource_id = Column(String, ForeignKey("resources.resource_id"), nullable=False)
    unit_code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    required_qualification_id = Column(
        String, ForeignKey("qualifications.qualification_id"), nullable=True
    )
    min_operators_required = Column(Integer, nullable=False, default=1)
    rated_hours_per_shift = Column(Float, nullable=False, default=11.5)
    status = Column(String, nullable=False, default="Available")  # Available, Maintenance, Retired
    created_at = Column(DateTime, default=datetime.utcnow)

    site = relationship("Site")
    resource = relationship("Resource")
    required_qualification = relationship("Qualification")
    assignments = relationship("ShiftAssignment", back_populates="equipment_unit")


class LeaveAndMaintenanceWindow(Base):
    """Planned leave (personnel) or maintenance outage (equipment) interval."""

    __tablename__ = "leave_maintenance_windows"
    __table_args__ = (
        CheckConstraint("target_type IN ('personnel', 'equipment')", name="ck_leave_window_target_type"),
        CheckConstraint("end_datetime > start_datetime", name="ck_leave_window_valid_range"),
    )

    window_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    target_type = Column(String, nullable=False)  # "personnel" | "equipment"
    target_id = Column(String, nullable=False)
    start_datetime = Column(DateTime, nullable=False)
    end_datetime = Column(DateTime, nullable=False)
    reason = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    site = relationship("Site")


class ShiftAssignment(Base):
    """Solved or manual operator-to-equipment shift assignment per Period."""

    __tablename__ = "shift_assignments"
    __table_args__ = (
        Index("ix_shift_assign_site_period_unit", "site_id", "period_id", "equipment_unit_id"),
        Index("ix_shift_assignments_schedule_version_id", "schedule_version_id"),
        Index(
            "uq_shift_assign_ver_person_period",
            "schedule_version_id",
            "period_id",
            "personnel_id",
            unique=True,
            sqlite_where=(Column("personnel_id").isnot(None) & Column("schedule_version_id").isnot(None)),
            postgresql_where=(Column("personnel_id").isnot(None) & Column("schedule_version_id").isnot(None)),
        ),
        Index(
            "uq_shift_assign_legacy_person_period",
            "period_id",
            "personnel_id",
            unique=True,
            sqlite_where=(Column("personnel_id").isnot(None) & Column("schedule_version_id").is_(None)),
            postgresql_where=(Column("personnel_id").isnot(None) & Column("schedule_version_id").is_(None)),
        ),
        CheckConstraint("planned_productive_hours >= 0", name="ck_shift_assign_hours_nonneg"),
    )

    assignment_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    site_id = Column(String, ForeignKey("sites.site_id"), nullable=False)
    period_id = Column(String, ForeignKey("periods.period_id"), nullable=False)
    schedule_version_id = Column(
        String,
        ForeignKey(
            "schedule_versions.version_id",
            name="fk_shift_assignments_schedule_version_id",
            ondelete="CASCADE",
        ),
        nullable=True,
    )
    crew_id = Column(String, ForeignKey("crews.crew_id"), nullable=True)
    equipment_unit_id = Column(
        String, ForeignKey("equipment_units.unit_id"), nullable=False
    )
    personnel_id = Column(String, ForeignKey("personnel.personnel_id"), nullable=True)
    fatigue_rule_set_id = Column(String, ForeignKey("fatigue_rule_sets.rule_set_id"), nullable=True)
    role = Column(String, nullable=False, default="Operator")
    planned_productive_hours = Column(Float, nullable=False, default=0.0)
    status = Column(String, nullable=False, default="Assigned")  # Assigned, Unmanned, Maintenance
    conflict_flags = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    site = relationship("Site")
    period = relationship("Period")
    crew = relationship("Crew")
    equipment_unit = relationship("EquipmentUnit", back_populates="assignments")
    personnel = relationship("Personnel", back_populates="assignments")
