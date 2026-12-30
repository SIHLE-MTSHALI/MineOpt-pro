"""
Domain Model Package

Exports all active Release Candidate SQLAlchemy entity definitions so that
Base.metadata contains 100% of schema tables upon package import.
"""

from .models_core import AuditLog, Role, Site, User, UserSession, UserSiteAccess, user_roles
from .models_calendar import Calendar, Period
from .models_resource import (
    Activity,
    ActivityArea,
    MaterialType,
    QualityField,
    Resource,
    ResourcePeriodParameters,
)
from .models_flow import (
    ArcQualityObjective,
    FlowArc,
    FlowNetwork,
    FlowNode,
    StockpileConfig,
    TransportTimeModel,
    WashPlantConfig,
)
from .models_parcel import Parcel, ParcelMovement
from .models_wash_table import WashPlantOperatingPoint, WashTable, WashTableRow
from .models_processing import ProcessingCircuit
from .models_staged_stockpile import (
    BuildSpec,
    StagedPileState,
    StagedPileTransaction,
    StagedStockpileConfig,
)
from .models_scheduling import ScheduleVersion, Task
from .models_schedule_results import (
    DecisionExplanation,
    FlowResult,
    InventoryBalance,
    ObjectiveProfile,
    OptimizationJob,
    ScheduleRunRequest,
)
from .models_borehole import (
    Borehole3DTrace,
    BoreholeAssay,
    BoreholeCollar,
    BoreholeInterval,
    BoreholeSurvey,
)
from .models_block_model import Block, BlockModelDefinition, BlockModelRun
from .models_surface import CADAnnotation, CADString, RasterOverlay, Surface, SurfaceProperty
from .models_surface_history import ExcavationProgress, SurfaceComparison, SurfaceVersion
from .models_demand import CustomerOrder, DemandFulfillment, DemandSchedule
from .models_planning_horizon import HorizonTarget, PlanningHorizon
from .models_precedence import PrecedenceRule, PrecedenceTemplate
from .models_shift_scheduling import (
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
from .models_reconciliation import ActualProductionRecord, ReconciliationSnapshot
from .models_budget import MineBudgetScenario

__all__ = [
    # Core & Security
    "User",
    "Role",
    "UserSession",
    "UserSiteAccess",
    "AuditLog",
    "Site",
    "user_roles",
    # Calendar
    "Calendar",
    "Period",
    # Resource
    "MaterialType",
    "QualityField",
    "Activity",
    "ActivityArea",
    "Resource",
    "ResourcePeriodParameters",
    # Flow
    "FlowNetwork",
    "FlowNode",
    "FlowArc",
    "ArcQualityObjective",
    "TransportTimeModel",
    "StockpileConfig",
    "WashPlantConfig",
    # Parcel
    "Parcel",
    "ParcelMovement",
    "ProcessingCircuit",
    # Wash Table
    "WashTable",
    "WashTableRow",
    "WashPlantOperatingPoint",
    # Staged Stockpile
    "StagedStockpileConfig",
    "BuildSpec",
    "StagedPileState",
    "StagedPileTransaction",
    # Scheduling
    "ScheduleVersion",
    "Task",
    # Schedule Results
    "ScheduleRunRequest",
    "FlowResult",
    "InventoryBalance",
    "DecisionExplanation",
    "ObjectiveProfile",
    # Geology & Spatial
    "BoreholeCollar",
    "BoreholeSurvey",
    "BoreholeInterval",
    "BoreholeAssay",
    "Borehole3DTrace",
    "BlockModelDefinition",
    "Block",
    "BlockModelRun",
    "Surface",
    "SurfaceProperty",
    "CADString",
    "CADAnnotation",
    "RasterOverlay",
    "SurfaceVersion",
    "SurfaceComparison",
    "ExcavationProgress",
    # Demand, Horizons & Precedence
    "DemandSchedule",
    "CustomerOrder",
    "DemandFulfillment",
    "PlanningHorizon",
    "HorizonTarget",
    "PrecedenceRule",
    "PrecedenceTemplate",
    # Shift Scheduling & Workforce Rostering
    "RosterTemplate",
    "FatigueRuleSet",
    "Qualification",
    "Crew",
    "Personnel",
    "PersonnelQualification",
    "EquipmentUnit",
    "LeaveAndMaintenanceWindow",
    "ShiftAssignment",
    # Reconciliation
    "ActualProductionRecord",
    "ReconciliationSnapshot",
    # Budgeting & Economics
    "MineBudgetScenario",
    "OptimizationJob",
]
