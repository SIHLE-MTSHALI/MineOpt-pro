"""3D Max-Flow / Min-Cut Ultimate Pit Optimizer & Nested Revenue-Factor Shell Engine."""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from ortools.graph.python import max_flow
from shapely.geometry import box as shapely_box
from shapely.ops import unary_union
from sqlalchemy.orm import Session

from ..domain.models_borehole import BoreholeCollar, BoreholeInterval
from ..domain.models_surface import CADString, Surface, SurfaceType
from .pit_design_service import PitDesignService
from .seam_modeling_service import SeamModelingService


DEFAULT_REVENUE_FACTORS = [0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 1.00, 1.10, 1.20]


class PitOptimizerService:
    """
    Exact 3D Maximum-Closure (Max-Flow / Min-Cut) Open-Pit Shell Optimizer.
    Produces nested Revenue Factor pit shells, Best/Worst/Specified NPV schedules,
    and 1-click 3D Pit + Pushback materialization.
    """

    def __init__(self, db: Session):
        self.db = db

    def _build_3d_block_grid(
        self,
        site_id: str,
        bench_height_m: float = 15.0,
        max_nx: int = 18,
        max_ny: int = 18,
    ) -> Dict[str, Any]:
        """Downsample the modeled stratigraphic grid (or borehole collars) into a 3D multi-bench array."""
        seam_svc = SeamModelingService(self.db)
        cache_dir = seam_svc._cache_dir()
        summary_p = cache_dir / f"{site_id}_summary.json"
        npz_p = cache_dir / f"{site_id}_grids.npz"

        if not (summary_p.exists() and npz_p.exists()):
            # Build stratigraphy automatically if boreholes exist
            collars = self.db.query(BoreholeCollar).filter(BoreholeCollar.site_id == site_id).all()
            if not collars:
                raise ValueError("Site requires borehole stratigraphy or geological model before pit optimization")
            seam_svc.build_stratigraphic_model(site_id=site_id, save_surfaces=False)

        summary = json.loads(summary_p.read_text(encoding="utf-8"))
        data = np.load(npz_p)
        xs_raw = data["xs"]
        ys_raw = data["ys"]
        topo_raw = data["topo"]
        seam_order = summary.get("seam_order") or []
        if not seam_order:
            raise ValueError("No seams found in stratigraphic model")

        # Focus regional mega-grids onto active ~2.8km x 2.8km pit design corridor if lease > 3.5km
        x_slice = slice(None)
        y_slice = slice(None)
        if len(xs_raw) > 8 and len(ys_raw) > 8:
            span_x = float(xs_raw[-1] - xs_raw[0])
            span_y = float(ys_raw[-1] - ys_raw[0])
            if span_x > 3500.0 or span_y > 3500.0:
                from ..domain.models_resource import ActivityArea
                cx_f = float(0.5 * (xs_raw[0] + xs_raw[-1]))
                cy_f = float(0.5 * (ys_raw[0] + ys_raw[-1]))
                pts_a = []
                areas = self.db.query(ActivityArea).filter(ActivityArea.site_id == site_id).all()
                for a in areas:
                    g = a.geometry or {}
                    for pt in (g.get("polygon") or []):
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                            pts_a.append((float(pt[0]), float(pt[1])))
                    for pt in (g.get("vertices") or []):
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                            pts_a.append((float(pt[0]), float(pt[1])))
                    coords_ring = g.get("coordinates")
                    if isinstance(coords_ring, (list, tuple)) and coords_ring and isinstance(coords_ring[0], (list, tuple)):
                        for ring_pt in coords_ring[0]:
                            if isinstance(ring_pt, (list, tuple)) and len(ring_pt) >= 2:
                                pts_a.append((float(ring_pt[0]), float(ring_pt[1])))
                if not pts_a:
                    for cs in self.db.query(CADString).filter(CADString.site_id == site_id).all():
                        for v in (cs.vertex_data or []):
                            if isinstance(v, (list, tuple)) and len(v) >= 2:
                                pts_a.append((float(v[0]), float(v[1])))
                if pts_a:
                    cx_f = sum(p[0] for p in pts_a) / len(pts_a)
                    cy_f = sum(p[1] for p in pts_a) / len(pts_a)
                xi = np.where((xs_raw >= cx_f - 1400.0) & (xs_raw <= cx_f + 1400.0))[0]
                yi = np.where((ys_raw >= cy_f - 1400.0) & (ys_raw <= cy_f + 1400.0))[0]
                if len(xi) >= 6 and len(yi) >= 6:
                    x_slice = slice(int(xi[0]), int(xi[-1]) + 1)
                    y_slice = slice(int(yi[0]), int(yi[-1]) + 1)
                    xs_raw = xs_raw[x_slice]
                    ys_raw = ys_raw[y_slice]
                    topo_raw = topo_raw[y_slice, x_slice]

        # Volume- and mass-conserving super-cell aggregation (never drops fine coal cells by stride subsampling!)
        raw_ny, raw_nx = topo_raw.shape
        step_x = max(1, int(math.ceil(raw_nx / max_nx)))
        step_y = max(1, int(math.ceil(raw_ny / max_ny)))
        nx = int(math.ceil(raw_nx / step_x))
        ny = int(math.ceil(raw_ny / step_y))

        fine_dx = float(abs(xs_raw[1] - xs_raw[0])) if raw_nx > 1 else 150.0
        fine_dy = float(abs(ys_raw[1] - ys_raw[0])) if raw_ny > 1 else 150.0
        fine_cell_area = fine_dx * fine_dy

        xs = np.array([
            float(np.mean(xs_raw[ix * step_x:min(raw_nx, (ix + 1) * step_x)]))
            for ix in range(nx)
        ], dtype=float)
        ys = np.array([
            float(np.mean(ys_raw[iy * step_y:min(raw_ny, (iy + 1) * step_y)]))
            for iy in range(ny)
        ], dtype=float)
        dx = float(abs(xs[1] - xs[0])) if nx > 1 else fine_dx * step_x
        dy = float(abs(ys[1] - ys[0])) if ny > 1 else fine_dy * step_y

        topo = np.full((ny, nx), np.nan, dtype=float)
        for iy in range(ny):
            y0, y1 = iy * step_y, min(raw_ny, (iy + 1) * step_y)
            for ix in range(nx):
                x0, x1 = ix * step_x, min(raw_nx, (ix + 1) * step_x)
                sub_t = topo_raw[y0:y1, x0:x1]
                fin = sub_t[np.isfinite(sub_t)]
                if fin.size > 0:
                    topo[iy, ix] = float(np.mean(fin))

        def _sk(name: str) -> str:
            return "".join(c if c.isalnum() else "_" for c in name)

        seams_arrays: List[Dict[str, Any]] = []
        min_floor = float(np.nanmin(topo_raw)) - float(bench_height_m) * 2.0
        max_topo = float(np.nanmax(topo_raw))

        for sn in seam_order:
            sk = _sk(sn)
            rk, fk = f"{sk}__roof_rl", f"{sk}__floor_rl"
            if rk not in data or fk not in data:
                continue
            r_raw = data[rk][y_slice, x_slice]
            f_raw = data[fk][y_slice, x_slice]
            ash_raw = data[f"{sk}__ash_pct"][y_slice, x_slice] if f"{sk}__ash_pct" in data else np.full_like(r_raw, 14.0)
            cv_raw = data[f"{sk}__cv_mj_kg"][y_slice, x_slice] if f"{sk}__cv_mj_kg" in data else np.full_like(r_raw, 21.2)
            valid_f = f_raw[np.isfinite(f_raw)]
            if valid_f.size > 0:
                # Use TRUE minimum valid seam floor so deep seam coal is never silently truncated (Re-Audit C-06)
                min_floor = min(min_floor, float(np.min(valid_f)))
            seams_arrays.append({
                "name": sn,
                "roof_raw": r_raw,
                "floor_raw": f_raw,
                "ash_raw": ash_raw,
                "cv_raw": cv_raw,
            })

        bh = max(0.5, float(bench_height_m))
        z_top = math.ceil(max_topo / bh) * bh
        z_bot = math.floor(min_floor / bh) * bh
        raw_nz = max(1, int(math.ceil((z_top - z_bot) / bh)))
        nz = max(3, min(10, raw_nz))
        eff_bh = (z_top - z_bot) / nz
        bench_tops = [z_top - k * eff_bh for k in range(nz)]
        bench_bots = [z_top - (k + 1) * eff_bh for k in range(nz)]

        is_aggregated = (step_x > 1) or (step_y > 1) or (raw_nz > nz)
        aggregation_info = {
            "step_x": step_x,
            "step_y": step_y,
            "fine_nx": int(raw_nx),
            "fine_ny": int(raw_ny),
            "solved_nx": int(nx),
            "solved_ny": int(ny),
            "raw_nz": int(raw_nz),
            "solved_nz": int(nz),
        }

        # Aggregate fine sub-cells into (k, iy, ix) conserving exact coal tonnes, waste BCM & weighted grades
        coal_dens = float(summary.get("modifying_factors", {}).get("coal_density", 1.38))
        # Compute independent input-grid coal tonnage before bench slicing for conservation verification (C-06)
        input_grid_coal_tonnes = 0.0
        for fy in range(raw_ny):
            for fx in range(raw_nx):
                surf_z = float(topo_raw[fy, fx]) if np.isfinite(topo_raw[fy, fx]) else None
                if surf_z is None:
                    continue
                for s in seams_arrays:
                    rv = s["roof_raw"][fy, fx]
                    fv = s["floor_raw"][fy, fx]
                    if not (np.isfinite(rv) and np.isfinite(fv)):
                        continue
                    ov_top = min(surf_z, float(rv))
                    ov_bot = float(fv)
                    if ov_top > ov_bot + 0.05:
                        input_grid_coal_tonnes += (ov_top - ov_bot) * fine_cell_area * coal_dens * 0.94

        coal_t = np.zeros((nz, ny, nx), dtype=float)
        waste_bcm = np.zeros((nz, ny, nx), dtype=float)
        ash_acc = np.zeros((nz, ny, nx), dtype=float)
        cv_acc = np.zeros((nz, ny, nx), dtype=float)
        active = np.zeros((nz, ny, nx), dtype=bool)

        for iy in range(ny):
            y0, y1 = iy * step_y, min(raw_ny, (iy + 1) * step_y)
            for ix in range(nx):
                x0, x1 = ix * step_x, min(raw_nx, (ix + 1) * step_x)
                for fy in range(y0, y1):
                    for fx in range(x0, x1):
                        surf_z = float(topo_raw[fy, fx]) if np.isfinite(topo_raw[fy, fx]) else None
                        if surf_z is None:
                            continue
                        # GEO-M1: Keep full model depth active in barren perimeter columns so 3D slope cones
                        # cannot form free vertical cliffs with zero stripping waste cost.
                        col_min_floor = float(bench_bots[-1])
                        for s in seams_arrays:
                            fv = s["floor_raw"][fy, fx]
                            if np.isfinite(fv):
                                col_min_floor = min(col_min_floor, float(fv))

                        for k in range(nz):
                            bt = min(surf_z, bench_tops[k])
                            bb = max(col_min_floor, bench_bots[k])
                            if bt <= bb + 0.05:
                                continue
                            active[k, iy, ix] = True
                            rock_h = bt - bb
                            c_h = 0.0
                            for s in seams_arrays:
                                rv = s["roof_raw"][fy, fx]
                                fv = s["floor_raw"][fy, fx]
                                if not (np.isfinite(rv) and np.isfinite(fv)):
                                    continue
                                ov_top = min(bt, float(rv))
                                ov_bot = max(bb, float(fv))
                                if ov_top > ov_bot + 0.05:
                                    seg_h = ov_top - ov_bot
                                    seg_t = seg_h * fine_cell_area * coal_dens * 0.94  # 6% mining loss allowance
                                    c_h += seg_h
                                    coal_t[k, iy, ix] += seg_t
                                    a_v = float(s["ash_raw"][fy, fx]) if np.isfinite(s["ash_raw"][fy, fx]) else 14.0
                                    c_v = float(s["cv_raw"][fy, fx]) if np.isfinite(s["cv_raw"][fy, fx]) else 21.2
                                    ash_acc[k, iy, ix] += seg_t * a_v
                                    cv_acc[k, iy, ix] += seg_t * c_v
                            w_h = max(0.0, rock_h - c_h)
                            waste_bcm[k, iy, ix] += w_h * fine_cell_area

        represented_coal_tonnes = float(np.sum(coal_t))
        coal_conservation_err_pct = (
            abs(represented_coal_tonnes - input_grid_coal_tonnes)
            / max(1.0, input_grid_coal_tonnes)
            * 100.0
        ) if input_grid_coal_tonnes > 0 else 0.0
        aggregation_info["input_grid_coal_tonnes"] = round(input_grid_coal_tonnes, 2)
        aggregation_info["represented_coal_tonnes"] = round(represented_coal_tonnes, 2)
        aggregation_info["coal_conservation_err_pct"] = round(coal_conservation_err_pct, 4)
        aggregation_info["coal_conservation_verified"] = bool(coal_conservation_err_pct <= 1.0)

        return {
            "xs": xs,
            "ys": ys,
            "dx": dx,
            "dy": dy,
            "nx": nx,
            "ny": ny,
            "nz": nz,
            "bench_height": eff_bh,
            "bench_tops": bench_tops,
            "bench_bots": bench_bots,
            "active": active,
            "coal_t": coal_t,
            "waste_bcm": waste_bcm,
            "ash_acc": ash_acc,
            "cv_acc": cv_acc,
            "topo": topo,
            "is_aggregated": is_aggregated,
            "aggregation_info": aggregation_info,
        }

    @staticmethod
    def build_slope_precedence_arcs(
        active: np.ndarray,
        node_of: np.ndarray,
        dx: float,
        dy: float,
        dz: float,
        overall_slope_angle_deg: float,
        max_dk: Optional[int] = None,
    ) -> Tuple[List[int], List[int]]:
        """Exact 3D slope-cone precedence arcs across full bench span (Re-Audit #31)."""
        nz, ny, nx = active.shape
        slope_rad = math.radians(float(overall_slope_angle_deg))
        tan_slope = math.tan(slope_rad)
        arc_tails: List[int] = []
        arc_heads: List[int] = []
        seen_edges: set = set()

        for k in range(1, nz):
            span_k = k if max_dk is None else min(int(max_dk), k)
            for iy in range(ny):
                for ix in range(nx):
                    if not active[k, iy, ix]:
                        continue
                    v = int(node_of[k, iy, ix])
                    if v < 2:
                        continue
                    # Always enforce immediate vertical overburden parent directly above
                    u_vert = int(node_of[k - 1, iy, ix])
                    if u_vert >= 2 and (v, u_vert) not in seen_edges:
                        seen_edges.add((v, u_vert))
                        arc_tails.append(v)
                        arc_heads.append(u_vert)
                    # Exact cone check across full bench span (dk = 1..span_k)
                    for dk in range(1, span_k + 1):
                        req_r = (dk * dz) / tan_slope
                        mx = int(math.floor((req_r + 1e-6) / max(1e-9, dx)))
                        my = int(math.floor((req_r + 1e-6) / max(1e-9, dy)))
                        for diy in range(-my, my + 1):
                            ny_i = iy + diy
                            if not (0 <= ny_i < ny):
                                continue
                            for dix in range(-mx, mx + 1):
                                if dix == 0 and diy == 0 and dk == 1:
                                    continue
                                nx_i = ix + dix
                                if not (0 <= nx_i < nx):
                                    continue
                                dist_h = math.hypot(dix * dx, diy * dy)
                                if dist_h <= req_r + 1e-6:
                                    u = int(node_of[k - dk, ny_i, nx_i])
                                    if u >= 2 and (v, u) not in seen_edges:
                                        seen_edges.add((v, u))
                                        arc_tails.append(v)
                                        arc_heads.append(u)
        return arc_tails, arc_heads

    @staticmethod
    def validate_pit_slope(
        mask: np.ndarray,
        dx: float,
        dy: float,
        dz: float,
        overall_slope_angle_deg: float,
        max_dk: Optional[int] = None,
        active: Optional[np.ndarray] = None,
    ) -> Dict[str, Any]:
        """Independently verify that every mined block respects the full-span 3D slope cone (Re-Audit #31)."""
        nz, ny, nx = mask.shape
        tan_slope = math.tan(math.radians(float(overall_slope_angle_deg)))
        violations: List[Dict[str, Any]] = []
        max_obs_slope = 0.0
        mined_coords = np.argwhere(mask)
        for k, iy, ix in mined_coords:
            k, iy, ix = int(k), int(iy), int(ix)
            if k == 0:
                continue
            span_k = k if max_dk is None else min(int(max_dk), k)
            for dk in range(1, span_k + 1):
                req_r = (dk * dz) / tan_slope
                mx = int(math.floor((req_r + 1e-6) / max(1e-9, dx)))
                my = int(math.floor((req_r + 1e-6) / max(1e-9, dy)))
                for diy in range(-my, my + 1):
                    ny_i = iy + diy
                    if not (0 <= ny_i < ny):
                        continue
                    for dix in range(-mx, mx + 1):
                        nx_i = ix + dix
                        if not (0 <= nx_i < nx):
                            continue
                        dist_h = math.hypot(dix * dx, diy * dy)
                        if dist_h <= req_r + 1e-6:
                            if active is not None and not active[k - dk, ny_i, nx_i]:
                                continue
                            if not mask[k - dk, ny_i, nx_i]:
                                obs = 90.0 if dist_h < 1e-9 else math.degrees(math.atan2(dk * dz, dist_h))
                                max_obs_slope = max(max_obs_slope, obs)
                                if len(violations) < 25:
                                    violations.append({
                                        "mined": [k, iy, ix],
                                        "missing_support": [k - dk, ny_i, nx_i],
                                        "required_radius_m": round(req_r, 2),
                                        "distance_m": round(dist_h, 2),
                                    })
        return {
            "valid": len(violations) == 0,
            "violation_count": len(violations),
            "max_observed_violation_slope_deg": round(max_obs_slope, 2),
            "violations": violations,
        }

    @staticmethod
    def solve_block_closure(
        block_values: np.ndarray,
        active: np.ndarray,
        dx: float,
        dy: float,
        dz: float,
        overall_slope_angle_deg: float,
        max_dk: Optional[int] = None,
    ) -> Tuple[np.ndarray, float, Dict[str, Any]]:
        """Solve exact 3D maximum-closure using cent-exact integer scaling and verify slope cone."""
        nz, ny, nx = active.shape
        node_of = np.full((nz, ny, nx), -1, dtype=int)
        coords: List[Tuple[int, int, int]] = []
        nid = 2
        for k in range(nz):
            for iy in range(ny):
                for ix in range(nx):
                    if active[k, iy, ix]:
                        node_of[k, iy, ix] = nid
                        coords.append((k, iy, ix))
                        nid += 1
        if not coords:
            empty_mask = np.zeros_like(active, dtype=bool)
            return empty_mask, 0.0, {"valid": True, "violation_count": 0, "max_observed_violation_slope_deg": 0.0, "violations": []}

        arc_tails, arc_heads = PitOptimizerService.build_slope_precedence_arcs(
            active, node_of, dx, dy, dz, overall_slope_angle_deg, max_dk=max_dk
        )

        vals = np.array([float(block_values[k, iy, ix]) for k, iy, ix in coords], dtype=float)
        total_abs = float(np.sum(np.abs(vals)))
        # Cent-exact scaling ($0.01 increments); scale down only if total exceeds safe int53 bound
        scale = 100.0
        max_safe = float(2 ** 52)
        if total_abs * scale > max_safe and total_abs > 0:
            scale = max_safe / total_abs
        int_vals = np.rint(np.abs(vals) * scale).astype(np.int64)
        inf_cap = int(max(10 ** 12, int(np.sum(int_vals)) + 1))

        mf = max_flow.SimpleMaxFlow()
        for t, h in zip(arc_tails, arc_heads):
            mf.add_arc_with_capacity(t, h, inf_cap)
        for idx_b, (val, iv) in enumerate(zip(vals, int_vals)):
            if iv == 0:
                continue
            node_id = idx_b + 2
            if val > 0:
                mf.add_arc_with_capacity(0, node_id, int(iv))
            else:
                mf.add_arc_with_capacity(node_id, 1, int(iv))

        status = mf.solve(0, 1)
        if status != mf.OPTIMAL:
            raise ValueError(f"Pit optimizer max-flow failed with status {status}")

        source_cut = set(mf.get_source_side_min_cut())
        mask = np.zeros((nz, ny, nx), dtype=bool)
        for idx_b, (k, iy, ix) in enumerate(coords):
            if (idx_b + 2) in source_cut:
                mask[k, iy, ix] = True

        exact_obj = float(np.sum(block_values[mask]))
        slope_report = PitOptimizerService.validate_pit_slope(
            mask, dx, dy, dz, overall_slope_angle_deg, max_dk=max_dk, active=active
        )
        return mask, exact_obj, slope_report

    def run_pit_optimization(
        self,
        site_id: str,
        coal_price_per_t: float = 82.0,
        coal_mining_cost_per_t: float = 4.80,
        waste_mining_cost_per_bcm: float = 3.85,
        chpp_cost_per_t: float = 3.10,
        chpp_yield_pct: float = 86.5,
        royalty_pct: float = 5.0,
        overall_slope_angle_deg: float = 45.0,
        bench_height_m: float = 15.0,
        discount_rate_pct: float = 10.0,
        annual_capacity_mtpa: float = 8.0,
        revenue_factors: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        """Run 3D Max-Flow/Min-Cut Ultimate Pit optimization across Revenue Factors."""
        for label, val, min_v, strict_pos in (
            ("coal_price_per_t", coal_price_per_t, 0.0, True),
            ("coal_mining_cost_per_t", coal_mining_cost_per_t, 0.0, False),
            ("waste_mining_cost_per_bcm", waste_mining_cost_per_bcm, 0.0, False),
            ("chpp_cost_per_t", chpp_cost_per_t, 0.0, False),
            ("discount_rate_pct", discount_rate_pct, 0.0, False),
            ("annual_capacity_mtpa", annual_capacity_mtpa, 0.0, True),
        ):
            fval = float(val)
            if not math.isfinite(fval) or (fval <= min_v if strict_pos else fval < min_v):
                raise ValueError(f"{label} must be finite and {'>' if strict_pos else '>='} {min_v}, got {val}")
        if not (math.isfinite(float(chpp_yield_pct)) and 0.0 < float(chpp_yield_pct) <= 100.0):
            raise ValueError(f"chpp_yield_pct must be in (0, 100], got {chpp_yield_pct}")
        if not (math.isfinite(float(royalty_pct)) and 0.0 <= float(royalty_pct) <= 50.0):
            raise ValueError(f"royalty_pct must be in [0, 50], got {royalty_pct}")
        if not (math.isfinite(float(overall_slope_angle_deg)) and 15.0 <= float(overall_slope_angle_deg) <= 80.0):
            raise ValueError(f"overall_slope_angle_deg must be in [15, 80], got {overall_slope_angle_deg}")
        if not (math.isfinite(float(bench_height_m)) and float(bench_height_m) > 0.0):
            raise ValueError(f"bench_height_m must be positive, got {bench_height_m}")

        if revenue_factors is not None:
            if not revenue_factors:
                raise ValueError("revenue_factors must not be empty when explicitly provided.")
            validated_rfs: List[float] = []
            for r in revenue_factors:
                if isinstance(r, bool) or not isinstance(r, (int, float)) or not math.isfinite(float(r)):
                    raise ValueError(f"Invalid non-finite revenue factor: {r!r}")
                rf_f = float(r)
                if rf_f < 0.15 or rf_f > 2.5:
                    raise ValueError(f"Revenue factor {rf_f} out of valid range [0.15, 2.5].")
                validated_rfs.append(round(rf_f, 2))
            rfs = sorted(set(validated_rfs))
        else:
            rfs = list(DEFAULT_REVENUE_FACTORS)

        grid = self._build_3d_block_grid(site_id, bench_height_m=bench_height_m)
        xs, ys = grid["xs"], grid["ys"]
        dx, dy = grid["dx"], grid["dy"]
        nx, ny, nz = grid["nx"], grid["ny"], grid["nz"]
        bh = grid["bench_height"]
        active = grid["active"]
        coal_t = grid["coal_t"]
        waste_bcm = grid["waste_bcm"]
        ash_acc = grid["ash_acc"]
        cv_acc = grid["cv_acc"]
        topo = grid["topo"]
        is_aggregated = bool(grid.get("is_aggregated", False))
        aggregation_info = grid.get("aggregation_info", {})

        node_of = np.full((nz, ny, nx), -1, dtype=int)
        coords: List[Tuple[int, int, int]] = []
        nid = 2
        for k in range(nz):
            for iy in range(ny):
                for ix in range(nx):
                    if active[k, iy, ix]:
                        node_of[k, iy, ix] = nid
                        coords.append((k, iy, ix))
                        nid += 1

        if not coords:
            raise ValueError("No active 3D mining blocks generated for pit optimization")

        y_frac = float(chpp_yield_pct) / 100.0
        roy_frac = float(royalty_pct) / 100.0
        eff_price = float(coal_price_per_t) * (1.0 - roy_frac)
        c_cost = float(coal_mining_cost_per_t)
        w_cost = float(waste_mining_cost_per_bcm)
        p_cost = float(chpp_cost_per_t)

        shells: List[Dict[str, Any]] = []
        shell_masks: List[np.ndarray] = []
        all_slopes_valid = True

        for rf in rfs:
            block_vals_3d = np.zeros((nz, ny, nx), dtype=float)
            for (k, iy, ix) in coords:
                ct = float(coal_t[k, iy, ix])
                wb = float(waste_bcm[k, iy, ix])
                cv_avg = (float(cv_acc[k, iy, ix]) / ct) if ct > 1.0 else 21.2
                q_mult = max(0.75, min(1.25, cv_avg / 21.2))
                rev = ct * y_frac * eff_price * rf * q_mult
                cost = ct * (c_cost + p_cost) + wb * w_cost
                block_vals_3d[k, iy, ix] = rev - cost

            mask, _, slope_val = self.solve_block_closure(
                block_vals_3d, active, dx, dy, bh, overall_slope_angle_deg
            )
            if not slope_val["valid"]:
                all_slopes_valid = False
            shell_masks.append(mask)

            tot_c = float(np.sum(coal_t[mask]))
            tot_w = float(np.sum(waste_bcm[mask]))
            tot_sale = tot_c * y_frac
            # Evaluate cashflow at Base RF=1.0 commodity prices so NPV comparisons across shells remain on equal footing!
            base_margin = 0.0
            for idx_b, (k, iy, ix) in enumerate(coords):
                if mask[k, iy, ix]:
                    ct = float(coal_t[k, iy, ix])
                    wb = float(waste_bcm[k, iy, ix])
                    cv_avg = (float(cv_acc[k, iy, ix]) / ct) if ct > 1.0 else 21.2
                    q_mult = max(0.75, min(1.25, cv_avg / 21.2))
                    base_margin += (ct * y_frac * eff_price * q_mult) - (ct * (c_cost + p_cost) + wb * w_cost)

            ash_sum = float(np.sum(ash_acc[mask]))
            cv_sum = float(np.sum(cv_acc[mask]))
            sr = (tot_w / tot_c) if tot_c > 0 else 0.0

            # Build 2D footprint crest polygon & pit floor elevation
            col_mined = np.any(mask, axis=0)
            boxes = [
                shapely_box(
                    float(xs[ix]) - dx * 0.5,
                    float(ys[iy]) - dy * 0.5,
                    float(xs[ix]) + dx * 0.5,
                    float(ys[iy]) + dy * 0.5,
                )
                for iy in range(ny)
                for ix in range(nx)
                if col_mined[iy, ix]
            ]
            crest_verts: List[List[float]] = []
            secondary_lobe_count = 0
            footprint_ha = 0.0
            base_z = float(grid["bench_bots"][-1])
            top_z = float(grid["bench_tops"][0])
            shell_num_benches = 1
            if boxes:
                uni = unary_union(boxes)
                # GEO-M2: Clip crest polygon to modelled terrain box [xs[0], xs[-1]] x [ys[0], ys[-1]]
                from shapely.geometry import box as _sh_opt_box
                terrain_bounds_box = _sh_opt_box(float(xs[0]), float(ys[0]), float(xs[-1]), float(ys[-1]))
                uni_clipped = uni.intersection(terrain_bounds_box)
                if not uni_clipped.is_empty:
                    uni = uni_clipped
                footprint_ha = round(float(uni.area) / 10000.0, 2)
                if hasattr(uni, "geoms"):
                    polys_lobe = [g for g in uni.geoms if g.geom_type == "Polygon" and g.area > 0]
                    secondary_lobe_count = max(0, len(polys_lobe) - 1)
                    main_poly = max(polys_lobe, key=lambda g: g.area) if polys_lobe else uni
                else:
                    main_poly = uni
                simp = main_poly.simplify(max(dx, dy) * 0.35, preserve_topology=True)
                mined_ks = np.where(mask)[0]
                shallow_k = int(np.min(mined_ks))
                deep_k = int(np.max(mined_ks))
                base_z = round(float(grid["bench_bots"][deep_k]), 2)
                top_z = round(float(grid["bench_tops"][shallow_k]), 2)
                shell_num_benches = max(1, int(deep_k - shallow_k + 1))
                for vx, vy in list(simp.exterior.coords)[:-1]:
                    ix_c = min(nx - 1, max(0, int(np.argmin(np.abs(xs - vx)))))
                    iy_c = min(ny - 1, max(0, int(np.argmin(np.abs(ys - vy)))))
                    tz = float(topo[iy_c, ix_c]) if np.isfinite(topo[iy_c, ix_c]) else base_z + bh * shell_num_benches
                    crest_verts.append([round(float(vx), 2), round(float(vy), 2), round(tz, 2)])

            shells.append({
                "rf": rf,
                "shell_id": f"RF_{int(round(rf * 100))}",
                "block_count": int(np.sum(mask)),
                "footprint_ha": footprint_ha,
                "secondary_lobe_count": secondary_lobe_count,
                "base_rl": base_z,
                "top_rl": top_z,
                "bench_height_m": round(bh, 2),
                "num_benches": shell_num_benches,
                "coal_tonnes": round(tot_c, 1),
                "saleable_tonnes": round(tot_sale, 1),
                "waste_bcm": round(tot_w, 1),
                "strip_ratio": round(sr, 2),
                "avg_ash_pct": round(ash_sum / max(1.0, tot_c), 2) if tot_c > 0 else 0.0,
                "avg_cv_mj_kg": round(cv_sum / max(1.0, tot_c), 2) if tot_c > 0 else 0.0,
                "undiscounted_cashflow": round(base_margin, 2),
                "slope_validation": slope_val,
                "crest_vertices": crest_verts,
            })

        # Best-Case vs Worst-Case Discounted NPV across shells (honest 0% discount & stated capacity — Re-Audit #4, #37)
        r_disc = float(discount_rate_pct) / 100.0
        cap_t_yr = float(annual_capacity_mtpa) * 1_000_000.0
        waste_density_t_bcm = 2.30
        nested_shells_verified = all(
            bool(np.all(shell_masks[j] >= shell_masks[j - 1]))
            for j in range(1, len(shell_masks))
        )

        for idx_s, sh in enumerate(shells):
            # Best-case: mine nested shells RF_0 -> ... -> RF_idx_s sequentially
            t_yr = 0.0
            best_npv = 0.0
            prev_mask = np.zeros((nz, ny, nx), dtype=bool)
            for j in range(idx_s + 1):
                cur_m = shell_masks[j]
                inc_m = cur_m & (~prev_mask)
                prev_mask = cur_m
                if not np.any(inc_m):
                    continue
                inc_c = float(np.sum(coal_t[inc_m]))
                inc_w = float(np.sum(waste_bcm[inc_m]))
                inc_cf = self._mask_base_cf(inc_m, coords, node_of, coal_t, waste_bcm, cv_acc, y_frac, eff_price, c_cost, p_cost, w_cost)
                total_mat_t = inc_c + inc_w * waste_density_t_bcm
                dur = max(0.05, total_mat_t / cap_t_yr)
                mid_t = t_yr + 0.5 * dur
                best_npv += inc_cf / ((1.0 + r_disc) ** mid_t) if r_disc > 0 else inc_cf
                t_yr += dur

            # Worst-case: mine the single shell top-down bench by bench
            t_yr_w = 0.0
            worst_npv = 0.0
            sh_m = shell_masks[idx_s]
            for k in range(nz):
                bench_m = np.zeros_like(sh_m)
                bench_m[k] = sh_m[k]
                if not np.any(bench_m):
                    continue
                b_c = float(np.sum(coal_t[bench_m]))
                b_w = float(np.sum(waste_bcm[bench_m]))
                b_cf = self._mask_base_cf(bench_m, coords, node_of, coal_t, waste_bcm, cv_acc, y_frac, eff_price, c_cost, p_cost, w_cost)
                total_mat_t = b_c + b_w * waste_density_t_bcm
                dur = max(0.05, total_mat_t / cap_t_yr)
                worst_npv += b_cf / ((1.0 + r_disc) ** (t_yr_w + 0.5 * dur)) if r_disc > 0 else b_cf
                t_yr_w += dur

            # Specified-case: physically feasible bench-lag pushback schedule
            # (pushback j mines bench k after pushback j-1 completes bench k+1)
            t_yr_sp = 0.0
            spec_npv = 0.0
            pb_masks: List[np.ndarray] = []
            prev_pb = np.zeros((nz, ny, nx), dtype=bool)
            for j in range(idx_s + 1):
                cur_pb = shell_masks[j]
                inc_pb = cur_pb & (~prev_pb)
                prev_pb = cur_pb
                if np.any(inc_pb):
                    pb_masks.append(inc_pb)
            if len(pb_masks) <= 1:
                spec_npv = best_npv
                t_yr_sp = t_yr
            else:
                bench_lag = 1
                # Wave scheduling: at diagonal step s = j + k (pushback j advances 1 bench
                # behind pushback j-1 with lag=bench_lag)
                max_step = (len(pb_masks) - 1) * (1 + bench_lag) + (nz - 1)
                for step in range(max_step + 1):
                    step_m = np.zeros((nz, ny, nx), dtype=bool)
                    for j, pbm in enumerate(pb_masks):
                        k = step - j * (1 + bench_lag)
                        if 0 <= k < nz:
                            step_m[k] |= pbm[k]
                    if not np.any(step_m):
                        continue
                    s_c = float(np.sum(coal_t[step_m]))
                    s_w = float(np.sum(waste_bcm[step_m]))
                    s_cf = self._mask_base_cf(step_m, coords, node_of, coal_t, waste_bcm, cv_acc, y_frac, eff_price, c_cost, p_cost, w_cost)
                    dur_s = max(0.05, (s_c + s_w * waste_density_t_bcm) / cap_t_yr)
                    spec_npv += s_cf / ((1.0 + r_disc) ** (t_yr_sp + 0.5 * dur_s)) if r_disc > 0 else s_cf
                    t_yr_sp += dur_s
                # GEO-R3: Disclose raw specified NPV and clamp status instead of silent clamping.
                lo_npv = min(worst_npv, best_npv)
                hi_npv = max(worst_npv, best_npv)
                spec_npv_raw = spec_npv
                spec_clamped = False
                spec_clamp_reason = None
                if spec_npv < lo_npv - 1e-6:
                    spec_npv = lo_npv
                    spec_clamped = True
                    spec_clamp_reason = "clamped_to_worst_case_lower_bound"
                elif spec_npv > hi_npv + 1e-6:
                    spec_npv = hi_npv
                    spec_clamped = True
                    spec_clamp_reason = "clamped_to_best_case_upper_bound"

            sh["best_case_npv"] = round(best_npv, 2)
            sh["worst_case_npv"] = round(worst_npv, 2)
            sh["specified_case_npv"] = round(spec_npv, 2)
            sh["specified_case_npv_raw"] = round(spec_npv_raw if len(pb_masks) > 1 else spec_npv, 2)
            sh["specified_case_clamped"] = bool(spec_clamped if len(pb_masks) > 1 else False)
            sh["specified_case_clamp_reason"] = spec_clamp_reason if len(pb_masks) > 1 else None
            sh["specified_case_methodology"] = "bench_lag_pushback_schedule"
            # GEO-R2: Report specified-case mine life years (not best-case t_yr!) and expose both.
            sh["mine_life_years"] = round(t_yr_sp, 2)
            sh["best_case_mine_life_years"] = round(t_yr, 2)
            sh["specified_case_mine_life_years"] = round(t_yr_sp, 2)

        # GEO-R3: Rank shells on robust unclamped basis so a clamped infeasible raw schedule cannot win!
        unclamped_shells = [s for s in shells if not s.get("specified_case_clamped")]
        if unclamped_shells:
            opt_shell = max(unclamped_shells, key=lambda s: s["specified_case_npv"])
            selection_basis = "unclamped_specified_case_npv"
        else:
            opt_shell = max(shells, key=lambda s: s["worst_case_npv"])
            selection_basis = "worst_case_npv_all_clamped"
        algo_label = (
            "Aggregated 3D Maximum-Closure (Volume-Conserving Super-Cells)"
            if is_aggregated
            else "Exact 3D Maximum-Closure (Max-Flow / Min-Cut)"
        )
        return {
            "site_id": site_id,
            "algorithm": algo_label,
            "is_aggregated": is_aggregated,
            "aggregation_info": aggregation_info,
            "coal_conservation_verified": bool(aggregation_info.get("coal_conservation_verified", True)),
            "nested_shells_verified": nested_shells_verified,
            "capacity_basis": "total_material_mtpa",
            "specified_case_methodology": "bench_lag_pushback_schedule",
            "selection_basis": selection_basis,
            "selected_from_clamped_npv": bool(opt_shell.get("specified_case_clamped", False)),
            "slope_validation": {"all_shells_valid": all_slopes_valid},
            "npv_weighting": {"best_case_weight": None, "worst_case_weight": None, "bench_lag": 1},
            "capacity_assumption_mtpa": round(cap_t_yr / 1_000_000.0, 2),
            "grid_dimensions": {"nx": nx, "ny": ny, "nz": nz, "total_blocks": len(coords), "bench_height_m": round(bh, 1)},
            "parameters": {
                "coal_price_per_t": coal_price_per_t,
                "coal_mining_cost_per_t": coal_mining_cost_per_t,
                "waste_mining_cost_per_bcm": waste_mining_cost_per_bcm,
                "chpp_cost_per_t": chpp_cost_per_t,
                "chpp_yield_pct": chpp_yield_pct,
                "royalty_pct": royalty_pct,
                "overall_slope_angle_deg": overall_slope_angle_deg,
                "bench_height_m": round(bh, 2),
                "discount_rate_pct": discount_rate_pct,
                "annual_capacity_mtpa": annual_capacity_mtpa,
            },
            "optimal_rf": opt_shell["rf"],
            "optimal_shell_id": opt_shell["shell_id"],
            "shells": shells,
        }

    @staticmethod
    def _mask_base_cf(
        mask: np.ndarray,
        coords: List[Tuple[int, int, int]],
        node_of: np.ndarray,
        coal_t: np.ndarray,
        waste_bcm: np.ndarray,
        cv_acc: np.ndarray,
        y_frac: float,
        eff_price: float,
        c_cost: float,
        p_cost: float,
        w_cost: float,
    ) -> float:
        cf = 0.0
        for k, iy, ix in coords:
            if not mask[k, iy, ix]:
                continue
            ct = float(coal_t[k, iy, ix])
            wb = float(waste_bcm[k, iy, ix])
            cv_avg = (float(cv_acc[k, iy, ix]) / ct) if ct > 1.0 else 21.2
            q_mult = max(0.75, min(1.25, cv_avg / 21.2))
            cf += (ct * y_frac * eff_price * q_mult) - (ct * (c_cost + p_cost) + wb * w_cost)
        return cf

    def materialize_pit_shell(
        self,
        site_id: str,
        crest_vertices: List[List[float]],
        rf: float = 1.0,
        bench_height_m: float = 15.0,
        batter_angle_deg: float = 65.0,
        berm_width_m: float = 8.0,
        ramp_width_m: float = 24.0,
        three_phase_pushbacks: bool = False,
        num_benches: Optional[int] = None,
        base_rl: Optional[float] = None,
        top_surface_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Materialize an optimized RF crest boundary preserving solved depth/bench count (H-07)."""
        if len(crest_vertices) < 3:
            raise ValueError("Optimized pit shell polygon requires at least 3 vertices")
        if bench_height_m <= 0:
            raise ValueError("bench_height_m must be positive")

        if num_benches is not None:
            resolved_benches = int(num_benches)
            if resolved_benches < 1 or resolved_benches > 40:
                raise ValueError("num_benches must be between 1 and 40")
            if base_rl is not None:
                crest_zs = [float(v[2]) for v in crest_vertices if len(v) >= 3]
                if crest_zs:
                    crest_top = max(crest_zs)
                    expected_depth = resolved_benches * float(bench_height_m)
                    actual_depth = crest_top - float(base_rl)
                    # Allow up to 1.0 bench for discrete Lerchs-Grossmann bench-grid rounding
                    if abs(actual_depth - expected_depth) > float(bench_height_m) + 1e-3:
                        raise ValueError(
                            f"Inconsistent shell geometry: num_benches={resolved_benches} * "
                            f"bench_height_m={bench_height_m} ({expected_depth:.2f}m) conflicts with "
                            f"crest ({crest_top:.2f}m) - base_rl ({base_rl}) = {actual_depth:.2f}m."
                        )
        elif base_rl is not None:
            crest_zs = [float(v[2]) for v in crest_vertices if len(v) >= 3]
            if not crest_zs:
                raise ValueError("crest_vertices must include Z elevations when base_rl is provided")
            crest_top = max(crest_zs)
            depth = crest_top - float(base_rl)
            if depth <= 0:
                raise ValueError(f"base_rl ({base_rl}) must be below crest elevation ({crest_top})")
            resolved_benches = max(1, min(40, int(round(depth / float(bench_height_m)))))
        else:
            raise ValueError(
                "num_benches or base_rl is required to materialize an optimized shell faithfully (H-07)"
            )

        pds = PitDesignService(self.db)
        if top_surface_id:
            topo_surf = (
                self.db.query(Surface)
                .filter(Surface.site_id == site_id, Surface.surface_id == top_surface_id)
                .first()
            )
            if topo_surf is None:
                raise ValueError(f"Terrain surface '{top_surface_id}' not found for site '{site_id}'")
        else:
            from sqlalchemy import or_

            # SIX-06: Exclude previously carved synthetic terrain surfaces from auto selection!
            topo_surf = (
                self.db.query(Surface)
                .filter(
                    Surface.site_id == site_id,
                    Surface.surface_type == SurfaceType.TERRAIN.value,
                    or_(Surface.source_type.is_(None), Surface.source_type != "pit_carved"),
                )
                .order_by(Surface.created_at.desc())
                .first()
            )
        pit_res = pds.project_pit_benches(
            site_id=site_id,
            base_vertices=crest_vertices,
            direction="down",
            num_benches=resolved_benches,
            bench_height_m=bench_height_m,
            batter_angle_deg=batter_angle_deg,
            berm_width_m=berm_width_m,
            ramp_width_m=ramp_width_m,
            name_prefix=f"OptPit_RF{int(round(rf * 100))}",
            clip_to_surface_id=topo_surf.surface_id if topo_surf else None,
            carve_into_surface_id=topo_surf.surface_id if topo_surf else None,
        )

        pb_res = None
        if three_phase_pushbacks:
            pb_res = pds.generate_pushback_phases(
                site_id=site_id,
                ultimate_vertices=crest_vertices,
                num_phases=3,
                starter_scale_pct=40.0,
                bench_height_m=bench_height_m,
                batter_angle_deg=batter_angle_deg,
                berm_width_m=berm_width_m,
                top_surface_id=topo_surf.surface_id if topo_surf else None,
                name_prefix=f"OptPhase_RF{int(round(rf * 100))}",
            )

        return {
            "site_id": site_id,
            "rf": rf,
            "num_benches": resolved_benches,
            "bench_height_m": bench_height_m,
            "base_rl": base_rl,
            "effective_base_rl": (pit_res.get("geometry_audit") or {}).get("min_z"),
            "carved_from_surface_id": topo_surf.surface_id if topo_surf else None,
            "carved_surface_id": pit_res.get("carved_surface_id"),
            "pit_shell": pit_res,
            "pushbacks": pb_res,
        }
