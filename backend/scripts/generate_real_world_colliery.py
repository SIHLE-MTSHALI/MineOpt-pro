"""
Real-World Large-Scale Open-Cast Colliery Dataset Generator & DB Loader.

Generates an authentic Highveld / Mpumalanga 2.4km x 1.8km (EPSG:32735) multi-seam
open-cast coal mine dataset:
- 1,000 boreholes (~9,000 geological lithology & coal-quality intervals)
- Georeferenced 1024x768 RGB Aerial Orthophoto GeoTIFF (pit benches, haul roads, ROM, CHPP)
- 60x45 Esri ASCII Grid & CSV Natural Topography DTM
- AutoCAD DXF Pit Crest/Toe & Haul Road CAD Strings
- 9-cutpoint Seam 4 Float-Sink Washability CSV + Operational Actuals CSV
And populates a production-grade SQLite/PostgreSQL database with full 3D geology,
block model kriging, 72 mining strip blocks, OR-Tools MILP schedules, CHPP network,
CP-SAT shift roster, and F1/F2/F3 reconciliation.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import math
import os
from pathlib import Path
import random
import shutil
import sys
import time
import uuid

import ezdxf
import numpy as np
from PIL import Image, ImageDraw
import rasterio
from rasterio.transform import from_bounds

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

DEFAULT_PACK_DIR = REPO_ROOT / "sample_mine_data" / "mpumalanga_colliery"

# Highveld UTM Zone 35S (EPSG:32735) extent: 2,400m (E) x 1,800m (N)
X_MIN, X_MAX = 714000.0, 716400.0
Y_MIN, Y_MAX = 7125000.0, 7126800.0


def _topo_z(x: float, y: float) -> float:
    dx = (x - X_MIN) / 1000.0
    dy = (y - Y_MIN) / 1000.0
    return (
        1566.0
        + 9.5 * math.sin(dx * 1.45) * math.cos(dy * 1.2)
        + 4.2 * dx
        - 1.8 * dy
    )


def _seam4_roof_z(x: float, y: float) -> float:
    dx = (x - X_MIN) / 1000.0
    dy = (y - Y_MIN) / 1000.0
    # Gentle 2.0-degree NNE dip + paleochannel roll
    return 1546.0 - 5.5 * dx - 4.0 * dy + 2.2 * math.sin(dx * 2.1 + dy * 1.3)


def generate_field_files(out_dir: Path = DEFAULT_PACK_DIR) -> Path:
    """Write real importable CSV, ASC, DXF, and GeoTIFF field data files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(202612)

    # 1. 1,000 Boreholes (40 E x 25 N = 1,000 collars, ~60m grid spacing with realistic collar jitter)
    collar_path = out_dir / "collars.csv"
    survey_path = out_dir / "surveys.csv"
    lith_path = out_dir / "lithology.csv"
    assay_path = out_dir / "assays.csv"

    nx, ny = 40, 25
    with (
        open(collar_path, "w", newline="", encoding="utf-8") as f_col,
        open(survey_path, "w", newline="", encoding="utf-8") as f_sur,
        open(lith_path, "w", newline="", encoding="utf-8") as f_lit,
        open(assay_path, "w", newline="", encoding="utf-8") as f_asy,
    ):
        w_col = csv.writer(f_col)
        w_sur = csv.writer(f_sur)
        w_lit = csv.writer(f_lit)
        w_asy = csv.writer(f_asy)

        w_col.writerow(["HOLE_ID", "EASTING", "NORTHING", "ELEVATION", "TOTAL_DEPTH"])
        w_sur.writerow(["HOLE_ID", "DEPTH", "DIP", "AZIMUTH"])
        w_lit.writerow(["HOLE_ID", "FROM", "TO", "SEAM", "LITHOLOGY", "RECOVERY_PCT"])
        w_asy.writerow(["HOLE_ID", "FROM", "TO", "ASH_ADB", "CV_ARB", "MOISTURE", "SULPHUR", "RD"])

        bh_idx = 0
        for ix in range(nx):
            for iy in range(ny):
                bh_idx += 1
                hole_id = f"MPBH-{bh_idx:04d}"
                e = X_MIN + 40.0 + ix * ((X_MAX - X_MIN - 80.0) / (nx - 1)) + rng.uniform(-9.0, 9.0)
                n = Y_MIN + 40.0 + iy * ((Y_MAX - Y_MIN - 80.0) / (ny - 1)) + rng.uniform(-9.0, 9.0)
                rl = _topo_z(e, n) + rng.uniform(-0.35, 0.35)

                s4_roof = _seam4_roof_z(e, n)
                ob_thick = max(8.0, rl - s4_roof)
                topsoil_t = round(rng.uniform(0.8, 1.8), 2)
                weath_t = round(min(ob_thick * 0.42, rng.uniform(5.0, 10.5)), 2)

                # Seam 5 occurs mainly in the southern-east deeper cover
                s5_present = (ob_thick > 18.0) and ((e - X_MIN) > 650.0)
                s5_thick = round(rng.uniform(1.4, 2.2), 2) if s5_present else 0.0

                s4_up_t = round(max(1.6, 3.1 + 0.5 * math.sin((e - X_MIN) / 450.0) + rng.uniform(-0.3, 0.3)), 2)
                parting_t = round(rng.uniform(0.45, 1.15), 2)
                s4_lo_t = round(max(1.2, 2.4 + 0.4 * math.cos((n - Y_MIN) / 400.0) + rng.uniform(-0.25, 0.25)), 2)
                s2_ib_t = round(rng.uniform(7.5, 11.5), 2)
                s2_t = round(rng.uniform(2.2, 3.8), 2)
                floor_t = 3.0

                # Construct intervals top-down
                intervals = []
                cur = 0.0
                intervals.append((cur, round(cur + topsoil_t, 2), "TOPSOIL", "Soil", 0.0, 0.0, 0.0, 0.0, 1.55))
                cur = round(cur + topsoil_t, 2)
                intervals.append((cur, round(cur + weath_t, 2), "WEATHERED_OB", "Weathered Shale", 68.0, 4.5, 12.0, 0.25, 1.95))
                cur = round(cur + weath_t, 2)

                rem_ob = round(ob_thick - cur, 2)
                if s5_present and rem_ob > s5_thick + 4.5:
                    ob_above_s5 = round(rem_ob - s5_thick - 3.5, 2)
                    intervals.append((cur, round(cur + ob_above_s5, 2), "HARD_OB", "Sandstone", 78.0, 2.0, 2.5, 0.15, 2.42))
                    cur = round(cur + ob_above_s5, 2)
                    ash5 = round(16.5 + 2.5 * math.sin((e - X_MIN) / 600.0) + rng.uniform(-1.5, 1.5), 2)
                    cv5 = round(max(18.0, 29.8 - ash5 * 0.33 + rng.uniform(-0.4, 0.4)), 2)
                    intervals.append((cur, round(cur + s5_thick, 2), "Seam 5", "Bituminous Coal", ash5, cv5, 6.2, 0.72, 1.44))
                    cur = round(cur + s5_thick, 2)
                    intervals.append((cur, round(cur + 3.5, 2), "IB_S5_S4", "Siltstone", 76.0, 2.4, 3.0, 0.18, 2.40))
                    cur = round(cur + 3.5, 2)
                elif rem_ob > 1.0:
                    intervals.append((cur, round(cur + rem_ob, 2), "HARD_OB", "Sandstone", 79.0, 1.8, 2.4, 0.15, 2.44))
                    cur = round(cur + rem_ob, 2)

                # Seam 4 Upper
                spatial_ash_shift = 2.8 * math.sin((e - X_MIN) / 500.0) + 1.9 * math.cos((n - Y_MIN) / 450.0)
                ash4u = round(max(11.0, min(28.0, 16.2 + spatial_ash_shift + rng.uniform(-1.4, 1.4))), 2)
                cv4u = round(max(19.0, 30.2 - ash4u * 0.34 + rng.uniform(-0.3, 0.3)), 2)
                intervals.append((cur, round(cur + s4_up_t, 2), "Seam 4 Upper", "Bituminous Coal", ash4u, cv4u, 5.8, 0.85, 1.41))
                cur = round(cur + s4_up_t, 2)

                intervals.append((cur, round(cur + parting_t, 2), "PARTING", "Carbonaceous Shale", 62.0, 6.2, 4.0, 0.45, 2.18))
                cur = round(cur + parting_t, 2)

                ash4l = round(max(10.5, min(26.0, 14.8 + spatial_ash_shift * 0.9 + rng.uniform(-1.2, 1.2))), 2)
                cv4l = round(max(19.5, 30.6 - ash4l * 0.34 + rng.uniform(-0.3, 0.3)), 2)
                intervals.append((cur, round(cur + s4_lo_t, 2), "Seam 4 Lower", "Bituminous Coal", ash4l, cv4l, 5.6, 0.78, 1.39))
                cur = round(cur + s4_lo_t, 2)

                intervals.append((cur, round(cur + s2_ib_t, 2), "IB_S4_S2", "Sandstone", 81.0, 1.5, 2.2, 0.14, 2.46))
                cur = round(cur + s2_ib_t, 2)

                ash2 = round(max(11.0, min(25.0, 15.4 + spatial_ash_shift * 0.7 + rng.uniform(-1.3, 1.3))), 2)
                cv2 = round(max(20.0, 30.4 - ash2 * 0.34), 2)
                intervals.append((cur, round(cur + s2_t, 2), "Seam 2", "Bituminous Coal", ash2, cv2, 5.4, 0.92, 1.42))
                cur = round(cur + s2_t, 2)

                intervals.append((cur, round(cur + floor_t, 2), "FLOOR", "Dwyka Tillite", 86.0, 0.5, 1.8, 0.10, 2.55))
                total_depth = round(cur + floor_t, 2)

                w_col.writerow([hole_id, f"{e:.2f}", f"{n:.2f}", f"{rl:.2f}", f"{total_depth:.2f}"])
                w_sur.writerow([hole_id, "0.00", "-90.0", "0.0"])
                w_sur.writerow([hole_id, f"{total_depth:.2f}", "-89.2", "45.0"])

                for f_d, t_d, seam, lith, ash, cv, moist, sulp, rd in intervals:
                    w_lit.writerow([hole_id, f"{f_d:.2f}", f"{t_d:.2f}", seam, lith, f"{rng.uniform(93.0, 99.8):.1f}"])
                    w_asy.writerow([hole_id, f"{f_d:.2f}", f"{t_d:.2f}", ash, cv, moist, sulp, rd])

    # 2. Esri ASCII Grid & XYZ CSV Topography DTM (60 x 45 grid)
    asc_cols, asc_rows = 60, 45
    cell = 40.0
    with open(out_dir / "topography_dtm.asc", "w", encoding="utf-8") as f_asc:
        f_asc.write(f"ncols         {asc_cols}\n")
        f_asc.write(f"nrows         {asc_rows}\n")
        f_asc.write(f"xllcorner     {X_MIN:.2f}\n")
        f_asc.write(f"yllcorner     {Y_MIN:.2f}\n")
        f_asc.write(f"cellsize      {cell:.2f}\n")
        f_asc.write("NODATA_value  -9999\n")
        for r in range(asc_rows):
            y_val = Y_MAX - r * cell
            row_vals = [f"{_topo_z(X_MIN + c * cell, y_val):.2f}" for c in range(asc_cols)]
            f_asc.write(" ".join(row_vals) + "\n")

    with open(out_dir / "topography_dtm.csv", "w", newline="", encoding="utf-8") as f_dcsv:
        w = csv.writer(f_dcsv)
        w.writerow(["X", "Y", "Z"])
        for c in range(0, asc_cols, 2):
            for r in range(0, asc_rows, 2):
                x_val = X_MIN + c * cell
                y_val = Y_MIN + r * cell
                w.writerow([f"{x_val:.2f}", f"{y_val:.2f}", f"{_topo_z(x_val, y_val):.2f}"])

    # 3. AutoCAD DXF Pit Perimeter, Haul Roads & Dump Crest (EPSG:32735)
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    pit_crest = [
        (714250.0, 7125250.0, 1572.0),
        (715850.0, 7125250.0, 1576.0),
        (715850.0, 7126350.0, 1571.0),
        (714250.0, 7126350.0, 1568.0),
    ]
    pit_toe = [
        (714320.0, 7125320.0, 1544.0),
        (715780.0, 7125320.0, 1540.0),
        (715780.0, 7126280.0, 1538.0),
        (714320.0, 7126280.0, 1542.0),
    ]
    main_haul = [
        (714350.0, 7125450.0, 1544.0),
        (714950.0, 7125450.0, 1554.0),
        (715600.0, 7125850.0, 1565.0),
        (716050.0, 7126420.0, 1572.0),
        (716250.0, 7126560.0, 1573.0),
    ]
    dump_crest = [
        (714280.0, 7126430.0, 1582.0),
        (715150.0, 7126430.0, 1585.0),
        (715150.0, 7126720.0, 1584.0),
        (714280.0, 7126720.0, 1581.0),
    ]
    msp.add_polyline3d(pit_crest, close=True, dxfattribs={"layer": "PIT_CREST"})
    msp.add_polyline3d(pit_toe, close=True, dxfattribs={"layer": "PIT_TOE"})
    msp.add_polyline3d(main_haul, close=False, dxfattribs={"layer": "HAUL_ROAD_MAIN"})
    msp.add_polyline3d(dump_crest, close=True, dxfattribs={"layer": "DUMP_PERIMETER"})
    doc.saveas(str(out_dir / "pit_boundary_and_haul_roads.dxf"))

    # 4. Realistic Georeferenced 1024x768 RGB Aerial Orthophoto GeoTIFF (EPSG:32735)
    img_w, img_h = 1024, 768
    img = Image.new("RGB", (img_w, img_h), (64, 74, 52))
    draw = ImageDraw.Draw(img)
    # Highveld grass/veld tonal bands
    for strip_y in range(0, img_h, 24):
        shade = 58 + (strip_y * 7) % 18
        draw.rectangle([0, strip_y, img_w, strip_y + 24], fill=(shade + 6, shade + 14, shade - 8))
    # Map world (x, y) to pixel (px, py)
    def w2px(wx, wy):
        px = int((wx - (X_MIN - 100.0)) / ((X_MAX + 100.0) - (X_MIN - 100.0)) * img_w)
        py = int(((Y_MAX + 100.0) - wy) / ((Y_MAX + 100.0) - (Y_MIN - 100.0)) * img_h)
        return px, py

    # Open-cast pit benches & exposed black coal seam strips
    p_tl = w2px(714250.0, 7126350.0)
    p_br = w2px(715850.0, 7125250.0)
    draw.rectangle([p_tl[0], p_tl[1], p_br[0], p_br[1]], fill=(138, 116, 94), outline=(210, 195, 160), width=2)
    for s_idx in range(6):
        sx0 = 714320.0 + s_idx * 240.0
        tl = w2px(sx0, 7126280.0)
        br = w2px(sx0 + 185.0, 7125320.0)
        color = (34, 38, 44) if s_idx < 3 else (112, 92, 74)
        draw.rectangle([tl[0], tl[1], br[0], br[1]], fill=color, outline=(165, 145, 115), width=1)
    # North Overburden Spoil Dump
    dtl = w2px(714280.0, 7126720.0)
    dbr = w2px(715150.0, 7126430.0)
    draw.rectangle([dtl[0], dtl[1], dbr[0], dbr[1]], fill=(122, 112, 102), outline=(185, 175, 160), width=2)
    # ROM Pad & CHPP Complex (NE corner)
    ctl = w2px(715950.0, 7126680.0)
    cbr = w2px(716360.0, 7126350.0)
    draw.rectangle([ctl[0], ctl[1], cbr[0], cbr[1]], fill=(82, 86, 92), outline=(245, 158, 11), width=2)
    sp1 = w2px(716060.0, 7126500.0)
    sp2 = w2px(716200.0, 7126500.0)
    draw.ellipse([sp1[0]-18, sp1[1]-18, sp1[0]+18, sp1[1]+18], fill=(24, 26, 30), outline=(245, 158, 11), width=2)
    draw.ellipse([sp2[0]-18, sp2[1]-18, sp2[0]+18, sp2[1]+18], fill=(24, 26, 30), outline=(245, 158, 11), width=2)
    # Haul road ribbon
    road_px = [w2px(x, y) for x, y, _ in main_haul]
    draw.line(road_px, fill=(214, 184, 128), width=9)

    arr = np.transpose(np.array(img, dtype=np.uint8), (2, 0, 1))
    transform = from_bounds(X_MIN - 100.0, Y_MIN - 100.0, X_MAX + 100.0, Y_MAX + 100.0, img_w, img_h)
    with rasterio.open(
        out_dir / "aerial_orthophoto.tif",
        "w",
        driver="GTiff",
        height=img_h,
        width=img_w,
        count=3,
        dtype="uint8",
        crs="EPSG:32735",
        transform=transform,
    ) as dst:
        dst.write(arr)

    # 5. Float-Sink Washability CSV
    with open(out_dir / "seam4_float_sink_washability.csv", "w", newline="", encoding="utf-8") as f_wt:
        w = csv.writer(f_wt)
        w.writerow(["rd_cutpoint", "cumulative_yield", "product_ash", "product_cv", "reject_ash"])
        for row in [
            (1.30, 0.24, 7.2, 29.1, 74.0),
            (1.35, 0.43, 8.6, 28.3, 71.5),
            (1.40, 0.57, 10.1, 27.4, 69.2),
            (1.45, 0.69, 11.4, 26.6, 66.8),
            (1.50, 0.77, 12.7, 25.8, 64.1),
            (1.55, 0.83, 14.0, 25.0, 61.5),
            (1.65, 0.89, 16.5, 23.6, 56.8),
            (1.75, 0.93, 19.1, 22.1, 52.0),
            (1.90, 0.96, 22.4, 20.3, 47.0),
        ]:
            w.writerow(row)

    # 6. Operational Actuals CSV (aligned to ~14-day coal schedule ~360k t)
    with open(out_dir / "operational_actuals_q1.csv", "w", newline="", encoding="utf-8") as f_act:
        w = csv.writer(f_act)
        w.writerow(["record_date", "source_type", "area_or_node", "tonnes", "ash", "cv", "notes"])
        w.writerows([
            ("2026-01-04", "weighbridge", "S1-P1-S4U", 168500, 15.9, 24.7, "Weighbridge dispatch Strip 1"),
            ("2026-01-10", "weighbridge", "S2-P1-S4U", 174200, 16.4, 24.4, "Weighbridge dispatch Strip 2"),
            ("2026-01-12", "plant_feed", "CHPP 1200tph", 329400, 16.1, 24.6, "CV04 weightometer feed into CHPP"),
            ("2026-01-14", "lab_assay", "RB1 Export Siding", 253600, 13.4, 26.2, "RB1 export train composite SABS"),
        ])

    return out_dir


def populate_real_world_colliery(
    db_url: str,
    raster_dir: Path,
    pack_dir: Path = DEFAULT_PACK_DIR,
) -> dict:
    """Reset target DB to clean Alembic schema and populate full 1,000-borehole colliery."""
    t0 = time.perf_counter()
    os.environ["DATABASE_URL"] = db_url
    os.environ["RASTER_STORAGE_DIR"] = str(raster_dir)

    if db_url.startswith("sqlite:///"):
        db_file = Path(db_url.replace("sqlite:///", "", 1))
        if db_file.exists():
            db_file.unlink()
        db_file.parent.mkdir(parents=True, exist_ok=True)
    if raster_dir.exists():
        shutil.rmtree(raster_dir, ignore_errors=True)
    raster_dir.mkdir(parents=True, exist_ok=True)

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()

    from app.domain.models_calendar import Calendar, Period
    from app.domain.models_core import Role, Site, User
    from app.domain.models_flow import (
        ArcQualityObjective,
        FlowArc,
        FlowNetwork,
        FlowNode,
        StockpileConfig,
        WashPlantConfig,
    )
    from app.domain.models_resource import Activity, ActivityArea, MaterialType, QualityField, Resource
    from app.domain.models_scheduling import ScheduleVersion, Task
    from app.domain.models_shift_scheduling import (
        Crew,
        EquipmentUnit,
        FatigueRuleSet,
        LeaveAndMaintenanceWindow,
        Personnel,
        PersonnelQualification,
        Qualification,
        RosterTemplate,
    )
    from app.domain.models_wash_table import WashTable, WashTableRow
    from app.routers.precedence_router import AutoPrecedenceRequest, auto_generate_precedence
    from app.services.auth_service import AuthService
    from app.services.block_model_service import BlockModelConfig, EstimationConfig, get_block_model_service
    from app.services.borehole_import_service import get_borehole_import_service
    from app.services.cad_string_service import CADStringService
    from app.services.dxf_service import DXFEntityType, get_dxf_service
    from app.services.material_flow_optimizer import MaterialFlowConfig, material_flow_optimizer
    from app.services.production_optimizer import ProductionScheduleConfig, production_optimizer
    from app.services.raster_service import get_raster_service
    from app.services.reconciliation_service import ReconciliationService
    from app.services.seam_modeling_service import SeamModelingService
    from app.services.shift_scheduling_service import shift_scheduling_service
    from app.services.surface_service import get_surface_service

    # 1. Users & RBAC Roles
    admin_role = Role(name="admin", permissions=["ALL"])
    planner_role = Role(name="planner", permissions=["SITE_READ", "SCHEDULE_EDIT", "FLOW_EDIT", "GEOLOGY_EDIT", "SHIFT_EDIT"])
    geo_role = Role(name="geologist", permissions=["SITE_READ", "GEOLOGY_EDIT"])
    db.add_all([admin_role, planner_role, geo_role])
    db.flush()

    import secrets as _secrets
    demo_pw = os.environ.get("MINEOPT_DEMO_PASSWORD")
    if not demo_pw:
        demo_pw = _secrets.token_urlsafe(16)
        print(f"[INFO] MINEOPT_DEMO_PASSWORD not set; generated one-time demo password: {demo_pw}")
    pw_hash = AuthService.get_password_hash(demo_pw)
    u_admin = User(username="admin", display_name="Mine Technical Manager", password_hash=pw_hash, is_active=True)
    u_admin.roles = [admin_role]
    u_planner = User(username="planner_v3", display_name="Senior Mine Planner", password_hash=pw_hash, is_active=True)
    u_planner.roles = [admin_role]
    u_geo = User(username="chief_geo", display_name="Chief Coal Geologist", password_hash=pw_hash, is_active=True)
    u_geo.roles = [geo_role]
    db.add_all([u_admin, u_planner, u_geo])

    # 2. Site, Materials & Qualities
    site = Site(
        name="Mpumalanga Opencast Colliery (2.4km x 1.8km)",
        time_zone="Africa/Johannesburg",
        unit_system="Metric",
        crs_epsg=32735,
        crs_name="WGS 84 / UTM zone 35S",
    )
    db.add(site)
    db.flush()
    site_id = site.site_id
    site_name = site.name

    mat_coal_4 = MaterialType(site_id=site_id, name="Seam 4 ROM Coal", category="ROM", reporting_group="Coal", default_density=1.41)
    mat_coal_5 = MaterialType(site_id=site_id, name="Seam 5 ROM Coal", category="ROM", reporting_group="Coal", default_density=1.44)
    mat_ob_soft = MaterialType(site_id=site_id, name="Weathered Overburden", category="Waste", reporting_group="Waste", default_density=1.95)
    mat_ob_hard = MaterialType(site_id=site_id, name="Hard Sandstone OB", category="Waste", reporting_group="Waste", default_density=2.42)
    db.add_all([mat_coal_4, mat_coal_5, mat_ob_soft, mat_ob_hard])

    for qn, unit, basis, rule, cdir in [
        ("Ash_ADB", "%", "ADB", "WeightedAverage", "Max"),
        ("CV_ARB", "MJ/kg", "ARB", "WeightedAverage", "Min"),
        ("Moisture", "%", "ARB", "WeightedAverage", "Max"),
        ("Sulphur", "%", "ADB", "WeightedAverage", "Max"),
        ("RD", "t/m3", "ARB", "WeightedAverage", "Target"),
    ]:
        db.add(QualityField(site_id=site_id, name=qn, units=unit, basis=basis, aggregation_rule=rule, constraint_direction_default=cdir))
    db.flush()

    # 3. Bulk Import 1,000 Boreholes (~9,000 intervals)
    bh_svc = get_borehole_import_service(db)
    bh_res = bh_svc.import_boreholes_bulk(
        site_id=site_id,
        collar_content=(pack_dir / "collars.csv").read_bytes(),
        collar_filename="collars.csv",
        survey_content=(pack_dir / "surveys.csv").read_bytes(),
        survey_filename="surveys.csv",
        lithology_content=(pack_dir / "lithology.csv").read_bytes(),
        lithology_filename="lithology.csv",
        assay_content=(pack_dir / "assays.csv").read_bytes(),
        assay_filename="assays.csv",
        source_format="CSV",
    )

    # 4. Build Topography DTM + Seam 4 Surfaces + Pit Shell
    surf_svc = get_surface_service(db)
    dtm_pts = []
    with open(pack_dir / "topography_dtm.csv", "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            dtm_pts.append((float(row["X"]), float(row["Y"]), float(row["Z"])))
    topo_tin = surf_svc.create_tin_from_points(dtm_pts, name="Natural Topography DTM", surface_type="terrain", max_edge_length=260.0)
    topo_id = surf_svc.save_surface(topo_tin, site_id, source_type="csv", source_reference="topography_dtm.csv")

    seam_res = SeamModelingService(db).build_seam_surfaces(
        site_id=site_id,
        seam_name="Seam 4 Upper",
        grid_spacing_m=150.0,
        top_surface_id=topo_id,
        bow_depth_m=6.0,
    )

    pit_pts = [
        (714250.0, 7125250.0, 1572.0), (715850.0, 7125250.0, 1576.0),
        (715850.0, 7126350.0, 1571.0), (714250.0, 7126350.0, 1568.0),
        (714320.0, 7125320.0, 1544.0), (715780.0, 7125320.0, 1540.0),
        (715780.0, 7126280.0, 1538.0), (714320.0, 7126280.0, 1542.0),
        (715050.0, 7125800.0, 1540.0),
    ]
    pit_tin = surf_svc.create_tin_from_points(pit_pts, name="3-Bench Open Pit Shell", surface_type="pit_design")
    surf_svc.save_surface(pit_tin, site_id, source_type="design", source_reference="pit_shell")

    # 5. Ingest 1024x768 Georeferenced GeoTIFF Aerial Orthophoto
    ras_svc = get_raster_service(db)
    ras_svc.ingest_raster_overlay(
        db=db,
        site_id=site_id,
        storage_root=raster_dir,
        filename="aerial_orthophoto.tif",
        raw_bytes=(pack_dir / "aerial_orthophoto.tif").read_bytes(),
        name="Highveld Pit Aerial Orthophoto (EPSG:32735)",
        is_dem=False,
    )

    # 6. Import AutoCAD DXF Pit Perimeter & Haul Roads into CADStrings
    cad_svc = CADStringService(db)
    parsed_dxf = get_dxf_service().parse_bytes((pack_dir / "pit_boundary_and_haul_roads.dxf").read_bytes(), "pit_boundary_and_haul_roads.dxf")
    poly_types = {DXFEntityType.POLYLINE, DXFEntityType.LWPOLYLINE, DXFEntityType.LINE}
    for idx, ent in enumerate(getattr(parsed_dxf, "entities", []) or []):
        if ent.entity_type not in poly_types:
            continue
        pts = getattr(ent, "points", []) or []
        if len(pts) < 2:
            continue
        lname = (getattr(ent, "layer", None) or "CAD").lower()
        stype = "haul_road" if "haul" in lname or "ramp" in lname else ("dump" if "dump" in lname else "bench_crest")
        cad_svc.create_string(
            site_id=site_id,
            name=f"{getattr(ent, 'layer', 'CAD')}_{idx+1}",
            layer=getattr(ent, "layer", None) or "DEFAULT",
            string_type=stype,
            vertices=[(float(p.x), float(p.y), float(p.z)) for p in pts],
            is_closed=bool(getattr(ent, "is_closed", False)),
            color="#f59e0b" if stype == "haul_road" else "#38bdf8",
        )
    db.flush()

    # 7. Rotated 3D Coal Block Model & Kriging Estimation
    bm_svc = get_block_model_service(db)
    cids = list(getattr(bh_res, "collar_ids", []) or [])
    bm_cfg = BlockModelConfig(
        site_id=site_id,
        name="Seam 4 Resource Model (150x150x5m)",
        origin_x=X_MIN + 150.0,
        origin_y=Y_MIN + 150.0,
        origin_z=1530.0,
        block_size_x=150.0,
        block_size_y=150.0,
        block_size_z=5.0,
        count_x=14,
        count_y=10,
        count_z=6,
    )
    bm_res = bm_svc.create_block_model(bm_cfg, cids[:120] if len(cids) > 120 else cids)
    bm_svc.estimate_grades(
        bm_res.model_id,
        cids,
        EstimationConfig(
            quality_field="Ash_ADB",
            method="kriging",
            max_samples=12,
            search_radius=450.0,
            run_cross_validation=False,
        ),
    )
    if seam_res.get("roof_surface_id") and seam_res.get("floor_surface_id"):
        bm_svc.subblock_to_seams(
            bm_res.model_id,
            roof_surface_id=seam_res["roof_surface_id"],
            floor_surface_id=seam_res["floor_surface_id"],
            density_t_m3=1.41,
            material_type_id=mat_coal_4.material_type_id,
        )

    # 8. Resources, Activities, 14-Day (28 x 12h Day/Night Shift) Production & Roster Calendar
    act_ob = Activity(site_id=site_id, name="Overburden Stripping", moves_material=True, required_haulage=True)
    act_coal = Activity(site_id=site_id, name="Coal Coaling", moves_material=True, required_haulage=True)
    db.add_all([act_ob, act_coal])
    db.flush()

    res_ob1 = Resource(site_id=site_id, name="SHV-01 Liebherr R9400", resource_type="Excavator", base_rate=2650.0, base_rate_units="t/h", cost_per_tonne=1.85)
    res_dl = Resource(site_id=site_id, name="DL-01 Marion 8200 Dragline", resource_type="Dragline", base_rate=2200.0, base_rate_units="t/h", cost_per_tonne=1.40)
    res_coal1 = Resource(site_id=site_id, name="EX-02 CAT 6040 Coal", resource_type="Excavator", base_rate=1350.0, base_rate_units="t/h", cost_per_tonne=1.60)
    db.add_all([res_ob1, res_dl, res_coal1])

    cal = Calendar(site_id=site_id, name="2026 Q1 14-Day Shift Calendar (28 x 12h)")
    db.add(cal)
    db.flush()

    periods = []
    start_dt = datetime(2026, 1, 1, 6, 0)
    for d_idx in range(14):
        for sh_idx, sh_name in enumerate(("Day", "Night")):
            p_start = start_dt + timedelta(days=d_idx, hours=12 * sh_idx)
            p_end = p_start + timedelta(hours=12)
            p = Period(
                calendar_id=cal.calendar_id,
                name=f"D{d_idx+1:02d}-{sh_name[0]}",
                group_day=f"Day {d_idx+1:02d}",
                group_shift=sh_name,
                start_datetime=p_start,
                end_datetime=p_end,
                is_working_period=True,
                is_maintenance_window=False,
            )
            db.add(p)
            periods.append(p)
    db.flush()

    # 9. Slice 72 Real 3D Mining Strip Blocks (6 Strips x 4 Panels x 3 Benches: OB, S4 Upper, S4 Lower)
    # Scaled to a crisp ~1.44 Mt 28-shift plan (3.0:1 stripping ratio: ~1.08 Mt OB + ~360k t Coal)
    areas = []
    rng_blk = random.Random(77)
    for s_i in range(6):
        x0 = 714320.0 + s_i * 240.0
        x1 = x0 + 230.0
        for p_j in range(4):
            y0 = 7125320.0 + p_j * 240.0
            y1 = y0 + 230.0
            cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
            roof_z = _seam4_roof_z(cx, cy)
            top_z = _topo_z(cx, cy)
            poly = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
            area_m2 = 230.0 * 230.0

            benches = [
                ("OB", "Hard Sandstone OB", top_z, max(3.5, top_z - roof_z), mat_ob_hard, act_ob.activity_id, False, 78.0, 2.0, 2.40, 30 - s_i * 2, 45000.0),
                ("S4U", "Seam 4 Upper", roof_z, 3.1, mat_coal_4, act_coal.activity_id, True, 16.0 + rng_blk.uniform(-1.5, 2.0), 24.7 + rng_blk.uniform(-0.8, 0.8), 1.41, 28 - s_i * 2, 8500.0),
                ("S4L", "Seam 4 Lower", roof_z - 3.9, 2.4, mat_coal_4, act_coal.activity_id, True, 14.5 + rng_blk.uniform(-1.2, 1.8), 25.4 + rng_blk.uniform(-0.7, 0.7), 1.39, 26 - s_i * 2, 6500.0),
            ]
            for bcode, bname, b_top, b_h, mat_obj, aid, is_c, ash_v, cv_v, sg, prio, cut_t in benches:
                tonnes = round(cut_t * rng_blk.uniform(0.92, 1.08), 1)
                a_name = f"S{s_i+1}-P{p_j+1}-{bcode}"
                ar = ActivityArea(
                    site_id=site_id,
                    name=a_name,
                    activity_id=aid,
                    elevation_rl=round(b_top, 2),
                    priority=prio,
                    geometry={
                        "polygon": poly,
                        "position": [cx, b_top, cy],
                        "size": [230.0, b_h, 230.0],
                        "bottom_rl": round(b_top - b_h, 2),
                        "area_m2": area_m2,
                        "volume_bcm": round(area_m2 * b_h, 1),
                    },
                    slice_count=1,
                    slice_states=[{
                        "slice_index": 0,
                        "tonnes": tonnes,
                        "material": mat_obj.name,
                        "material_type_id": mat_obj.material_type_id,
                        "is_coal": is_c,
                        "quality_vector": {"Ash": round(ash_v, 2), "CV": round(cv_v, 2), "Ash_ADB": round(ash_v, 2), "CV_ARB": round(cv_v, 2)},
                    }],
                )
                db.add(ar)
                areas.append(ar)
    db.flush()

    auto_generate_precedence(
        AutoPrecedenceRequest(site_id=site_id, advance_azimuth_deg=90.0),
        db=db,
    )

    # 10. Solve 4-Crew 24/7 Continental Shift Roster first so MILP uses real manned ResourcePeriodParameters
    tpl = RosterTemplate(site_id=site_id, name="Continental 4-Crew (2D-2N-4O)", cycle_length_days=8, shift_duration_hours=12.0, changeover_loss_hours=0.5, pattern_json=["Day", "Day", "Night", "Night", "Off", "Off", "Off", "Off"])
    fat = FatigueRuleSet(site_id=site_id, name="MHSA 12h Fatigue Policy", max_consecutive_shifts=4, max_consecutive_nights=2, min_rest_hours_between_shifts=12.0)
    q_shv = Qualification(site_id=site_id, code="SHOVEL-OPS", name="Hydraulic Shovel 400t+", equipment_type="Excavator")
    q_trk = Qualification(site_id=site_id, code="HAUL-785", name="Rigid Dump Truck 136t", equipment_type="TruckFleet")
    db.add_all([tpl, fat, q_shv, q_trk])
    db.flush()

    crews = []
    for cname, offset in [("Crew Alpha", 0), ("Crew Bravo", 2), ("Crew Charlie", 4), ("Crew Delta", 6)]:
        c = Crew(site_id=site_id, name=cname, roster_template_id=tpl.template_id, cycle_offset_days=offset)
        db.add(c)
        crews.append(c)
    db.flush()

    names = [
        "Thabo Mokoena", "Sipho Dlamini", "Lindiwe Nkosi", "Pieter van der Merwe",
        "Nomsa Khumalo", "Kagiso Molefe", "Bongani Zulu", "Willem Botha",
        "Zanele Mahlangu", "Jaco Pretorius", "Mpho Ndlovu", "Siyabonga Cele",
        "Naledi Mbeki", "Hendrik Coetzee", "Lerato Sithole", "Francois Joubert",
        "Tshepo Modise", "Annelize Venter", "Sello Mofokeng", "Mandla Buthelezi",
        "Dineo Mashaba", "Ruan du Plessis", "Karabo Sebeko", "Gerrit Nel",
    ]
    now_dt = datetime.now(timezone.utc).replace(tzinfo=None)
    for idx_op, full_name in enumerate(names):
        op = Personnel(site_id=site_id, employee_code=f"MP-{101+idx_op}", full_name=full_name, crew_id=crews[idx_op % 4].crew_id)
        db.add(op)
        db.flush()
        exp = now_dt + timedelta(days=12 if idx_op in (2, 7) else 240)
        slot_in_crew = idx_op // 4
        qual_id = q_shv.qualification_id if slot_in_crew < 4 else q_trk.qualification_id
        db.add(PersonnelQualification(personnel_id=op.personnel_id, qualification_id=qual_id, issued_date=now_dt - timedelta(days=180), expiry_date=exp, is_active=True))

    eq_coal = EquipmentUnit(site_id=site_id, resource_id=res_coal1.resource_id, unit_code="6040-02", name="CAT 6040 Coal Shovel", required_qualification_id=q_shv.qualification_id)
    db.add_all([
        EquipmentUnit(site_id=site_id, resource_id=res_ob1.resource_id, unit_code="R9400-01", name="Liebherr R9400 Face Shovel", required_qualification_id=q_shv.qualification_id),
        EquipmentUnit(site_id=site_id, resource_id=res_dl.resource_id, unit_code="M8200-01", name="Marion 8200 Dragline", required_qualification_id=q_shv.qualification_id),
        eq_coal,
        EquipmentUnit(site_id=site_id, resource_id=res_ob1.resource_id, unit_code="785D-11", name="CAT 785D Haul Truck 11", required_qualification_id=q_trk.qualification_id),
    ])
    db.flush()
    db.add(LeaveAndMaintenanceWindow(site_id=site_id, target_type="equipment", target_id=eq_coal.unit_id, start_datetime=periods[4].start_datetime, end_datetime=periods[4].end_datetime, reason="Planned 2,000hr PM"))
    db.commit()

    roster_res = shift_scheduling_service.solve_roster(db=db, site_id=site_id, calendar_id=cal.calendar_id, fatigue_rule_set_id=fat.rule_set_id, persist=True, roll_up_capacity=True)
    assert roster_res["manned_unit_shifts"] >= 100, f"Roster solver manned too few shifts: {roster_res}"

    # 11. Two Production Schedule Versions (24-shift Base Published + 28-shift Operational Draft with Pinned Tasks)
    sv_base = ScheduleVersion(site_id=site_id, name="2026 Q1 Base Horizon Plan", schedule_type="Authoritative", status="Draft")
    db.add(sv_base)
    db.flush()
    res_b = production_optimizer.optimize(
        db,
        ProductionScheduleConfig(
            site_id=site_id,
            schedule_version_id=sv_base.version_id,
            horizon_start_period_id=periods[0].period_id,
            horizon_end_period_id=periods[23].period_id,
            mode="fast",
            time_limit_seconds=12.0,
        ),
    )
    assert res_b.success and res_b.total_tonnes > 0, f"Base schedule produced 0t: {res_b}"
    sv_base.status = "Published"
    sv_base.published_at = datetime.now(timezone.utc)

    sv_draft = ScheduleVersion(site_id=site_id, name="2026 Q1 Operational Draft", schedule_type="Operational", status="Draft")
    db.add(sv_draft)
    db.flush()
    res_d = production_optimizer.optimize(
        db,
        ProductionScheduleConfig(
            site_id=site_id,
            schedule_version_id=sv_draft.version_id,
            horizon_start_period_id=periods[0].period_id,
            horizon_end_period_id=periods[27].period_id,
            mode="fast",
            time_limit_seconds=12.0,
        ),
    )
    assert res_d.success and res_d.total_tonnes > 1_000_000, f"Draft schedule below 1Mt threshold: {res_d}"
    assert abs(res_d.total_tonnes - res_b.total_tonnes) > 10_000, f"Draft delta vs Base too small: {res_d.total_tonnes} vs {res_b.total_tonnes}"
    draft_coal_tasks = db.query(Task).filter(Task.schedule_version_id == sv_draft.version_id).limit(2).all()
    for dt in draft_coal_tasks:
        dt.status = "Pinned"
    db.commit()

    # 11. Material Flow Network & Float-Sink WashTable + CHPP Optimization
    wt = WashTable(site_id=site_id, name="Seam 4 Lab Float-Sink", source_reference="seam4_float_sink_washability.csv", table_format="Cumulative")
    db.add(wt)
    db.flush()
    with open(pack_dir / "seam4_float_sink_washability.csv", "r", encoding="utf-8") as f:
        for seq_i, r in enumerate(csv.DictReader(f)):
            db.add(WashTableRow(
                wash_table_id=wt.wash_table_id,
                rd_cutpoint=float(r["rd_cutpoint"]),
                cumulative_yield_fraction=float(r["cumulative_yield"]),
                product_quality_vector={"Ash": float(r["product_ash"]), "CV": float(r["product_cv"])},
                reject_quality_vector={"Ash": float(r["reject_ash"])},
                sequence=seq_i,
            ))

    net = FlowNetwork(site_id=site_id, name="Mpumalanga Pit-to-Siding Coal Network")
    db.add(net)
    db.flush()

    n_pit = FlowNode(network_id=net.network_id, name="Pit Coal Benches", node_type="Source", location_geometry={"position": [40, 120]})
    n_crush = FlowNode(network_id=net.network_id, name="Primary Crusher", node_type="Crusher", location_geometry={"position": [220, 120]}, capacity_tonnes=2500000.0)
    n_sp_w = FlowNode(network_id=net.network_id, name="ROM Stockpile West", node_type="Stockpile", location_geometry={"position": [400, 50, 1573.0]}, capacity_tonnes=350000.0)
    n_sp_e = FlowNode(network_id=net.network_id, name="ROM Stockpile East", node_type="Stockpile", location_geometry={"position": [400, 200, 1574.0]}, capacity_tonnes=350000.0)
    n_chpp = FlowNode(network_id=net.network_id, name="CHPP 1200tph", node_type="WashPlant", location_geometry={"position": [600, 110]}, capacity_tonnes=2000000.0)
    n_rb1 = FlowNode(network_id=net.network_id, name="RB1 Export Siding", node_type="ProductSink", location_geometry={"position": [830, 50]})
    n_eskom = FlowNode(network_id=net.network_id, name="Eskom Domestic Pad", node_type="ProductSink", location_geometry={"position": [830, 180]})
    n_disc = FlowNode(network_id=net.network_id, name="Coarse Discard Dump", node_type="Dump", location_geometry={"position": [600, 260]})
    db.add_all([n_pit, n_crush, n_sp_w, n_sp_e, n_chpp, n_rb1, n_eskom, n_disc])
    db.flush()

    db.add_all([
        StockpileConfig(node_id=n_sp_w.node_id, current_inventory_tonnes=42500.0, reclaim_method="FEL"),
        StockpileConfig(node_id=n_sp_e.node_id, current_inventory_tonnes=36800.0, reclaim_method="DozerTrap"),
        WashPlantConfig(node_id=n_chpp.node_id, wash_table_id=wt.wash_table_id, feed_capacity_tph=1200.0),
    ])

    arcs = [
        FlowArc(network_id=net.network_id, from_node_id=n_pit.node_id, to_node_id=n_crush.node_id, capacity_tonnes_per_period=1200000.0, cost_per_tonne=1.8),
        FlowArc(network_id=net.network_id, from_node_id=n_crush.node_id, to_node_id=n_sp_w.node_id, capacity_tonnes_per_period=650000.0, cost_per_tonne=0.45),
        FlowArc(network_id=net.network_id, from_node_id=n_crush.node_id, to_node_id=n_sp_e.node_id, capacity_tonnes_per_period=650000.0, cost_per_tonne=0.45),
        FlowArc(network_id=net.network_id, from_node_id=n_sp_w.node_id, to_node_id=n_chpp.node_id, capacity_tonnes_per_period=600000.0, cost_per_tonne=0.80),
        FlowArc(network_id=net.network_id, from_node_id=n_sp_e.node_id, to_node_id=n_chpp.node_id, capacity_tonnes_per_period=600000.0, cost_per_tonne=0.80),
        FlowArc(network_id=net.network_id, from_node_id=n_chpp.node_id, to_node_id=n_rb1.node_id, capacity_tonnes_per_period=800000.0, cost_per_tonne=1.2, benefit_per_tonne=98.0),
        FlowArc(network_id=net.network_id, from_node_id=n_sp_e.node_id, to_node_id=n_eskom.node_id, capacity_tonnes_per_period=450000.0, cost_per_tonne=1.1, benefit_per_tonne=54.0),
        FlowArc(network_id=net.network_id, from_node_id=n_chpp.node_id, to_node_id=n_disc.node_id, capacity_tonnes_per_period=450000.0, cost_per_tonne=0.9),
    ]
    db.add_all(arcs)
    db.flush()
    db.add(ArcQualityObjective(arc_id=arcs[5].arc_id, quality_field_id="Ash", objective_type="Max", max_value=14.5, hard_constraint=True, penalty_weight=50.0))
    db.commit()

    material_flow_optimizer.optimize(db, MaterialFlowConfig(site_id=site_id, schedule_version_id=sv_draft.version_id, network_id=net.network_id))

    # 11b. Seed Flow & CHPP Network + Reconciliation once schedule & roster exist

    # 13. Seed Real Reconciliation (Block-Aligned Q1 Actuals + Audited Stockpile Adjust)
    area_lookup = {a.area_id: a.name for a in areas}
    area_agg = {}
    for t_row in db.query(Task).filter(Task.schedule_version_id == sv_draft.version_id).all():
        if not t_row.activity_area_id or not (t_row.planned_quantity or 0):
            continue
        aname = area_lookup.get(t_row.activity_area_id)
        if not aname:
            continue
        qty = float(t_row.planned_quantity)
        qv = t_row.expected_quality_vector or {}
        rec = area_agg.setdefault(aname, {"tonnes": 0.0, "ash_num": 0.0, "ash_den": 0.0, "cv_num": 0.0, "cv_den": 0.0})
        rec["tonnes"] += qty
        if qv.get("Ash") is not None:
            rec["ash_num"] += qty * float(qv["Ash"])
            rec["ash_den"] += qty
        if qv.get("CV") is not None:
            rec["cv_num"] += qty * float(qv["CV"])
            rec["cv_den"] += qty

    rng_act = random.Random(2026)
    actual_rows = []
    total_weigh = 0.0
    for idx_blk, (aname, agg) in enumerate(sorted(area_agg.items())):
        factor = 0.81 if idx_blk == 0 else rng_act.uniform(0.94, 1.01)
        w_tonnes = round(agg["tonnes"] * factor, 1)
        total_weigh += w_tonnes
        p_ash = (agg["ash_num"] / agg["ash_den"]) if agg["ash_den"] > 0 else 16.0
        p_cv = (agg["cv_num"] / agg["cv_den"]) if agg["cv_den"] > 0 else 24.5
        rec_day = f"2026-01-{(idx_blk % 14) + 1:02d}"
        actual_rows.append((rec_day, "weighbridge", aname, w_tonnes, round(p_ash + 0.3, 2), round(p_cv - 0.15, 2), f"Weighbridge dispatch {aname}"))

    actual_rows.append(("2026-01-14", "plant_feed", "CHPP 1200tph", round(total_weigh * 0.982, 1), 16.2, 24.5, "CV04 weightometer feed into CHPP"))
    actual_rows.append(("2026-01-14", "lab_assay", "RB1 Export Siding", round(total_weigh * 0.24, 1), 13.6, 26.1, "RB1 export train composite SABS"))

    with open(pack_dir / "operational_actuals_q1.csv", "w", newline="", encoding="utf-8") as f_act:
        w = csv.writer(f_act)
        w.writerow(["record_date", "source_type", "area_or_node", "tonnes", "ash", "cv", "notes"])
        w.writerows(actual_rows)

    recon = ReconciliationService(db)
    recon.import_actuals_csv(site_id=site_id, csv_bytes=(pack_dir / "operational_actuals_q1.csv").read_bytes())
    recon.adjust_stockpile(node_id=n_sp_w.node_id, surveyed_tonnes=44150.0, reason="Q1 drone photogrammetry stockpile check", adjusted_by="chief_geo")
    kpis = recon.compute_kpis(site_id=site_id, schedule_version_id=sv_draft.version_id, save_snapshot=True)
    assert 0.85 <= (kpis["f1_model_to_mine"] or 0) <= 1.05, f"F1 out of range: {kpis}"
    assert 0.85 <= (kpis["f2_mine_to_plant"] or 0) <= 1.05, f"F2 out of range: {kpis}"
    assert 0.85 <= (kpis["f3_model_to_plant"] or 0) <= 1.05, f"F3 out of range: {kpis}"
    assert (kpis["spatial_compliance_pct"] or 0) >= 80.0, f"Spatial compliance too low: {kpis}"

    elapsed = round(time.perf_counter() - t0, 2)
    db.close()
    engine.dispose()
    return {
        "site_id": site_id,
        "site_name": site_name,
        "boreholes_imported": getattr(bh_res, "collars_imported", 0),
        "intervals_imported": getattr(bh_res, "intervals_imported", 0),
        "mining_blocks": len(areas),
        "elapsed_seconds": elapsed,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate & load real-world Mpumalanga Colliery dataset")
    parser.add_argument("--pack-dir", type=Path, default=DEFAULT_PACK_DIR)
    parser.add_argument("--db-url", type=str, default=os.environ.get("DATABASE_URL", f"sqlite:///{BACKEND_ROOT / 'mineopt_pro.db'}"))
    parser.add_argument("--raster-dir", type=Path, default=BACKEND_ROOT / "storage" / "rasters")
    parser.add_argument("--files-only", action="store_true")
    args = parser.parse_args()

    out = generate_field_files(args.pack_dir)
    print(f"Generated importable field pack in: {out}")
    if not args.files_only:
        summary = populate_real_world_colliery(args.db_url, args.raster_dir, args.pack_dir)
        print(f"Populated DB: {summary}")
