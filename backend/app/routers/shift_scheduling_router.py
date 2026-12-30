"""
Shift Scheduling & Workforce Rostering API Router — Milestone 4 (Pillar 4).

Provides CRUD for customizable roster templates, fatigue rules, qualifications,
crews, personnel, equipment units, leave/maintenance windows, plus OR-Tools
CP-SAT solving and ResourcePeriodParameters capacity roll-up queries.
"""

from datetime import datetime, timezone
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from ..schemas.base import FiniteBaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain.models_calendar import Calendar, Period
from ..domain.models_resource import Resource, ResourcePeriodParameters
from ..domain.models_shift_scheduling import (
    Crew,
    EquipmentUnit,
    FatigueRuleSet,
    LeaveAndMaintenanceWindow,
    Personnel,
    PersonnelQualification,
    Qualification,
    RosterTemplate,
    ShiftAssignment,
)
from ..services.security import UserContext, get_current_user, scope_query_to_user_sites
from ..services.shift_scheduling_service import shift_scheduling_service

router = APIRouter(prefix="/shift-scheduling", tags=["Shift Scheduling"])


# =============================================================================
# Request / Response Schemas
# =============================================================================


class RosterTemplateCreate(FiniteBaseModel):
    site_id: str
    name: str = Field(..., min_length=1, max_length=120)
    description: Optional[str] = None
    shift_duration_hours: float = Field(12.0, gt=0, le=24)
    changeover_loss_hours: float = Field(0.5, ge=0, le=6)
    pattern: List[str] = Field(
        default_factory=lambda: ["Day", "Day", "Night", "Night", "Off", "Off", "Off", "Off"],
        min_length=1,
    )
    roster_epoch_date: Optional[str] = None
    is_active: bool = True


class FatigueRuleSetCreate(FiniteBaseModel):
    site_id: str
    name: str = Field(..., min_length=1, max_length=120)
    max_consecutive_shifts: int = Field(4, ge=1, le=30)
    max_consecutive_nights: int = Field(2, ge=1, le=30)
    min_rest_hours_between_shifts: float = Field(12.0, ge=0, le=48)
    max_hours_per_rolling_week: float = Field(60.0, ge=8, le=168)
    is_default: bool = True


class QualificationCreate(FiniteBaseModel):
    site_id: str
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)
    equipment_type: Optional[str] = None
    requires_renewal: bool = True


class CrewCreate(FiniteBaseModel):
    site_id: str
    name: str = Field(..., min_length=1, max_length=80)
    roster_template_id: Optional[str] = None
    cycle_offset_days: int = 0
    shift_supervisor: Optional[str] = None
    is_active: bool = True


class PersonnelCreate(FiniteBaseModel):
    site_id: str
    employee_code: str = Field(..., min_length=1, max_length=40)
    full_name: str = Field(..., min_length=1, max_length=120)
    role: str = "Operator"
    crew_id: Optional[str] = None
    is_active: bool = True


class AssignQualificationRequest(FiniteBaseModel):
    qualification_id: str
    issued_date: Optional[datetime] = None
    expiry_date: Optional[datetime] = None
    is_active: bool = True

    @model_validator(mode="after")
    def _validate_qualification_dates(self) -> "AssignQualificationRequest":
        if self.issued_date is None and self.expiry_date is None:
            raise ValueError(
                "Safety compliance requires at least an issued_date or expiry_date on personnel qualifications."
            )
        if self.issued_date is not None and self.expiry_date is not None:
            issued = (
                self.issued_date.astimezone(timezone.utc)
                if self.issued_date.tzinfo is not None
                else self.issued_date
            )
            expiry = (
                self.expiry_date.astimezone(timezone.utc)
                if self.expiry_date.tzinfo is not None
                else self.expiry_date
            )
            if (issued.tzinfo is None) != (expiry.tzinfo is None):
                issued = issued.replace(tzinfo=None)
                expiry = expiry.replace(tzinfo=None)
            if expiry < issued:
                raise ValueError("expiry_date cannot be earlier than issued_date.")
        return self


class EquipmentUnitCreate(FiniteBaseModel):
    site_id: str
    resource_id: str
    unit_code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)
    required_qualification_id: Optional[str] = None
    min_operators_required: int = Field(1, ge=1, le=10)
    rated_hours_per_shift: float = Field(11.5, gt=0, le=24)
    status: str = "Available"


class WindowCreate(FiniteBaseModel):
    site_id: str
    target_type: str = Field(..., pattern="^(personnel|equipment)$")
    target_id: str
    start_datetime: datetime
    end_datetime: datetime
    reason: Optional[str] = None


class SolveRosterRequest(FiniteBaseModel):
    site_id: str
    calendar_id: str
    schedule_version_id: Optional[str] = None
    fatigue_rule_set_id: Optional[str] = None
    respect_crew_rosters: bool = True
    persist: bool = True
    roll_up_capacity: bool = True
    time_limit_seconds: float = Field(10.0, gt=0.1, le=120.0)


class ReassignAssignmentRequest(FiniteBaseModel):
    personnel_id: str
    fatigue_rule_set_id: Optional[str] = None
    reason: Optional[str] = None


# =============================================================================
# CRUD Endpoints
# =============================================================================


@router.get("/roster-templates")
def list_roster_templates(
    site_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    q = scope_query_to_user_sites(
        db.query(RosterTemplate), RosterTemplate.site_id, current_user, site_id=site_id, db=db
    )
    rows = q.order_by(RosterTemplate.name.asc()).all()
    return [
        {
            "template_id": r.template_id,
            "site_id": r.site_id,
            "name": r.name,
            "description": r.description,
            "cycle_length_days": r.cycle_length_days,
            "shift_duration_hours": r.shift_duration_hours,
            "changeover_loss_hours": r.changeover_loss_hours,
            "pattern": r.pattern_json,
            "is_active": r.is_active,
        }
        for r in rows
    ]


@router.post("/roster-templates")
def create_roster_template(
    req: RosterTemplateCreate, db: Session = Depends(get_db)
):
    from datetime import date as _date
    from ..services.shift_scheduling_service import validate_roster_pattern

    try:
        validate_roster_pattern(req.pattern)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    epoch_d = None
    if req.roster_epoch_date:
        try:
            epoch_d = _date.fromisoformat(req.roster_epoch_date[:10])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid roster_epoch_date") from exc

    tpl = RosterTemplate(
        template_id=str(uuid.uuid4()),
        site_id=req.site_id,
        name=req.name,
        description=req.description,
        cycle_length_days=len(req.pattern),
        shift_duration_hours=req.shift_duration_hours,
        changeover_loss_hours=req.changeover_loss_hours,
        pattern_json=req.pattern,
        roster_epoch_date=epoch_d,
        is_active=req.is_active,
    )
    db.add(tpl)
    db.commit()
    db.refresh(tpl)
    return {
        "template_id": tpl.template_id,
        "site_id": tpl.site_id,
        "name": tpl.name,
        "description": tpl.description,
        "cycle_length_days": tpl.cycle_length_days,
        "shift_duration_hours": tpl.shift_duration_hours,
        "changeover_loss_hours": tpl.changeover_loss_hours,
        "pattern": tpl.pattern_json,
        "is_active": tpl.is_active,
    }


@router.get("/fatigue-rules")
def list_fatigue_rules(
    site_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    q = scope_query_to_user_sites(
        db.query(FatigueRuleSet), FatigueRuleSet.site_id, current_user, site_id=site_id, db=db
    )
    rows = q.order_by(FatigueRuleSet.name.asc()).all()
    return [
        {
            "rule_set_id": r.rule_set_id,
            "site_id": r.site_id,
            "name": r.name,
            "max_consecutive_shifts": r.max_consecutive_shifts,
            "max_consecutive_nights": r.max_consecutive_nights,
            "min_rest_hours_between_shifts": r.min_rest_hours_between_shifts,
            "max_hours_per_rolling_week": r.max_hours_per_rolling_week,
            "is_default": r.is_default,
        }
        for r in rows
    ]


@router.post("/fatigue-rules")
def create_fatigue_rule_set(
    req: FatigueRuleSetCreate, db: Session = Depends(get_db)
):
    if req.is_default:
        db.query(FatigueRuleSet).filter(
            FatigueRuleSet.site_id == req.site_id
        ).update({"is_default": False})
    rule = FatigueRuleSet(
        rule_set_id=str(uuid.uuid4()),
        site_id=req.site_id,
        name=req.name,
        max_consecutive_shifts=req.max_consecutive_shifts,
        max_consecutive_nights=req.max_consecutive_nights,
        min_rest_hours_between_shifts=req.min_rest_hours_between_shifts,
        max_hours_per_rolling_week=req.max_hours_per_rolling_week,
        is_default=req.is_default,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return {
        "rule_set_id": rule.rule_set_id,
        "site_id": rule.site_id,
        "name": rule.name,
        "max_consecutive_shifts": rule.max_consecutive_shifts,
        "max_consecutive_nights": rule.max_consecutive_nights,
        "min_rest_hours_between_shifts": rule.min_rest_hours_between_shifts,
        "max_hours_per_rolling_week": rule.max_hours_per_rolling_week,
        "is_default": rule.is_default,
    }


@router.get("/qualifications")
def list_qualifications(
    site_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    q = scope_query_to_user_sites(
        db.query(Qualification), Qualification.site_id, current_user, site_id=site_id, db=db
    )
    rows = q.order_by(Qualification.code.asc()).all()
    return [
        {
            "qualification_id": r.qualification_id,
            "site_id": r.site_id,
            "code": r.code,
            "name": r.name,
            "equipment_type": r.equipment_type,
            "requires_renewal": r.requires_renewal,
        }
        for r in rows
    ]


@router.post("/qualifications")
def create_qualification(
    req: QualificationCreate, db: Session = Depends(get_db)
):
    qual = Qualification(
        qualification_id=str(uuid.uuid4()),
        site_id=req.site_id,
        code=req.code,
        name=req.name,
        equipment_type=req.equipment_type,
        requires_renewal=req.requires_renewal,
    )
    db.add(qual)
    db.commit()
    db.refresh(qual)
    return {
        "qualification_id": qual.qualification_id,
        "site_id": qual.site_id,
        "code": qual.code,
        "name": qual.name,
        "equipment_type": qual.equipment_type,
        "requires_renewal": qual.requires_renewal,
    }


@router.get("/crews")
def list_crews(
    site_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    q = scope_query_to_user_sites(
        db.query(Crew), Crew.site_id, current_user, site_id=site_id, db=db
    )
    rows = q.order_by(Crew.name.asc()).all()
    return [
        {
            "crew_id": c.crew_id,
            "site_id": c.site_id,
            "name": c.name,
            "roster_template_id": c.roster_template_id,
            "cycle_offset_days": c.cycle_offset_days,
            "shift_supervisor": c.shift_supervisor,
            "is_active": c.is_active,
        }
        for c in rows
    ]


@router.post("/crews")
def create_crew(req: CrewCreate, db: Session = Depends(get_db)):
    crew = Crew(
        crew_id=str(uuid.uuid4()),
        site_id=req.site_id,
        name=req.name,
        roster_template_id=req.roster_template_id,
        cycle_offset_days=req.cycle_offset_days,
        shift_supervisor=req.shift_supervisor,
        is_active=req.is_active,
    )
    db.add(crew)
    db.commit()
    db.refresh(crew)
    return {
        "crew_id": crew.crew_id,
        "site_id": crew.site_id,
        "name": crew.name,
        "roster_template_id": crew.roster_template_id,
        "cycle_offset_days": crew.cycle_offset_days,
        "shift_supervisor": crew.shift_supervisor,
        "is_active": crew.is_active,
    }


@router.get("/personnel")
def list_personnel(
    site_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    q = scope_query_to_user_sites(
        db.query(Personnel), Personnel.site_id, current_user, site_id=site_id, db=db
    )
    people = q.order_by(Personnel.employee_code.asc()).all()
    out = []
    for p in people:
        out.append(
            {
                "personnel_id": p.personnel_id,
                "site_id": p.site_id,
                "employee_code": p.employee_code,
                "full_name": p.full_name,
                "role": p.role,
                "crew_id": p.crew_id,
                "is_active": p.is_active,
                "qualifications": [
                    {
                        "id": pq.id,
                        "qualification_id": pq.qualification_id,
                        "issued_date": pq.issued_date.isoformat()
                        if pq.issued_date
                        else None,
                        "expiry_date": pq.expiry_date.isoformat()
                        if pq.expiry_date
                        else None,
                        "is_active": pq.is_active,
                    }
                    for pq in p.qualifications
                ],
            }
        )
    return out


@router.post("/personnel")
def create_personnel(req: PersonnelCreate, db: Session = Depends(get_db)):
    person = Personnel(
        personnel_id=str(uuid.uuid4()),
        site_id=req.site_id,
        employee_code=req.employee_code,
        full_name=req.full_name,
        role=req.role,
        crew_id=req.crew_id,
        is_active=req.is_active,
    )
    db.add(person)
    db.commit()
    db.refresh(person)
    return {
        "personnel_id": person.personnel_id,
        "site_id": person.site_id,
        "employee_code": person.employee_code,
        "full_name": person.full_name,
        "role": person.role,
        "crew_id": person.crew_id,
        "is_active": person.is_active,
        "qualifications": [],
    }


@router.post("/personnel/{personnel_id}/qualifications")
def assign_qualification(
    personnel_id: str,
    req: AssignQualificationRequest,
    db: Session = Depends(get_db),
):
    person = (
        db.query(Personnel)
        .filter(Personnel.personnel_id == personnel_id)
        .first()
    )
    if not person:
        raise HTTPException(status_code=404, detail="Personnel member not found")
    qual = (
        db.query(Qualification)
        .filter(Qualification.qualification_id == req.qualification_id)
        .first()
    )
    if not qual:
        raise HTTPException(status_code=404, detail="Qualification not found")

    pq = PersonnelQualification(
        id=str(uuid.uuid4()),
        personnel_id=personnel_id,
        qualification_id=req.qualification_id,
        issued_date=req.issued_date,
        expiry_date=req.expiry_date,
        is_active=req.is_active,
    )
    db.add(pq)
    db.commit()
    db.refresh(pq)
    return {
        "id": pq.id,
        "personnel_id": pq.personnel_id,
        "qualification_id": pq.qualification_id,
        "issued_date": pq.issued_date.isoformat() if pq.issued_date else None,
        "expiry_date": pq.expiry_date.isoformat() if pq.expiry_date else None,
        "is_active": pq.is_active,
    }


@router.get("/equipment-units")
def list_equipment_units(
    site_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    q = scope_query_to_user_sites(
        db.query(EquipmentUnit), EquipmentUnit.site_id, current_user, site_id=site_id, db=db
    )
    units = q.order_by(EquipmentUnit.unit_code.asc()).all()
    return [
        {
            "unit_id": u.unit_id,
            "site_id": u.site_id,
            "resource_id": u.resource_id,
            "unit_code": u.unit_code,
            "name": u.name,
            "required_qualification_id": u.required_qualification_id,
            "min_operators_required": u.min_operators_required,
            "rated_hours_per_shift": u.rated_hours_per_shift,
            "status": u.status,
        }
        for u in units
    ]


@router.post("/equipment-units")
def create_equipment_unit(
    req: EquipmentUnitCreate, db: Session = Depends(get_db)
):
    res = (
        db.query(Resource)
        .filter(Resource.resource_id == req.resource_id)
        .first()
    )
    if not res:
        raise HTTPException(status_code=404, detail="Parent Resource fleet not found")
    unit = EquipmentUnit(
        unit_id=str(uuid.uuid4()),
        site_id=req.site_id,
        resource_id=req.resource_id,
        unit_code=req.unit_code,
        name=req.name,
        required_qualification_id=req.required_qualification_id,
        min_operators_required=req.min_operators_required,
        rated_hours_per_shift=req.rated_hours_per_shift,
        status=req.status,
    )
    db.add(unit)
    db.commit()
    db.refresh(unit)
    return {
        "unit_id": unit.unit_id,
        "site_id": unit.site_id,
        "resource_id": unit.resource_id,
        "unit_code": unit.unit_code,
        "name": unit.name,
        "required_qualification_id": unit.required_qualification_id,
        "min_operators_required": unit.min_operators_required,
        "rated_hours_per_shift": unit.rated_hours_per_shift,
        "status": unit.status,
    }


@router.get("/windows")
def list_windows(
    site_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    q = scope_query_to_user_sites(
        db.query(LeaveAndMaintenanceWindow),
        LeaveAndMaintenanceWindow.site_id,
        current_user,
        site_id=site_id,
        db=db,
    )
    rows = q.order_by(LeaveAndMaintenanceWindow.start_datetime.asc()).all()
    return [
        {
            "window_id": w.window_id,
            "site_id": w.site_id,
            "target_type": w.target_type,
            "target_id": w.target_id,
            "start_datetime": w.start_datetime.isoformat(),
            "end_datetime": w.end_datetime.isoformat(),
            "reason": w.reason,
        }
        for w in rows
    ]


@router.post("/windows")
def create_window(req: WindowCreate, db: Session = Depends(get_db)):
    if req.end_datetime <= req.start_datetime:
        raise HTTPException(
            status_code=400, detail="end_datetime must be after start_datetime"
        )
    win = LeaveAndMaintenanceWindow(
        window_id=str(uuid.uuid4()),
        site_id=req.site_id,
        target_type=req.target_type,
        target_id=req.target_id,
        start_datetime=req.start_datetime,
        end_datetime=req.end_datetime,
        reason=req.reason,
    )
    db.add(win)
    db.commit()
    db.refresh(win)
    return {
        "window_id": win.window_id,
        "site_id": win.site_id,
        "target_type": win.target_type,
        "target_id": win.target_id,
        "start_datetime": win.start_datetime.isoformat(),
        "end_datetime": win.end_datetime.isoformat(),
        "reason": win.reason,
    }


@router.delete("/windows/{window_id}")
def delete_window(window_id: str, db: Session = Depends(get_db)):
    win = (
        db.query(LeaveAndMaintenanceWindow)
        .filter(LeaveAndMaintenanceWindow.window_id == window_id)
        .first()
    )
    if not win:
        raise HTTPException(status_code=404, detail="Window not found")
    db.delete(win)
    db.commit()
    return {"deleted": True, "window_id": window_id}


# =============================================================================
# CP-SAT Solve & Roster Readback
# =============================================================================


@router.post("/solve")
def solve_shift_roster(req: SolveRosterRequest, db: Session = Depends(get_db)):
    cal = (
        db.query(Calendar)
        .filter(Calendar.calendar_id == req.calendar_id, Calendar.site_id == req.site_id)
        .first()
    )
    if not cal:
        raise HTTPException(status_code=404, detail="Calendar not found for site")

    from ..services.job_manager import JobConflictError, job_manager
    try:
        if req.schedule_version_id and req.persist:
            from ..domain.models_scheduling import ScheduleVersion

            sv = (
                db.query(ScheduleVersion)
                .filter(
                    ScheduleVersion.version_id == req.schedule_version_id,
                    ScheduleVersion.site_id == req.site_id,
                )
                .first()
            )
            if sv is None:
                raise ValueError(
                    f"INVALID_SCHEDULE_VERSION: Schedule version '{req.schedule_version_id}' not found for site '{req.site_id}'."
                )
            if (sv.status or "").strip().lower() in {"published", "archived"}:
                raise PermissionError(
                    f"Schedule version '{sv.name}' is {sv.status} and immutable; fork a Draft before modifying shifts."
                )
            result = job_manager.run_fenced_sync(
                db,
                req.site_id,
                req.schedule_version_id,
                job_type="shift_roster",
                runner_fn=lambda _cc, _hook: shift_scheduling_service.solve_roster(
                    db=db,
                    site_id=req.site_id,
                    calendar_id=req.calendar_id,
                    schedule_version_id=req.schedule_version_id,
                    fatigue_rule_set_id=req.fatigue_rule_set_id,
                    respect_crew_rosters=req.respect_crew_rosters,
                    persist=req.persist,
                    roll_up_capacity=req.roll_up_capacity,
                    time_limit_seconds=req.time_limit_seconds,
                    commit=False,
                    skip_active_job_check=True,
                ),
            )
        else:
            result = shift_scheduling_service.solve_roster(
                db=db,
                site_id=req.site_id,
                calendar_id=req.calendar_id,
                schedule_version_id=req.schedule_version_id,
                fatigue_rule_set_id=req.fatigue_rule_set_id,
                respect_crew_rosters=req.respect_crew_rosters,
                persist=req.persist,
                roll_up_capacity=req.roll_up_capacity,
                time_limit_seconds=req.time_limit_seconds,
            )
    except (PermissionError, JobConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not result.get("solved", True):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.get("/roster/{site_id}")
def get_site_roster_overview(
    site_id: str,
    calendar_id: Optional[str] = Query(default=None),
    schedule_version_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(get_current_user),
):
    templates = list_roster_templates(site_id=site_id, db=db, current_user=current_user)
    fatigue_rules = list_fatigue_rules(site_id=site_id, db=db, current_user=current_user)
    qualifications = list_qualifications(site_id=site_id, db=db, current_user=current_user)
    crews = list_crews(site_id=site_id, db=db, current_user=current_user)
    personnel = list_personnel(site_id=site_id, db=db, current_user=current_user)
    equipment_units = list_equipment_units(site_id=site_id, db=db, current_user=current_user)
    windows = list_windows(site_id=site_id, db=db, current_user=current_user)
    resources = (
        db.query(Resource)
        .filter(Resource.site_id == site_id)
        .order_by(Resource.name.asc())
        .all()
    )

    if calendar_id:
        cal_chk = (
            db.query(Calendar)
            .filter(Calendar.calendar_id == calendar_id, Calendar.site_id == site_id)
            .first()
        )
        if cal_chk is None:
            raise HTTPException(status_code=404, detail="Calendar not found for site")
        periods = (
            db.query(Period)
            .filter(Period.calendar_id == calendar_id)
            .order_by(Period.start_datetime.asc())
            .all()
        )
    else:
        from ..services.calendar_service import get_default_calendar

        first_cal = get_default_calendar(db, site_id)
        calendar_id = first_cal.calendar_id if first_cal else None
        periods = (
            db.query(Period)
            .filter(Period.calendar_id == calendar_id)
            .order_by(Period.start_datetime.asc())
            .all()
            if calendar_id
            else []
        )

    from ..services.time_contract import resolve_site_timezone

    cal_tz = resolve_site_timezone(db, site_id, calendar_id=calendar_id) if calendar_id else "UTC"
    if periods:
        _utc_max = datetime.max.replace(tzinfo=timezone.utc)
        periods.sort(
            key=lambda p: (
                shift_scheduling_service.period_utc_interval(p, cal_tz)[0] or _utc_max,
                p.period_id,
            )
        )

    period_ids = [p.period_id for p in periods]
    assignments_q = db.query(ShiftAssignment).filter(ShiftAssignment.site_id == site_id)
    if schedule_version_id is not None:
        from ..domain.models_scheduling import ScheduleVersion

        sv_chk = (
            db.query(ScheduleVersion)
            .filter(
                ScheduleVersion.version_id == schedule_version_id,
                ScheduleVersion.site_id == site_id,
            )
            .first()
        )
        if sv_chk is None:
            raise HTTPException(status_code=404, detail="Schedule version not found for site")
        assignments_q = assignments_q.filter(ShiftAssignment.schedule_version_id == schedule_version_id)
    else:
        # W43-R3-M3: Default to legacy untagged site-level rows (never mix versions + NULL together).
        assignments_q = assignments_q.filter(ShiftAssignment.schedule_version_id.is_(None))
    if period_ids:
        assignments_q = assignments_q.filter(ShiftAssignment.period_id.in_(period_ids))
        assignments = assignments_q.all()
    else:
        assignments = []

    res_ids = [r.resource_id for r in resources]
    capacity_rollup = []
    if res_ids and period_ids:
        res_name_map = {r.resource_id: r.name for r in resources}
        per_map = {p.period_id: p for p in periods}
        if schedule_version_id is not None:
            # W43-R3-H1: Compute version-scoped capacity read-only from this version's assignments
            # rather than reading shared ResourcePeriodParameters potentially written by another version.
            units_all = (
                db.query(EquipmentUnit)
                .filter(EquipmentUnit.site_id == site_id, EquipmentUnit.status != "Retired")
                .all()
            )
            unit_to_res = {u.unit_id: u.resource_id for u in units_all}
            units_by_res_ov: dict = {}
            for u in units_all:
                units_by_res_ov.setdefault(u.resource_id, []).append(u)
            manned_by_rpu: dict = {}
            for a in assignments:
                if a.status != "Assigned":
                    continue
                rid = unit_to_res.get(a.equipment_unit_id)
                if not rid:
                    continue
                key = (rid, a.period_id, a.equipment_unit_id)
                manned_by_rpu[key] = max(manned_by_rpu.get(key, 0.0), float(a.planned_productive_hours or 0.0))
            manned_by_rp: dict = {}
            for (rid, pid, _uid), hrs in manned_by_rpu.items():
                manned_by_rp[(rid, pid)] = manned_by_rp.get((rid, pid), 0.0) + hrs
            # Emit 0.0 availability for unmanned shift-scale resource-periods (matching solve_roster, incl. 25h DST fall-back).
            for rid in sorted(units_by_res_ov.keys()):
                for p_obj in periods:
                    is_shift, p_dur = shift_scheduling_service.classify_shift_scale_period(p_obj, cal_tz)
                    if not is_shift:
                        continue
                    fleet_cap = sum(
                        max(0.0, min(float(u.rated_hours_per_shift or p_dur), p_dur))
                        for u in units_by_res_ov[rid]
                    )
                    manned_hrs = manned_by_rp.get((rid, p_obj.period_id), 0.0)
                    avail = round(min(1.0, max(0.0, manned_hrs / fleet_cap)), 4) if fleet_cap > 0 else 0.0
                    capacity_rollup.append(
                        {
                            "resource_id": rid,
                            "resource_name": res_name_map.get(rid, rid),
                            "period_id": p_obj.period_id,
                            "period_name": p_obj.name,
                            "availability_fraction": avail,
                            "notes": f"Version-scoped ({schedule_version_id[:8]}): {manned_hrs:.2f}h / {fleet_cap:.2f}h manned",
                        }
                    )
        else:
            params = (
                db.query(ResourcePeriodParameters)
                .filter(
                    ResourcePeriodParameters.resource_id.in_(res_ids),
                    ResourcePeriodParameters.period_id.in_(period_ids),
                )
                .all()
            )
            for rp in params:
                p_obj = per_map.get(rp.period_id)
                capacity_rollup.append(
                    {
                        "resource_id": rp.resource_id,
                        "resource_name": res_name_map.get(rp.resource_id, rp.resource_id),
                        "period_id": rp.period_id,
                        "period_name": p_obj.name if p_obj else rp.period_id,
                        "availability_fraction": rp.availability_fraction,
                        "notes": rp.notes,
                    }
                )

    return {
        "site_id": site_id,
        "calendar_id": calendar_id,
        "resources": [
            {
                "resource_id": r.resource_id,
                "name": r.name,
                "resource_type": r.resource_type,
                "base_rate": r.base_rate,
                "base_rate_units": r.base_rate_units,
            }
            for r in resources
        ],
        "periods": [
            {
                "period_id": p.period_id,
                "name": p.name,
                "start_datetime": p.start_datetime.isoformat(),
                "end_datetime": p.end_datetime.isoformat(),
                "duration_hours": p.calculated_duration_hours,
                "group_shift": p.group_shift,
                "group_day": p.group_day,
                "is_working_period": p.is_working_period,
                "is_maintenance_window": p.is_maintenance_window,
            }
            for p in periods
        ],
        "templates": templates,
        "fatigue_rules": fatigue_rules,
        "qualifications": qualifications,
        "crews": crews,
        "personnel": personnel,
        "equipment_units": equipment_units,
        "windows": windows,
        "assignments": [
            {
                "assignment_id": a.assignment_id,
                "period_id": a.period_id,
                "schedule_version_id": a.schedule_version_id,
                "crew_id": a.crew_id,
                "equipment_unit_id": a.equipment_unit_id,
                "personnel_id": a.personnel_id,
                "role": a.role,
                "planned_productive_hours": a.planned_productive_hours,
                "status": a.status,
                "conflict_flags": a.conflict_flags or [],
            }
            for a in assignments
        ],
        "capacity_rollup": capacity_rollup,
    }


@router.put("/assignments/{assignment_id}/reassign")
def reassign_shift_assignment(
    assignment_id: str,
    req: ReassignAssignmentRequest,
    db: Session = Depends(get_db),
):
    """Reassign a manned shift assignment enforcing full-window eligibility, roster, leave & fatigue (SHIFT-03)."""
    from ..services.shift_scheduling_service import ShiftSchedulingService

    assignment = (
        db.query(ShiftAssignment)
        .filter(ShiftAssignment.assignment_id == assignment_id)
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=404, detail="Shift assignment not found")
    if assignment.schedule_version_id:
        from ..domain.models_scheduling import ScheduleVersion
        from ..services.job_manager import JobConflictError, job_manager

        sv = (
            db.query(ScheduleVersion)
            .filter(ScheduleVersion.version_id == assignment.schedule_version_id)
            .first()
        )
        if sv and (sv.status or "").strip().lower() in {"published", "archived"}:
            raise HTTPException(
                status_code=409,
                detail=f"Schedule version '{sv.name}' is {sv.status} and immutable; fork a Draft before reassigning shifts.",
            )
        try:
            job_manager.ensure_no_active_job(db, assignment.schedule_version_id)
        except JobConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    target = (
        db.query(Personnel)
        .filter(Personnel.personnel_id == req.personnel_id)
        .first()
    )
    if not target:
        raise HTTPException(status_code=404, detail="Target personnel not found")
    if target.site_id != assignment.site_id:
        raise HTTPException(
            status_code=400, detail="Target personnel belongs to a different site"
        )

    period = db.query(Period).filter(Period.period_id == assignment.period_id).first()
    if not period:
        raise HTTPException(status_code=404, detail="Assignment period not found")
    unit = (
        db.query(EquipmentUnit)
        .filter(EquipmentUnit.unit_id == assignment.equipment_unit_id)
        .first()
    )

    svc = ShiftSchedulingService()
    eff_rule_set_id = req.fatigue_rule_set_id or getattr(assignment, "fatigue_rule_set_id", None)
    try:
        violations = svc.validate_assignment_candidate(
            db=db,
            site_id=assignment.site_id,
            period=period,
            unit=unit,
            person=target,
            exclude_assignment_id=assignment_id,
            fatigue_rule_set_id=eff_rule_set_id,
            schedule_version_id=assignment.schedule_version_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if violations:
        raise HTTPException(
            status_code=409,
            detail="; ".join(violations),
        )

    assignment.personnel_id = req.personnel_id
    assignment.crew_id = target.crew_id
    if eff_rule_set_id:
        assignment.fatigue_rule_set_id = eff_rule_set_id
    assignment.status = "Assigned"
    assignment.conflict_flags = []
    if unit and period:
        p_hrs = max(0.0, float(period.calculated_duration_hours or 0.0))
        changeover = 0.5
        if target.crew_id:
            crew = db.query(Crew).filter(Crew.crew_id == target.crew_id).first()
            if crew and crew.roster_template_id:
                tpl = db.query(RosterTemplate).filter(RosterTemplate.template_id == crew.roster_template_id).first()
                if tpl is not None:
                    changeover = float(tpl.changeover_loss_hours or 0.0)
        assignment.planned_productive_hours = round(
            max(0.0, min(float(unit.rated_hours_per_shift or p_hrs), max(0.0, p_hrs - changeover), p_hrs)),
            4,
        )
    db.flush()
    # SIX-11 / W43-R3-H1: Only update shared ResourcePeriodParameters for legacy site-level assignments.
    if unit and period and assignment.schedule_version_id is None:
        svc.recompute_resource_period_availability(
            db=db,
            site_id=assignment.site_id,
            resource_id=unit.resource_id,
            period=period,
            note_prefix="Shift reassign roll-up",
            schedule_version_id=None,
        )
    db.commit()
    db.refresh(assignment)
    return {
        "assignment_id": assignment.assignment_id,
        "personnel_id": assignment.personnel_id,
        "crew_id": assignment.crew_id,
        "fatigue_rule_set_id": getattr(assignment, "fatigue_rule_set_id", None),
        "personnel_name": target.full_name,
        "planned_productive_hours": assignment.planned_productive_hours,
        "warnings": [],
    }
