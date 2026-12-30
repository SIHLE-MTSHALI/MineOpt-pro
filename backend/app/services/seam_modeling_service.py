"""
Stratigraphic Coal / Layered Seam Modeling Service (Phase 3).

Builds continuous 2.5D seam surfaces & isopachs directly from borehole picks:
- Roof Elevation TIN (SEAM_ROOF)
- Floor Elevation TIN (SEAM_FLOOR)
- Topography / Base-of-Weathering (BOW) erosion truncation
- Fault-aware partitioning
- In-situ Volume (m3), Average Thickness (m), Area (m2), Tonnes (t), and Weighted Qualities
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Collection, Dict, List, Optional, Tuple
import numpy as np
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
from scipy.spatial import cKDTree
from shapely.geometry import Point as ShapelyPoint, Polygon as ShapelyPolygon
from shapely.prepared import prep
from sqlalchemy.orm import Session

from ..domain.models_borehole import Borehole3DTrace, BoreholeAssay, BoreholeCollar, BoreholeInterval
from ..domain.models_surface import CADString, StringType, Surface, SurfaceType
from .compositing_service import interpolate_point_on_trace
from .surface_service import Point3D, SurfaceService, TINSurface, Triangle


class SeamModelingService:
    """Stratigraphic seam roof/floor/isopach surface and reserve engine."""

    def __init__(self, db: Session):
        self.db = db

    def list_seams(self, site_id: str) -> List[Dict[str, Any]]:
        """List distinct named seams detected in imported borehole intervals."""
        collars = (
            self.db.query(BoreholeCollar.collar_id)
            .filter(BoreholeCollar.site_id == site_id)
            .all()
        )
        cids = [c.collar_id for c in collars]
        if not cids:
            return []
        ivs = (
            self.db.query(BoreholeInterval)
            .filter(
                BoreholeInterval.collar_id.in_(cids),
                BoreholeInterval.seam_name.isnot(None),
            )
            .all()
        )
        stats: Dict[str, Dict[str, Any]] = {}
        for iv in ivs:
            name = (iv.seam_name or "").strip()
            if not name:
                continue
            entry = stats.setdefault(name, {"seam_name": name, "hole_ids": set(), "thicknesses": []})
            entry["hole_ids"].add(iv.collar_id)
            entry["thicknesses"].append(max(0.0, float(iv.to_depth - iv.from_depth)))
        out = []
        for s in sorted(stats.values(), key=lambda x: x["seam_name"]):
            ths = s["thicknesses"]
            out.append(
                {
                    "seam_name": s["seam_name"],
                    "intercept_count": len(ths),
                    "hole_count": len(s["hole_ids"]),
                    "avg_thickness_m": round(sum(ths) / len(ths), 2) if ths else 0.0,
                }
            )
        return out

    @staticmethod
    def _grid_to_masked_tin(
        gx: np.ndarray,
        gy: np.ndarray,
        gz: np.ndarray,
        valid_mask: np.ndarray,
        name: str,
        surface_type: str,
        seam_name: str,
    ) -> TINSurface:
        ny, nx = gz.shape
        vert_idx = np.full((ny, nx), -1, dtype=int)
        vertices: List[Point3D] = []
        for iy in range(ny):
            for ix in range(nx):
                if valid_mask[iy, ix] and np.isfinite(gz[iy, ix]):
                    vert_idx[iy, ix] = len(vertices)
                    vertices.append(Point3D(x=float(gx[iy, ix]), y=float(gy[iy, ix]), z=float(gz[iy, ix])))

        triangles: List[Triangle] = []
        for iy in range(ny - 1):
            for ix in range(nx - 1):
                i00 = vert_idx[iy, ix]
                i10 = vert_idx[iy, ix + 1]
                i01 = vert_idx[iy + 1, ix]
                i11 = vert_idx[iy + 1, ix + 1]
                if i00 >= 0 and i10 >= 0 and i11 >= 0:
                    triangles.append(Triangle(i=int(i00), j=int(i10), k=int(i11)))
                if i00 >= 0 and i11 >= 0 and i01 >= 0:
                    triangles.append(Triangle(i=int(i00), j=int(i11), k=int(i01)))

        return TINSurface(
            name=name,
            vertices=vertices,
            triangles=triangles,
            surface_type=surface_type,
            seam_name=seam_name,
        )

    def build_seam_surfaces(
        self,
        site_id: str,
        seam_name: str,
        grid_spacing_m: float = 25.0,
        top_surface_id: Optional[str] = None,
        bow_depth_m: float = 0.0,
        density_t_m3: float = 1.45,
        quality_fields: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Interpolate Roof, Floor, and Thickness grids for `seam_name`, optionally clip against
        Topography / Base-of-Weathering (BOW), and persist Roof/Floor TIN surfaces.
        """
        collars = (
            self.db.query(BoreholeCollar)
            .filter(BoreholeCollar.site_id == site_id)
            .all()
        )
        if not collars:
            raise ValueError("Site has no boreholes")

        cid_map = {c.collar_id: c for c in collars}
        cids = list(cid_map.keys())
        traces_all = (
            self.db.query(Borehole3DTrace)
            .filter(Borehole3DTrace.collar_id.in_(cids))
            .order_by(Borehole3DTrace.collar_id, Borehole3DTrace.sequence)
            .all()
        )
        tr_map: Dict[str, List[Borehole3DTrace]] = {}
        for t in traces_all:
            tr_map.setdefault(t.collar_id, []).append(t)

        ivs = (
            self.db.query(BoreholeInterval)
            .filter(
                BoreholeInterval.collar_id.in_(cids),
                BoreholeInterval.seam_name == seam_name,
            )
            .all()
        )
        if len(ivs) < 3:
            raise ValueError(f"Seam '{seam_name}' requires at least 3 borehole intercepts (found {len(ivs)})")

        by_cid: Dict[str, List[BoreholeInterval]] = {}
        for iv in ivs:
            by_cid.setdefault(iv.collar_id, []).append(iv)

        pts_xy: List[Tuple[float, float]] = []
        roof_zs: List[float] = []
        floor_zs: List[float] = []
        q_samples: Dict[str, List[float]] = {}

        for cid, h_ivs in by_cid.items():
            collar = cid_map[cid]
            tr_list = tr_map.get(cid, [])
            fd = min(x.from_depth for x in h_ivs)
            td = max(x.to_depth for x in h_ivs)
            rx, ry, rz = interpolate_point_on_trace(collar, tr_list, fd)
            _fx, _fy, fz = interpolate_point_on_trace(collar, tr_list, td)
            pts_xy.append((rx, ry))
            roof_zs.append(rz)
            floor_zs.append(fz)

            # Collect thickness-weighted qualities per intercept
            q_num: Dict[str, float] = {}
            q_den: Dict[str, float] = {}
            for x in h_ivs:
                thk = max(0.01, float(x.to_depth - x.from_depth))
                for k, v in (x.quality_vector or {}).items():
                    if quality_fields and k not in quality_fields:
                        continue
                    if v is not None:
                        q_num[k] = q_num.get(k, 0.0) + float(v) * thk
                        q_den[k] = q_den.get(k, 0.0) + thk
            for k in q_num:
                q_samples.setdefault(k, []).append(q_num[k] / (q_den[k] or 1.0))

        pts_arr = np.array(pts_xy, dtype=float)
        roof_arr = np.array(roof_zs, dtype=float)
        floor_arr = np.array(floor_zs, dtype=float)

        min_x, min_y = float(pts_arr[:, 0].min()), float(pts_arr[:, 1].min())
        max_x, max_y = float(pts_arr[:, 0].max()), float(pts_arr[:, 1].max())
        step = max(2.0, float(grid_spacing_m))
        xs = np.arange(min_x, max_x + step * 0.5, step)
        ys = np.arange(min_y, max_y + step * 0.5, step)
        if len(xs) < 2:
            xs = np.linspace(min_x, max_x + 1.0, 2)
        if len(ys) < 2:
            ys = np.linspace(min_y, max_y + 1.0, 2)
        gx, gy = np.meshgrid(xs, ys)

        lin_roof = LinearNDInterpolator(pts_arr, roof_arr)
        lin_floor = LinearNDInterpolator(pts_arr, floor_arr)
        nn_roof = NearestNDInterpolator(pts_arr, roof_arr)
        nn_floor = NearestNDInterpolator(pts_arr, floor_arr)

        grid_roof = lin_roof(gx, gy)
        hull_mask = np.isfinite(grid_roof)
        grid_roof = np.where(hull_mask, grid_roof, nn_roof(gx, gy))

        grid_floor = lin_floor(gx, gy)
        grid_floor = np.where(np.isfinite(grid_floor), grid_floor, nn_floor(gx, gy))

        # Apply Topography / Base-of-Weathering (BOW) truncation
        if top_surface_id:
            surf_svc = SurfaceService(self.db)
            topo_tin = surf_svc.load_surface(top_surface_id)
            if topo_tin:
                ny, nx = gx.shape
                for iy in range(ny):
                    for ix in range(nx):
                        if not hull_mask[iy, ix]:
                            continue
                        tz = surf_svc.query_elevation(topo_tin, float(gx[iy, ix]), float(gy[iy, ix]))
                        if tz is not None:
                            cap = float(tz) - float(bow_depth_m)
                            if grid_roof[iy, ix] > cap:
                                grid_roof[iy, ix] = cap

        thick_grid = np.where(hull_mask, grid_roof - grid_floor, np.nan)
        valid_mask = hull_mask & (thick_grid > 0.05)

        cell_area = step * step
        valid_thk = thick_grid[valid_mask]
        area_m2 = float(valid_thk.size * cell_area)
        vol_m3 = float(np.sum(valid_thk) * cell_area) if valid_thk.size else 0.0
        avg_thk = float(np.mean(valid_thk)) if valid_thk.size else 0.0
        in_situ_tonnes = vol_m3 * float(density_t_m3)

        surf_svc = SurfaceService(self.db)
        roof_tin = self._grid_to_masked_tin(
            gx, gy, grid_roof, valid_mask, f"{seam_name} Roof", SurfaceType.SEAM_ROOF.value, seam_name
        )
        floor_tin = self._grid_to_masked_tin(
            gx, gy, grid_floor, valid_mask, f"{seam_name} Floor", SurfaceType.SEAM_FLOOR.value, seam_name
        )
        roof_id = surf_svc.save_surface(roof_tin, site_id, source_type="seam_modeling")
        floor_id = surf_svc.save_surface(floor_tin, site_id, source_type="seam_modeling")

        mean_qualities = {
            k: round(float(np.mean(vals)), 3) for k, vals in q_samples.items() if vals
        }

        return {
            "seam_name": seam_name,
            "intercept_holes": len(pts_xy),
            "roof_surface_id": roof_id,
            "floor_surface_id": floor_id,
            "area_m2": round(area_m2, 2),
            "volume_m3": round(vol_m3, 2),
            "avg_thickness_m": round(avg_thk, 3),
            "in_situ_tonnes": round(in_situ_tonnes, 2),
            "bow_depth_m": bow_depth_m,
            "mean_qualities": mean_qualities,
        }

    # =========================================================================
    # MULTI-SEAM STRATIGRAPHIC ENGINE, CONTOURS & RESERVES
    # =========================================================================

    @staticmethod
    def _cache_dir() -> Path:
        base = os.environ.get("RASTER_STORAGE_DIR")
        p = (Path(base).parent / "strat_cache") if base else (Path(tempfile.gettempdir()) / "mineopt_strat_cache")
        p.mkdir(parents=True, exist_ok=True)
        return p

    @staticmethod
    def _fault_side_signature(x: float, y: float, fault_lines: List[List[List[float]]]) -> Tuple[int, ...]:
        """Classify which side of each 2D polyline fault a point (x, y) lies on."""
        sig = []
        for line in fault_lines:
            if len(line) < 2:
                continue
            # Use the closest segment of the fault polyline to determine side reliably
            best_d2 = float("inf")
            best_cross = 1.0
            for k in range(len(line) - 1):
                x0, y0 = float(line[k][0]), float(line[k][1])
                x1, y1 = float(line[k + 1][0]), float(line[k + 1][1])
                dx, dy = x1 - x0, y1 - y0
                seg_l2 = dx * dx + dy * dy
                if seg_l2 < 1e-9:
                    continue
                t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / seg_l2))
                px, py = x0 + t * dx, y0 + t * dy
                d2 = (x - px) ** 2 + (y - py) ** 2
                if d2 < best_d2:
                    best_d2 = d2
                    best_cross = dx * (y - y0) - dy * (x - x0)
            sig.append(1 if best_cross >= 0.0 else -1)
        return tuple(sig)

    @staticmethod
    def _interp_grid_with_faults(
        pts_xy: np.ndarray,
        vals: np.ndarray,
        gx: np.ndarray,
        gy: np.ndarray,
        fault_lines: Optional[List[List[List[float]]]] = None,
    ) -> np.ndarray:
        """Interpolate scattered borehole picks onto (gx, gy), respecting fault partition lines."""
        if not fault_lines:
            lin = LinearNDInterpolator(pts_xy, vals)
            near = NearestNDInterpolator(pts_xy, vals)
            out = lin(gx, gy)
            nan_mask = ~np.isfinite(out)
            if np.any(nan_mask):
                out[nan_mask] = near(gx[nan_mask], gy[nan_mask])
            return out

        pt_sigs = [SeamModelingService._fault_side_signature(float(p[0]), float(p[1]), fault_lines) for p in pts_xy]
        by_sig: Dict[Tuple[int, ...], List[int]] = {}
        for idx, s in enumerate(pt_sigs):
            by_sig.setdefault(s, []).append(idx)

        out = np.full(gx.shape, np.nan, dtype=float)
        ny, nx = gx.shape
        # Evaluate partition interpolators
        interps = {}
        for sig, idxs in by_sig.items():
            sub_xy = pts_xy[idxs]
            sub_v = vals[idxs]
            lin_s = LinearNDInterpolator(sub_xy, sub_v) if len(idxs) >= 3 else None
            near_s = NearestNDInterpolator(sub_xy, sub_v)
            interps[sig] = (lin_s, near_s)

        lin_all = LinearNDInterpolator(pts_xy, vals)
        near_all = NearestNDInterpolator(pts_xy, vals)

        for iy in range(ny):
            for ix in range(nx):
                x, y = float(gx[iy, ix]), float(gy[iy, ix])
                sig = SeamModelingService._fault_side_signature(x, y, fault_lines)
                if sig in interps:
                    lin_s, near_s = interps[sig]
                    v = float(lin_s(x, y)) if lin_s is not None else float("nan")
                    if not math.isfinite(v):
                        v = float(near_s(x, y))
                else:
                    v = float(lin_all(x, y))
                    if not math.isfinite(v):
                        v = float(near_all(x, y))
                out[iy, ix] = v
        return out

    def _upsert_seam_surface(self, tin: TINSurface, site_id: str) -> str:
        """Save a seam surface cleanly, replacing any previous modeled surface with identical name & type."""
        existing = (
            self.db.query(Surface)
            .filter(
                Surface.site_id == site_id,
                Surface.name == tin.name,
                Surface.surface_type == tin.surface_type,
            )
            .all()
        )
        for row in existing:
            self.db.delete(row)
        if existing:
            self.db.flush()
        return SurfaceService(self.db).save_surface(tin, site_id, source_type="seam_modeling")

    def build_stratigraphic_model(
        self,
        site_id: str,
        seam_order: Optional[List[str]] = None,
        grid_spacing_m: float = 120.0,
        top_surface_id: Optional[str] = None,
        bow_depth_m: float = 4.0,
        fault_lines: Optional[List[List[List[float]]]] = None,
        min_mining_thickness_m: float = 0.5,
        roof_loss_m: float = 0.05,
        floor_loss_m: float = 0.05,
        roof_dilution_m: float = 0.05,
        floor_dilution_m: float = 0.05,
        dilution_density: float = 2.35,
        dilution_ash: float = 75.0,
        coal_density: float = 1.38,
        waste_density: float = 2.30,
        measured_radius_m: float = 450.0,
        indicated_radius_m: float = 950.0,
        explicit_overrides: Optional[Collection[str]] = None,
        save_surfaces: bool = True,
    ) -> Dict[str, Any]:
        """
        Conformable multi-seam stratigraphic modeler:
        - Auto-orders seams top-down (unless specified)
        - Enforces non-crossing horizons & Base-of-Weathering (BOW / LOX) truncation
        - Supports fault-line domain partitioning
        - Computes thickness isopachs, OB/IB depth, strip ratio (BCM/t), Loss & Dilution ROM tonnes,
          and JORC/SAMREC Measured / Indicated / Inferred reserve statement.
        """
        collars = self.db.query(BoreholeCollar).filter(BoreholeCollar.site_id == site_id).all()
        if not collars:
            raise ValueError("Site has no boreholes")

        cid_map = {c.collar_id: c for c in collars}
        cids = list(cid_map.keys())
        traces_all = (
            self.db.query(Borehole3DTrace)
            .filter(Borehole3DTrace.collar_id.in_(cids))
            .order_by(Borehole3DTrace.collar_id, Borehole3DTrace.sequence)
            .all()
        )
        tr_map: Dict[str, List[Borehole3DTrace]] = {}
        for t in traces_all:
            tr_map.setdefault(t.collar_id, []).append(t)

        ivs_all = (
            self.db.query(BoreholeInterval)
            .filter(BoreholeInterval.collar_id.in_(cids), BoreholeInterval.seam_name.isnot(None))
            .all()
        )
        seam_stats_tmp: Dict[str, List[float]] = {}
        by_seam_cid: Dict[str, Dict[str, List[BoreholeInterval]]] = {}
        for iv in ivs_all:
            sname = (iv.seam_name or "").strip()
            if not sname:
                continue
            by_seam_cid.setdefault(sname, {}).setdefault(iv.collar_id, []).append(iv)
            seam_stats_tmp.setdefault(sname, []).append(float(cid_map[iv.collar_id].elevation - iv.from_depth))

        if seam_order:
            ordered_seams = [s for s in seam_order if len(by_seam_cid.get(s, {})) >= 3]
        else:
            # Auto-order seams top-down by mean roof RL descending, keeping seams with >= 10 intercepts (or >= 3 for small sites)
            min_holes = 10 if len(collars) >= 40 else 3
            eligible = [(s, float(np.mean(rls))) for s, rls in seam_stats_tmp.items() if len(by_seam_cid.get(s, {})) >= min_holes]
            if not eligible:
                eligible = [(s, float(np.mean(rls))) for s, rls in seam_stats_tmp.items() if len(by_seam_cid.get(s, {})) >= 3]
            eligible.sort(key=lambda item: item[1], reverse=True)
            ordered_seams = [s for s, _ in eligible]

        if not ordered_seams:
            raise ValueError("No correlatable coal seams (>= 3 intercepts) found")

        # Shared regular UTM grid covering borehole collars
        all_xy = np.array([[c.easting, c.northing] for c in collars], dtype=float)
        all_z = np.array([c.elevation for c in collars], dtype=float)
        min_x, min_y = float(all_xy[:, 0].min()), float(all_xy[:, 1].min())
        max_x, max_y = float(all_xy[:, 0].max()), float(all_xy[:, 1].max())
        step = max(5.0, float(grid_spacing_m))
        xs = np.arange(min_x, max_x + step * 0.5, step)
        ys = np.arange(min_y, max_y + step * 0.5, step)
        if len(xs) < 4:
            xs = np.linspace(min_x, max_x + 10.0, 6)
            step = float(xs[1] - xs[0])
        if len(ys) < 4:
            ys = np.linspace(min_y, max_y + 10.0, 6)
        gx, gy = np.meshgrid(xs, ys)
        ny, nx = gx.shape
        cell_area = float((xs[1] - xs[0]) * (ys[1] - ys[0]))

        # Hull mask from all collars
        collar_lin = LinearNDInterpolator(all_xy, all_z)
        collar_near = NearestNDInterpolator(all_xy, all_z)
        topo_grid = collar_lin(gx, gy)
        hull_mask = np.isfinite(topo_grid)
        topo_grid = np.where(hull_mask, topo_grid, collar_near(gx, gy))

        surf_svc = SurfaceService(self.db)
        if not top_surface_id:
            trow = (
                self.db.query(Surface)
                .filter(Surface.site_id == site_id, Surface.surface_type == SurfaceType.TERRAIN.value)
                .order_by(Surface.created_at.desc())
                .first()
            )
            top_surface_id = trow.surface_id if trow else None
        if top_surface_id:
            topo_tin = surf_svc.load_surface(top_surface_id)
            if topo_tin:
                for iy in range(ny):
                    for ix in range(nx):
                        tz = surf_svc.query_elevation(topo_tin, float(gx[iy, ix]), float(gy[iy, ix]))
                        if tz is not None:
                            topo_grid[iy, ix] = float(tz)

        bow_grid = topo_grid - float(bow_depth_m)
        prev_floor = None
        has_overlying_valid = np.zeros((ny, nx), dtype=bool)
        total_coal_m = np.zeros((ny, nx), dtype=float)
        total_rom_t_grid = np.zeros((ny, nx), dtype=float)
        total_waste_m = np.zeros((ny, nx), dtype=float)
        any_seam_valid = np.zeros((ny, nx), dtype=bool)
        loss_m_total = max(0.0, float(roof_loss_m) + float(floor_loss_m))
        dil_m_total = max(0.0, float(roof_dilution_m) + float(floor_dilution_m))

        seam_results: List[Dict[str, Any]] = []
        seam_grids_cache: Dict[str, Dict[str, np.ndarray]] = {}

        for sname in ordered_seams:
            cid_groups = by_seam_cid[sname]
            s_xy, s_roof, s_thk, s_ash, s_cv = [], [], [], [], []
            for cid, h_ivs in cid_groups.items():
                col = cid_map[cid]
                tr_list = tr_map.get(cid, [])
                fd = min(x.from_depth for x in h_ivs)
                td = max(x.to_depth for x in h_ivs)
                rx, ry, rz = interpolate_point_on_trace(col, tr_list, fd)
                _fx, _fy, fz = interpolate_point_on_trace(col, tr_list, td)
                thk = max(0.05, rz - fz)
                s_xy.append((rx, ry))
                s_roof.append(rz)
                s_thk.append(thk)

                ash_num = ash_den = cv_num = cv_den = 0.0
                for x in h_ivs:
                    w = max(0.01, float(x.to_depth - x.from_depth))
                    qv = x.quality_vector or {}
                    a_v = qv.get("Ash_ADB", qv.get("Ash", qv.get("ash")))
                    c_v = qv.get("CV_ARB", qv.get("CV", qv.get("cv")))
                    if a_v is not None:
                        ash_num += float(a_v) * w
                        ash_den += w
                    if c_v is not None:
                        cv_num += float(c_v) * w
                        cv_den += w
                s_ash.append((ash_num / ash_den) if ash_den > 0 else 12.0)
                s_cv.append((cv_num / cv_den) if cv_den > 0 else 21.0)

            pts_s = np.array(s_xy, dtype=float)
            roof_g = self._interp_grid_with_faults(pts_s, np.array(s_roof), gx, gy, fault_lines)
            thk_g = np.clip(self._interp_grid_with_faults(pts_s, np.array(s_thk), gx, gy, fault_lines), 0.0, 100.0)
            ash_g = np.clip(self._interp_grid_with_faults(pts_s, np.array(s_ash), gx, gy, fault_lines), 1.0, 85.0)
            cv_g = np.clip(self._interp_grid_with_faults(pts_s, np.array(s_cv), gx, gy, fault_lines), 1.0, 36.0)

            # Enforce conformable non-crossing stratigraphy below BOW & overlying seam floor
            # Clamp THICKNESS to available space — never push floor_g downward through underlying seams!
            # GEO-M5: Only subtract 0.3m interburden standoff where a valid overlying seam actually exists!
            if prev_floor is None:
                upper_cap = bow_grid
            else:
                upper_cap = np.where(has_overlying_valid, np.minimum(bow_grid, prev_floor - 0.3), bow_grid)
            raw_floor_g = roof_g - thk_g
            roof_clamped = np.minimum(roof_g, upper_cap)
            floor_g = np.minimum(raw_floor_g, roof_clamped)
            eff_thk_g = np.maximum(0.0, roof_clamped - floor_g)
            clamped_cells = int(np.sum(hull_mask & (roof_clamped < roof_g - 1e-6)))

            # Extrapolation distance check (borehole distance proxy — requires CP review)
            tree = cKDTree(pts_s)
            dists, _ = tree.query(np.column_stack([gx.ravel(), gy.ravel()]))
            dists = dists.reshape((ny, nx))
            max_extrap_m = max(float(indicated_radius_m) * 1.5, 1500.0)
            extrap_mask = hull_mask & (dists > max_extrap_m)
            extrapolated_cells = int(np.sum(extrap_mask))

            valid_s = hull_mask & (~extrap_mask) & (eff_thk_g >= float(min_mining_thickness_m))
            any_seam_valid |= valid_s

            # Overburden / Interburden thickness above this seam (using pre-update prev_floor)
            if prev_floor is None or sname == ordered_seams[0]:
                ob_above_g = np.maximum(0.0, topo_grid - roof_clamped)
            else:
                # GEO-M5: Where no valid overlying seam exists, overburden is full depth from topo_grid
                ob_above_g = np.where(
                    has_overlying_valid,
                    np.maximum(0.0, prev_floor - roof_clamped),
                    np.maximum(0.0, topo_grid - roof_clamped),
                )

            # GEO-M5: Only advance prev_floor where this seam is actually VALID so absent/pinched upper seams
            # never erase overburden cover for lower seams!
            if prev_floor is None:
                prev_floor = np.where(valid_s, np.minimum(upper_cap, floor_g), topo_grid)
            else:
                prev_floor = np.where(valid_s, np.minimum(upper_cap, floor_g), prev_floor)
            has_overlying_valid |= valid_s

            # Stratigraphic roof/floor loss & dilution calculations per valid cell
            rec_thk_g = np.where(valid_s, np.maximum(0.0, eff_thk_g - loss_m_total), 0.0)
            dil_thk_g = np.where(valid_s & (rec_thk_g > 0), float(dil_m_total), 0.0)

            insitu_t_g = np.where(valid_s, eff_thk_g * cell_area * float(coal_density), 0.0)
            loss_t_g = np.where(valid_s, np.maximum(0.0, eff_thk_g - rec_thk_g) * cell_area * float(coal_density), 0.0)
            rec_t_g = rec_thk_g * cell_area * float(coal_density)
            dil_t_g = dil_thk_g * cell_area * float(dilution_density)
            rom_t_g = rec_t_g + dil_t_g

            rom_ash_g = np.where(
                rom_t_g > 0,
                (rec_t_g * ash_g + dil_t_g * float(dilution_ash)) / np.maximum(1e-6, rom_t_g),
                ash_g,
            )
            rom_cv_g = np.where(
                rom_t_g > 0,
                (rec_t_g * cv_g + dil_t_g * 1.5) / np.maximum(1e-6, rom_t_g),
                cv_g,
            )

            # Drillhole distance-proxy classification (requires Competent Person sign-off)
            meas_mask = valid_s & (dists <= float(measured_radius_m))
            ind_mask = valid_s & (dists > float(measured_radius_m)) & (dists <= float(indicated_radius_m))
            inf_mask = valid_s & (dists > float(indicated_radius_m))

            total_coal_m = np.where(valid_s, total_coal_m + eff_thk_g, total_coal_m)
            total_rom_t_grid += rom_t_g
            # Total waste depth is from natural topography down to bottom of lowest economic seam minus coal
            if sname == ordered_seams[0]:
                total_waste_m = np.where(valid_s, np.maximum(0.0, topo_grid - roof_clamped), total_waste_m)
            else:
                total_waste_m = np.where(valid_s, np.maximum(total_waste_m, np.maximum(0.0, topo_grid - floor_g) - total_coal_m), total_waste_m)

            roof_id = floor_id = None
            if save_surfaces and int(np.sum(valid_s)) >= 3:
                roof_tin = self._grid_to_masked_tin(gx, gy, roof_clamped, valid_s, f"{sname} Roof", SurfaceType.SEAM_ROOF.value, sname)
                floor_tin = self._grid_to_masked_tin(gx, gy, floor_g, valid_s, f"{sname} Floor", SurfaceType.SEAM_FLOOR.value, sname)
                if roof_tin.triangles:
                    roof_id = self._upsert_seam_surface(roof_tin, site_id)
                if floor_tin.triangles:
                    floor_id = self._upsert_seam_surface(floor_tin, site_id)

            ins_tot = float(np.sum(insitu_t_g))
            loss_tot = float(np.sum(loss_t_g))
            dil_tot = float(np.sum(dil_t_g))
            rom_tot = float(np.sum(rom_t_g))
            ob_bcm = float(np.sum(np.where(valid_s, ob_above_g, 0.0)) * cell_area)

            seam_results.append({
                "seam_name": sname,
                "intercept_holes": len(pts_s),
                "valid_area_ha": round(float(np.sum(valid_s) * cell_area) / 10000.0, 2),
                "avg_thickness_m": round(float(np.mean(eff_thk_g[valid_s])) if np.any(valid_s) else 0.0, 2),
                "clamped_cells": clamped_cells,
                "extrapolated_cells": extrapolated_cells,
                "classification_method": "borehole_distance_proxy",
                "requires_cp_review": True,
                "avg_roof_rl": round(float(np.mean(roof_clamped[valid_s])) if np.any(valid_s) else 0.0, 2),
                "avg_cover_m": round(float(np.mean((topo_grid - roof_clamped)[valid_s])) if np.any(valid_s) else 0.0, 2),
                "insitu_tonnes": round(ins_tot, 1),
                "mining_loss_tonnes": round(loss_tot, 1),
                "dilution_tonnes": round(dil_tot, 1),
                "rom_tonnes": round(rom_tot, 1),
                "overburden_bcm": round(ob_bcm, 1),
                "incremental_sr_bcm_t": round(ob_bcm / max(1.0, rom_tot), 3) if rom_tot > 0 else 0.0,
                "rom_ash_pct": round(float(np.sum(rom_t_g * rom_ash_g) / max(1.0, rom_tot)), 2),
                "rom_cv_mj_kg": round(float(np.sum(rom_t_g * rom_cv_g) / max(1.0, rom_tot)), 2),
                "measured_tonnes": round(float(np.sum(rom_t_g[meas_mask])), 1),
                "indicated_tonnes": round(float(np.sum(rom_t_g[ind_mask])), 1),
                "inferred_tonnes": round(float(np.sum(rom_t_g[inf_mask])), 1),
                "roof_surface_id": roof_id,
                "floor_surface_id": floor_id,
            })

            seam_grids_cache[sname] = {
                "roof_rl": np.where(valid_s, roof_clamped, np.nan),
                "floor_rl": np.where(valid_s, floor_g, np.nan),
                "thickness_m": np.where(valid_s, eff_thk_g, np.nan),
                "overburden_m": np.where(valid_s, ob_above_g, np.nan),
                "ash_pct": np.where(valid_s, rom_ash_g, np.nan),
                "cv_mj_kg": np.where(valid_s, rom_cv_g, np.nan),
                "insitu_t": insitu_t_g,
                "loss_t": loss_t_g,
                "dil_t": dil_t_g,
                "rom_t": rom_t_g,
                "ob_bcm": np.where(valid_s, ob_above_g * cell_area, 0.0),
                "meas_mask": meas_mask,
                "ind_mask": ind_mask,
                "inf_mask": inf_mask,
                "valid_mask": valid_s,
            }

        sr_grid = np.where(
            (total_rom_t_grid > 1.0) & any_seam_valid,
            (total_waste_m * cell_area) / np.maximum(1.0, total_rom_t_grid),
            np.nan,
        )
        cum_waste_bcm = float(np.sum(np.where(any_seam_valid, total_waste_m, 0.0)) * cell_area)
        cum_rom_t = float(np.sum(total_rom_t_grid))

        _DEFAULTS = {
            "min_mining_thickness_m": 0.5,
            "roof_loss_m": 0.05,
            "floor_loss_m": 0.05,
            "roof_dilution_m": 0.05,
            "floor_dilution_m": 0.05,
            "coal_density": 1.38,
            "dilution_density": 2.35,
            "dilution_ash": 75.0,
            "waste_density": 2.30,
            "bow_depth_m": 4.0,
            "measured_radius_m": 450.0,
            "indicated_radius_m": 950.0,
        }
        mod_factors_dict = {
            "min_mining_thickness_m": min_mining_thickness_m,
            "roof_loss_m": roof_loss_m,
            "floor_loss_m": floor_loss_m,
            "roof_dilution_m": roof_dilution_m,
            "floor_dilution_m": floor_dilution_m,
            "coal_density": coal_density,
            "dilution_density": dilution_density,
            "dilution_ash": dilution_ash,
            "waste_density": waste_density,
            "bow_depth_m": float(bow_depth_m),
            "measured_radius_m": measured_radius_m,
            "indicated_radius_m": indicated_radius_m,
        }
        if explicit_overrides is not None:
            ov_set = set(explicit_overrides)
            mod_factors_source = {
                k: ("user_override" if k in ov_set else "default")
                for k in mod_factors_dict
            }
        else:
            mod_factors_source = {
                k: ("default" if abs(float(v) - float(_DEFAULTS[k])) <= 1e-9 else "user_override")
                for k, v in mod_factors_dict.items()
            }
        mod_factors_provenance = {
            k: {"value": v, "source": mod_factors_source[k]}
            for k, v in mod_factors_dict.items()
        }

        summary = {
            "site_id": site_id,
            "seams_modeled": len(seam_results),
            "seam_order": [s["seam_name"] for s in seam_results],
            "grid_spacing_m": step,
            "grid_shape": [int(ny), int(nx)],
            "bounds": [round(min_x, 2), round(min_y, 2), round(max_x, 2), round(max_y, 2)],
            "bow_depth_m": float(bow_depth_m),
            "modifying_factors": mod_factors_dict,
            "modifying_factors_source": mod_factors_source,
            "modifying_factors_provenance": mod_factors_provenance,
            "totals": {
                "insitu_tonnes": round(sum(s["insitu_tonnes"] for s in seam_results), 1),
                "mining_loss_tonnes": round(sum(s["mining_loss_tonnes"] for s in seam_results), 1),
                "dilution_tonnes": round(sum(s["dilution_tonnes"] for s in seam_results), 1),
                "rom_tonnes": round(cum_rom_t, 1),
                "total_waste_bcm": round(cum_waste_bcm, 1),
                "overall_strip_ratio_bcm_t": round(cum_waste_bcm / max(1.0, cum_rom_t), 3) if cum_rom_t > 0 else 0.0,
                "measured_tonnes": round(sum(s["measured_tonnes"] for s in seam_results), 1),
                "indicated_tonnes": round(sum(s["indicated_tonnes"] for s in seam_results), 1),
                "inferred_tonnes": round(sum(s["inferred_tonnes"] for s in seam_results), 1),
            },
            "seams": seam_results,
        }

        # Persist cache for fast contour generation & polygon reserve evaluation across requests
        cache_dir = self._cache_dir()
        with open(cache_dir / f"{site_id}_summary.json", "w", encoding="utf-8") as f_sum:
            json.dump(summary, f_sum)
        npz_payload = {
            "xs": xs,
            "ys": ys,
            "topo": topo_grid,
            "strip_ratio": sr_grid,
            "any_valid": any_seam_valid,
        }
        for sname, sdict in seam_grids_cache.items():
            safe_k = "".join(c if c.isalnum() else "_" for c in sname)
            for gk, gval in sdict.items():
                npz_payload[f"{safe_k}__{gk}"] = gval
        np.savez_compressed(cache_dir / f"{site_id}_grids.npz", **npz_payload)

        return summary

    def get_stratigraphy_summary(self, site_id: str) -> Optional[Dict[str, Any]]:
        """Return latest cached stratigraphic model summary for a site if built."""
        p = self._cache_dir() / f"{site_id}_summary.json"
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    @staticmethod
    def _extract_marching_squares_contours(
        xs: np.ndarray,
        ys: np.ndarray,
        field: np.ndarray,
        z_height: np.ndarray,
        interval: float,
    ) -> List[Dict[str, Any]]:
        """Vector marching-squares contour extractor + greedy polyline chainer."""
        valid = np.isfinite(field)
        if not np.any(valid):
            return []
        vmin = float(np.nanmin(field))
        vmax = float(np.nanmax(field))
        step = max(0.05, float(interval))
        start_lvl = math.ceil(vmin / step) * step
        levels = np.arange(start_lvl, vmax, step)
        if len(levels) > 45:
            # Auto-coarsen if too many contour intervals requested
            step = (vmax - vmin) / 30.0
            start_lvl = math.ceil(vmin / step) * step
            levels = np.arange(start_lvl, vmax, step)

        ny, nx = field.shape
        out_contours = []

        # Marching squares edge lookup: (corners bitmask above level) -> list of edge pairs (0=bottom,1=right,2=top,3=left)
        MS_TABLE = {
            1: [(3, 0)], 2: [(0, 1)], 3: [(3, 1)], 4: [(1, 2)],
            5: [(3, 2), (0, 1)], 6: [(0, 2)], 7: [(3, 2)], 8: [(2, 3)],
            9: [(0, 2)], 10: [(0, 3), (1, 2)], 11: [(1, 2)], 12: [(1, 3)],
            13: [(0, 1)], 14: [(3, 0)],
        }

        def interp_edge(ix: int, iy: int, edge: int, lvl: float) -> Optional[Tuple[float, float, float]]:
            # corners: bl=(iy,ix), br=(iy,ix+1), tr=(iy+1,ix+1), tl=(iy+1,ix)
            coords = {
                0: ((ix, iy), (ix + 1, iy)),
                1: ((ix + 1, iy), (ix + 1, iy + 1)),
                2: ((ix + 1, iy + 1), (ix, iy + 1)),
                3: ((ix, iy + 1), (ix, iy)),
            }
            (ax, ay), (bx, by) = coords[edge]
            va, vb = float(field[ay, ax]), float(field[by, bx])
            if abs(vb - va) < 1e-9:
                t = 0.5
            else:
                t = max(0.0, min(1.0, (lvl - va) / (vb - va)))
            px = float(xs[ax] + t * (xs[bx] - xs[ax]))
            py = float(ys[ay] + t * (ys[by] - ys[ay]))
            za = float(z_height[ay, ax]) if np.isfinite(z_height[ay, ax]) else lvl
            zb = float(z_height[by, bx]) if np.isfinite(z_height[by, bx]) else lvl
            pz = za + t * (zb - za)
            return (round(px, 2), round(py, 2), round(pz, 2))

        for lvl_idx, lvl_raw in enumerate(levels):
            lvl = round(float(lvl_raw), 3)
            segs: List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = []
            for iy in range(ny - 1):
                for ix in range(nx - 1):
                    v0 = field[iy, ix]
                    v1 = field[iy, ix + 1]
                    v2 = field[iy + 1, ix + 1]
                    v3 = field[iy + 1, ix]
                    if not (math.isfinite(v0) and math.isfinite(v1) and math.isfinite(v2) and math.isfinite(v3)):
                        continue
                    code = (1 if v0 >= lvl else 0) | (2 if v1 >= lvl else 0) | (4 if v2 >= lvl else 0) | (8 if v3 >= lvl else 0)
                    pairs = MS_TABLE.get(code)
                    if not pairs:
                        continue
                    for e0, e1 in pairs:
                        p0 = interp_edge(ix, iy, e0, lvl)
                        p1 = interp_edge(ix, iy, e1, lvl)
                        if p0 and p1 and p0 != p1:
                            segs.append((p0, p1))

            # Chain segments into continuous polylines
            adj: Dict[Tuple[float, float], List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]]] = {}
            used = [False] * len(segs)
            for s_i, (a, b) in enumerate(segs):
                adj.setdefault((a[0], a[1]), []).append((s_i, b))
                adj.setdefault((b[0], b[1]), []).append((s_i, a))

            polylines: List[List[Tuple[float, float, float]]] = []
            for s_i, (a, b) in enumerate(segs):
                if used[s_i]:
                    continue
                used[s_i] = True
                chain = [a, b]
                # Extend forward
                for _step in range(len(segs)):
                    tail = (chain[-1][0], chain[-1][1])
                    nxt = None
                    for cand_idx, cand_pt in adj.get(tail, []):
                        if not used[cand_idx]:
                            used[cand_idx] = True
                            nxt = cand_pt
                            break
                    if nxt is None:
                        break
                    chain.append(nxt)
                # Extend backward
                for _step in range(len(segs)):
                    head = (chain[0][0], chain[0][1])
                    nxt = None
                    for cand_idx, cand_pt in adj.get(head, []):
                        if not used[cand_idx]:
                            used[cand_idx] = True
                            nxt = cand_pt
                            break
                    if nxt is None:
                        break
                    chain.insert(0, nxt)
                if len(chain) >= 3:
                    polylines.append(chain)

            is_major = (lvl_idx % 5 == 0)
            for poly in polylines:
                out_contours.append({
                    "level": lvl,
                    "is_major": is_major,
                    "points": [list(p) for p in poly],
                })
        return out_contours

    def generate_contours(
        self,
        site_id: str,
        attribute: str = "elevation",
        seam_name: Optional[str] = None,
        surface_id: Optional[str] = None,
        interval: float = 10.0,
        save_as_cad: bool = False,
    ) -> Dict[str, Any]:
        """Generate marching-squares contours for elevation or stratigraphic attributes."""
        cache_dir = self._cache_dir()
        summary_p = cache_dir / f"{site_id}_summary.json"
        npz_p = cache_dir / f"{site_id}_grids.npz"

        unit = "mRL"
        z_height = None
        field = None
        xs = ys = None

        if attribute == "elevation" and surface_id:
            surf_svc = SurfaceService(self.db)
            tin = surf_svc.load_surface(surface_id)
            if not tin:
                raise ValueError("Surface not found")
            mn, mx = tin.get_extent()
            xs = np.linspace(mn.x, mx.x, 56)
            ys = np.linspace(mn.y, mx.y, 48)
            gx, gy = np.meshgrid(xs, ys)
            pts_xyz = np.array([[v.x, v.y, v.z] for v in tin.vertices], dtype=float)
            lin = LinearNDInterpolator(pts_xyz[:, :2], pts_xyz[:, 2])
            field = lin(gx, gy)
            z_height = field + 0.35
        elif npz_p.exists() and summary_p.exists():
            summary = json.loads(summary_p.read_text(encoding="utf-8"))
            data = np.load(npz_p)
            xs = data["xs"]
            ys = data["ys"]
            topo = data["topo"]
            target_seam = seam_name or (summary["seam_order"][0] if summary.get("seam_order") else None)
            safe_k = "".join(c if c.isalnum() else "_" for c in (target_seam or ""))

            if attribute == "strip_ratio":
                field = data["strip_ratio"]
                z_height = topo + 0.4
                unit = "BCM/t"
            elif attribute == "elevation":
                field = topo
                z_height = topo + 0.4
            elif safe_k and f"{safe_k}__{attribute}" in data:
                field = data[f"{safe_k}__{attribute}"]
                roof_key = f"{safe_k}__roof_rl"
                z_height = (data[roof_key] + 0.4) if (attribute == "roof_rl" and roof_key in data) else (topo + 0.4)
                unit = {"roof_rl": "mRL", "floor_rl": "mRL", "thickness_m": "m", "overburden_m": "m", "ash_pct": "%", "cv_mj_kg": "MJ/kg"}.get(attribute, "")
            else:
                raise ValueError(f"Attribute '{attribute}' not found in stratigraphic model")
        else:
            raise ValueError("Build stratigraphic model or specify surface_id before generating contours")

        valid_vals = field[np.isfinite(field)]
        if valid_vals.size == 0:
            return {"attribute": attribute, "unit": unit, "interval": interval, "min_val": 0.0, "max_val": 0.0, "contours": []}

        contours = self._extract_marching_squares_contours(xs, ys, field, z_height, interval)

        if save_as_cad and contours:
            layer_name = f"CONTOUR_{attribute.upper()}"
            self.db.query(CADString).filter(CADString.site_id == site_id, CADString.layer == layer_name).delete()
            for idx, c in enumerate(contours[:120]):
                self.db.add(
                    CADString(
                        site_id=site_id,
                        name=f"{layer_name}_{c['level']}_{idx+1}",
                        layer=layer_name,
                        string_type=StringType.CONTOUR.value,
                        vertex_data=c["points"],
                        is_closed=False,
                        elevation=float(c["level"]),
                        color="#eab308" if c["is_major"] else "#94a3b8",
                    )
                )
            self.db.commit()

        return {
            "attribute": attribute,
            "seam_name": seam_name,
            "unit": unit,
            "interval": float(interval),
            "min_val": round(float(np.min(valid_vals)), 2),
            "max_val": round(float(np.max(valid_vals)), 2),
            "contour_count": len(contours),
            "contours": contours,
        }

    def evaluate_polygon_reserves(
        self,
        site_id: str,
        vertices: List[List[float]],
    ) -> Dict[str, Any]:
        """Clip the modeled stratigraphic grids inside a polygon to compute ROM reserves."""
        if len(vertices) < 3:
            raise ValueError("Polygon requires at least 3 vertices")
        cache_dir = self._cache_dir()
        summary_p = cache_dir / f"{site_id}_summary.json"
        npz_p = cache_dir / f"{site_id}_grids.npz"
        if not summary_p.exists() or not npz_p.exists():
            raise ValueError("Stratigraphic model has not been built for this site yet")

        summary = json.loads(summary_p.read_text(encoding="utf-8"))
        data = np.load(npz_p)
        xs = data["xs"]
        ys = data["ys"]
        gx, gy = np.meshgrid(xs, ys)
        poly = ShapelyPolygon([(float(v[0]), float(v[1])) for v in vertices])
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or poly.area <= 1e-9:
            return {
                "site_id": site_id,
                "polygon_area_ha": 0.0,
                "rom_tonnes": 0.0,
                "insitu_tonnes": 0.0,
                "mining_loss_tonnes": 0.0,
                "dilution_tonnes": 0.0,
                "waste_bcm": 0.0,
                "strip_ratio_bcm_t": 0.0,
                "measured_tonnes": 0.0,
                "indicated_tonnes": 0.0,
                "inferred_tonnes": 0.0,
                "seams": [],
            }
        pp = prep(poly)

        ny, nx = gx.shape
        dx = float(abs(xs[1] - xs[0])) if len(xs) > 1 else 1.0
        dy = float(abs(ys[1] - ys[0])) if len(ys) > 1 else 1.0
        cell_area = dx * dy

        # Fractional polygon-cell area clipping so small/angled polygons yield exact reserves
        from shapely.geometry import box as _sh_box

        frac_poly = np.zeros((ny, nx), dtype=float)
        p_minx, p_miny, p_maxx, p_maxy = poly.bounds
        for iy in range(ny):
            cy = float(ys[iy])
            y0, y1 = cy - 0.5 * dy, cy + 0.5 * dy
            if y1 < p_miny or y0 > p_maxy:
                continue
            for ix in range(nx):
                cx = float(xs[ix])
                x0, x1 = cx - 0.5 * dx, cx + 0.5 * dx
                if x1 < p_minx or x0 > p_maxx:
                    continue
                cbox = _sh_box(x0, y0, x1, y1)
                if not pp.intersects(cbox):
                    continue
                if pp.covers(cbox):
                    frac_poly[iy, ix] = 1.0
                else:
                    inter = poly.intersection(cbox)
                    if not inter.is_empty and inter.area > 1e-9:
                        frac_poly[iy, ix] = min(1.0, float(inter.area) / max(cell_area, 1e-12))

        in_poly = frac_poly > 0.0
        seam_breakdown = []
        tot_ins = tot_loss = tot_dil = tot_rom = tot_ob = tot_meas = tot_ind = tot_inf = 0.0

        for sname in summary.get("seam_order", []):
            safe_k = "".join(c if c.isalnum() else "_" for c in sname)
            vmask = data[f"{safe_k}__valid_mask"] & in_poly
            if not np.any(vmask):
                continue
            w = frac_poly[vmask]
            ins_v = float(np.sum(data[f"{safe_k}__insitu_t"][vmask] * w))
            los_v = float(np.sum(data[f"{safe_k}__loss_t"][vmask] * w))
            dil_v = float(np.sum(data[f"{safe_k}__dil_t"][vmask] * w))
            rom_arr = data[f"{safe_k}__rom_t"]
            rom_w = rom_arr[vmask] * w
            rom_v = float(np.sum(rom_w))
            ob_v = float(np.sum(data[f"{safe_k}__ob_bcm"][vmask] * w))
            ash_v = float(np.sum(rom_w * data[f"{safe_k}__ash_pct"][vmask]) / max(1.0, rom_v))
            cv_v = float(np.sum(rom_w * data[f"{safe_k}__cv_mj_kg"][vmask]) / max(1.0, rom_v))
            meas_v = float(np.sum(rom_arr[vmask & data[f"{safe_k}__meas_mask"]] * frac_poly[vmask & data[f"{safe_k}__meas_mask"]]))
            ind_v = float(np.sum(rom_arr[vmask & data[f"{safe_k}__ind_mask"]] * frac_poly[vmask & data[f"{safe_k}__ind_mask"]]))
            inf_v = float(np.sum(rom_arr[vmask & data[f"{safe_k}__inf_mask"]] * frac_poly[vmask & data[f"{safe_k}__inf_mask"]]))

            tot_ins += ins_v
            tot_loss += los_v
            tot_dil += dil_v
            tot_rom += rom_v
            tot_ob += ob_v
            tot_meas += meas_v
            tot_ind += ind_v
            tot_inf += inf_v

            thk_vals = data[f"{safe_k}__thickness_m"][vmask]
            fin_thk = np.isfinite(thk_vals)
            if np.any(fin_thk):
                avg_thk = float(np.sum(thk_vals[fin_thk] * w[fin_thk]) / max(float(np.sum(w[fin_thk])), 1e-12))
            else:
                avg_thk = 0.0
            seam_breakdown.append({
                "seam_name": sname,
                "area_ha": round(float(np.sum(w) * cell_area) / 10000.0, 2),
                "avg_thickness_m": round(avg_thk, 2),
                "insitu_tonnes": round(ins_v, 1),
                "mining_loss_tonnes": round(los_v, 1),
                "dilution_tonnes": round(dil_v, 1),
                "rom_tonnes": round(rom_v, 1),
                "overburden_bcm": round(ob_v, 1),
                "rom_ash_pct": round(ash_v, 2),
                "rom_cv_mj_kg": round(cv_v, 2),
                "measured_tonnes": round(meas_v, 1),
                "indicated_tonnes": round(ind_v, 1),
                "inferred_tonnes": round(inf_v, 1),
            })

        return {
            "site_id": site_id,
            "polygon_area_ha": round(poly.area / 10000.0, 2),
            "insitu_tonnes": round(tot_ins, 1),
            "mining_loss_tonnes": round(tot_loss, 1),
            "dilution_tonnes": round(tot_dil, 1),
            "rom_tonnes": round(tot_rom, 1),
            "waste_bcm": round(tot_ob, 1),
            "strip_ratio_bcm_t": round(tot_ob / max(1.0, tot_rom), 3) if tot_rom > 0 else 0.0,
            "measured_tonnes": round(tot_meas, 1),
            "indicated_tonnes": round(tot_ind, 1),
            "inferred_tonnes": round(tot_inf, 1),
            "seams": seam_breakdown,
        }

    def get_surface_heatmap(
        self,
        site_id: str,
        attribute: str = "strip_ratio",
        seam_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return cached 2D regular grid values & percentile ramp bounds for 3D terrain heatmaps."""
        cache_dir = self._cache_dir()
        summary_p = cache_dir / f"{site_id}_summary.json"
        npz_p = cache_dir / f"{site_id}_grids.npz"
        if not summary_p.exists() or not npz_p.exists():
            raise ValueError("Stratigraphic model has not been built yet for this site")

        summary = json.loads(summary_p.read_text(encoding="utf-8"))
        data = np.load(npz_p)
        xs = data["xs"]
        ys = data["ys"]
        seam_order = summary.get("seam_order") or []
        target_seam = seam_name or (seam_order[0] if seam_order else None)
        safe_k = "".join(c if c.isalnum() else "_" for c in (target_seam or ""))

        attr = (attribute or "strip_ratio").strip().lower()
        unit = ""
        label = ""
        if attr == "strip_ratio":
            field = np.clip(data["strip_ratio"], 0.0, 18.0)
            unit = "BCM/t"
            label = "Cumulative Strip Ratio"
        elif attr == "elevation":
            field = data["topo"]
            unit = "mRL"
            label = "Surface Elevation"
        elif attr == "thickness_m":
            if seam_name and seam_name.upper() != "ALL" and safe_k and f"{safe_k}__thickness_m" in data:
                field = data[f"{safe_k}__thickness_m"]
                label = f"{target_seam} Thickness"
            else:
                acc = np.zeros_like(data["topo"], dtype=float)
                has_any = np.zeros_like(data["topo"], dtype=bool)
                for sn in seam_order:
                    sk = "".join(c if c.isalnum() else "_" for c in sn)
                    key = f"{sk}__thickness_m"
                    if key in data:
                        arr = data[key]
                        m = np.isfinite(arr)
                        acc[m] += arr[m]
                        has_any |= m
                field = np.where(has_any, acc, np.nan)
                label = "Total Coal Thickness"
            unit = "m"
        elif safe_k and f"{safe_k}__{attr}" in data:
            field = data[f"{safe_k}__{attr}"]
            meta = {
                "overburden_m": ("m", f"{target_seam} Cover Depth"),
                "ash_pct": ("% ADB", f"{target_seam} ROM Ash"),
                "cv_mj_kg": ("MJ/kg", f"{target_seam} ROM CV"),
                "roof_rl": ("mRL", f"{target_seam} Roof RL"),
                "floor_rl": ("mRL", f"{target_seam} Floor RL"),
            }.get(attr, ("", f"{target_seam} {attr}"))
            unit, label = meta
        else:
            raise ValueError(f"Unsupported heatmap attribute '{attribute}'")

        valid_vals = field[np.isfinite(field)]
        if valid_vals.size == 0:
            raise ValueError(f"No valid modeled values for '{attribute}'")

        p5 = float(np.percentile(valid_vals, 5))
        p95 = float(np.percentile(valid_vals, 95))
        if abs(p95 - p5) < 1e-6:
            p5 = float(np.min(valid_vals))
            p95 = float(np.max(valid_vals))

        ny, nx = field.shape
        values = [
            [round(float(field[iy, ix]), 3) if np.isfinite(field[iy, ix]) else None for ix in range(nx)]
            for iy in range(ny)
        ]

        return {
            "site_id": site_id,
            "attribute": attr,
            "seam_name": target_seam,
            "label": label,
            "unit": unit,
            "min_val": round(float(np.min(valid_vals)), 3),
            "max_val": round(float(np.max(valid_vals)), 3),
            "p5": round(p5, 3),
            "p95": round(p95, 3),
            "nx": int(nx),
            "ny": int(ny),
            "bounds": [round(float(xs[0]), 2), round(float(ys[0]), 2), round(float(xs[-1]), 2), round(float(ys[-1]), 2)],
            "values": values,
        }

    def evaluate_grid_math(
        self,
        site_id: str,
        operation: str = "economic_sr_mask",
        seam_a: Optional[str] = None,
        seam_b: Optional[str] = None,
        max_strip_ratio: float = 8.0,
        min_thickness_m: float = 0.6,
    ) -> Dict[str, Any]:
        """
        Evaluate stratigraphic grid algebra across modeled seam surfaces:
        - interburden: parting thickness (Seam A floor RL - Seam B roof RL)
        - cumulative_coal: total net coal thickness across all modeled seams
        - economic_sr_mask: binary/marginal headroom (max_strip_ratio - strip_ratio) & economic reserve tonnage
        - overburden_ratio: strip ratio field weighted with parting dilution
        """
        cache_dir = self._cache_dir()
        summary_p = cache_dir / f"{site_id}_summary.json"
        npz_p = cache_dir / f"{site_id}_grids.npz"
        if not summary_p.exists() or not npz_p.exists():
            raise ValueError("Stratigraphic model has not been built yet for this site")

        summary = json.loads(summary_p.read_text(encoding="utf-8"))
        data = np.load(npz_p)
        xs = data["xs"]
        ys = data["ys"]
        dx = float(abs(xs[1] - xs[0])) if len(xs) > 1 else 100.0
        dy = float(abs(ys[1] - ys[0])) if len(ys) > 1 else 100.0
        cell_area = dx * dy
        seam_order = summary.get("seam_order") or []
        op = (operation or "economic_sr_mask").strip().lower()

        def _sk(name: str) -> str:
            return "".join(c if c.isalnum() else "_" for c in (name or ""))

        coal_dens = float(summary.get("modifying_factors", {}).get("coal_density", 1.38))
        ny, nx = data["topo"].shape
        unit = "m"
        label = ""

        # Always compute cumulative coal thickness
        cum_thk = np.zeros((ny, nx), dtype=float)
        has_coal = np.zeros((ny, nx), dtype=bool)
        for sn in seam_order:
            k = f"{_sk(sn)}__thickness_m"
            if k in data:
                arr = data[k]
                m = np.isfinite(arr) & (arr >= float(min_thickness_m))
                cum_thk[m] += arr[m]
                has_coal |= m

        sr_arr = data["strip_ratio"] if "strip_ratio" in data else np.zeros((ny, nx), dtype=float)

        if op == "interburden":
            sa = seam_a or (seam_order[0] if seam_order else None)
            sb = seam_b or (seam_order[1] if len(seam_order) > 1 else sa)
            ka = f"{_sk(sa)}__floor_rl"
            kb = f"{_sk(sb)}__roof_rl"
            if ka not in data or kb not in data:
                raise ValueError(f"Seam grids missing for interburden ({sa} -> {sb})")
            field = np.maximum(0.0, data[ka] - data[kb])
            unit = "m"
            label = f"Parting / Interburden ({sa} Floor → {sb} Roof)"
        elif op == "cumulative_coal":
            field = np.where(has_coal, cum_thk, np.nan)
            unit = "m"
            label = f"Cumulative Coal Isopach (>= {min_thickness_m}m)"
        elif op == "overburden_ratio":
            ob_key = f"{_sk(seam_a or (seam_order[0] if seam_order else ''))}__overburden_m"
            ob_arr = data[ob_key] if ob_key in data else np.maximum(0.0, data["topo"] - np.nanmin(data["topo"]))
            field = np.where((cum_thk > 0.1) & np.isfinite(ob_arr), np.clip(ob_arr / np.maximum(0.25, cum_thk * coal_dens), 0.0, 25.0), np.nan)
            unit = "BCM/t"
            label = "First-Seam Insitu Strip Ratio"
        else:
            # economic_sr_mask: strip ratio inside economic cut-off & thickness
            econ_mask = has_coal & np.isfinite(sr_arr) & (sr_arr <= float(max_strip_ratio))
            field = np.where(econ_mask, np.clip(sr_arr, 0.0, float(max_strip_ratio)), np.nan)
            unit = "BCM/t"
            label = f"Economic Cut-Off Corridor (SR <= {max_strip_ratio} & Thk >= {min_thickness_m}m)"

        econ_mask = has_coal & np.isfinite(sr_arr) & (sr_arr <= float(max_strip_ratio))
        econ_cells = int(np.sum(econ_mask))
        total_cells = int(np.sum(has_coal))
        econ_coal_t = float(np.sum(np.where(econ_mask, cum_thk, 0.0)) * cell_area * coal_dens)
        econ_waste_bcm = float(np.sum(np.where(econ_mask, cum_thk * sr_arr, 0.0)) * cell_area * coal_dens)

        valid_vals = field[np.isfinite(field)]
        if valid_vals.size == 0:
            min_v = max_v = mean_v = p5 = p95 = 0.0
        else:
            min_v = float(np.min(valid_vals))
            max_v = float(np.max(valid_vals))
            mean_v = float(np.mean(valid_vals))
            p5 = float(np.percentile(valid_vals, 5))
            p95 = float(np.percentile(valid_vals, 95))

        values = [
            [round(float(field[iy, ix]), 3) if np.isfinite(field[iy, ix]) else None for ix in range(nx)]
            for iy in range(ny)
        ]

        return {
            "site_id": site_id,
            "operation": op,
            "label": label,
            "unit": unit,
            "max_strip_ratio": float(max_strip_ratio),
            "min_thickness_m": float(min_thickness_m),
            "economic_cells": econ_cells,
            "modeled_cells": total_cells,
            "economic_pct": round((econ_cells / max(1, total_cells)) * 100.0, 1),
            "economic_area_ha": round((econ_cells * cell_area) / 10000.0, 2),
            "economic_coal_tonnes": round(econ_coal_t, 1),
            "economic_waste_bcm": round(econ_waste_bcm, 1),
            "economic_avg_sr": round(econ_waste_bcm / max(1.0, econ_coal_t), 2) if econ_coal_t > 0 else 0.0,
            "min_val": round(min_v, 3),
            "max_val": round(max_v, 3),
            "mean_val": round(mean_v, 3),
            "p5": round(p5, 3),
            "p95": round(p95, 3),
            "nx": int(nx),
            "ny": int(ny),
            "bounds": [round(float(xs[0]), 2), round(float(ys[0]), 2), round(float(xs[-1]), 2), round(float(ys[-1]), 2)],
            "values": values,
        }

    def get_seam_correlation_matrix(
        self,
        site_id: str,
        limit: int = 80,
    ) -> Dict[str, Any]:
        """Return borehole-by-borehole seam intercept matrix (Roof RL, Floor RL, Thickness, Ash, CV)."""
        collars = (
            self.db.query(BoreholeCollar)
            .filter(BoreholeCollar.site_id == site_id)
            .order_by(BoreholeCollar.hole_id)
            .limit(max(1, min(300, int(limit))))
            .all()
        )
        if not collars:
            return {"site_id": site_id, "seams": [], "rows": []}

        c_ids = [c.collar_id for c in collars]
        intervals = (
            self.db.query(BoreholeInterval)
            .filter(BoreholeInterval.collar_id.in_(c_ids))
            .all()
        )
        iv_ids = [iv.interval_id for iv in intervals]
        assays = (
            self.db.query(BoreholeAssay)
            .filter(BoreholeAssay.interval_id.in_(iv_ids))
            .all()
        ) if iv_ids else []

        assay_map: Dict[str, Dict[str, float]] = {}
        for a in assays:
            if a.quality_field_name and a.value is not None:
                assay_map.setdefault(a.interval_id, {})[a.quality_field_name] = float(a.value)

        by_hole: Dict[str, Dict[str, Any]] = {}
        seam_depths: Dict[str, List[float]] = {}
        for iv in intervals:
            if not iv.seam_name:
                continue
            sn = str(iv.seam_name).strip()
            seam_depths.setdefault(sn, []).append(float(iv.from_depth))
            by_hole.setdefault(iv.collar_id, {})[sn] = iv

        ordered_seams = [
            k for k, _ in sorted(seam_depths.items(), key=lambda kv: sum(kv[1]) / len(kv[1]))
        ]

        def _pick_q(qvec: Dict[str, Any], *keys: str) -> Optional[float]:
            low_map = {str(k).lower(): v for k, v in (qvec or {}).items()}
            for k in keys:
                if k.lower() in low_map and low_map[k.lower()] is not None:
                    return round(float(low_map[k.lower()]), 2)
            return None

        rows = []
        for c in collars:
            hole_seams = by_hole.get(c.collar_id, {})
            if not hole_seams:
                continue
            entry: Dict[str, Any] = {
                "collar_id": c.collar_id,
                "hole_id": c.hole_id,
                "easting": round(float(c.easting), 2),
                "northing": round(float(c.northing), 2),
                "collar_rl": round(float(c.elevation), 2),
                "seams": {},
            }
            for sn in ordered_seams:
                iv = hole_seams.get(sn)
                if not iv:
                    entry["seams"][sn] = None
                    continue
                qv = dict(assay_map.get(iv.interval_id, {}))
                if isinstance(iv.quality_vector, dict):
                    qv.update(iv.quality_vector)
                roof_rl = float(c.elevation) - float(iv.from_depth)
                floor_rl = float(c.elevation) - float(iv.to_depth)
                thk = max(0.0, float(iv.to_depth) - float(iv.from_depth))
                entry["seams"][sn] = {
                    "roof_rl": round(roof_rl, 2),
                    "floor_rl": round(floor_rl, 2),
                    "thickness_m": round(thk, 2),
                    "ash_pct": _pick_q(qv, "Ash_ADB", "Ash"),
                    "cv_mj_kg": _pick_q(qv, "CV_ARB", "CV"),
                }
            rows.append(entry)

        return {"site_id": site_id, "seams": ordered_seams, "hole_count": len(rows), "rows": rows}

    def get_quality_analytics(
        self,
        site_id: str,
        seam_name: Optional[str] = None,
        x_field: Optional[str] = None,
        y_field: Optional[str] = None,
        cutoff_field: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Compute dynamic multi-quality regression (R^2), correlation matrix,
        grade-tonnage curve, per-unit summary stats, and E-W / N-S swath profiles.
        Defaults to Ash vs CV for coal sites while supporting any commodity fields.
        """
        import math as _math
        from ..domain.models_core import Site
        from ..domain.models_resource import QualityField
        from .formula_evaluator import evaluate_formula, topological_sort_derived_fields

        site = self.db.query(Site).filter(Site.site_id == site_id).first()
        commodity_profile = str(getattr(site, "commodity_profile", None) or "coal").strip().lower()
        qfields = self.db.query(QualityField).filter(QualityField.site_id == site_id).all()
        derived_defs = [
            (f.name, str(f.formula_expression))
            for f in qfields
            if str(getattr(f, "field_type", "base") or "base").strip().lower() == "derived"
            and getattr(f, "formula_expression", None)
        ]
        ordered_derived = []
        if derived_defs:
            try:
                ordered_derived = topological_sort_derived_fields(derived_defs)
            except ValueError:
                ordered_derived = []
        key_grade_names = [f.name for f in qfields if bool(getattr(f, "is_key_grade", False))]

        collars = self.db.query(BoreholeCollar).filter(BoreholeCollar.site_id == site_id).all()
        if not collars:
            raise ValueError("No boreholes found for site")
        c_map = {c.collar_id: c for c in collars}
        intervals = (
            self.db.query(BoreholeInterval)
            .filter(BoreholeInterval.collar_id.in_(list(c_map.keys())))
            .all()
        )
        iv_ids = [iv.interval_id for iv in intervals]
        assays = (
            self.db.query(BoreholeAssay)
            .filter(BoreholeAssay.interval_id.in_(iv_ids))
            .all()
        ) if iv_ids else []
        assay_map: Dict[str, Dict[str, float]] = {}
        for a in assays:
            if a.quality_field_name and a.value is not None:
                fv = float(a.value)
                if _math.isfinite(fv):
                    assay_map.setdefault(a.interval_id, {})[a.quality_field_name] = fv

        def _q(vec: Dict[str, Any], *keys: str) -> Optional[float]:
            low = {str(k).lower(): v for k, v in vec.items()}
            for k in keys:
                raw = low.get(k.lower())
                if raw is not None and not isinstance(raw, bool):
                    try:
                        fv = float(raw)
                    except (TypeError, ValueError):
                        continue
                    if _math.isfinite(fv):
                        return fv
            return None

        def _canonical_key(name: str, avail: List[str]) -> Optional[str]:
            if not name:
                return None
            nl = name.strip().lower()
            for a in avail:
                if a.lower() == nl:
                    return a
            return None

        target_seam = (seam_name or "").strip().upper()
        records: List[Dict[str, Any]] = []
        discovered_counts: Dict[str, int] = {}

        for iv in intervals:
            if not iv.seam_name:
                continue
            sn = str(iv.seam_name).strip()
            if target_seam and target_seam != "ALL" and sn.upper() != target_seam:
                continue
            c = c_map.get(iv.collar_id)
            if not c:
                continue
            raw_qv: Dict[str, Any] = dict(assay_map.get(iv.interval_id, {}))
            if isinstance(iv.quality_vector, dict):
                raw_qv.update(iv.quality_vector)
            qv: Dict[str, float] = {}
            for k, v in raw_qv.items():
                if v is None or isinstance(v, bool):
                    continue
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if _math.isfinite(fv):
                    qv[str(k)] = fv
            # Evaluate derived QualityField formulas per interval when base operands exist
            for dname, dexpr, _dvars in ordered_derived:
                try:
                    dv = evaluate_formula(dexpr, qv)
                except ValueError:
                    dv = None
                if dv is not None and _math.isfinite(dv):
                    qv[dname] = round(dv, 4)

            for k in qv:
                discovered_counts[k] = discovered_counts.get(k, 0) + 1

            records.append({
                "hole_id": c.hole_id,
                "seam_name": sn,
                "easting": float(c.easting),
                "northing": float(c.northing),
                "thickness_m": max(0.0, float(iv.to_depth) - float(iv.from_depth)),
                "qv": qv,
            })

        # Order available fields deterministically (most populated first, then alphabetical)
        available_fields = sorted(discovered_counts.keys(), key=lambda k: (-discovered_counts[k], k.lower()))

        # Choose sensible default X and Y fields
        resolved_x = _canonical_key(x_field or "", available_fields)
        resolved_y = _canonical_key(y_field or "", available_fields)
        if not resolved_x or not resolved_y:
            if commodity_profile == "coal":
                coal_x = _canonical_key("Ash_ADB", available_fields) or _canonical_key("Ash", available_fields)
                coal_y = _canonical_key("CV_ARB", available_fields) or _canonical_key("CV", available_fields)
                resolved_x = resolved_x or coal_x
                resolved_y = resolved_y or coal_y
            if not resolved_y:
                for kg in key_grade_names:
                    hit = _canonical_key(kg, available_fields)
                    if hit:
                        resolved_y = hit
                        break
            if not resolved_x and available_fields:
                resolved_x = next((f for f in available_fields if f != resolved_y), available_fields[0])
            if not resolved_y and available_fields:
                resolved_y = next((f for f in available_fields if f != resolved_x), available_fields[0])

        resolved_cutoff = _canonical_key(cutoff_field or "", available_fields) or resolved_y

        scatter: List[Dict[str, Any]] = []
        by_seam: Dict[str, Dict[str, Any]] = {}
        eastings: List[float] = []
        northings: List[float] = []
        x_vals: List[float] = []
        y_vals: List[float] = []

        for rec in records:
            sn = rec["seam_name"]
            qv = rec["qv"]
            ash = _q(qv, "Ash_ADB", "Ash")
            cv = _q(qv, "CV_ARB", "CV")
            sulph = _q(qv, "TS_ADB", "TS", "Sulphur", "S")
            rd_val = _q(qv, "RD", "SG", "Density")

            bucket = by_seam.setdefault(sn, {"thk": [], "ash": [], "cv": [], "sulph": [], "rd": [], "fields": {}})
            bucket["thk"].append(rec["thickness_m"])
            if ash is not None:
                bucket["ash"].append(ash)
            if cv is not None:
                bucket["cv"].append(cv)
            if sulph is not None:
                bucket["sulph"].append(sulph)
            if rd_val is not None:
                bucket["rd"].append(rd_val)
            for fk, fv in qv.items():
                bucket["fields"].setdefault(fk, []).append(fv)

            xv = qv.get(resolved_x) if resolved_x else None
            yv = qv.get(resolved_y) if resolved_y else None
            if xv is not None and yv is not None:
                x_vals.append(xv)
                y_vals.append(yv)
                eastings.append(rec["easting"])
                northings.append(rec["northing"])
                pt = {
                    "hole_id": rec["hole_id"],
                    "seam_name": sn,
                    "easting": round(rec["easting"], 1),
                    "northing": round(rec["northing"], 1),
                    "x": round(xv, 4),
                    "y": round(yv, 4),
                }
                if ash is not None:
                    pt["ash_pct"] = round(ash, 2)
                if cv is not None:
                    pt["cv_mj_kg"] = round(cv, 2)
                scatter.append(pt)

        regression = {
            "slope": 0.0,
            "intercept": 0.0,
            "r_squared": 0.0,
            "pearson_r": 0.0,
            "sample_count": len(x_vals),
            "x_field": resolved_x,
            "y_field": resolved_y,
        }
        if len(x_vals) >= 3:
            ax = np.array(x_vals, dtype=float)
            cy = np.array(y_vals, dtype=float)
            if np.std(ax) > 1e-6:
                slope, intercept = np.polyfit(ax, cy, 1)
                preds = slope * ax + intercept
                ss_res = float(np.sum((cy - preds) ** 2))
                ss_tot = float(np.sum((cy - np.mean(cy)) ** 2))
                r2 = max(0.0, 1.0 - ss_res / ss_tot) if ss_tot > 1e-9 else 0.0
                corr_r = float(np.corrcoef(ax, cy)[0, 1]) if np.std(cy) > 1e-6 else 0.0
                if not _math.isfinite(corr_r):
                    corr_r = 0.0
                regression = {
                    "slope": round(float(slope), 4),
                    "intercept": round(float(intercept), 2),
                    "r_squared": round(float(r2), 3),
                    "pearson_r": round(corr_r, 3),
                    "sample_count": len(x_vals),
                    "x_field": resolved_x,
                    "y_field": resolved_y,
                }

        # Pairwise Pearson correlation matrix (up to top 8 fields)
        corr_fields = available_fields[:8]
        corr_matrix: Dict[str, Dict[str, Optional[float]]] = {}
        for fa in corr_fields:
            corr_matrix[fa] = {}
            for fb in corr_fields:
                if fa == fb:
                    corr_matrix[fa][fb] = 1.0
                    continue
                pairs = [(r["qv"][fa], r["qv"][fb]) for r in records if fa in r["qv"] and fb in r["qv"]]
                if len(pairs) < 3:
                    corr_matrix[fa][fb] = None
                    continue
                va = np.array([p[0] for p in pairs], dtype=float)
                vb = np.array([p[1] for p in pairs], dtype=float)
                if np.std(va) <= 1e-9 or np.std(vb) <= 1e-9:
                    corr_matrix[fa][fb] = None
                else:
                    rv = float(np.corrcoef(va, vb)[0, 1])
                    corr_matrix[fa][fb] = round(rv, 3) if _math.isfinite(rv) else None

        # Grade-tonnage style cutoff curve over cutoff_field (6 steps across observed range)
        grade_tonnage: List[Dict[str, Any]] = []
        if resolved_cutoff:
            c_rows = [(r["qv"][resolved_cutoff], r["thickness_m"]) for r in records if resolved_cutoff in r["qv"]]
            if c_rows:
                vals = [v for v, _t in c_rows]
                lo_v, hi_v = min(vals), max(vals)
                cutoffs = [lo_v] if hi_v - lo_v <= 1e-9 else list(np.linspace(lo_v, lo_v + 0.85 * (hi_v - lo_v), 6))
                total_n = len(c_rows)
                for cut in cutoffs:
                    above = [(v, t) for v, t in c_rows if v >= cut - 1e-12]
                    if not above:
                        continue
                    grade_tonnage.append({
                        "cutoff": round(float(cut), 3),
                        "sample_count": len(above),
                        "pct_above": round(len(above) / total_n * 100.0, 1),
                        "mean_grade": round(sum(v for v, _t in above) / len(above), 3),
                        "mean_thickness_m": round(sum(t for _v, t in above) / len(above), 2),
                    })

        def _swath(coords: List[float], n_bins: int = 8) -> List[Dict[str, Any]]:
            if not coords:
                return []
            arr = np.array(coords, dtype=float)
            mn, mx = float(np.min(arr)), float(np.max(arr))
            if mx - mn < 1e-3:
                mx_mean = round(float(np.mean(x_vals)), 2) if x_vals else 0.0
                my_mean = round(float(np.mean(y_vals)), 2) if y_vals else 0.0
                return [{"bin_center": round(mn, 1), "mean_x": mx_mean, "mean_y": my_mean, "mean_ash": mx_mean, "mean_cv": my_mean, "count": len(coords)}]
            edges = np.linspace(mn, mx, n_bins + 1)
            out = []
            for i in range(n_bins):
                lo, hi = float(edges[i]), float(edges[i + 1])
                idxs = [k for k, v in enumerate(coords) if (lo <= v <= hi if i == n_bins - 1 else lo <= v < hi)]
                if not idxs:
                    continue
                mx_v = round(sum(x_vals[k] for k in idxs) / len(idxs), 2)
                my_v = round(sum(y_vals[k] for k in idxs) / len(idxs), 2)
                out.append({
                    "bin_center": round(0.5 * (lo + hi), 1),
                    "mean_x": mx_v,
                    "mean_y": my_v,
                    "mean_ash": mx_v,
                    "mean_cv": my_v,
                    "count": len(idxs),
                })
            return out

        seam_stats = []
        for sn, d in sorted(by_seam.items()):
            fmeans = {
                fk: round(sum(fv_list) / len(fv_list), 3)
                for fk, fv_list in sorted(d["fields"].items())
                if fv_list
            }
            seam_stats.append({
                "seam_name": sn,
                "samples": len(d["thk"]),
                "sample_count": len(d["thk"]),
                "mean_thickness_m": round(sum(d["thk"]) / max(1, len(d["thk"])), 2),
                "mean_ash_pct": round(sum(d["ash"]) / len(d["ash"]), 2) if d["ash"] else None,
                "min_ash_pct": round(min(d["ash"]), 2) if d["ash"] else None,
                "max_ash_pct": round(max(d["ash"]), 2) if d["ash"] else None,
                "mean_cv_mj_kg": round(sum(d["cv"]) / len(d["cv"]), 2) if d["cv"] else None,
                "mean_sulphur_pct": round(sum(d["sulph"]) / len(d["sulph"]), 3) if d["sulph"] else None,
                "mean_rd": round(sum(d["rd"]) / len(d["rd"]), 2) if d["rd"] else None,
                "field_means": fmeans,
            })

        return {
            "site_id": site_id,
            "commodity_profile": commodity_profile,
            "seam_filter": target_seam or "ALL",
            "available_fields": available_fields,
            "x_field": resolved_x,
            "y_field": resolved_y,
            "cutoff_field": resolved_cutoff,
            "regression": regression,
            "correlation_matrix": corr_matrix,
            "grade_tonnage": grade_tonnage,
            "seam_stats": seam_stats,
            "scatter": scatter[:280],
            "ew_swath": _swath(eastings, 8),
            "ns_swath": _swath(northings, 8),
        }
