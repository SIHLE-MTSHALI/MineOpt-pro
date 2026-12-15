"""
Enterprise 4-Pillar Demo Seed Service — MineOpt Pro v2 RC.

Populates a coherent open-cast coal mine dataset spanning all 4 pillars:
1. Geology & 3D Spatial Modeling (Boreholes, Assays, TIN Surface, 3D Block Model, 9 Mining Benches)
2. Production Scheduling (Resources, Chronological Periods, Precedence, Draft ScheduleVersion)
3. Material Flow, Blending & CHPP (Connected FlowNetwork, ROM Stockpile, WashTable, ArcQualityObjective)
4. Customizable Shift Scheduling (RosterTemplate, FatigueRuleSet, Qualification, Crews, Personnel, EquipmentUnits, PM Window)
"""

import datetime
import uuid

from sqlalchemy.orm import Session

from ..domain import (
    models_block_model,
    models_borehole,
    models_calendar,
    models_core,
    models_flow,
    models_precedence,
    models_resource,
    models_scheduling,
    models_shift_scheduling,
    models_surface,
    models_wash_table,
)


def seed_enterprise_data(db: Session):
    """Seed a complete 4-pillar open-cast coal mine demonstration site."""
    # 1. Site Configuration
    site = models_core.Site(
        name="Highveld Colliery — Demo Site",
        time_zone="Africa/Johannesburg",
        unit_system="Metric",
        crs_epsg=32735,
        crs_name="WGS 84 / UTM zone 35S",
        default_quality_basis_preferences={"CV": "ARB", "Ash": "ADB"},
    )
    db.add(site)
    db.flush()

    # 2. Materials & Quality Fields
    mat_coal = models_resource.MaterialType(
        site_id=site.site_id, name="Thermal Coal", category="Coal", reporting_group="Coal"
    )
    mat_waste = models_resource.MaterialType(
        site_id=site.site_id, name="Overburden", category="Waste", reporting_group="Waste"
    )
    q_cv = models_resource.QualityField(
        site_id=site.site_id,
        name="CV_ARB",
        units="MJ/kg",
        basis="ARB",
        aggregation_rule="WeightedAverage",
        constraint_direction_default="Min",
    )
    q_ash = models_resource.QualityField(
        site_id=site.site_id,
        name="Ash_ADB",
        units="%",
        basis="ADB",
        aggregation_rule="WeightedAverage",
        constraint_direction_default="Max",
    )
    db.add_all([mat_coal, mat_waste, q_cv, q_ash])
    db.flush()

    # 3. Calendar & 14 Chronological 12h Shift Periods
    cal = models_calendar.Calendar(
        site_id=site.site_id,
        name="Continuous 12h Roster",
        period_granularity_type="Shift",
        default_period_hours=12.0,
    )
    db.add(cal)
    db.flush()

    start_dt = datetime.datetime.now().replace(hour=6, minute=0, second=0, microsecond=0)
    periods = []
    for i in range(14):
        is_day = i % 2 == 0
        p_start = start_dt + datetime.timedelta(hours=12 * i)
        p_end = p_start + datetime.timedelta(hours=12)
        p = models_calendar.Period(
            calendar_id=cal.calendar_id,
            name=f"D{i // 2 + 1} {'Day' if is_day else 'Night'}",
            start_datetime=p_start,
            end_datetime=p_end,
            duration_hours=12.0,
            group_shift="Day" if is_day else "Night",
            group_day=p_start.strftime("%Y-%m-%d"),
            is_working_period=True,
            sequence=i + 1,
        )
        periods.append(p)
    db.add_all(periods)
    db.flush()

    # 4. Pillar 1: Geology (Boreholes, TIN Topography, 3D Block Model & Activity Areas)
    bh_coords = [
        ("BH-01", -35.0, -35.0, 22.0, 40.0, 10.5, 27.2),
        ("BH-02", 35.0, -35.0, 23.0, 42.0, 12.2, 25.8),
        ("BH-03", -35.0, 35.0, 21.0, 38.0, 14.8, 23.9),
        ("BH-04", 35.0, 35.0, 22.5, 41.0, 11.4, 26.4),
    ]
    for hid, ex, ny, el, depth, ash, cv in bh_coords:
        collar = models_borehole.BoreholeCollar(
            site_id=site.site_id,
            hole_id=hid,
            easting=ex,
            northing=ny,
            elevation=el,
            total_depth=depth,
            hole_type="Exploration",
        )
        db.add(collar)
        db.flush()
        interval = models_borehole.BoreholeInterval(
            collar_id=collar.collar_id,
            from_depth=12.0,
            to_depth=24.0,
            seam_name="Seam 4",
            lithology_code="COAL",
            material_type_id=mat_coal.material_type_id,
            quality_vector={"Ash_ADB": ash, "CV_ARB": cv},
        )
        db.add(interval)
        db.flush()
        db.add_all(
            [
                models_borehole.BoreholeAssay(
                    interval_id=interval.interval_id,
                    quality_field_id=q_ash.quality_field_id,
                    quality_field_name="Ash_ADB",
                    value=ash,
                    units="%",
                ),
                models_borehole.BoreholeAssay(
                    interval_id=interval.interval_id,
                    quality_field_id=q_cv.quality_field_id,
                    quality_field_name="CV_ARB",
                    value=cv,
                    units="MJ/kg",
                ),
            ]
        )

    # TIN Surface near pit bounds (4x4 grid centered at origin, z=18..25)
    verts = []
    for gx in range(4):
        for gy in range(4):
            vx = -60.0 + gx * 40.0
            vy = -60.0 + gy * 40.0
            vz = 19.0 + 1.2 * gx + 0.8 * gy
            verts.append([vx, vy, vz])
    tris = []
    for gx in range(3):
        for gy in range(3):
            idx0 = gx * 4 + gy
            idx1 = idx0 + 1
            idx2 = idx0 + 4
            idx3 = idx2 + 1
            tris.append([idx0, idx2, idx1])
            tris.append([idx1, idx2, idx3])
    topo = models_surface.Surface(
        site_id=site.site_id,
        name="Pit Topography TIN",
        surface_type="terrain",
        vertex_data=verts,
        triangle_data=tris,
        vertex_count=len(verts),
        triangle_count=len(tris),
        area_m2=14400.0,
    )
    db.add(topo)

    # 3D Block Model (3x3x2 cells = 18 blocks)
    bm = models_block_model.BlockModelDefinition(
        site_id=site.site_id,
        name="Seam 4 Quality Model",
        origin_x=-30.0,
        origin_y=-30.0,
        origin_z=2.0,
        block_size_x=20.0,
        block_size_y=20.0,
        block_size_z=5.0,
        count_x=3,
        count_y=3,
        count_z=2,
    )
    db.add(bm)
    db.flush()
    for i in range(3):
        for j in range(3):
            for k in range(2):
                ash_val = 10.5 + 1.5 * i + 0.8 * j + (2.0 if k == 1 else 0.0)
                cv_val = 27.5 - 0.5 * i - 0.3 * j
                db.add(
                    models_block_model.Block(
                        model_id=bm.model_id,
                        i=i,
                        j=j,
                        k=k,
                        centroid_x=-20.0 + i * 20.0,
                        centroid_y=-20.0 + j * 20.0,
                        centroid_z=4.5 + k * 5.0,
                        tonnes=4500.0,
                        primary_field="Ash_ADB",
                        primary_value=ash_val,
                        material_type_id=mat_coal.material_type_id if k == 0 else mat_waste.material_type_id,
                        quality_vector={"Ash_ADB": round(ash_val, 2), "CV_ARB": round(cv_val, 2)},
                        is_mineable=True,
                    )
                )

    # 5. Pillar 2 Resources & Staged Mining Activity Areas (9 benches)
    ex1 = models_resource.Resource(
        site_id=site.site_id,
        name="EX-2500 Primary Shovel",
        resource_type="Excavator",
        capacity_type="Throughput",
        base_rate=450.0,
        base_rate_units="t/h",
        cost_per_tonne=3.2,
    )
    ex2 = models_resource.Resource(
        site_id=site.site_id,
        name="EX-1900 Coal Shovel",
        resource_type="Excavator",
        capacity_type="Throughput",
        base_rate=350.0,
        base_rate_units="t/h",
        cost_per_tonne=2.8,
    )
    db.add_all([ex1, ex2])
    db.flush()

    act_mine = models_resource.Activity(
        site_id=site.site_id, name="Coal & Waste Excavation", display_color="#0a84ff"
    )
    db.add(act_mine)
    db.flush()

    bench_areas = []
    for gx in range(3):
        for gz in range(3):
            is_coal = (gx + gz) % 2 == 0
            ash = 10.2 + gx * 1.4 + gz * 1.1 if is_coal else 68.0
            cv = 27.2 - gx * 0.6 - gz * 0.5 if is_coal else 4.0
            mat_id = mat_coal.material_type_id if is_coal else mat_waste.material_type_id
            slices = [
                {
                    "slice_index": 0,
                    "status": "Available",
                    "tonnes": 6500.0 if is_coal else 4800.0,
                    "material_type_id": mat_id,
                    "material_name": "Thermal Coal" if is_coal else "Overburden",
                    "quality_vector": {"Ash_ADB": round(ash, 2), "CV_ARB": round(cv, 2)},
                }
            ]
            area = models_resource.ActivityArea(
                site_id=site.site_id,
                activity_id=act_mine.activity_id,
                name=f"Strip-S{gx+1}-B{gz+1}",
                bench_level="Seam 4" if is_coal else "OB Bench 1",
                elevation_rl=6.0 if is_coal else 12.0,
                geometry={
                    "position": [(gx - 1) * 26.0, 6.0 if is_coal else 12.0, (gz - 1) * 26.0],
                    "size": [22.0, 6.0, 22.0],
                },
                slice_states=slices,
                priority=12 - gx - gz,
            )
            bench_areas.append(area)
    db.add_all(bench_areas)
    db.flush()

    # Add sample strip-before-coal precedence between OB bench and adjacent coal bench
    db.add(
        models_precedence.PrecedenceRule(
            site_id=site.site_id,
            rule_type="bench_sequence",
            name="Expose Seam S1-B2 before S1-B1 Coal",
            predecessor_area_id=bench_areas[1].area_id,
            successor_area_id=bench_areas[0].area_id,
            lag_periods=0,
            min_completion_pct=100.0,
            is_active=True,
        )
    )

    # 6. Pillar 4: Shift Scheduling Data (4-Panel Roster, Certs, Crew, Equipment, Fatigue, PM)
    tpl_4p = models_shift_scheduling.RosterTemplate(
        site_id=site.site_id,
        name="4-Panel 2D/2N/4O",
        cycle_length_days=8,
        shift_duration_hours=12.0,
        changeover_loss_hours=0.5,
        pattern_json=["Day", "Day", "Night", "Night", "Off", "Off", "Off", "Off"],
    )
    fatigue = models_shift_scheduling.FatigueRuleSet(
        site_id=site.site_id,
        name="Standard Mine Fatigue Policy",
        max_consecutive_shifts=4,
        max_consecutive_nights=2,
        min_rest_hours_between_shifts=12.0,
        max_hours_per_rolling_week=60.0,
        is_default=True,
    )
    qual = models_shift_scheduling.Qualification(
        site_id=site.site_id,
        code="SHOVEL-OPS",
        name="Heavy Hydraulic Shovel Operator",
        equipment_type="Excavator",
    )
    db.add_all([tpl_4p, fatigue, qual])
    db.flush()

    crews = []
    for idx, (cname, offset) in enumerate(
        [("Panel A", 0), ("Panel B", 6), ("Panel C", 4), ("Panel D", 2)]
    ):
        c = models_shift_scheduling.Crew(
            site_id=site.site_id,
            name=cname,
            roster_template_id=tpl_4p.template_id,
            cycle_offset_days=offset,
        )
        crews.append(c)
    db.add_all(crews)
    db.flush()

    ops_names = [
        ("OP-101", "Sipho Dlamini", crews[0].crew_id),
        ("OP-102", "Thabo Mokoena", crews[0].crew_id),
        ("OP-103", "Nomsa Zulu", crews[1].crew_id),
        ("OP-104", "Kagiso Molefe", crews[1].crew_id),
        ("OP-105", "Pieter Van Wyk", crews[2].crew_id),
        ("OP-106", "Lerato Ndlovu", crews[2].crew_id),
        ("OP-107", "David Khumalo", crews[3].crew_id),
        ("OP-108", "Bongani Nkosi", crews[3].crew_id),
    ]
    for code, fname, cid in ops_names:
        person = models_shift_scheduling.Personnel(
            site_id=site.site_id,
            employee_code=code,
            full_name=fname,
            role="Operator",
            crew_id=cid,
        )
        db.add(person)
        db.flush()
        db.add(
            models_shift_scheduling.PersonnelQualification(
                personnel_id=person.personnel_id,
                qualification_id=qual.qualification_id,
                expiry_date=datetime.datetime.now() + datetime.timedelta(days=180),
                is_active=True,
            )
        )

    unit1 = models_shift_scheduling.EquipmentUnit(
        site_id=site.site_id,
        resource_id=ex1.resource_id,
        unit_code="EX-2501",
        name="Hitachi EX2500 #1",
        required_qualification_id=qual.qualification_id,
        min_operators_required=1,
        rated_hours_per_shift=11.5,
    )
    unit2 = models_shift_scheduling.EquipmentUnit(
        site_id=site.site_id,
        resource_id=ex2.resource_id,
        unit_code="EX-1901",
        name="Komatsu PC1900 #1",
        required_qualification_id=qual.qualification_id,
        min_operators_required=1,
        rated_hours_per_shift=11.5,
    )
    db.add_all([unit1, unit2])
    db.flush()

    # Schedule a 12h PM maintenance window on EX-2501 during Shift 3 (periods[2])
    db.add(
        models_shift_scheduling.LeaveAndMaintenanceWindow(
            site_id=site.site_id,
            target_type="equipment",
            target_id=unit1.unit_id,
            start_datetime=periods[2].start_datetime,
            end_datetime=periods[2].end_datetime,
            reason="250h Scheduled Hydraulic PM",
        )
    )

    # 7. Pillar 3: Wash Table, Material Flow Network, Stockpile & CHPP
    wt = models_wash_table.WashTable(
        site_id=site.site_id, name="Seam 4 Float-Sink Curve"
    )
    db.add(wt)
    db.flush()
    db.add_all(
        [
            models_wash_table.WashTableRow(
                wash_table_id=wt.wash_table_id,
                rd_cutpoint=1.40,
                cumulative_yield_fraction=0.62,
                product_quality_vector={"Ash_ADB": 8.4, "CV_ARB": 28.2},
                reject_quality_vector={"Ash_ADB": 48.0, "CV_ARB": 10.0},
            ),
            models_wash_table.WashTableRow(
                wash_table_id=wt.wash_table_id,
                rd_cutpoint=1.55,
                cumulative_yield_fraction=0.81,
                product_quality_vector={"Ash_ADB": 11.4, "CV_ARB": 26.2},
                reject_quality_vector={"Ash_ADB": 58.0, "CV_ARB": 6.5},
            ),
            models_wash_table.WashTableRow(
                wash_table_id=wt.wash_table_id,
                rd_cutpoint=1.70,
                cumulative_yield_fraction=0.91,
                product_quality_vector={"Ash_ADB": 15.2, "CV_ARB": 23.8},
                reject_quality_vector={"Ash_ADB": 68.0, "CV_ARB": 3.5},
            ),
        ]
    )

    net = models_flow.FlowNetwork(
        site_id=site.site_id, name="Highveld Coal Chain"
    )
    db.add(net)
    db.flush()

    n_src = models_flow.FlowNode(
        network_id=net.network_id,
        node_type="Source",
        name="Active Pit Face",
        location_geometry={"position": [40.0, 95.0, 0.0]},
    )
    n_rom = models_flow.FlowNode(
        network_id=net.network_id,
        node_type="Stockpile",
        name="ROM Blending Pad",
        capacity_tonnes=25000.0,
        location_geometry={"position": [270.0, 35.0, 0.0]},
    )
    n_chpp = models_flow.FlowNode(
        network_id=net.network_id,
        node_type="WashPlant",
        name="CHPP Module 1",
        capacity_tonnes=12000.0,
        location_geometry={"position": [510.0, 35.0, 0.0]},
    )
    n_sink = models_flow.FlowNode(
        network_id=net.network_id,
        node_type="ProductSink",
        name="RBCT Export Loadout",
        location_geometry={"position": [750.0, 95.0, 0.0]},
    )
    n_dump = models_flow.FlowNode(
        network_id=net.network_id,
        node_type="Dump",
        name="Overburden & Rejects Dump",
        location_geometry={"position": [510.0, 155.0, 0.0]},
    )
    db.add_all([n_src, n_rom, n_chpp, n_sink, n_dump])
    db.flush()

    db.add(
        models_flow.StockpileConfig(
            node_id=n_rom.node_id,
            inventory_method="WeightedAverage",
            max_capacity_tonnes=25000.0,
            current_inventory_tonnes=2500.0,
            current_grade_vector={"Ash_ADB": 13.5, "CV_ARB": 24.5},
        )
    )
    db.add(
        models_flow.WashPlantConfig(
            node_id=n_chpp.node_id,
            feed_capacity_tph=650.0,
            operating_hours_per_period=12.0,
            cutpoint_selection_mode="OptimiserSelected",
            wash_table_id=wt.wash_table_id,
            yield_adjustment_factor=0.98,
            reject_destination_node_id=n_dump.node_id,
        )
    )

    a_src_rom = models_flow.FlowArc(
        network_id=net.network_id,
        from_node_id=n_src.node_id,
        to_node_id=n_rom.node_id,
        capacity_tonnes_per_period=12000.0,
        cost_per_tonne=1.5,
    )
    a_src_sink = models_flow.FlowArc(
        network_id=net.network_id,
        from_node_id=n_src.node_id,
        to_node_id=n_sink.node_id,
        capacity_tonnes_per_period=8000.0,
        cost_per_tonne=2.0,
        benefit_per_tonne=102.0,
    )
    a_rom_chpp = models_flow.FlowArc(
        network_id=net.network_id,
        from_node_id=n_rom.node_id,
        to_node_id=n_chpp.node_id,
        capacity_tonnes_per_period=7800.0,
        cost_per_tonne=1.2,
    )
    a_rom_sink = models_flow.FlowArc(
        network_id=net.network_id,
        from_node_id=n_rom.node_id,
        to_node_id=n_sink.node_id,
        capacity_tonnes_per_period=6000.0,
        cost_per_tonne=1.8,
        benefit_per_tonne=100.0,
    )
    a_chpp_sink = models_flow.FlowArc(
        network_id=net.network_id,
        from_node_id=n_chpp.node_id,
        to_node_id=n_sink.node_id,
        capacity_tonnes_per_period=7800.0,
        cost_per_tonne=2.5,
        benefit_per_tonne=118.0,
    )
    db.add_all([a_src_rom, a_src_sink, a_rom_chpp, a_rom_sink, a_chpp_sink])
    db.flush()

    for sink_arc in (a_src_sink, a_rom_sink, a_chpp_sink):
        db.add(
            models_flow.ArcQualityObjective(
                arc_id=sink_arc.arc_id,
                quality_field_id=q_ash.quality_field_id,
                objective_type="Max",
                max_value=12.5,
                hard_constraint=True,
            )
        )

    # 8. Initial Schedule Version
    sched_ver = models_scheduling.ScheduleVersion(
        site_id=site.site_id,
        name="Q4 Baseline Plan",
        description="Initial OR-Tools baseline schedule across Highveld Seam 4",
        status="Draft",
    )
    db.add(sched_ver)
    db.commit()

    return {"site_id": site.site_id, "version_id": sched_ver.version_id}
