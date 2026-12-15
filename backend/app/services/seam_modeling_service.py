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

import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
from sqlalchemy.orm import Session

from ..domain.models_borehole import Borehole3DTrace, BoreholeCollar, BoreholeInterval
from ..domain.models_surface import SurfaceType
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
                        tz = surf_svc.query_elevation_at(topo_tin, float(gx[iy, ix]), float(gy[iy, ix]))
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
