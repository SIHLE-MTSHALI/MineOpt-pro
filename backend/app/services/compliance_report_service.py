"""
SAMREC (2016) / SANS 10320:2020 & JORC (2012) Table 1 Compliance Report Engine.

Synthesizes live geological, QA/QC, mine design, production scheduling, CHPP washability,
and reconciliation F1/F2/F3 datasets into an auditable Coal Resource & Reserve statement
and 4-Section Table 1 disclosure pack exportable as JSON, CSV, and Print-to-PDF HTML.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import html as html_lib
import json
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from ..domain.models_block_model import BlockModelDefinition
from ..domain.models_borehole import BoreholeCollar, BoreholeInterval
from ..domain.models_core import Site
from ..domain.models_resource import ActivityArea, QualityField
from ..domain.models_scheduling import ScheduleVersion, Task
from ..domain.models_surface import Surface, SurfaceType
from ..domain.models_wash_table import WashPlantOperatingPoint, WashTable
from .reconciliation_service import ReconciliationService
from .report_branding import REPORT_BRAND_CSS, render_brand_footer, render_brand_header
from .seam_modeling_service import SeamModelingService


ILLUSTRATIVE_DISCLAIMER_BANNER = (
    "Illustrative only — not a Competent Person's Report / not JORC/SAMREC-compliant."
)

STANDARD_TITLES = {
    "SAMREC_2016": "SAMREC (2016) / SANS 10320 Technical Drafting Memo (DRAFT — Not for Statutory Sign-Off)",
    "JORC_2012": "JORC (2012) Table 1 Technical Drafting Memo (DRAFT — Not for Statutory Sign-Off)",
    "DUAL_JORC_SAMREC": "SAMREC (2016) & JORC (2012) Technical Drafting Memo (DRAFT — Not for Statutory Sign-Off)",
}

NON_COAL_STANDARD_TITLES = {
    "SAMREC_2016": "SAMREC (2016) Mineral Resource & Reserve Technical Drafting Memo (DRAFT — Not for Statutory Sign-Off)",
    "JORC_2012": "JORC (2012) Table 1 Technical Drafting Memo (DRAFT — Not for Statutory Sign-Off)",
    "DUAL_JORC_SAMREC": "SAMREC (2016) & JORC (2012) Technical Drafting Memo (DRAFT — Not for Statutory Sign-Off)",
}


def _localize_text(text: str, terminology: Dict[str, Any]) -> str:
    """Adapt coal-centric narrative phrasing to site-specific commodity terminology."""
    if not text or terminology.get("commodity_profile", "coal") == "coal":
        return text
    import re as _re
    ore = str(terminology.get("ore_label") or "Ore")
    unit = str(terminology.get("unit_label") or "Layer")
    units = str(terminology.get("unit_plural") or "Layers")
    plant = str(terminology.get("plant_label") or "Processing Plant")
    out = text
    out = _re.sub(r"\s*/\s*SANS\s*10320(?::\d{4})?(?:\s+Cl\.\s*[0-9.]+)?", "", out, flags=_re.IGNORECASE)
    out = _re.sub(r"\bSANS\s*10320(?::\d{4})?(?:\s+Cl\.\s*[0-9.]+)?\b", "SAMREC (2016)", out, flags=_re.IGNORECASE)
    out = _re.sub(r"\bCHPP\b", plant, out)
    out = _re.sub(r"\bCoal\b", ore, out)
    out = _re.sub(r"\bcoal\b", ore.lower(), out)
    out = _re.sub(r"\bSeams\b", units, out)
    out = _re.sub(r"\bseams\b", units.lower(), out)
    out = _re.sub(r"\bSeam\b", unit, out)
    out = _re.sub(r"\bseam\b", unit.lower(), out)
    return out


class ComplianceReportService:
    """Generates draft Resource/Reserve technical memos & Table 1 checklists without fabricated defaults."""

    def __init__(self, db: Session):
        self.db = db

    def generate_report(
        self,
        site_id: str,
        standard: str = "DUAL_JORC_SAMREC",
        schedule_version_id: Optional[str] = None,
        cp_metadata: Optional[Dict[str, Any]] = None,
        modifying_overrides: Optional[Dict[str, Any]] = None,
        section_overrides: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Compile a full SAMREC/JORC Technical Report payload from live mine datasets."""
        site = self.db.query(Site).filter(Site.site_id == site_id).first()
        if not site:
            raise ValueError(f"Site '{site_id}' not found")

        from .commodity_profiles import resolve_site_terminology
        terminology = resolve_site_terminology(site)
        is_coal_site = terminology["commodity_profile"] == "coal"

        if standard not in STANDARD_TITLES:
            raise ValueError(
                f"Unsupported reporting standard '{standard}'. Expected one of: {sorted(STANDARD_TITLES)}"
            )
        std_key = standard
        cp_in = cp_metadata or {}
        mod_in = modifying_overrides or {}
        sec_ov = section_overrides or {}
        missing_inputs: List[str] = []

        # 1. Geological & QA/QC inventory
        collars = (
            self.db.query(BoreholeCollar)
            .filter(BoreholeCollar.site_id == site_id)
            .all()
        )
        cids = [c.collar_id for c in collars]
        intervals = (
            self.db.query(BoreholeInterval)
            .filter(BoreholeInterval.collar_id.in_(cids))
            .all()
            if cids
            else []
        )
        qfields = (
            self.db.query(QualityField)
            .filter(QualityField.site_id == site_id)
            .all()
        )
        surfaces = (
            self.db.query(Surface)
            .filter(Surface.site_id == site_id)
            .all()
        )
        block_models = (
            self.db.query(BlockModelDefinition)
            .filter(BlockModelDefinition.site_id == site_id)
            .all()
        )
        areas = (
            self.db.query(ActivityArea)
            .filter(ActivityArea.site_id == site_id)
            .all()
        )

        # Lightweight collar/interval QA/QC counts
        seen_xy: Dict[tuple, int] = {}
        overlaps = 0
        gaps = 0
        elevs = [float(c.elevation) for c in collars if c.elevation is not None]
        for c in collars:
            key = (round(float(c.easting), 1), round(float(c.northing), 1))
            seen_xy[key] = seen_xy.get(key, 0) + 1
        dup_collars = sum(1 for v in seen_xy.values() if v > 1)

        ivs_by_cid: Dict[str, List[BoreholeInterval]] = {}
        coal_ivs = 0
        for iv in intervals:
            ivs_by_cid.setdefault(iv.collar_id, []).append(iv)
            if iv.seam_name:
                coal_ivs += 1
        for cid_list in ivs_by_cid.values():
            cid_list.sort(key=lambda x: float(x.from_depth or 0.0))
            for k in range(len(cid_list) - 1):
                cur_to = float(cid_list[k].to_depth or 0.0)
                nxt_from = float(cid_list[k + 1].from_depth or 0.0)
                if cur_to - nxt_from > 0.02:
                    overlaps += 1
                elif nxt_from - cur_to > 0.5:
                    gaps += 1

        quality_field_names: List[str] = [str(q.name) for q in qfields]
        qaqc_summary = {
            "total_holes": len(collars),
            "total_intervals": len(intervals),
            "coal_intercepts": coal_ivs,
            "duplicate_collars": dup_collars,
            "interval_overlaps": overlaps,
            "interval_gaps": gaps,
            "elevation_min_m": round(min(elevs), 1) if elevs else 0.0,
            "elevation_max_m": round(max(elevs), 1) if elevs else 0.0,
            "elevation_relief_m": round(max(elevs) - min(elevs), 1) if elevs else 0.0,
            "quality_fields": quality_field_names,
        }

        # 2. Stratigraphic Geo-Model (Resource / Waterfall Basis)
        seam_svc = SeamModelingService(self.db)
        strat = seam_svc.get_stratigraphy_summary(site_id)
        if not strat and collars and coal_ivs >= 3:
            try:
                strat = seam_svc.build_stratigraphic_model(site_id=site_id, save_surfaces=False)
            except Exception:
                strat = None

        geo_loss_pct = max(0.0, min(35.0, float(mod_in.get("geological_loss_pct", 5.0))))
        geo_loss_frac = geo_loss_pct / 100.0
        attr_pct = max(1.0, min(100.0, float(cp_in.get("attribution_pct", 100.0))))
        attr_frac = attr_pct / 100.0

        # Schedule & CHPP data — strict site-scoped lookup when schedule_version_id is explicitly provided
        sv = None
        if schedule_version_id is not None and str(schedule_version_id).strip() != "":
            sv = (
                self.db.query(ScheduleVersion)
                .filter(
                    ScheduleVersion.version_id == schedule_version_id,
                    ScheduleVersion.site_id == site_id,
                )
                .first()
            )
            if sv is None:
                raise ValueError(
                    f"Schedule version '{schedule_version_id}' not found for site '{site_id}'"
                )
        else:
            sv = (
                self.db.query(ScheduleVersion)
                .filter(ScheduleVersion.site_id == site_id)
                .order_by(ScheduleVersion.created_at.desc())
                .first()
            )
        tasks = (
            self.db.query(Task)
            .filter(Task.schedule_version_id == sv.version_id)
            .all()
            if sv
            else []
        )
        wp_ops = (
            self.db.query(WashPlantOperatingPoint)
            .filter(WashPlantOperatingPoint.schedule_version_id == sv.version_id)
            .all()
            if sv
            else []
        )
        wash_tables = (
            self.db.query(WashTable)
            .filter(WashTable.site_id == site_id)
            .all()
        )
        recon = ReconciliationService(self.db).compute_kpis(
            site_id=site_id, schedule_version_id=sv.version_id if sv else None
        )

        # Derive CHPP plant yield & operating RD cutpoints
        feed_sum = sum(float(o.feed_tonnes or 0.0) for o in wp_ops)
        prod_sum = sum(float(o.product_tonnes or 0.0) for o in wp_ops)
        rej_sum = sum(float(o.reject_tonnes or 0.0) for o in wp_ops)
        chpp_yield_frac = (prod_sum / feed_sum) if feed_sum > 0 else None
        yield_source = "schedule_chpp_operating_points" if chpp_yield_frac is not None else None
        if chpp_yield_frac is None and wash_tables and wash_tables[0].rows:
            mid_row = wash_tables[0].rows[len(wash_tables[0].rows) // 2]
            if mid_row.cumulative_yield_fraction is not None:
                chpp_yield_frac = float(mid_row.cumulative_yield_fraction)
                yield_source = "wash_table_midpoint_unverified"
        if chpp_yield_frac is None:
            missing_inputs.append("Missing measured CHPP washability or operating plant yield")

        rd_cutpoints = sorted(
            {round(float(o.selected_rd_cutpoint), 2) for o in wp_ops if o.selected_rd_cutpoint}
        )

        # Build Seam-by-Seam SANS 10320 / JORC Waterfall Statement
        seam_rows: List[Dict[str, Any]] = []
        tot_gtis = tot_ttis = tot_mtis = tot_rom = tot_proved = tot_probable = tot_saleable = 0.0
        tot_meas = tot_ind = tot_inf = tot_ob_bcm = 0.0
        ash_acc = cv_acc = 0.0

        for sr in (strat or {}).get("seams", []):
            insitu = float(sr.get("insitu_tonnes", 0.0)) * attr_frac
            rom = float(sr.get("rom_tonnes", 0.0)) * attr_frac
            meas = float(sr.get("measured_tonnes", 0.0)) * attr_frac
            ind = float(sr.get("indicated_tonnes", 0.0)) * attr_frac
            inf = float(sr.get("inferred_tonnes", 0.0)) * attr_frac
            ob_bcm = float(sr.get("overburden_bcm", 0.0)) * attr_frac

            # Forward loss pathway: never back-solve GTIS upward from in-situ tonnage
            gtis = insitu
            ttis = gtis * (1.0 - geo_loss_frac)
            mtis = ttis
            # Only report resource-derived candidate tonnes when confidence classes are present;
            # apply geological loss discount so Reserves never exceed MTIS before dilution.
            conf_tot = meas + ind + inf
            if conf_tot > 0:
                net_rom = rom * (1.0 - geo_loss_frac)
                proved = net_rom * (meas / conf_tot)
                probable = net_rom * (ind / conf_tot)
            else:
                proved = 0.0
                probable = 0.0
                if rom > 0 and "Missing geological confidence classification" not in missing_inputs:
                    missing_inputs.append("Missing geological confidence classification")
            economic_rom = proved + probable
            saleable = (economic_rom * chpp_yield_frac) if chpp_yield_frac is not None else None
            ash_v = float(sr.get("rom_ash_pct", 0.0))
            cv_v = float(sr.get("rom_cv_mj_kg", 0.0))

            tot_gtis += gtis
            tot_ttis += ttis
            tot_mtis += mtis
            tot_rom += economic_rom
            tot_proved += proved
            tot_probable += probable
            if saleable is not None:
                tot_saleable += saleable
            tot_meas += meas
            tot_ind += ind
            tot_inf += inf
            tot_ob_bcm += ob_bcm
            ash_acc += economic_rom * ash_v
            cv_acc += economic_rom * cv_v

            seam_rows.append({
                "seam_name": sr["seam_name"],
                "avg_thickness_m": sr.get("avg_thickness_m", 0.0),
                "avg_cover_m": sr.get("avg_cover_m", 0.0),
                "valid_area_ha": round(float(sr.get("valid_area_ha", 0.0)) * attr_frac, 2),
                "gtis_tonnes": round(gtis, 1),
                "ttis_tonnes": round(ttis, 1),
                "mtis_tonnes": round(mtis, 1),
                "measured_tonnes": round(meas, 1),
                "indicated_tonnes": round(ind, 1),
                "inferred_tonnes": round(inf, 1),
                "proved_rom_tonnes": round(proved, 1),
                "probable_rom_tonnes": round(probable, 1),
                "total_rom_tonnes": round(economic_rom, 1),
                "saleable_tonnes": round(saleable, 1) if saleable is not None else None,
                "overburden_bcm": round(ob_bcm, 1),
                "strip_ratio_bcm_t": round(ob_bcm / max(1.0, economic_rom), 2) if economic_rom > 0 else 0.0,
                "rom_ash_pct": round(ash_v, 2),
                "rom_cv_mj_kg": round(cv_v, 2),
            })

        avg_ash = round(ash_acc / max(1.0, tot_rom), 2) if tot_rom > 0 else 0.0
        avg_cv = round(cv_acc / max(1.0, tot_rom), 2) if tot_rom > 0 else 0.0
        mod_factors = (strat or {}).get("modifying_factors", {})
        pit_surfaces = [s for s in surfaces if s.surface_type == SurfaceType.PIT_DESIGN.value]

        # Schedule & mining model totals (shared tri-state classifier — FIN-R3 / FIN-07)
        from .material_classification import classify_material_tristate
        from ..domain.models_resource import MaterialType

        mat_map_comp = {
            m.material_type_id: m
            for m in self.db.query(MaterialType).filter(MaterialType.site_id == site_id).all()
        }
        sched_total_t = 0.0
        sched_coal_t = 0.0
        sched_waste_t = 0.0
        sched_unknown_t = 0.0
        for t in tasks:
            qty_t = float(t.planned_quantity or 0.0)
            sched_total_t += qty_t
            m_cls = classify_material_tristate(
                t.kpi_tags if isinstance(t.kpi_tags, dict) else None,
                mat_map_comp.get(t.material_type_id) if t.material_type_id else None,
                commodity_profile=terminology["commodity_profile"],
            )
            if m_cls == "coal":
                sched_coal_t += qty_t
            elif m_cls == "waste":
                sched_waste_t += qty_t
            else:
                sched_unknown_t += qty_t

        # 3. Build 4-Section JORC (2012) & SAMREC (2016) Table 1 Disclosure Matrix
        # Never emit affirmative claims, hardcoded quality fields, or 'Data Populated' when evidence is absent.
        grid_sp = (strat or {}).get("grid_spacing_m", 180.0)
        bow_m = (strat or {}).get("bow_depth_m", 4.0)
        meas_r = mod_factors.get("measured_radius_m", 450.0)
        ind_r = mod_factors.get("indicated_radius_m", 950.0)
        roof_l = mod_factors.get("roof_loss_m", 0.05)
        floor_l = mod_factors.get("floor_loss_m", 0.05)
        roof_d = mod_factors.get("roof_dilution_m", 0.05)
        floor_d = mod_factors.get("floor_dilution_m", 0.05)
        coal_rd = mod_factors.get("coal_density", 1.38)
        waste_rd = mod_factors.get("waste_density", 2.30)
        dilution_rd = mod_factors.get("dilution_density", 2.35)
        dilution_ash_val = mod_factors.get("dilution_ash", 75.0)
        min_thk = mod_factors.get("min_mining_thickness_m", 0.5)
        # FIN-R4 / FIN-F02: Canonical per-factor provenance (value + source); never drop dilution_ash/waste_density/bow_depth.
        mod_factors_src_map = (strat or {}).get("modifying_factors_source") or {}
        strat_prov_map = (strat or {}).get("modifying_factors_provenance") or {}
        canonical_mod_values = {
            "min_mining_thickness_m": min_thk,
            "bow_depth_m": bow_m,
            "roof_loss_m": roof_l,
            "floor_loss_m": floor_l,
            "roof_dilution_m": roof_d,
            "floor_dilution_m": floor_d,
            "coal_density": coal_rd,
            "waste_density": waste_rd,
            "dilution_density": dilution_rd,
            "dilution_ash": dilution_ash_val,
            "measured_radius_m": meas_r,
            "indicated_radius_m": ind_r,
        }
        mod_factors_prov_detail = {
            k: {
                "value": v,
                "source": (
                    strat_prov_map[k]["source"]
                    if isinstance(strat_prov_map.get(k), dict) and "source" in strat_prov_map[k]
                    else mod_factors_src_map.get(k, "default")
                ),
            }
            for k, v in canonical_mod_values.items()
        }
        default_mod_factors = sorted(
            k for k, meta in mod_factors_prov_detail.items() if meta["source"] != "user_override"
        )
        override_mod_factors = sorted(
            k for k, meta in mod_factors_prov_detail.items() if meta["source"] == "user_override"
        )
        if mod_factors_src_map and len(default_mod_factors) == 0:
            mod_factors_provenance = "derived"
            mod_factors_source_label = "derived from stratigraphic model (all modifying factors user-overridden)"
        elif override_mod_factors:
            mod_factors_provenance = "partially_verified"
            mod_factors_source_label = (
                f"partially verified ({len(override_mod_factors)} overridden, "
                f"{len(default_mod_factors)} unverified defaults)"
            )
        else:
            mod_factors_provenance = "default_unverified"
            mod_factors_source_label = "unverified default assumptions"
        rpeee_text = (mod_in.get("rpeee_statement") or "").strip()

        quality_fields_display = (
            ", ".join(quality_field_names)
            if quality_field_names
            else "None assessed"
        )

        if sec_ov.get("s2_aggregation"):
            s2_agg_status = "Data Populated"
            s2_agg_comment = sec_ov["s2_aggregation"]
        elif collars and seam_rows and intervals:
            s2_agg_status = "Requires CP Narrative"
            s2_agg_comment = (
                f"Composited across {len(intervals)} intervals ({coal_ivs} coal intercepts) and "
                f"{len(seam_rows)} modeled seams; selective high-grade cutting policy requires Competent Person confirmation."
            )
        else:
            s2_agg_status = "Not Assessed"
            s2_agg_comment = "No drillhole or seam dataset available; data aggregation and cutting policy have not been assessed."

        has_classification = bool(seam_rows and (tot_meas + tot_ind + tot_inf) > 0)
        if rpeee_text:
            rpeee_status = "Data Populated"
            rpeee_comment = rpeee_text
        elif tot_rom > 0:
            rpeee_status = "Not Assessed"
            rpeee_comment = (
                "RPEEE has not been assessed by a Competent Person. Unverified draft context only: "
                f"strip ratio {round(tot_ob_bcm / tot_rom, 2)} BCM/t, weighted ROM CV {avg_cv} MJ/kg, Ash {avg_ash}% ADB."
            )
        else:
            rpeee_status = "Not Assessed"
            rpeee_comment = "RPEEE has not been assessed by a Competent Person."

        table1_sections = [
            {
                "section_id": "section_1",
                "title": "Section 1 — Sampling Techniques & Data",
                "criteria": [
                    {
                        "criterion": "Drilling Techniques & Survey Control",
                        "code_ref": "JORC S1 / SAMREC T1.1-1.3",
                        # FIN-09: Without explicit drilling method / survey evidence, collars alone are Partial!
                        "status": (
                            "Data Populated"
                            if sec_ov.get("s1_drilling")
                            else ("Partial" if collars else "Not Assessed")
                        ),
                        "commentary": sec_ov.get("s1_drilling") or (
                            (
                                f"{len(collars)} drillholes imported in CRS EPSG:{site.crs_epsg or 'Local'} "
                                f"({site.crs_name or 'Metric'}) with collar elevations ranging "
                                f"{qaqc_summary['elevation_min_m']}–{qaqc_summary['elevation_max_m']} mRL "
                                f"({qaqc_summary['elevation_relief_m']} m relief) and {len(intervals)} geological intervals."
                            )
                            if collars
                            else "No drillhole collars imported; drilling techniques and survey control have not been assessed."
                        ),
                    },
                    {
                        "criterion": "Verification, QA/QC & Database Integrity",
                        "code_ref": "JORC S1 / SAMREC T1.4-1.7",
                        "status": (
                            "Data Populated"
                            if (collars and quality_field_names)
                            else ("Partial" if collars else "Not Assessed")
                        ),
                        "commentary": sec_ov.get("s1_qaqc") or (
                            (
                                f"Automated borehole QA/QC audit completed across {len(collars)} collars: "
                                f"{dup_collars} duplicate XY collars, {overlaps} overlapping intervals, and {gaps} logging gaps >0.5m detected. "
                                f"Assay quality fields configured: {quality_fields_display}."
                            )
                            if (collars and quality_field_names)
                            else (
                                (
                                    f"Collars present ({len(collars)}) with {dup_collars} duplicate XY collars, "
                                    f"{overlaps} overlapping intervals, and {gaps} logging gaps >0.5m, "
                                    "but NO assay QA/QC quality fields are configured — QA/QC audit is incomplete."
                                )
                                if collars
                                else f"No drillhole collars or assay records imported; QA/QC and database integrity have not been assessed. Assay quality fields configured: {quality_fields_display}."
                            )
                        ),
                    },
                ],
            },
            {
                "section_id": "section_2",
                "title": "Section 2 — Reporting of Exploration Results",
                "criteria": [
                    {
                        "criterion": "Mineral Tenement & Geological Deposit Type",
                        "code_ref": "JORC S2 / SAMREC T2.1-2.3",
                        "status": "Data Populated" if seam_rows else "Not Assessed",
                        "commentary": sec_ov.get("s2_geology") or (
                            (
                                f"Multi-seam coal stratigraphy across {len(seam_rows)} correlated seams "
                                f"({', '.join(r['seam_name'] for r in seam_rows)}) with {coal_ivs} coal seam intercepts "
                                "stored on conformable Roof/Floor TIN grids."
                            )
                            if seam_rows
                            else "No stratigraphic seam model built; geological deposit continuity has not been assessed."
                        ),
                    },
                    {
                        "criterion": "Exploration Data Aggregation & Balanced Reporting",
                        "code_ref": "JORC S2 / SAMREC T2.4-2.6",
                        "status": s2_agg_status,
                        "commentary": s2_agg_comment,
                    },
                ],
            },
            {
                "section_id": "section_3",
                "title": "Section 3 — Estimation & Reporting of Mineral Resources",
                "criteria": [
                    {
                        "criterion": "Geological Interpretation & Estimation Methodology",
                        "code_ref": "JORC S3 / SAMREC T3.1-3.4 / SANS 10320",
                        "status": "Data Populated" if seam_rows else "Not Assessed",
                        "commentary": sec_ov.get("s3_estimation") or (
                            (
                                f"Conformable top-down stratigraphic grid interpolation at {grid_sp} m spacing clamped below Base-of-Weathering "
                                f"({bow_m} m below natural topography DTM). Minimum mineable seam thickness cutoff = {min_thk} m; "
                                f"in-situ coal density = {coal_rd} t/m3 ({mod_factors_source_label}); Geological Loss discount = {geo_loss_pct:.1f}% "
                                f"({'provided' if 'geological_loss_pct' in mod_in else 'default'}). "
                                f"{len(block_models)} 3D resource block model(s) registered."
                            )
                            if seam_rows
                            else "No stratigraphic seam model built; estimation methodology has not been assessed."
                        ),
                    },
                    {
                        "criterion": "Classification Criteria (Measured / Indicated / Inferred)",
                        "code_ref": "JORC S3 / SAMREC T3.5 / SANS 10320 Cl. 6",
                        "status": "Data Populated" if has_classification else "Not Assessed",
                        "commentary": (
                            (
                                f"Drillhole distance-to-sample Point of Observation classification: Measured <= {meas_r} m "
                                f"({round(tot_meas / 1e6, 2)} Mt), Indicated <= {ind_r} m ({round(tot_ind / 1e6, 2)} Mt), "
                                f"Inferred > {ind_r} m ({round(tot_inf / 1e6, 2)} Mt). Inferred resources are strictly excluded from Coal Reserves."
                            )
                            if has_classification
                            else "No classified Mineral Resource tonnage is available; resource classification has not been assessed."
                        ),
                    },
                    {
                        "criterion": "RPEEE Statement (Reasonable Prospects for Eventual Economic Extraction)",
                        "code_ref": "SAMREC Cl. 20 / JORC Cl. 20",
                        "status": rpeee_status,
                        "commentary": rpeee_comment,
                    },
                ],
            },
            {
                "section_id": "section_4",
                "title": "Section 4 — Estimation & Reporting of Ore / Coal Reserves",
                "criteria": [
                    {
                        "criterion": "Mine Design, Modifying Factors & Production Schedule",
                        "code_ref": "JORC S4 / SAMREC T4.1-4.3",
                        "status": "Data Populated" if (areas or pit_surfaces or tasks) else "Not Assessed",
                        "commentary": sec_ov.get("s4_mining") or (
                            (
                                f"{len(pit_surfaces)} 3D pit shell surface(s) designed with {len(areas)} geological strip/panel mining blocks. "
                                f"Modifying factors ({mod_factors_source_label}): roof loss {roof_l} m, floor loss {floor_l} m, roof dilution {roof_d} m, "
                                f"floor dilution {floor_d} m (dilution RD {dilution_rd} t/m3, Ash {dilution_ash_val}% [{mod_factors_prov_detail['dilution_ash']['source']}]). "
                                f"Active schedule ({sv.name if sv else 'None'}) plans {round(sched_coal_t, 1):,.1f} t coal and "
                                f"{round(sched_waste_t, 1):,.1f} t waste ({len(tasks)} tasks)."
                            )
                            if (areas or pit_surfaces or tasks)
                            else "No pit design surfaces, mining blocks, or schedule tasks found; modifying factors and production scheduling have not been assessed."
                        ),
                    },
                    {
                        "criterion": "Metallurgical / CHPP Processing & Reconciliation",
                        "code_ref": "JORC S4 / SAMREC T4.4-4.7",
                        "status": "Data Populated" if (wp_ops or wash_tables) else "Not Assessed",
                        "commentary": (
                            (
                                f"Beneficiation modeled using {len(wash_tables)} float-sink washability table(s) across {len(wp_ops)} CHPP operating periods "
                                f"(cutpoint RD {', '.join(str(x) for x in rd_cutpoints) or 'Not Set'}); "
                                f"effective yield {f'{round(chpp_yield_frac * 100, 1)}%' if chpp_yield_frac is not None else 'Not Available'} "
                                f"(source: {yield_source or 'not_assessed'}; scheduled plant product {round(prod_sum, 1):,.1f} t, reject {round(rej_sum, 1):,.1f} t). "
                                f"Actuals reconciliation: F1={recon.get('f1_model_to_mine') if recon.get('f1_model_to_mine') is not None else 'N/A'}, "
                                f"F2={recon.get('f2_mine_to_plant') if recon.get('f2_mine_to_plant') is not None else 'N/A'}, "
                                f"F3={recon.get('f3_model_to_plant') if recon.get('f3_model_to_plant') is not None else 'N/A'}, "
                                f"Spatial Compliance={recon.get('spatial_compliance_pct') if recon.get('spatial_compliance_pct') is not None else 'N/A'}%."
                            )
                            if (wp_ops or wash_tables)
                            else "No washability tables or CHPP operating points configured; metallurgical processing has not been assessed."
                        ),
                    },
                ],
            },
        ]

        cp_name_val = (cp_in.get("cp_name") or "").strip() or None
        cp_reg_val = (cp_in.get("cp_registration_number") or "").strip() or None

        # Evidence-backed readiness checks & explicit per-field provenance
        data_provenance: Dict[str, str] = {
            "drillhole_collars": "derived" if collars else "not_assessed",
            "borehole_intervals": "derived" if intervals else "not_assessed",
            "quality_fields": "derived" if qaqc_summary["quality_fields"] else "not_assessed",
            "stratigraphic_seams": "derived" if seam_rows else "not_assessed",
            "geological_loss_pct": "provided" if "geological_loss_pct" in mod_in else "default",
            "modifying_factors": mod_factors_provenance,
            "chpp_yield_pct": (
                "derived"
                if yield_source == "schedule_chpp_operating_points"
                else ("default" if yield_source == "wash_table_midpoint_unverified" else "not_assessed")
            ),
            "schedule": "derived" if (sv is not None and len(tasks) > 0) else "not_assessed",
            "rpeee_statement": "provided" if bool(rpeee_text) else "not_assessed",
            "competent_person": "provided" if (cp_name_val and cp_reg_val) else "not_assessed",
        }

        if not collars:
            missing_inputs.append("No drillhole collars imported")
        if not seam_rows:
            missing_inputs.append("No stratigraphic seams modeled")
        if not qaqc_summary["quality_fields"]:
            missing_inputs.append("No assay quality fields configured")
        if "geological_loss_pct" not in mod_in:
            missing_inputs.append("Geological loss percentage is using an unverified default")
        if mod_factors_provenance == "default_unverified":
            missing_inputs.append("Mining modifying factors (loss/dilution/cutoffs) are using unverified defaults")
        elif mod_factors_provenance == "partially_verified":
            missing_inputs.append(
                f"Some mining modifying factors remain unverified defaults: {', '.join(default_mod_factors)}"
            )
        if sched_unknown_t > 0.0:
            missing_inputs.append(
                f"{sched_unknown_t:,.1f} t of scheduled material lacks explicit coal/waste classification"
            )
        if yield_source == "wash_table_midpoint_unverified":
            missing_inputs.append("CHPP yield is from an unverified wash-table midpoint rather than scheduled plant operating points")
        if not rpeee_text:
            missing_inputs.append("RPEEE economic extraction assessment not provided by Competent Person")
        if not cp_name_val or not cp_reg_val:
            missing_inputs.append("Competent Person name and registration number required")

        cp_block = {
            "cp_name": cp_name_val,
            "cp_registration_body": (cp_in.get("cp_registration_body") or "").strip() or None,
            "cp_registration_number": cp_reg_val,
            "cp_qualifications": (cp_in.get("cp_qualifications") or "").strip() or None,
            "company_name": (cp_in.get("company_name") or "").strip() or site.name,
            "effective_date": (cp_in.get("effective_date") or "").strip() or None,
            "attribution_pct": attr_pct,
            "consent_statement": (
                f"{ILLUSTRATIVE_DISCLAIMER_BANNER} "
                "Requires independent Competent Person review, verified modifying factors, and signed consent."
            ),
        }

        saleable_total_out = round(tot_saleable, 1) if chpp_yield_frac is not None else None
        yield_pct_out = round(chpp_yield_frac * 100.0, 2) if chpp_yield_frac is not None else None
        strip_ratio_out = round(tot_ob_bcm / tot_rom, 2) if tot_rom > 0 else None

        readiness_status = "INCOMPLETE_DRAFT" if missing_inputs else "DRAFT_COMPLETE"
        if readiness_status == "INCOMPLETE_DRAFT":
            from .observability import record_domain_event

            record_domain_event(
                "incomplete_compliance_draft",
                site_id=site_id,
                details={"standard": std_key, "missing_count": len(missing_inputs)},
                metric_name="incomplete_compliance_draft_total",
            )

        report_title = STANDARD_TITLES[std_key] if is_coal_site else NON_COAL_STANDARD_TITLES[std_key]
        if not is_coal_site:
            missing_inputs = [_localize_text(m, terminology) for m in missing_inputs]
            for sec in table1_sections:
                sec["title"] = _localize_text(str(sec.get("title") or ""), terminology)
                criteria_list = sec.get("criteria")
                if isinstance(criteria_list, list):
                    for c in criteria_list:
                        if isinstance(c, dict):
                            c["code_ref"] = _localize_text(str(c.get("code_ref") or ""), terminology)
                            c["criterion"] = _localize_text(str(c.get("criterion") or ""), terminology)
                            c["commentary"] = _localize_text(str(c.get("commentary") or ""), terminology)

        report_payload: Dict[str, Any] = {
            "report_title": report_title,
            "standard": std_key,
            "commodity_profile": terminology["commodity_profile"],
            "terminology": terminology,
            "disclaimer_banner": ILLUSTRATIVE_DISCLAIMER_BANNER,
            "readiness_status": readiness_status,
            "is_statutory_compliant": False,
            "missing_inputs": missing_inputs,
            "data_provenance": data_provenance,
            "yield_source": yield_source,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "site": {
                "site_id": site.site_id,
                "name": site.name,
                "crs_epsg": site.crs_epsg,
                "crs_name": site.crs_name,
                "unit_system": site.unit_system,
            },
            "competent_person": cp_block,
            "modifying_factors": {
                "geological_loss_pct": geo_loss_pct,
                "min_mining_thickness_m": min_thk,
                "bow_depth_m": bow_m,
                "roof_loss_m": roof_l,
                "floor_loss_m": floor_l,
                "roof_dilution_m": roof_d,
                "floor_dilution_m": floor_d,
                "coal_density_t_m3": coal_rd,
                "waste_density_t_m3": waste_rd,
                "dilution_density_t_m3": dilution_rd,
                "dilution_ash": dilution_ash_val,
                "chpp_yield_pct": yield_pct_out,
                "measured_radius_m": meas_r,
                "indicated_radius_m": ind_r,
                "moisture_basis": mod_in.get("moisture_basis", "ADB / ARB Reporting Basis"),
            },
            "modifying_factors_provenance": mod_factors_prov_detail,
            "qaqc_summary": qaqc_summary,
            "schedule_summary": {
                "version_id": sv.version_id if sv else None,
                "version_name": sv.name if sv else None,
                "status": sv.status if sv else None,
                "tasks_count": len(tasks),
                "planned_coal_tonnes": round(sched_coal_t, 1),
                "planned_waste_tonnes": round(sched_waste_t, 1),
                "chpp_feed_tonnes": round(feed_sum, 1),
                "chpp_product_tonnes": round(prod_sum, 1),
            },
            "reconciliation": recon,
            "totals": {
                "gtis_tonnes": round(tot_gtis, 1),
                "ttis_tonnes": round(tot_ttis, 1),
                "mtis_tonnes": round(tot_mtis, 1),
                "measured_tonnes": round(tot_meas, 1),
                "indicated_tonnes": round(tot_ind, 1),
                "inferred_tonnes": round(tot_inf, 1),
                "proved_rom_tonnes": round(tot_proved, 1),
                "probable_rom_tonnes": round(tot_probable, 1),
                "total_rom_reserves_tonnes": round(tot_rom, 1),
                "saleable_product_tonnes": saleable_total_out,
                "total_overburden_bcm": round(tot_ob_bcm, 1),
                "overall_strip_ratio_bcm_t": strip_ratio_out,
                "weighted_rom_ash_pct": avg_ash,
                "weighted_rom_cv_mj_kg": avg_cv,
                "chpp_yield_pct": yield_pct_out,
                "geological_loss_pct": geo_loss_pct,
            },
            "seams": seam_rows,
            "table_1": table1_sections,
        }
        full_digest = hashlib.sha256(
            json.dumps(report_payload, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        report_payload["payload_integrity_sha256"] = full_digest
        report_payload["sha256_digest"] = full_digest
        return report_payload

    @staticmethod
    def render_csv(report: Dict[str, Any]) -> str:
        """Render the draft technical memo as formula-sanitized CSV sections."""
        import csv as _csv
        import io as _io
        from .csv_safety import sanitize_csv_cell

        t = report["totals"]
        cp = report["competent_person"]
        terms = report.get("terminology") or {"commodity_profile": "coal", "ore_label": "Coal", "unit_label": "Seam", "plant_label": "CHPP", "key_grade_label": "CV (MJ/kg)"}
        is_coal = terms.get("commodity_profile", "coal") == "coal"
        unit_lbl = terms.get("unit_label", "Seam")
        banner = report.get("disclaimer_banner") or ILLUSTRATIVE_DISCLAIMER_BANNER
        buf = _io.StringIO()
        w = _csv.writer(buf)
        w.writerow([sanitize_csv_cell(banner)])
        w.writerow([
            "Section",
            f"Category/{unit_lbl}",
            "GTIS (t)" if is_coal else "In-Situ (t)",
            "TTIS (t)" if is_coal else "Net Geo (t)",
            "MTIS (t)" if is_coal else "Mineable (t)",
            "Measured (t)", "Indicated (t)", "Inferred (t)", "Proved ROM (t)",
            "Probable ROM (t)", "Total ROM Reserves (t)", "Saleable Product (t)",
            "Ash % ADB" if is_coal else "Deleterious / Gangue",
            "CV MJ/kg" if is_coal else terms.get("key_grade_label", "Key Grade"),
            "SR BCM/t",
        ])
        for s in report.get("seams", []):
            w.writerow([
                sanitize_csv_cell(v) for v in (
                    f"{unit_lbl} Statement", s["seam_name"], s["gtis_tonnes"], s["ttis_tonnes"], s["mtis_tonnes"],
                    s["measured_tonnes"], s["indicated_tonnes"], s["inferred_tonnes"],
                    s["proved_rom_tonnes"], s["probable_rom_tonnes"], s["total_rom_tonnes"],
                    s["saleable_tonnes"] if s["saleable_tonnes"] is not None else "MISSING",
                    s["rom_ash_pct"], s["rom_cv_mj_kg"], s["strip_ratio_bcm_t"],
                )
            ])
        w.writerow([
            sanitize_csv_cell(v) for v in (
                "TOTAL", report["site"]["name"], t["gtis_tonnes"], t["ttis_tonnes"], t["mtis_tonnes"],
                t["measured_tonnes"], t["indicated_tonnes"], t["inferred_tonnes"],
                t["proved_rom_tonnes"], t["probable_rom_tonnes"], t["total_rom_reserves_tonnes"],
                t["saleable_product_tonnes"] if t["saleable_product_tonnes"] is not None else "MISSING",
                t["weighted_rom_ash_pct"], t["weighted_rom_cv_mj_kg"],
                t["overall_strip_ratio_bcm_t"] if t["overall_strip_ratio_bcm_t"] is not None else "UNDEFINED",
            )
        ])
        w.writerow([])
        w.writerow(["Table 1 Section", "Code Ref", "Criterion", "Status", "Commentary"])
        for sec in report.get("table_1", []):
            for c in sec.get("criteria", []):
                w.writerow([
                    sanitize_csv_cell(sec["title"]),
                    sanitize_csv_cell(c["code_ref"]),
                    sanitize_csv_cell(c["criterion"]),
                    sanitize_csv_cell(c["status"]),
                    sanitize_csv_cell(c["commentary"]),
                ])
        w.writerow([])
        w.writerow([
            "Audit",
            sanitize_csv_cell(f"Status: {report.get('readiness_status', 'INCOMPLETE_DRAFT')}"),
            sanitize_csv_cell(f"{cp['cp_name'] or 'MISSING'} ({cp['cp_registration_body'] or 'MISSING'} {cp['cp_registration_number'] or 'MISSING'})"),
            sanitize_csv_cell(f"Effective {cp['effective_date'] or 'MISSING'}"),
            sanitize_csv_cell(f"SHA256={report['sha256_digest']}"),
        ])
        return buf.getvalue()

    @staticmethod
    def render_html(report: Dict[str, Any]) -> str:
        """Render a publication-grade A4 print-to-PDF HTML Compliance Technical Report."""
        esc = html_lib.escape
        t = report["totals"]
        cp = report["competent_person"]
        q = report["qaqc_summary"]
        rec = report["reconciliation"]
        sch = report["schedule_summary"]
        mod = report["modifying_factors"]
        prov = report.get("data_provenance") or {}
        banner = report.get("disclaimer_banner") or ILLUSTRATIVE_DISCLAIMER_BANNER
        terms = report.get("terminology") or {"commodity_profile": "coal", "ore_label": "Coal", "unit_label": "Seam", "unit_plural": "Seams", "plant_label": "CHPP", "key_grade_label": "CV (MJ/kg)"}
        is_coal = terms.get("commodity_profile", "coal") == "coal"
        ore_lbl = str(terms.get("ore_label") or "Coal")
        unit_lbl = str(terms.get("unit_label") or "Seam")
        unit_pl = str(terms.get("unit_plural") or "Seams")
        plant_lbl = str(terms.get("plant_label") or "CHPP")
        sec1_heading = (
            "1. SANS 10320 / JORC Coal Resource &amp; Reserve Statement by Seam (Mt)"
            if is_coal
            else f"1. SAMREC (2016) / JORC (2012) {esc(ore_lbl)} Resource &amp; Reserve Statement by {esc(unit_lbl)} (Mt)"
        )
        col_g1 = "Ash %" if is_coal else "Gangue"
        col_g2 = "CV MJ/kg" if is_coal else esc(str(terms.get("key_grade_label") or "Key Grade"))

        seam_trs = "".join(
            f"<tr><td><strong>{esc(s['seam_name'])}</strong></td>"
            f"<td class='num'>{s['avg_thickness_m']:.2f}</td>"
            f"<td class='num'>{s['gtis_tonnes']/1e6:.2f}</td>"
            f"<td class='num'>{s['ttis_tonnes']/1e6:.2f}</td>"
            f"<td class='num'>{s['measured_tonnes']/1e6:.2f}</td>"
            f"<td class='num'>{s['indicated_tonnes']/1e6:.2f}</td>"
            f"<td class='num'>{s['inferred_tonnes']/1e6:.2f}</td>"
            f"<td class='num'>{s['proved_rom_tonnes']/1e6:.2f}</td>"
            f"<td class='num'>{s['probable_rom_tonnes']/1e6:.2f}</td>"
            f"<td class='num'><strong>{('%.2f' % (s['saleable_tonnes']/1e6)) if s['saleable_tonnes'] is not None else 'N/A'}</strong></td>"
            f"<td class='num'>{s['rom_ash_pct']:.2f}</td>"
            f"<td class='num'>{s['rom_cv_mj_kg']:.2f}</td></tr>"
            for s in report.get("seams", [])
        )

        t1_blocks = ""
        for sec in report.get("table_1", []):
            rows = "".join(
                f"<tr><td><strong>{esc(c['criterion'])}</strong><br><small>{esc(c['code_ref'])}</small></td>"
                f"<td><span class='badge'>{esc(c['status'])}</span></td>"
                f"<td>{esc(c['commentary'])}</td></tr>"
                for c in sec.get("criteria", [])
            )
            t1_blocks += f"<h3>{esc(sec['title'])}</h3><table><thead><tr><th style='width:24%'>Criterion</th><th style='width:14%'>Status</th><th>Technical Disclosure Commentary</th></tr></thead><tbody>{rows}</tbody></table>"

        return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>{esc(report['report_title'])} — {esc(report['site']['name'])}</title>
<style>
  @page {{ size: A4; margin: 16mm; }}
  {REPORT_BRAND_CSS}
  .warn {{ background: #FFFBEB; border: 1px solid #FCD34D; padding: 8px 12px; border-radius: 4px; font-size: 11px; margin-bottom: 14px; }}
  .illustrative-banner {{ background: #FEF2F2; border: 2px solid #B91C1C; color: #7F1D1D; padding: 9px 14px; border-radius: 4px; font-size: 11.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.03em; margin-bottom: 12px; print-color-adjust: exact; -webkit-print-color-adjust: exact; }}
  .kpis {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin: 12px 0; }}
  .kpi {{ border: 1px solid #CBD5E1; border-radius: 4px; padding: 8px 10px; background: #FFFFFF; }}
  .kpi small {{ display: block; color: #64748B; font-size: 9.5px; text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi strong {{ font-size: 14.5px; color: #0F172A; }}
  .badge {{ display: inline-block; padding: 2px 6px; border-radius: 3px; font-size: 9.5px; font-weight: 600; background: #E2E8F0; color: #0F172A; }}
  .sig {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 20px; border-top: 1.5px solid #0F172A; padding-top: 12px; }}
</style>
</head>
<body>
  {render_brand_header(
      title=report['report_title'],
      category="Technical Disclosure & Reserves",
      meta_pairs=[
          [
              ("Operation / Property", report['site']['name']),
              ("CRS", f"EPSG:{report['site']['crs_epsg'] or ''} ({report['site']['crs_name'] or ''})"),
          ],
          [
              ("Effective Date", cp['effective_date'] or 'Not Set'),
              ("Attributable Share", f"{cp['attribution_pct']:.1f}%"),
              ("Schedule Baseline", sch['version_name'] or 'N/A'),
          ],
          [
              ("Payload SHA-256", report['sha256_digest']),
              ("Status", report.get('readiness_status', 'INCOMPLETE_DRAFT')),
          ],
      ],
      doc_ref=f"DRAFT · {str(cp['effective_date'] or 'PENDING')}",
  )}

  <div class="illustrative-banner">{esc(banner)}</div>

  <div class="warn">
    <strong>DRAFT — NOT FOR STATUTORY USE:</strong> {esc(cp['consent_statement'])} Mineral Resources are reported inclusive of Mineral Reserves. Inferred Mineral Resources are strictly excluded from {esc(ore_lbl)} Reserve totals.
    {(' <br><strong>Missing Inputs:</strong> ' + esc('; '.join(report.get('missing_inputs', [])))) if report.get('missing_inputs') else ''}
  </div>

  <div class="kpis">
    <div class="kpi"><small>{'GTIS (Gross In-Situ)' if is_coal else 'Gross In-Situ'}</small><strong>{t['gtis_tonnes']/1e6:,.2f} Mt</strong></div>
    <div class="kpi"><small>{'MTIS (After Geo Loss)' if is_coal else 'Mineable (Net Geo)'}</small><strong>{t['mtis_tonnes']/1e6:,.2f} Mt</strong></div>
    <div class="kpi"><small>Candidate ROM (M+I)</small><strong>{t['total_rom_reserves_tonnes']/1e6:,.2f} Mt</strong></div>
    <div class="kpi"><small>Saleable Product</small><strong>{f"{t['saleable_product_tonnes']/1e6:,.2f} Mt" if t['saleable_product_tonnes'] is not None else 'Missing Yield'}</strong></div>
    <div class="kpi"><small>Strip Ratio / {esc(plant_lbl)} Yield</small><strong>{f"{t['overall_strip_ratio_bcm_t']:.2f}" if t['overall_strip_ratio_bcm_t'] is not None else 'N/A'} / {f"{t['chpp_yield_pct']:.1f}%" if t['chpp_yield_pct'] is not None else 'N/A'}</strong></div>
  </div>

  <h2>{sec1_heading}</h2>
  <table>
    <thead>
      <tr>
        <th>{esc(unit_lbl)}</th><th class="num">Thk (m)</th><th class="num">{'GTIS' if is_coal else 'In-Situ'}</th><th class="num">{'TTIS' if is_coal else 'Net Geo'}</th>
        <th class="num">Measured</th><th class="num">Indicated</th><th class="num">Inferred</th>
        <th class="num">Proved ROM</th><th class="num">Probable ROM</th><th class="num">Saleable</th>
        <th class="num">{col_g1}</th><th class="num">{col_g2}</th>
      </tr>
    </thead>
    <tbody>
      {seam_trs or f"<tr><td colspan='12'>No {esc(unit_pl.lower())} modeled yet. Run Stratigraphic Modeling to populate.</td></tr>"}
      <tr class="tot">
        <td>TOTAL / WEIGHTED AVG</td><td class="num">—</td>
        <td class="num">{t['gtis_tonnes']/1e6:.2f}</td><td class="num">{t['ttis_tonnes']/1e6:.2f}</td>
        <td class="num">{t['measured_tonnes']/1e6:.2f}</td><td class="num">{t['indicated_tonnes']/1e6:.2f}</td><td class="num">{t['inferred_tonnes']/1e6:.2f}</td>
        <td class="num">{t['proved_rom_tonnes']/1e6:.2f}</td><td class="num">{t['probable_rom_tonnes']/1e6:.2f}</td><td class="num">{f"{t['saleable_product_tonnes']/1e6:.2f}" if t['saleable_product_tonnes'] is not None else 'N/A'}</td>
        <td class="num">{t['weighted_rom_ash_pct']:.2f}</td><td class="num">{t['weighted_rom_cv_mj_kg']:.2f}</td>
      </tr>
    </tbody>
  </table>

  <h2>2. Modifying Factors, Drillhole QA/QC &amp; Operational Reconciliation</h2>
  <table>
    <tbody>
      <tr><th>Geological Loss Discount</th><td>{mod['geological_loss_pct']:.1f}% <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('geological_loss_pct', {}).get('source', prov.get('geological_loss_pct', 'default'))))}</span></td><th>Mining Loss (Roof + Floor)</th><td>{mod['roof_loss_m']:.2f}m <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('roof_loss_m', {}).get('source', prov.get('modifying_factors', 'default'))))}</span> + {mod['floor_loss_m']:.2f}m <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('floor_loss_m', {}).get('source', prov.get('modifying_factors', 'default'))))}</span></td></tr>
      <tr><th>Dilution (Roof + Floor)</th><td>{mod['roof_dilution_m']:.2f}m <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('roof_dilution_m', {}).get('source', prov.get('modifying_factors', 'default'))))}</span> + {mod['floor_dilution_m']:.2f}m <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('floor_dilution_m', {}).get('source', prov.get('modifying_factors', 'default'))))}</span> · Density {mod['dilution_density_t_m3']:.2f} t/m3 <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('dilution_density', {}).get('source', prov.get('modifying_factors', 'default'))))}</span> · {'Ash' if is_coal else 'Dilution Grade'} {mod.get('dilution_ash', 75.0):.1f}% <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('dilution_ash', {}).get('source', prov.get('modifying_factors', 'default'))))}</span></td><th>Effective {esc(plant_lbl)} Yield</th><td>{f"{mod['chpp_yield_pct']:.2f}%" if mod['chpp_yield_pct'] is not None else 'Not Available'} ({esc(str(mod['moisture_basis']))}) <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('chpp_yield_pct', {}).get('source', prov.get('chpp_yield_pct', 'not_assessed'))))}</span></td></tr>
      <tr><th>Densities ({esc(ore_lbl)} / Waste)</th><td>{esc(ore_lbl)} {mod['coal_density_t_m3']:.2f} t/m3 <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('coal_density', {}).get('source', prov.get('modifying_factors', 'default'))))}</span> · Waste {mod['waste_density_t_m3']:.2f} t/m3 <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('waste_density', {}).get('source', prov.get('modifying_factors', 'default'))))}</span></td><th>Cutoffs (Min Thk / BOW)</th><td>Min Thk {mod['min_mining_thickness_m']:.2f}m <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('min_mining_thickness_m', {}).get('source', prov.get('modifying_factors', 'default'))))}</span> · BOW {mod['bow_depth_m']:.2f}m <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('bow_depth_m', {}).get('source', prov.get('modifying_factors', 'default'))))}</span></td></tr>
      <tr><th>Classification Radii</th><td>Measured &le; {mod['measured_radius_m']:.0f}m <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('measured_radius_m', {}).get('source', prov.get('modifying_factors', 'default'))))}</span> · Indicated &le; {mod['indicated_radius_m']:.0f}m <span class="badge">{esc(str((report.get('modifying_factors_provenance') or {}).get('indicated_radius_m', {}).get('source', prov.get('modifying_factors', 'default'))))}</span></td><th>Drillhole QA/QC Population</th><td>{q['total_holes']} holes / {q['total_intervals']} intervals ({q['coal_intercepts']} {esc(ore_lbl.lower())})</td></tr>
      <tr><th>QA/QC Flagged Issues</th><td>Dups: {q['duplicate_collars']} · Overlaps: {q['interval_overlaps']} · Gaps: {q['interval_gaps']}</td><th>Reconciliation Factors</th><td>F1={rec.get('f1_model_to_mine') if rec.get('f1_model_to_mine') is not None else '—'} · F2={rec.get('f2_mine_to_plant') if rec.get('f2_mine_to_plant') is not None else '—'} · F3={rec.get('f3_model_to_plant') if rec.get('f3_model_to_plant') is not None else '—'} · Spatial {rec.get('spatial_compliance_pct') if rec.get('spatial_compliance_pct') is not None else '—'}%</td></tr>
    </tbody>
  </table>

  <div class="page-break"></div>
  <h2>3. JORC (2012) &amp; SAMREC (2016) Table 1 Compliance Matrix (Sections 1–4)</h2>
  {t1_blocks}

  <h2>4. Competent Person Sign-Off &amp; Consent</h2>
  <div class="sig">
    <div>
      <strong>Competent Person:</strong> {esc(str(cp['cp_name'] or 'NOT PROVIDED'))}<br>
      <strong>Qualifications:</strong> {esc(str(cp['cp_qualifications'] or 'NOT PROVIDED'))}<br>
      <strong>Registration:</strong> {esc(str(cp['cp_registration_body'] or 'NOT PROVIDED'))} #{esc(str(cp['cp_registration_number'] or 'NOT PROVIDED'))}
    </div>
    <div>
      <strong>Company / Mandate:</strong> {esc(str(cp['company_name'] or 'NOT PROVIDED'))}<br>
      <strong>Signature:</strong> ___________________________<br>
      <strong>Date:</strong> {esc(str(cp['effective_date'] or 'NOT PROVIDED'))}
    </div>
  </div>
  {render_brand_footer(f"Audit Digest {report['sha256_digest'][:16]}")}
</body>
</html>"""
