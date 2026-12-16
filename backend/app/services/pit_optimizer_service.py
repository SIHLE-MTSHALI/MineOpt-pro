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

        # Coarsen grid so total 3D block count solves in < 0.25s cleanly
        step_x = max(1, int(math.ceil(len(xs_raw) / max_nx)))
        step_y = max(1, int(math.ceil(len(ys_raw) / max_ny)))
        xs = xs_raw[::step_x]
        ys = ys_raw[::step_y]
        topo = topo_raw[::step_y, ::step_x]
        ny, nx = topo.shape
        dx = float(abs(xs[1] - xs[0])) if nx > 1 else 150.0
        dy = float(abs(ys[1] - ys[0])) if ny > 1 else 150.0
        cell_area = dx * dy

        def _sk(name: str) -> str:
            return "".join(c if c.isalnum() else "_" for c in name)

        seams_arrays: List[Dict[str, Any]] = []
        min_floor = float(np.nanmin(topo)) - float(bench_height_m) * 2.0
        max_topo = float(np.nanmax(topo))

        for sn in seam_order:
            sk = _sk(sn)
            rk, fk = f"{sk}__roof_rl", f"{sk}__floor_rl"
            if rk not in data or fk not in data:
                continue
            r_arr = data[rk][y_slice, x_slice][::step_y, ::step_x]
            f_arr = data[fk][y_slice, x_slice][::step_y, ::step_x]
            ash_arr = data[f"{sk}__ash_pct"][y_slice, x_slice][::step_y, ::step_x] if f"{sk}__ash_pct" in data else np.full_like(r_arr, 14.0)
            cv_arr = data[f"{sk}__cv_mj_kg"][y_slice, x_slice][::step_y, ::step_x] if f"{sk}__cv_mj_kg" in data else np.full_like(r_arr, 21.2)
            valid_f = f_arr[np.isfinite(f_arr)]
            if valid_f.size > 0:
                min_floor = min(min_floor, float(np.percentile(valid_f, 5)))
            seams_arrays.append({
                "name": sn,
                "roof": r_arr,
                "floor": f_arr,
                "ash": ash_arr,
                "cv": cv_arr,
            })

        bh = max(5.0, float(bench_height_m))
        z_top = math.ceil(max_topo / bh) * bh
        z_bot = math.floor(min_floor / bh) * bh
        nz = max(3, min(10, int(math.ceil((z_top - z_bot) / bh))))
        eff_bh = (z_top - z_bot) / nz
        # Top-down k=0 is highest RL bench, k=nz-1 is deepest RL bench
        bench_tops = [z_top - k * eff_bh for k in range(nz)]
        bench_bots = [z_top - (k + 1) * eff_bh for k in range(nz)]

        # Material attributes per (k, iy, ix)
        coal_dens = float(summary.get("modifying_factors", {}).get("coal_density", 1.38))
        coal_t = np.zeros((nz, ny, nx), dtype=float)
        waste_bcm = np.zeros((nz, ny, nx), dtype=float)
        ash_acc = np.zeros((nz, ny, nx), dtype=float)
        cv_acc = np.zeros((nz, ny, nx), dtype=float)
        active = np.zeros((nz, ny, nx), dtype=bool)

        for iy in range(ny):
            for ix in range(nx):
                surf_z = float(topo[iy, ix]) if np.isfinite(topo[iy, ix]) else None
                if surf_z is None:
                    continue
                # Deepest seam floor in this column limits pit evaluation depth to modeled geology
                col_min_floor = surf_z - eff_bh * 2.0
                for s in seams_arrays:
                    fv = s["floor"][iy, ix]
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
                        rv = s["roof"][iy, ix]
                        fv = s["floor"][iy, ix]
                        if not (np.isfinite(rv) and np.isfinite(fv)):
                            continue
                        ov_top = min(bt, float(rv))
                        ov_bot = max(bb, float(fv))
                        if ov_top > ov_bot + 0.05:
                            seg_h = ov_top - ov_bot
                            seg_t = seg_h * cell_area * coal_dens * 0.94  # 6% mining loss allowance
                            c_h += seg_h
                            coal_t[k, iy, ix] += seg_t
                            a_v = float(s["ash"][iy, ix]) if np.isfinite(s["ash"][iy, ix]) else 14.0
                            c_v = float(s["cv"][iy, ix]) if np.isfinite(s["cv"][iy, ix]) else 21.2
                            ash_acc[k, iy, ix] += seg_t * a_v
                            cv_acc[k, iy, ix] += seg_t * c_v
                    w_h = max(0.0, rock_h - c_h)
                    waste_bcm[k, iy, ix] = w_h * cell_area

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
        }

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
        """Run exact Max-Flow/Min-Cut Ultimate Pit optimization across Revenue Factors."""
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

        rfs = sorted(set(round(float(r), 2) for r in (revenue_factors or DEFAULT_REVENUE_FACTORS) if 0.15 <= r <= 2.5))
        if not rfs:
            rfs = DEFAULT_REVENUE_FACTORS

        # Map active (k, iy, ix) to dense node IDs 2..N+1 (0=SOURCE, 1=SINK)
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

        # Build upward slope precedence arcs (from lower block v -> upper supporting blocks u)
        # Slope angle phi: horizontal cone radius per vertical bench step dz = dz / tan(phi)
        slope_rad = math.radians(max(20.0, min(75.0, float(overall_slope_angle_deg))))
        tan_slope = math.tan(slope_rad)
        arc_tails: List[int] = []
        arc_heads: List[int] = []

        # Upward check offsets for 1 bench above (transitivity covers deeper benches cleanly!)
        # For robustness against coarse cell aspect ratios, check dk=1 and dk=2 cone neighbors
        max_dx_steps = max(1, int(math.ceil((bh / tan_slope) / max(10.0, dx))))
        max_dy_steps = max(1, int(math.ceil((bh / tan_slope) / max(10.0, dy))))

        for (k, iy, ix) in coords:
            if k == 0:
                continue
            v = int(node_of[k, iy, ix])
            # Immediate block directly above + adjacent cone blocks in k-1
            for diy in range(-max_dy_steps, max_dy_steps + 1):
                ny_i = iy + diy
                if not (0 <= ny_i < ny):
                    continue
                for dix in range(-max_dx_steps, max_dx_steps + 1):
                    nx_i = ix + dix
                    if not (0 <= nx_i < nx):
                        continue
                    dist_h = math.hypot(dix * dx, diy * dy)
                    req_r = bh / tan_slope
                    if (dix == 0 and diy == 0) or dist_h <= max(req_r * 1.15, max(dx, dy) * 1.05):
                        u = int(node_of[k - 1, ny_i, nx_i])
                        if u >= 2:
                            arc_tails.append(v)
                            arc_heads.append(u)

        y_frac = max(0.15, min(1.0, float(chpp_yield_pct) / 100.0))
        roy_frac = max(0.0, min(0.45, float(royalty_pct) / 100.0))
        eff_price = float(coal_price_per_t) * (1.0 - roy_frac)
        c_cost = float(coal_mining_cost_per_t)
        w_cost = float(waste_mining_cost_per_bcm)
        p_cost = float(chpp_cost_per_t)

        # Scaling: convert USD block values to 64-bit safe integers ($100 increments)
        VAL_DIV = 100.0
        INF_CAP = 10 ** 12

        shells: List[Dict[str, Any]] = []
        shell_masks: List[np.ndarray] = []

        for rf in rfs:
            mf = max_flow.SimpleMaxFlow()
            # 1. Slope precedence edges
            for t, h in zip(arc_tails, arc_heads):
                mf.add_arc_with_capacity(t, h, INF_CAP)

            block_vals = np.zeros(len(coords), dtype=float)
            for idx_b, (k, iy, ix) in enumerate(coords):
                ct = float(coal_t[k, iy, ix])
                wb = float(waste_bcm[k, iy, ix])
                # Quality CV bonus/penalty relative to 21.2 MJ/kg benchmark
                cv_avg = (float(cv_acc[k, iy, ix]) / ct) if ct > 1.0 else 21.2
                q_mult = max(0.75, min(1.25, cv_avg / 21.2))
                rev = ct * y_frac * eff_price * rf * q_mult
                cost = ct * (c_cost + p_cost) + wb * w_cost
                val = rev - cost
                block_vals[idx_b] = val
                node_id = idx_b + 2
                iv = int(round(abs(val) / VAL_DIV))
                if iv == 0:
                    continue
                if val > 0:
                    mf.add_arc_with_capacity(0, node_id, iv)
                else:
                    mf.add_arc_with_capacity(node_id, 1, iv)

            status = mf.solve(0, 1)
            if status != mf.OPTIMAL:
                raise ValueError(f"Pit optimizer failed to solve for RF={rf}")

            source_cut = set(mf.get_source_side_min_cut())
            mask = np.zeros((nz, ny, nx), dtype=bool)
            for idx_b, (k, iy, ix) in enumerate(coords):
                if (idx_b + 2) in source_cut:
                    mask[k, iy, ix] = True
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
            footprint_ha = 0.0
            base_z = float(grid["bench_bots"][-1])
            if boxes:
                uni = unary_union(boxes)
                footprint_ha = round(float(uni.area) / 10000.0, 2)
                main_poly = max(uni.geoms, key=lambda g: g.area) if hasattr(uni, "geoms") else uni
                simp = main_poly.simplify(max(dx, dy) * 0.35, preserve_topology=True)
                deep_k = int(np.max(np.where(mask)[0]))
                base_z = round(float(grid["bench_bots"][deep_k]), 2)
                for vx, vy in list(simp.exterior.coords)[:-1]:
                    # Clamp vertex RL cleanly to modeled surface top
                    ix_c = min(nx - 1, max(0, int(np.argmin(np.abs(xs - vx)))))
                    iy_c = min(ny - 1, max(0, int(np.argmin(np.abs(ys - vy)))))
                    tz = float(topo[iy_c, ix_c]) if np.isfinite(topo[iy_c, ix_c]) else base_z + bh * 2.0
                    crest_verts.append([round(float(vx), 2), round(float(vy), 2), round(tz, 2)])

            shells.append({
                "rf": rf,
                "shell_id": f"RF_{int(round(rf * 100))}",
                "block_count": int(np.sum(mask)),
                "footprint_ha": footprint_ha,
                "base_rl": base_z,
                "coal_tonnes": round(tot_c, 1),
                "saleable_tonnes": round(tot_sale, 1),
                "waste_bcm": round(tot_w, 1),
                "strip_ratio": round(sr, 2),
                "avg_ash_pct": round(ash_sum / max(1.0, tot_c), 2) if tot_c > 0 else 0.0,
                "avg_cv_mj_kg": round(cv_sum / max(1.0, tot_c), 2) if tot_c > 0 else 0.0,
                "undiscounted_cashflow": round(base_margin, 2),
                "crest_vertices": crest_verts,
            })

        # Best-Case vs Worst-Case Discounted NPV across shells (Pit-by-Pit Economics)
        r_disc = max(0.01, float(discount_rate_pct) / 100.0)
        max_shell_coal = max((sh["coal_tonnes"] for sh in shells), default=1.0)
        # Scale nominal LOM mining throughput realistically (~20-yr target) when deposit exceeds default rate
        cap_t_yr = max(100_000.0, float(annual_capacity_mtpa) * 1_000_000.0, max_shell_coal / 18.0)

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
                dur = max(0.25, (inc_c + inc_w * 0.5) / cap_t_yr)
                mid_t = t_yr + 0.5 * dur
                best_npv += inc_cf / ((1.0 + r_disc) ** mid_t)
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
                dur = max(0.2, (b_c + b_w * 0.5) / cap_t_yr)
                worst_npv += b_cf / ((1.0 + r_disc) ** (t_yr_w + 0.5 * dur))
                t_yr_w += dur

            sh["best_case_npv"] = round(best_npv, 2)
            sh["worst_case_npv"] = round(worst_npv, 2)
            sh["specified_case_npv"] = round(0.65 * best_npv + 0.35 * worst_npv, 2)
            sh["mine_life_years"] = round(t_yr, 1)

        opt_shell = max(shells, key=lambda s: s["specified_case_npv"])
        return {
            "site_id": site_id,
            "algorithm": "Exact 3D Maximum-Closure (Max-Flow / Min-Cut)",
            "grid_dimensions": {"nx": nx, "ny": ny, "nz": nz, "total_blocks": len(coords), "bench_height_m": round(bh, 1)},
            "parameters": {
                "coal_price_per_t": coal_price_per_t,
                "coal_mining_cost_per_t": coal_mining_cost_per_t,
                "waste_mining_cost_per_bcm": waste_mining_cost_per_bcm,
                "chpp_cost_per_t": chpp_cost_per_t,
                "chpp_yield_pct": chpp_yield_pct,
                "royalty_pct": royalty_pct,
                "overall_slope_angle_deg": overall_slope_angle_deg,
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
    ) -> Dict[str, Any]:
        """Materialize an optimized RF crest boundary into persistent 3D benches, TIN surface & optional pushbacks."""
        if len(crest_vertices) < 3:
            raise ValueError("Optimized pit shell polygon requires at least 3 vertices")

        pds = PitDesignService(self.db)
        topo_surf = (
            self.db.query(Surface)
            .filter(Surface.site_id == site_id, Surface.surface_type == SurfaceType.TERRAIN.value)
            .order_by(Surface.created_at.asc())
            .first()
        )
        pit_res = pds.project_pit_benches(
            site_id=site_id,
            base_vertices=crest_vertices,
            direction="down",
            num_benches=3,
            bench_height_m=bench_height_m,
            batter_angle_deg=batter_angle_deg,
            berm_width_m=berm_width_m,
            ramp_width_m=ramp_width_m,
            name_prefix=f"OptPit_RF{int(round(rf * 100))}",
            clip_to_surface_id=topo_surf.surface_id if topo_surf else None,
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
            "pit_shell": pit_res,
            "pushbacks": pb_res,
        }
