"""
Report Generator Service - Section 4.6 of Enterprise Specification

Comprehensive reporting service providing:
- Template-based report building
- Data aggregation from schedule results
- Multiple export formats (JSON, CSV, PDF-ready)
- Standard report pack for mining operations
"""

from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy.orm import Session
from dataclasses import dataclass, asdict
from datetime import datetime, date
import json
import csv
import html
import io
import uuid

from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_calendar import Period
from ..domain.models_flow import FlowNode, FlowNetwork
from ..domain.models_reconciliation import ActualProductionRecord
from ..domain.models_resource import Resource, Activity, ActivityArea
from ..domain.models_schedule_results import FlowResult, InventoryBalance
from ..domain.models_wash_table import WashPlantOperatingPoint
from .report_branding import REPORT_BRAND_CSS, render_brand_footer, render_brand_header


def _esc(val: Any) -> str:
    """HTML-escape dynamic strings before embedding in HTML/CSS templates."""
    if val is None:
        return ""
    return html.escape(str(val), quote=True)


def _safe_weasyprint_url_fetcher(url: str, *args, **kwargs):
    """Block all external/local URL resolution (file://, http://, https://) in WeasyPrint."""
    raise ValueError(f"Blocked external or local URL fetch during PDF export: {url}")


@dataclass
class ReportMetadata:
    """Metadata for a generated report."""
    report_id: str
    report_type: str
    title: str
    generated_at: str
    schedule_version_id: Optional[str]
    period_range: Optional[str]
    site_name: Optional[str]


@dataclass
class ReportSection:
    """A section within a report."""
    section_id: str
    title: str
    content_type: str  # table, summary, chart_data
    data: Any


@dataclass
class GeneratedReport:
    """A complete generated report."""
    metadata: ReportMetadata
    sections: List[ReportSection]
    summary: Dict[str, Any]


class ReportGeneratorService:
    """
    Generates standardized reports from schedule data.
    
    Reports:
    - Daily Plan Summary
    - Shift Plan
    - Equipment Utilisation
    - Production by Seam/Material
    - Haulage Routes
    - Stockpile Balances
    - Plant Performance
    - Quality Compliance
    - Planned vs Actual
    """
    
    def __init__(self, db: Session):
        self.db = db
    
    # -------------------------------------------------------------------------
    # Core Report Generation
    # -------------------------------------------------------------------------
    
    def generate_report(
        self,
        report_type: str,
        schedule_version_id: str,
        period_ids: List[str] = None,
        options: Dict = None
    ) -> GeneratedReport:
        """
        Generate a report of the specified type.
        
        Available types:
        - daily_summary
        - shift_plan
        - equipment_utilisation
        - production_by_material
        - haulage_routes
        - stockpile_balance
        - plant_performance
        - quality_compliance
        - planned_vs_actual
        """
        options = options or {}
        
        report_generators = {
            'daily_summary': self._generate_daily_summary,
            'shift_plan': self._generate_shift_plan,
            'equipment_utilisation': self._generate_equipment_utilisation,
            'production_by_material': self._generate_production_by_material,
            'haulage_routes': self._generate_haulage_routes,
            'stockpile_balance': self._generate_stockpile_balance,
            'plant_performance': self._generate_plant_performance,
            'quality_compliance': self._generate_quality_compliance,
            'planned_vs_actual': self._generate_planned_vs_actual,
        }
        
        generator = report_generators.get(report_type)
        if not generator:
            return self._generate_empty_report(report_type, schedule_version_id)
        
        return generator(schedule_version_id, period_ids, options)
    
    def generate_full_pack(
        self,
        schedule_version_id: str,
        period_ids: List[str] = None
    ) -> List[GeneratedReport]:
        """Generate all standard reports as a pack."""
        report_types = [
            'daily_summary',
            'equipment_utilisation',
            'production_by_material',
            'stockpile_balance',
            'plant_performance',
            'quality_compliance'
        ]
        
        reports = []
        for rtype in report_types:
            try:
                report = self.generate_report(rtype, schedule_version_id, period_ids)
                reports.append(report)
            except Exception as e:
                # Add error placeholder
                reports.append(self._generate_error_report(rtype, str(e)))
        
        return reports
    
    # -------------------------------------------------------------------------
    # Daily Summary Report
    # -------------------------------------------------------------------------
    
    def _generate_daily_summary(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate daily plan summary report."""
        schedule = self._get_schedule(schedule_version_id)
        
        # Get tasks for periods
        task_query = self.db.query(Task)\
            .filter(Task.schedule_version_id == schedule_version_id)
        if period_ids:
            task_query = task_query.filter(Task.period_id.in_(period_ids))
        tasks = task_query.all()
        
        # Aggregate by activity
        activity_summary = {}
        total_tonnes = 0
        
        for task in tasks:
            activity_name = (task.activity.name if task.activity else None) or task.task_type or 'Unknown'
            if activity_name not in activity_summary:
                activity_summary[activity_name] = {
                    'activity': activity_name,
                    'total_tonnes': 0,
                    'task_count': 0,
                    'resources': set()
                }
            activity_summary[activity_name]['total_tonnes'] += task.planned_quantity or 0
            activity_summary[activity_name]['task_count'] += 1
            if task.resource_id:
                activity_summary[activity_name]['resources'].add(task.resource_id)
            total_tonnes += task.planned_quantity or 0
        
        # Convert sets to counts
        activity_data = []
        for k, v in activity_summary.items():
            activity_data.append({
                'activity': v['activity'],
                'total_tonnes': round(v['total_tonnes'], 0),
                'task_count': v['task_count'],
                'resource_count': len(v['resources'])
            })
        
        sections = [
            ReportSection(
                section_id='activity_summary',
                title='Activity Summary',
                content_type='table',
                data=activity_data
            )
        ]
        
        metadata = self._create_metadata(
            'daily_summary', 'Daily Plan Summary', schedule_version_id
        )
        
        return GeneratedReport(
            metadata=metadata,
            sections=sections,
            summary={
                'total_tonnes': round(total_tonnes, 0),
                'total_tasks': len(tasks),
                'activities': len(activity_summary)
            }
        )
    
    # -------------------------------------------------------------------------
    # Shift Plan Report
    # -------------------------------------------------------------------------
    
    def _generate_shift_plan(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate shift-level plan document."""
        task_query = self.db.query(Task)\
            .filter(Task.schedule_version_id == schedule_version_id)\
            .order_by(Task.period_id, Task.start_datetime)
        
        if period_ids:
            task_query = task_query.filter(Task.period_id.in_(period_ids))
        
        tasks = task_query.all()
        
        # Group by period (shift)
        shifts = {}
        for task in tasks:
            period_id = task.period_id
            if period_id not in shifts:
                shifts[period_id] = []
            shifts[period_id].append({
                'resource': task.resource_id,
                'activity': (task.activity.name if task.activity else None) or task.task_type,
                'area': task.activity_area_id,
                'destination': task.to_node_id,
                'tonnes': round(task.planned_quantity or 0, 0),
                'start_time': task.start_datetime.isoformat() if task.start_datetime else None,
                'duration': task.duration_hours
            })
        
        sections = [
            ReportSection(
                section_id=f'shift_{pid}',
                title=f'Shift: {pid}',
                content_type='table',
                data=task_list
            )
            for pid, task_list in shifts.items()
        ]
        
        metadata = self._create_metadata(
            'shift_plan', 'Shift Plan', schedule_version_id
        )
        
        return GeneratedReport(
            metadata=metadata,
            sections=sections,
            summary={'shift_count': len(shifts), 'total_tasks': len(tasks)}
        )
    
    # -------------------------------------------------------------------------
    # Equipment Utilisation Report
    # -------------------------------------------------------------------------
    
    def _generate_equipment_utilisation(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate equipment utilisation report."""
        version = self._get_schedule(schedule_version_id)
        if not version:
            return self._generate_error_report('equipment_utilisation', 'Schedule version not found')

        from .time_contract import elapsed_hours_between, resolve_site_timezone

        task_query = self.db.query(Task)\
            .filter(Task.schedule_version_id == schedule_version_id)
        if period_ids:
            task_query = task_query.filter(Task.period_id.in_(period_ids))
        tasks = task_query.all()
        
        # Aggregate by resource
        resource_stats = {}
        for task in tasks:
            rid = task.resource_id or 'Unassigned'
            if rid not in resource_stats:
                resource_stats[rid] = {
                    'resource_id': rid,
                    'scheduled_hours': 0.0,
                    'total_tonnes': 0.0,
                    'task_count': 0
                }
            resource_stats[rid]['scheduled_hours'] += float(task.duration_hours or 0.0)
            resource_stats[rid]['total_tonnes'] += float(task.planned_quantity or 0.0)
            resource_stats[rid]['task_count'] += 1
        
        # Calculate utilisation from actual site-scoped Period effective_working_hours (never invent 12h/100%)
        from ..domain.models_calendar import Calendar

        pids = list(dict.fromkeys(period_ids)) if period_ids else list({t.period_id for t in tasks if t.period_id})
        shift_hours = 0.0
        non_working_period_count = 0
        if pids:
            p_rows = (
                self.db.query(Period)
                .join(Calendar, Period.calendar_id == Calendar.calendar_id)
                .filter(Period.period_id.in_(pids), Calendar.site_id == version.site_id)
                .all()
            )
            tz_by_cal: Dict[str, str] = {}
            for p_row in p_rows:
                if not p_row.is_working_period or p_row.is_maintenance_window:
                    non_working_period_count += 1
                    continue
                if p_row.calendar_id not in tz_by_cal:
                    tz_by_cal[p_row.calendar_id] = resolve_site_timezone(
                        self.db, version.site_id, calendar_id=p_row.calendar_id
                    )
                cal_tz = tz_by_cal[p_row.calendar_id]
                if p_row.duration_hours is not None and float(p_row.duration_hours) > 0.0:
                    dur_h = float(p_row.duration_hours)
                elif p_row.start_datetime and p_row.end_datetime:
                    try:
                        dur_h = max(0.0, elapsed_hours_between(p_row.start_datetime, p_row.end_datetime, cal_tz))
                    except ValueError:
                        dur_h = max(0.0, (p_row.end_datetime - p_row.start_datetime).total_seconds() / 3600.0)
                else:
                    dur_h = 0.0
                if p_row.working_hours is not None:
                    eff_h = max(0.0, min(float(p_row.working_hours), dur_h))
                else:
                    eff_h = dur_h
                if eff_h <= 0.0:
                    non_working_period_count += 1
                else:
                    shift_hours += eff_h

        resource_data = []
        for rs in resource_stats.values():
            utilisation: Optional[float] = (
                round(rs['scheduled_hours'] / shift_hours * 100.0, 1)
                if shift_hours > 0.0
                else None
            )
            resource_data.append({
                'resource': rs['resource_id'],
                'scheduled_hours': round(rs['scheduled_hours'], 1),
                'effective_available_hours': round(shift_hours, 1),
                'total_tonnes': round(rs['total_tonnes'], 0),
                'task_count': rs['task_count'],
                'utilisation_pct': utilisation,
            })
        
        sections = [
            ReportSection(
                section_id='equipment_utilisation',
                title='Equipment Utilisation',
                content_type='table',
                data=resource_data
            )
        ]
        
        valid_utils = [r['utilisation_pct'] for r in resource_data if r['utilisation_pct'] is not None]
        avg_utilisation: Optional[float] = (
            round(sum(valid_utils) / len(valid_utils), 1) if valid_utils else None
        )
        
        return GeneratedReport(
            metadata=self._create_metadata('equipment_utilisation', 'Equipment Utilisation Report', schedule_version_id),
            sections=sections,
            summary={
                'resource_count': len(resource_stats),
                'effective_available_hours': round(shift_hours, 1),
                'non_working_periods': non_working_period_count,
                'average_utilisation': avg_utilisation,
            }
        )
    
    # -------------------------------------------------------------------------
    # Production by Material Report
    # -------------------------------------------------------------------------
    
    def _generate_production_by_material(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate production breakdown by material/seam."""
        flow_query = self.db.query(FlowResult)\
            .filter(FlowResult.schedule_version_id == schedule_version_id)
        if period_ids:
            flow_query = flow_query.filter(FlowResult.period_id.in_(period_ids))
        flows = flow_query.all()
        
        material_stats = {}
        for flow in flows:
            mat = flow.material_type_id or 'Unknown'
            if mat not in material_stats:
                material_stats[mat] = {
                    'material_type': mat,
                    'total_tonnes': 0,
                    'flow_count': 0,
                    'quality_sum': {},
                    'quality_weight': 0
                }
            material_stats[mat]['total_tonnes'] += flow.tonnes
            material_stats[mat]['flow_count'] += 1
            
            # Accumulate quality for weighted average
            if flow.quality_vector:
                for k, v in flow.quality_vector.items():
                    if k not in material_stats[mat]['quality_sum']:
                        material_stats[mat]['quality_sum'][k] = 0
                    material_stats[mat]['quality_sum'][k] += v * flow.tonnes
                material_stats[mat]['quality_weight'] += flow.tonnes
        
        # Calculate weighted average qualities
        material_data = []
        for ms in material_stats.values():
            avg_quality = {}
            if ms['quality_weight'] > 0:
                for k, v in ms['quality_sum'].items():
                    avg_quality[k] = round(v / ms['quality_weight'], 2)
            material_data.append({
                'material_type': ms['material_type'],
                'total_tonnes': round(ms['total_tonnes'], 0),
                'flow_count': ms['flow_count'],
                'avg_quality': avg_quality
            })
        
        return GeneratedReport(
            metadata=self._create_metadata('production_by_material', 'Production by Material', schedule_version_id),
            sections=[ReportSection('material_breakdown', 'Material Breakdown', 'table', material_data)],
            summary={'material_types': len(material_stats), 'total_tonnes': sum(m['total_tonnes'] for m in material_data)}
        )
    
    # -------------------------------------------------------------------------
    # Haulage Routes Report
    # -------------------------------------------------------------------------
    
    def _generate_haulage_routes(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate haulage route tonnes report."""
        flow_query = self.db.query(FlowResult)\
            .filter(FlowResult.schedule_version_id == schedule_version_id)
        if period_ids:
            flow_query = flow_query.filter(FlowResult.period_id.in_(period_ids))
        flows = flow_query.all()
        
        route_stats = {}
        for flow in flows:
            route_key = f"{flow.from_node_id} → {flow.to_node_id}"
            if route_key not in route_stats:
                route_stats[route_key] = {
                    'route': route_key,
                    'from_node': flow.from_node_id,
                    'to_node': flow.to_node_id,
                    'total_tonnes': 0,
                    'trip_count': 0
                }
            route_stats[route_key]['total_tonnes'] += flow.tonnes
            route_stats[route_key]['trip_count'] += 1
        
        route_data = sorted(route_stats.values(), key=lambda x: -x['total_tonnes'])
        
        return GeneratedReport(
            metadata=self._create_metadata('haulage_routes', 'Haulage Routes Report', schedule_version_id),
            sections=[ReportSection('routes', 'Haulage Routes', 'table', route_data)],
            summary={'route_count': len(route_stats), 'total_tonnes': sum(r['total_tonnes'] for r in route_data)}
        )
    
    # -------------------------------------------------------------------------
    # Stockpile Balance Report
    # -------------------------------------------------------------------------
    
    def _generate_stockpile_balance(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate ROM and product stockpile balance report."""
        balance_query = self.db.query(InventoryBalance)\
            .filter(InventoryBalance.schedule_version_id == schedule_version_id)
        if period_ids:
            balance_query = balance_query.filter(InventoryBalance.period_id.in_(period_ids))
        balance_query = balance_query.order_by(InventoryBalance.node_id, InventoryBalance.period_id)
        balances = balance_query.all()
        
        # Group by stockpile
        stockpile_data = {}
        for bal in balances:
            nid = bal.node_id
            if nid not in stockpile_data:
                stockpile_data[nid] = []
            stockpile_data[nid].append({
                'period': bal.period_id,
                'opening': round(bal.opening_tonnes, 0),
                'additions': round(bal.additions_tonnes, 0),
                'reclaim': round(bal.reclaim_tonnes, 0),
                'closing': round(bal.closing_tonnes, 0)
            })
        
        sections = [
            ReportSection(
                section_id=f'stockpile_{nid}',
                title=f'Stockpile: {nid}',
                content_type='table',
                data=periods
            )
            for nid, periods in stockpile_data.items()
        ]
        
        return GeneratedReport(
            metadata=self._create_metadata('stockpile_balance', 'Stockpile Balance Report', schedule_version_id),
            sections=sections,
            summary={'stockpile_count': len(stockpile_data)}
        )
    
    # -------------------------------------------------------------------------
    # Plant Performance Report
    # -------------------------------------------------------------------------
    
    def _generate_plant_performance(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate wash plant performance report."""
        op_query = self.db.query(WashPlantOperatingPoint)\
            .filter(WashPlantOperatingPoint.schedule_version_id == schedule_version_id)
        if period_ids:
            op_query = op_query.filter(WashPlantOperatingPoint.period_id.in_(period_ids))
        ops = op_query.all()
        
        plant_data = []
        total_feed = 0
        total_product = 0
        
        for op in ops:
            plant_data.append({
                'period': op.period_id,
                'plant': op.plant_node_id,
                'feed_tonnes': round(op.feed_tonnes, 0),
                'product_tonnes': round(op.product_tonnes, 0),
                'reject_tonnes': round(op.reject_tonnes, 0),
                'yield_pct': round(op.yield_fraction * 100, 1),
                'cutpoint': op.selected_rd_cutpoint,
                'mode': op.cutpoint_selection_mode
            })
            total_feed += op.feed_tonnes
            total_product += op.product_tonnes
        
        avg_yield = (total_product / total_feed * 100) if total_feed > 0 else 0
        
        return GeneratedReport(
            metadata=self._create_metadata('plant_performance', 'Plant Performance Report', schedule_version_id),
            sections=[ReportSection('plant_ops', 'Plant Operations', 'table', plant_data)],
            summary={
                'total_feed': round(total_feed, 0),
                'total_product': round(total_product, 0),
                'average_yield': round(avg_yield, 1)
            }
        )
    
    # -------------------------------------------------------------------------
    # Quality Compliance Report
    # -------------------------------------------------------------------------
    
    def _generate_quality_compliance(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate quality compliance report."""
        op_query = self.db.query(WashPlantOperatingPoint)\
            .filter(WashPlantOperatingPoint.schedule_version_id == schedule_version_id)
        if period_ids:
            op_query = op_query.filter(WashPlantOperatingPoint.period_id.in_(period_ids))
        ops = op_query.all()
        
        compliance_data = []
        for op in ops:
            if op.product_quality_vector:
                for field, value in op.product_quality_vector.items():
                    compliance_data.append({
                        'period': op.period_id,
                        'plant': op.plant_node_id,
                        'quality_field': field,
                        'value': round(value, 2),
                        'product_tonnes': round(op.product_tonnes, 0)
                    })
        
        return GeneratedReport(
            metadata=self._create_metadata('quality_compliance', 'Quality Compliance Report', schedule_version_id),
            sections=[ReportSection('quality_data', 'Product Quality', 'table', compliance_data)],
            summary={'data_points': len(compliance_data)}
        )
    
    # -------------------------------------------------------------------------
    # Planned vs Actual Report
    # -------------------------------------------------------------------------
    
    def _generate_planned_vs_actual(
        self,
        schedule_version_id: str,
        period_ids: List[str],
        options: Dict
    ) -> GeneratedReport:
        """Generate planned vs actual reconciliation report."""
        
        # Get schedule version
        version = self.db.query(ScheduleVersion).filter(
            ScheduleVersion.version_id == schedule_version_id
        ).first()
        
        if not version:
            return self._generate_error_report('planned_vs_actual', 'Schedule version not found')
        
        # Get scheduled tasks
        task_query = self.db.query(Task).filter(
            Task.schedule_version_id == schedule_version_id
        )
        if period_ids:
            task_query = task_query.filter(Task.period_id.in_(period_ids))
        tasks = task_query.all()
        
        # Get comparable real actuals (ActualProductionRecord), never dropping period_id=None records
        from .calendar_service import get_default_calendar
        from .reconciliation_service import is_comparable_mine_survey_record
        from .time_contract import actual_utc_instant, period_utc_bounds, resolve_site_timezone

        from ..domain.models_calendar import Calendar

        period_filter = set(period_ids) if period_ids else None
        task_pids = {t.period_id for t in tasks if t.period_id}
        ref_pids = task_pids | (period_filter or set())
        cal_ids: List[str] = []
        if ref_pids:
            cal_ids = sorted({
                cid
                for (cid,) in (
                    self.db.query(Period.calendar_id)
                    .join(Calendar, Period.calendar_id == Calendar.calendar_id)
                    .filter(Period.period_id.in_(ref_pids), Calendar.site_id == version.site_id)
                    .distinct()
                    .all()
                )
                if cid
            })
        if not cal_ids:
            def_cal = get_default_calendar(self.db, version.site_id)
            if def_cal is not None:
                cal_ids = [def_cal.calendar_id]

        cal_periods_by_tz: List[Tuple[str, List[Period]]] = []
        allowed_cal_pids: set[str] = set()
        period_start_utc_map: Dict[str, Any] = {}
        for cid in cal_ids:
            c_tz = resolve_site_timezone(self.db, version.site_id, calendar_id=cid)
            c_pers = (
                self.db.query(Period)
                .filter(Period.calendar_id == cid)
                .order_by(Period.start_datetime.asc())
                .all()
            )
            for cp in c_pers:
                allowed_cal_pids.add(cp.period_id)
                s_u, _e_u = period_utc_bounds(cp, c_tz)
                if s_u is not None:
                    period_start_utc_map[cp.period_id] = s_u
            cal_periods_by_tz.append((c_tz, c_pers))

        coverage_warnings: List[str] = []
        if len(cal_ids) > 1:
            coverage_warnings.append(
                f"MULTI_CALENDAR_SCHEDULE: Schedule references {len(cal_ids)} calendars ({', '.join(cal_ids)}); "
                "date-matching period_id=None actuals checks each referenced calendar in its own timezone."
            )

        all_actuals = self.db.query(ActualProductionRecord).filter(
            ActualProductionRecord.site_id == version.site_id
        ).all()

        # Assign period_id using explicit value or UTC-instant resolver across referenced calendars (FIN-8-01 / FIN-8-06)
        survey_by_period: Dict[str, List[ActualProductionRecord]] = {}
        weigh_by_period: Dict[str, List[ActualProductionRecord]] = {}
        unassigned_actuals = 0
        other_cal_actuals = 0

        for act in all_actuals:
            is_survey = is_comparable_mine_survey_record(act)
            is_weigh = (getattr(act, 'source_type', None) or '').strip().lower() == 'weighbridge'
            if not is_survey and not is_weigh:
                continue
            matched_pid = act.period_id
            if matched_pid and matched_pid not in allowed_cal_pids:
                other_cal_actuals += 1
                continue
            if not matched_pid:
                if (getattr(act, 'record_date', None) is not None or getattr(act, 'record_timestamp_utc', None) is not None) and cal_periods_by_tz:
                    candidate_pids: List[str] = []
                    for c_tz, c_pers in cal_periods_by_tz:
                        r_utc = actual_utc_instant(act, c_tz)
                        if r_utc is None:
                            continue
                        for p_cand in c_pers:
                            ps_u, pe_u = period_utc_bounds(p_cand, c_tz)
                            if ps_u is not None and pe_u is not None and ps_u <= r_utc < pe_u:
                                candidate_pids.append(p_cand.period_id)
                                break
                    if candidate_pids:
                        if period_filter is not None:
                            matched_pid = next(
                                (pid for pid in candidate_pids if pid in task_pids),
                                next((pid for pid in candidate_pids if pid in period_filter), candidate_pids[0]),
                            )
                        else:
                            matched_pid = next((pid for pid in candidate_pids if pid in task_pids), candidate_pids[0])
                if not matched_pid:
                    unassigned_actuals += 1
                    continue
            if period_filter is not None and matched_pid not in period_filter:
                continue
            if is_survey:
                survey_by_period.setdefault(matched_pid, []).append(act)
            else:
                weigh_by_period.setdefault(matched_pid, []).append(act)

        if other_cal_actuals > 0:
            coverage_warnings.append(
                f"EXCLUDED_OTHER_CALENDAR_ACTUALS: {other_cal_actuals} actual production record(s) belong to "
                "calendars not referenced by this schedule version and were excluded."
            )
        if unassigned_actuals > 0:
            coverage_warnings.append(
                f"UNASSIGNED_ACTUALS: {unassigned_actuals} actual production record(s) could not be matched to any calendar period."
            )

        # Aggregate planned by period
        planned_by_period: Dict[str, Dict[str, Any]] = {}
        for task in tasks:
            pid = task.period_id
            if not pid:
                continue
            if pid not in planned_by_period:
                planned_by_period[pid] = {'tonnes': 0.0, 'tasks': 0}
            planned_by_period[pid]['tonnes'] += float(task.planned_quantity or 0.0)
            planned_by_period[pid]['tasks'] += 1

        # Select source PER PERIOD: survey preferred ONLY when comparable survey tonnage > 0 (FIN-8-05)
        actual_by_period: Dict[str, Dict[str, Any]] = {}
        source_by_period: Dict[str, str] = {}
        all_act_pids = set(survey_by_period.keys()) | set(weigh_by_period.keys())
        for pid in all_act_pids:
            s_recs = survey_by_period.get(pid) or []
            w_recs = weigh_by_period.get(pid) or []
            s_tonnes = sum(float(r.actual_tonnes or 0.0) for r in s_recs)
            w_tonnes = sum(float(r.actual_tonnes or 0.0) for r in w_recs)
            if s_tonnes > 0.0:
                chosen = s_recs
                source_by_period[pid] = 'survey'
                tot_t = s_tonnes
            elif w_recs and w_tonnes > 0.0:
                chosen = w_recs
                source_by_period[pid] = 'weighbridge'
                tot_t = w_tonnes
            elif s_recs:
                chosen = s_recs
                source_by_period[pid] = 'survey'
                tot_t = s_tonnes
            else:
                chosen = w_recs
                source_by_period[pid] = 'weighbridge'
                tot_t = w_tonnes
            actual_by_period[pid] = {
                'tonnes': tot_t,
                'records': len(chosen),
            }

        distinct_sources = sorted(set(source_by_period.values()))
        if len(distinct_sources) > 1:
            coverage_warnings.append(
                f"MIXED_ACTUAL_SOURCES: Periods use mixed sources ({', '.join(distinct_sources)}); "
                "survey is preferred per period with weighbridge fallback where survey is absent."
            )

        # Build variance table sorted chronologically by period UTC start (FIN-8-06)
        all_periods = sorted(
            set(list(planned_by_period.keys()) + list(actual_by_period.keys())),
            key=lambda pid: (
                period_start_utc_map.get(pid) is None,
                period_start_utc_map.get(pid) or '',
                pid,
            ),
        )
        
        variance_data = []
        total_planned = 0.0
        total_actual = 0.0
        
        for period_id in all_periods:
            planned = float(planned_by_period.get(period_id, {}).get('tonnes', 0.0))
            actual = float(actual_by_period.get(period_id, {}).get('tonnes', 0.0))
            variance = actual - planned
            if planned > 0.0:
                variance_pct: Optional[float] = round(variance / planned * 100.0, 1)
                status = 'on_target' if abs(variance_pct) < 5.0 else ('over' if variance > 0.0 else 'under')
            elif actual > 0.0:
                variance_pct = None
                status = 'no_plan'
            else:
                variance_pct = None
                status = 'no_activity'
            
            variance_data.append({
                'period_id': period_id,
                'planned_tonnes': round(planned, 1),
                'actual_tonnes': round(actual, 1),
                'variance_tonnes': round(variance, 1),
                'variance_percent': variance_pct,
                'status': status,
                'actual_source': source_by_period.get(period_id, 'none'),
            })
            
            total_planned += planned
            total_actual += actual
        
        # Summary statistics
        total_variance = total_actual - total_planned
        if total_planned > 0.0:
            total_variance_pct: Optional[float] = round(total_variance / total_planned * 100.0, 1)
        elif total_actual > 0.0:
            total_variance_pct = None
        else:
            total_variance_pct = 0.0
        
        # Build chart data for waterfall visualization
        waterfall_data = []
        waterfall_data.append({'label': 'Planned', 'value': total_planned, 'type': 'total'})
        
        for row in variance_data:
            waterfall_data.append({
                'label': row['period_id'],
                'value': row['variance_tonnes'],
                'type': 'increase' if row['variance_tonnes'] > 0 else ('decrease' if row['variance_tonnes'] < 0 else 'flat')
            })
        
        waterfall_data.append({'label': 'Actual', 'value': total_actual, 'type': 'total'})
        
        # Build sections
        sections = [
            ReportSection(
                section_id='summary',
                title='Variance Summary',
                content_type='summary',
                data={
                    'total_planned': round(total_planned, 1),
                    'total_actual': round(total_actual, 1),
                    'total_variance': round(total_variance, 1),
                    'variance_percent': total_variance_pct,
                    'periods_analyzed': len(all_periods),
                    'on_target_periods': len([v for v in variance_data if v['status'] == 'on_target']),
                    'over_periods': len([v for v in variance_data if v['status'] == 'over']),
                    'under_periods': len([v for v in variance_data if v['status'] == 'under']),
                    'no_plan_periods': len([v for v in variance_data if v['status'] == 'no_plan']),
                    'warnings': coverage_warnings,
                }
            ),
            ReportSection(
                section_id='variance_table',
                title='Period Variance Details',
                content_type='table',
                data={
                    'columns': ['Period', 'Planned (t)', 'Actual (t)', 'Variance (t)', 'Variance %', 'Status', 'Source'],
                    'rows': [
                        [
                            v['period_id'],
                            v['planned_tonnes'],
                            v['actual_tonnes'],
                            v['variance_tonnes'],
                            f"{v['variance_percent']:+.1f}%" if v['variance_percent'] is not None else "N/A",
                            v['status'],
                            v['actual_source'],
                        ]
                        for v in variance_data
                    ]
                }
            ),
            ReportSection(
                section_id='waterfall_chart',
                title='Variance Waterfall',
                content_type='chart',
                data={
                    'chart_type': 'waterfall',
                    'data': waterfall_data
                }
            ),
            ReportSection(
                section_id='bar_chart',
                title='Planned vs Actual by Period',
                content_type='chart',
                data={
                    'chart_type': 'grouped_bar',
                    'categories': [v['period_id'] for v in variance_data],
                    'series': [
                        {'name': 'Planned', 'data': [v['planned_tonnes'] for v in variance_data]},
                        {'name': 'Actual', 'data': [v['actual_tonnes'] for v in variance_data]}
                    ]
                }
            )
        ]
        
        return GeneratedReport(
            metadata=self._create_metadata('planned_vs_actual', 'Planned vs Actual Reconciliation', schedule_version_id),
            sections=sections,
            summary={
                'total_planned': round(total_planned, 1),
                'total_actual': round(total_actual, 1),
                'variance_percent': total_variance_pct,
                'no_plan_periods': len([v for v in variance_data if v['status'] == 'no_plan']),
                'sources_used': ', '.join(distinct_sources) if distinct_sources else 'none',
            }
        )
    
    # -------------------------------------------------------------------------
    # Export Methods
    # -------------------------------------------------------------------------
    
    def export_to_json(self, report: GeneratedReport) -> str:
        """Export report to JSON string."""
        return json.dumps({
            'metadata': asdict(report.metadata),
            'sections': [asdict(s) for s in report.sections],
            'summary': report.summary
        }, indent=2, default=str)
    
    def export_to_csv(self, report: GeneratedReport) -> str:
        """Export report tables to CSV format with spreadsheet formula sanitization."""
        from .csv_safety import sanitize_csv_cell

        output = io.StringIO()
        writer = csv.writer(output)
        
        # Write metadata
        writer.writerow(['Report:', sanitize_csv_cell(report.metadata.title)])
        writer.writerow(['Generated:', sanitize_csv_cell(report.metadata.generated_at)])
        writer.writerow([])
        
        # Write each table section (supports both list[dict] and {'columns', 'rows'} shapes)
        for section in report.sections:
            if section.content_type == 'table' and section.data:
                writer.writerow([sanitize_csv_cell(f'=== {section.title} ===')])
                if isinstance(section.data, dict) and 'columns' in section.data and 'rows' in section.data:
                    headers = list(section.data['columns'])
                    writer.writerow([sanitize_csv_cell(h) for h in headers])
                    for row in section.data['rows']:
                        writer.writerow([sanitize_csv_cell(v) for v in row])
                elif isinstance(section.data, list) and section.data and isinstance(section.data[0], dict):
                    headers = list(section.data[0].keys())
                    writer.writerow([sanitize_csv_cell(h) for h in headers])
                    for row in section.data:
                        writer.writerow([sanitize_csv_cell(row.get(h, '')) for h in headers])
                writer.writerow([])
        
        # Write summary
        writer.writerow(['=== Summary ==='])
        for k, v in report.summary.items():
            writer.writerow([sanitize_csv_cell(k), sanitize_csv_cell(v)])
        
        return output.getvalue()

    def export_to_html(self, report: GeneratedReport) -> str:
        """Export report to branded HTML format (XSS-escaped)."""
        title_esc = _esc(report.metadata.title)
        header_html = render_brand_header(
            title=report.metadata.title,
            category="Operational Schedule Report",
            meta_pairs=[[
                ("Generated", report.metadata.generated_at),
                ("Site", report.metadata.site_name or "Active Site"),
            ]],
            doc_ref=str(report.metadata.report_type).replace("_", " ").upper(),
        )
        footer_html = render_brand_footer(f"Schedule Version {report.metadata.schedule_version_id or 'N/A'}")
        doc = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>{title_esc}</title>
    <style>
        @page {{ size: A4; margin: 14mm; }}
        {REPORT_BRAND_CSS}
        .summary {{ background: #F8FAFC; border: 1px solid #CBD5E1; border-left: 4px solid #D97706; padding: 12px 16px; margin-top: 18px; }}
    </style>
</head>
<body>
    {header_html}
"""
        for section in report.sections:
            doc += f"<h2>{_esc(section.title)}</h2>"
            if section.content_type == 'table' and section.data:
                doc += "<table><tr>"
                if isinstance(section.data, dict) and 'columns' in section.data and 'rows' in section.data:
                    headers = list(section.data['columns'])
                    for h in headers:
                        doc += f"<th>{_esc(h)}</th>"
                    doc += "</tr>"
                    for row in section.data['rows']:
                        doc += "<tr>"
                        for val in row:
                            if isinstance(val, dict):
                                val = json.dumps(val)
                            elif val is None:
                                val = "N/A"
                            doc += f"<td>{_esc(val)}</td>"
                        doc += "</tr>"
                elif isinstance(section.data, list) and section.data and isinstance(section.data[0], dict):
                    headers = list(section.data[0].keys())
                    for h in headers:
                        doc += f"<th>{_esc(h)}</th>"
                    doc += "</tr>"
                    for row in section.data:
                        doc += "<tr>"
                        for h in headers:
                            val = row.get(h, '')
                            if isinstance(val, dict):
                                val = json.dumps(val)
                            elif val is None:
                                val = "N/A"
                            doc += f"<td>{_esc(val)}</td>"
                        doc += "</tr>"
                else:
                    doc += "</tr>"
                doc += "</table>"
            elif section.content_type == 'summary':
                if isinstance(section.data, dict):
                    doc += '<div class="summary"><ul>'
                    for k, v in section.data.items():
                        label = _esc(str(k).replace('_', ' ').title())
                        if isinstance(v, list):
                            val_str = '; '.join(_esc(item) for item in v) if v else 'None'
                        elif v is None:
                            val_str = 'N/A'
                        elif isinstance(v, float):
                            val_str = _esc(f"{v:,.2f}")
                        else:
                            val_str = _esc(v)
                        doc += f"<li><strong>{label}:</strong> {val_str}</li>"
                    doc += '</ul></div>'
                else:
                    doc += f"<p>{_esc(section.data)}</p>"
        
        doc += '<div class="summary"><h2>Summary</h2><ul>'
        for k, v in report.summary.items():
            doc += f"<li><strong>{_esc(k)}:</strong> {_esc('N/A' if v is None else v)}</li>"
        doc += f"</ul></div>{footer_html}</body></html>"
        
        return doc
    
    def export_to_pdf(self, report: GeneratedReport) -> bytes:
        """
        Export report to PDF format.
        
        Uses WeasyPrint with an SSRF/LFI-blocking url_fetcher.
        """
        try:
            from weasyprint import HTML
        except ImportError:
            raise ImportError(
                "WeasyPrint is required for PDF export. "
                "Install with: pip install weasyprint"
            )
        
        html_content = self._generate_print_html(report)
        html_doc = HTML(string=html_content, url_fetcher=_safe_weasyprint_url_fetcher)
        return html_doc.write_pdf()
    
    def _generate_print_html(self, report: GeneratedReport) -> str:
        """Generate branded HTML optimized for PDF printing (XSS-escaped)."""
        import re as _re
        title_esc = _esc(report.metadata.title)
        css_title_esc = (
            _re.sub(r"[\x00-\x1f\x7f\u2028\u2029]+", " ", str(report.metadata.title or ""))
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("<", "\\3c ")
        )
        gen_esc = _esc(report.metadata.generated_at)
        ver_esc = _esc(report.metadata.schedule_version_id or 'N/A')
        site_esc = _esc(report.metadata.site_name or 'N/A')
        header_html = render_brand_header(
            title=report.metadata.title,
            category="Operational Schedule PDF",
            meta_pairs=[[
                ("Site", report.metadata.site_name or "N/A"),
                ("Schedule Version", report.metadata.schedule_version_id or "N/A"),
                ("Generated", report.metadata.generated_at),
            ]],
            doc_ref=str(report.metadata.report_type).replace("_", " ").upper(),
        )
        doc = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>{title_esc}</title>
    <style>
        @page {{
            size: A4;
            margin: 18mm;
            @top-center {{
                content: "{css_title_esc}";
                font-size: 9pt;
                color: #475569;
            }}
            @bottom-center {{
                content: "MineOpt Pro · Page " counter(page) " of " counter(pages);
                font-size: 8.5pt;
                color: #475569;
            }}
        }}
        {REPORT_BRAND_CSS}
        .summary-box {{
            background: #F8FAFC;
            border: 1px solid #CBD5E1;
            border-left: 4px solid #D97706;
            padding: 12px 16px;
            margin-top: 20px;
            page-break-inside: avoid;
        }}
        .kpi-grid {{
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 12px;
            margin: 14px 0;
        }}
        .kpi-card {{
            background: #F8FAFC;
            border: 1px solid #CBD5E1;
            padding: 12px;
            text-align: center;
            border-radius: 4px;
        }}
        .kpi-value {{
            font-size: 16pt;
            font-weight: 800;
            color: #0F172A;
        }}
        .kpi-label {{
            font-size: 8.5pt;
            color: #475569;
            margin-top: 4px;
        }}
    </style>
</head>
<body>
    {header_html}
"""
        
        if report.summary:
            kpi_items = []
            for key, value in report.summary.items():
                if isinstance(value, (int, float)):
                    if 'tonnes' in key.lower() or 'tonnage' in key.lower():
                        kpi_items.append((key, f"{value:,.0f}t"))
                    elif 'cost' in key.lower() or 'value' in key.lower() or 'benefit' in key.lower():
                        kpi_items.append((key, f"${value:,.0f}"))
                    elif 'percent' in key.lower() or '%' in key:
                        kpi_items.append((key, f"{value:.1f}%"))
                    else:
                        kpi_items.append((key, f"{value:,.2f}"))
            
            if kpi_items:
                doc += '<div class="kpi-grid">'
                for label, value in kpi_items[:6]:
                    doc += f'''
                    <div class="kpi-card">
                        <div class="kpi-value">{_esc(value)}</div>
                        <div class="kpi-label">{_esc(label.replace("_", " ").title())}</div>
                    </div>'''
                doc += '</div>'
        
        for section in report.sections:
            doc += f'<h2>{_esc(section.title)}</h2>'
            
            if section.content_type == 'table' and section.data:
                if isinstance(section.data, dict) and 'columns' in section.data and 'rows' in section.data:
                    headers = list(section.data['columns'])
                    doc += '<table><thead><tr>'
                    for h in headers:
                        doc += f'<th>{_esc(h)}</th>'
                    doc += '</tr></thead><tbody>'
                    for row in section.data['rows']:
                        doc += '<tr>'
                        for val in row:
                            if isinstance(val, dict):
                                val = json.dumps(val)
                            elif isinstance(val, float):
                                val = f"{val:,.2f}"
                            elif val is None:
                                val = 'N/A'
                            doc += f'<td>{_esc(val)}</td>'
                        doc += '</tr>'
                    doc += '</tbody></table>'
                elif isinstance(section.data, list) and section.data and isinstance(section.data[0], dict):
                    doc += '<table><thead><tr>'
                    headers = list(section.data[0].keys())
                    for h in headers:
                        doc += f'<th>{_esc(h.replace("_", " ").title())}</th>'
                    doc += '</tr></thead><tbody>'
                    
                    for row in section.data:
                        doc += '<tr>'
                        for h in headers:
                            val = row.get(h, '')
                            if isinstance(val, dict):
                                val = json.dumps(val)
                            elif isinstance(val, float):
                                val = f"{val:,.2f}"
                            elif val is None:
                                val = 'N/A'
                            doc += f'<td>{_esc(val)}</td>'
                        doc += '</tr>'
                    doc += '</tbody></table>'
                
            elif section.content_type == 'summary':
                if isinstance(section.data, dict):
                    doc += '<div class="summary-box"><ul>'
                    for k, v in section.data.items():
                        label = _esc(str(k).replace('_', ' ').title())
                        if isinstance(v, list):
                            val_str = '; '.join(_esc(item) for item in v) if v else 'None'
                        elif v is None:
                            val_str = 'N/A'
                        elif isinstance(v, float):
                            val_str = _esc(f"{v:,.2f}")
                        else:
                            val_str = _esc(v)
                        doc += f'<li><strong>{label}:</strong> {val_str}</li>'
                    doc += '</ul></div>'
                else:
                    doc += f'<p>{_esc(section.data)}</p>'
                
            elif section.content_type == 'kpi':
                doc += '<div class="kpi-grid">'
                if isinstance(section.data, dict):
                    for k, v in section.data.items():
                        doc += f'''
                        <div class="kpi-card">
                            <div class="kpi-value">{_esc(v)}</div>
                            <div class="kpi-label">{_esc(k)}</div>
                        </div>'''
                doc += '</div>'
        
        if report.summary:
            doc += '''
            <div class="summary-box">
                <h2>Summary</h2>
                <ul>'''
            for k, v in report.summary.items():
                if v is None:
                    v = "N/A"
                elif isinstance(v, float):
                    v = f"{v:,.2f}"
                doc += f'<li><strong>{_esc(k.replace("_", " ").title())}:</strong> {_esc(v)}</li>'
            doc += '''
                </ul>
            </div>'''
        
        doc += f'''
    {render_brand_footer(datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"))}
</body>
</html>'''
        
        return doc
    
    # -------------------------------------------------------------------------
    # Helper Methods
    # -------------------------------------------------------------------------
    
    def _get_schedule(self, schedule_version_id: str) -> Optional[ScheduleVersion]:
        return self.db.query(ScheduleVersion)\
            .filter(ScheduleVersion.version_id == schedule_version_id)\
            .first()
    
    def _create_metadata(
        self, report_type: str, title: str, schedule_version_id: str
    ) -> ReportMetadata:
        return ReportMetadata(
            report_id=str(uuid.uuid4()),
            report_type=report_type,
            title=title,
            generated_at=datetime.utcnow().isoformat(),
            schedule_version_id=schedule_version_id,
            period_range=None,
            site_name=None
        )
    
    def _generate_empty_report(
        self, report_type: str, schedule_version_id: str
    ) -> GeneratedReport:
        return GeneratedReport(
            metadata=self._create_metadata(report_type, f'Unknown Report: {report_type}', schedule_version_id),
            sections=[],
            summary={'error': 'Unknown report type'}
        )
    
    def _generate_error_report(self, report_type: str, error: str) -> GeneratedReport:
        return GeneratedReport(
            metadata=self._create_metadata(report_type, f'Error: {report_type}', None),
            sections=[],
            summary={'error': error}
        )
