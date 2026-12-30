import React, { useEffect, useState } from 'react';
import {
  ArrowRight,
  Calculator,
  Compass,
  Download,
  Eye,
  Flame,
  Layers,
  Mountain,
  Pickaxe,
  Scissors,
} from 'lucide-react';
import {
  cadStringAPI,
  geologyStudioAPI,
  pitDesignAPI,
  surfaceAPI,
} from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { useAsyncContextGuard, isAbortError } from '../../../hooks/useAsyncContextGuard';

const SUB_TABS = [
  { id: 'pit-opt', label: 'Pit Optimizer (RF)' },
  { id: 'pit', label: 'Pit & Slope Domains' },
  { id: 'pushbacks', label: 'Pushback Phases' },
  { id: 'mining-model', label: 'Geo → Mining Model' },
  { id: 'blast', label: 'Drill & Blast' },
  { id: 'cutfill', label: 'Dump & Cut/Fill' },
];

const DEFAULT_SLOPE_SECTORS = [
  { label: 'North Highwall (315–45°)', azimuth_start_deg: 315, azimuth_end_deg: 45, batter_angle_deg: 68, berm_width_m: 8 },
  { label: 'East Endwall (45–135°)', azimuth_start_deg: 45, azimuth_end_deg: 135, batter_angle_deg: 62, berm_width_m: 9 },
  { label: 'South Lowwall (135–225°)', azimuth_start_deg: 135, azimuth_end_deg: 225, batter_angle_deg: 55, berm_width_m: 10 },
  { label: 'West Endwall (225–315°)', azimuth_start_deg: 225, azimuth_end_deg: 315, batter_angle_deg: 65, berm_width_m: 8 },
];

export default function MineDesignPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);
  const sceneRevision = useWorkspaceStore((s) => s.sceneRevision);
  const setActiveMode = useWorkspaceStore((s) => s.setActiveMode);
  const draftStringPoints = useWorkspaceStore((s) => s.draftStringPoints);
  const activeSubTabIntent = useWorkspaceStore((s) => s.activeSubTabIntent);
  const setBlastPreviewHoles = useWorkspaceStore((s) => s.setBlastPreviewHoles);
  const setSurfaceHidden = useWorkspaceStore((s) => s.setSurfaceHidden);

  const [subTab, setSubTab] = useState('pit');
  const [useSlopeDomains, setUseSlopeDomains] = useState(false);
  const [slopeSectors, setSlopeSectors] = useState(DEFAULT_SLOPE_SECTORS);

  // Pushback Phases state
  const [numPhases, setNumPhases] = useState(3);
  const [starterScalePct, setStarterScalePct] = useState(45);
  const [phasePrefix, setPhasePrefix] = useState('Phase');
  const [pushbackRes, setPushbackRes] = useState(null);

  // Drill & Blast state + Kuz-Ram / Timing
  const [blastBenchH, setBlastBenchH] = useState(12);
  const [blastBurden, setBlastBurden] = useState(4.5);
  const [blastSpacing, setBlastSpacing] = useState(5.5);
  const [blastType, setBlastType] = useState('staggered');
  const [blastAz, setBlastAz] = useState(0);
  const [blastDiam, setBlastDiam] = useState(165);
  const [blastSubdrill, setBlastSubdrill] = useState(1.0);
  const [blastStemming, setBlastStemming] = useState(3.5);
  const [rockFactorA, setRockFactorA] = useState(8.0);
  const [explosiveRws, setExplosiveRws] = useState(100);
  const [tieInPattern, setTieInPattern] = useState('v_cut');
  const [rowDelayMs, setRowDelayMs] = useState(42);
  const [holeDelayMs, setHoleDelayMs] = useState(17);
  const [monitorDistM, setMonitorDistM] = useState(300);
  const [blastRes, setBlastRes] = useState(null);

  // Ultimate Pit Optimizer (Max-Flow/Min-Cut Nested Revenue Factors)
  const [optPrice, setOptPrice] = useState(84);
  const [optWasteCost, setOptWasteCost] = useState(3.75);
  const [optCoalCost, setOptCoalCost] = useState(4.8);
  const [optYield, setOptYield] = useState(86.5);
  const [optSlopeDeg, setOptSlopeDeg] = useState(45);
  const [optDiscount, setOptDiscount] = useState(10);
  const [optRes, setOptRes] = useState(null);
  const [selectedRf, setSelectedRf] = useState(1.0);

  useEffect(() => {
    if (activeSubTabIntent?.mode === 'design' && activeSubTabIntent?.subTab) {
      setSubTab(activeSubTabIntent.subTab);
    }
  }, [activeSubTabIntent]);
  const [cadStrings, setCadStrings] = useState([]);
  const [surfaces, setSurfaces] = useState([]);
  const [seams, setSeams] = useState([]);
  const [selectedStringId, setSelectedStringId] = useState('');
  const [topoSurfaceId, setTopoSurfaceId] = useState('');
  const [busy, setBusy] = useState(false);

  // Pit & Haul Ramp parameters
  const [direction, setDirection] = useState('down');
  const [numBenches, setNumBenches] = useState(5);
  const [benchHeight, setBenchHeight] = useState(15);
  const [batterAngle, setBatterAngle] = useState(65);
  const [bermWidth, setBermWidth] = useState(8);
  const [rampWidth, setRampWidth] = useState(28);
  const [rampGrad, setRampGrad] = useState(10);
  const [rampClockwise, setRampClockwise] = useState(true);
  const [clipToTopo, setClipToTopo] = useState(true);
  const [pitPrefix, setPitPrefix] = useState('DeckerMain');
  const [pitResult, setPitResult] = useState(null);

  // Geo -> Mining Model parameters
  const [azimuthDeg, setAzimuthDeg] = useState(0);
  const [stripWidth, setStripWidth] = useState(400);
  const [blockLength, setBlockLength] = useState(500);
  const [mmBenchH, setMmBenchH] = useState(25);
  const [minCoalThk, setMinCoalThk] = useState(0.8);
  const [roofLoss, setRoofLoss] = useState(0.05);
  const [floorLoss, setFloorLoss] = useState(0.05);
  const [roofDil, setRoofDil] = useState(0.05);
  const [floorDil, setFloorDil] = useState(0.05);
  const [replaceExisting, setReplaceExisting] = useState(true);
  const [autoPrec, setAutoPrec] = useState(true);
  const [mmResult, setMmResult] = useState(null);

  // Cut/Fill & Dump parameters
  const [baseSurfId, setBaseSurfId] = useState('');
  const [designSurfId, setDesignSurfId] = useState('');
  const [cutFillGrid, setCutFillGrid] = useState(60);
  const [cutFillResult, setCutFillResult] = useState(null);
  const [dumpLifts, setDumpLifts] = useState(3);
  const [dumpLiftH, setDumpLiftH] = useState(15);
  const [dumpBatter, setDumpBatter] = useState(37);
  const [dumpSwell, setDumpSwell] = useState(1.25);
  const [dumpResult, setDumpResult] = useState(null);
  const guard = useAsyncContextGuard(currentSiteId || '');

  useEffect(() => {
    setBusy(false);
  }, [currentSiteId]);

  const loadDesignAssets = () => {
    if (!currentSiteId) return;
    const token = guard.begin('loadDesignAssets');
    Promise.allSettled([
      cadStringAPI?.listBySite ? cadStringAPI.listBySite(currentSiteId) : Promise.resolve([]),
      surfaceAPI?.listBySite ? surfaceAPI.listBySite(currentSiteId) : Promise.resolve([]),
      geologyStudioAPI?.listSeams ? geologyStudioAPI.listSeams(currentSiteId) : Promise.resolve([]),
    ]).then(([strRes, surfRes, seamRes]) => {
      if (!guard.isCurrent(token)) return;
      const sList = strRes.status === 'fulfilled' && Array.isArray(strRes.value) ? strRes.value : [];
      const closedPolys = sList.filter((s) => (s.vertices || s.vertex_data || []).length >= 3);
      setCadStrings(closedPolys);
      if (closedPolys.length > 0) {
        setSelectedStringId((prev) =>
          closedPolys.some((s) => s.string_id === prev) ? prev : closedPolys[0].string_id
        );
      }

      const surfs = surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : [];
      setSurfaces(surfs);
      const topo =
        surfs.find((s) => s.surface_type === 'terrain' && s.source_type !== 'pit_carved') ||
        surfs.find((s) => s.surface_type === 'terrain');
      const pit = surfs.find((s) => s.surface_type === 'pit_design') || surfs[1];
      if (topo) {
        setTopoSurfaceId((prev) => prev || topo.surface_id);
        setBaseSurfId((prev) => prev || topo.surface_id);
      }
      if (pit) {
        setDesignSurfId((prev) => prev || pit.surface_id);
      }

      const smList = seamRes.status === 'fulfilled' && Array.isArray(seamRes.value) ? seamRes.value : [];
      setSeams(smList);
    });
  };

  useEffect(() => {
    loadDesignAssets();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentSiteId, sceneRevision]);

  const getActivePolygon = () => {
    if (draftStringPoints && draftStringPoints.length >= 3) {
      return draftStringPoints;
    }
    const found = cadStrings.find((s) => s.string_id === selectedStringId);
    return found?.vertices || found?.vertex_data || null;
  };

  const handleProjectPit = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed CAD pit string or draw a polygon in 3D first', 'warning');
      return;
    }
    const token = guard.begin('projectPit');
    setBusy(true);
    try {
      const res = await pitDesignAPI.projectPit({
        site_id: currentSiteId,
        base_vertices: verts,
        direction,
        num_benches: Number(numBenches),
        bench_height_m: Number(benchHeight),
        batter_angle_deg: Number(batterAngle),
        berm_width_m: Number(bermWidth),
        ramp_width_m: Number(rampWidth),
        ramp_gradient_pct: Number(rampGrad),
        ramp_clockwise: rampClockwise,
        clip_to_surface_id: clipToTopo && topoSurfaceId ? topoSurfaceId : null,
        carve_into_surface_id: clipToTopo && topoSurfaceId ? topoSurfaceId : null,
        name_prefix: pitPrefix || 'Pit',
        ...(useSlopeDomains ? { slope_domains: slopeSectors } : {}),
      });
      if (!guard.isCurrent(token)) return;
      setPitResult(res);
      setDesignSurfId(res.surface_id);
      if (res?.carved_surface_id && topoSurfaceId) {
        setSurfaceHidden?.(topoSurfaceId, true);
        setSurfaceHidden?.(res.carved_surface_id, false);
      }
      loadDesignAssets();
      bumpSceneRevision();
      showToast(
        `Projected ${res.benches_projected}-bench pit shell (${res.overall_slope_angle_deg}° OSA, ${Math.round(res.excavation_volume_bcm).toLocaleString()} BCM)`,
        'success'
      );
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Pit shell projection failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleGenerateMiningModel = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed pit boundary polygon first', 'warning');
      return;
    }
    const token = guard.begin('generateMiningModel');
    setBusy(true);
    try {
      const res = await pitDesignAPI.generateMiningModel({
        site_id: currentSiteId,
        boundary_vertices: verts,
        azimuth_deg: Number(azimuthDeg),
        strip_width_m: Number(stripWidth),
        block_length_m: Number(blockLength),
        top_surface_id: topoSurfaceId || null,
        bench_height_m: Number(mmBenchH),
        min_coal_thickness_m: Number(minCoalThk),
        roof_loss_m: Number(roofLoss),
        floor_loss_m: Number(floorLoss),
        roof_dilution_m: Number(roofDil),
        floor_dilution_m: Number(floorDil),
        replace_existing: replaceExisting,
        auto_precedence: autoPrec,
      });
      if (!guard.isCurrent(token)) return;
      setMmResult(res);
      bumpSceneRevision();
      showToast(
        `Generated ${res.blocks_created} mining blocks (${res.coal_blocks} coal · SR ${res.avg_strip_ratio} BCM/t)`,
        'success'
      );
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Mining model generation failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleComputeCutFill = async () => {
    if (!currentSiteId || !baseSurfId || !designSurfId) {
      showToast('Select both Base (Topography) and Design (Pit/Dump) surfaces', 'warning');
      return;
    }
    const token = guard.begin('cutFill');
    setBusy(true);
    try {
      const verts = getActivePolygon();
      const res = await pitDesignAPI.cutFillVolume({
        site_id: currentSiteId,
        base_surface_id: baseSurfId,
        design_surface_id: designSurfId,
        boundary_vertices: verts,
        grid_spacing_m: Number(cutFillGrid),
      });
      if (!guard.isCurrent(token)) return;
      setCutFillResult(res);
      showToast(
        `Cut: ${Math.round(res.cut_volume_bcm).toLocaleString()} BCM · Fill: ${Math.round(res.fill_volume_bcm).toLocaleString()} BCM`,
        'success'
      );
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Cut/fill calculation failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleDesignDump = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed dump footprint string first', 'warning');
      return;
    }
    const token = guard.begin('designDump');
    setBusy(true);
    try {
      const res = await pitDesignAPI.designDump({
        site_id: currentSiteId,
        toe_vertices: verts,
        num_lifts: Number(dumpLifts),
        lift_height_m: Number(dumpLiftH),
        batter_angle_deg: Number(dumpBatter),
        berm_width_m: 12,
        swell_factor: Number(dumpSwell),
        name_prefix: 'NorthSpoil',
      });
      if (!guard.isCurrent(token)) return;
      setDumpResult(res);
      loadDesignAssets();
      bumpSceneRevision();
      showToast(
        `Projected ${res.lifts?.length || dumpLifts}-lift dump (${Math.round(res.total_loose_m3).toLocaleString()} LCM)`,
        'success'
      );
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Dump design failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleGeneratePushbacks = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed ultimate pit boundary polygon first', 'warning');
      return;
    }
    const token = guard.begin('generatePushbacks');
    setBusy(true);
    try {
      const res = await pitDesignAPI.generatePushbacks({
        site_id: currentSiteId,
        ultimate_vertices: verts,
        num_phases: Number(numPhases),
        starter_scale_pct: Number(starterScalePct),
        bench_height_m: Number(benchHeight),
        batter_angle_deg: Number(batterAngle),
        berm_width_m: Number(bermWidth),
        top_surface_id: topoSurfaceId || null,
        name_prefix: phasePrefix || 'Phase',
      });
      if (!guard.isCurrent(token)) return;
      setPushbackRes(res);
      loadDesignAssets();
      bumpSceneRevision();
      showToast(`Generated ${res.phases_created} pushback shells (Ult SR ${res.ultimate_strip_ratio} BCM/t)`, 'success');
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Pushback generation failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleDesignBlast = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed blast block polygon first', 'warning');
      return;
    }
    const token = guard.begin('designBlast');
    setBusy(true);
    try {
      const res = await pitDesignAPI.designBlastPattern({
        site_id: currentSiteId,
        boundary_vertices: verts,
        bench_height_m: Number(blastBenchH),
        burden_m: Number(blastBurden),
        spacing_m: Number(blastSpacing),
        pattern_type: blastType,
        azimuth_deg: Number(blastAz),
        hole_diameter_mm: Number(blastDiam),
        subdrill_m: Number(blastSubdrill),
        stemming_m: Number(blastStemming),
        rock_factor_a: Number(rockFactorA),
        explosive_rws: Number(explosiveRws),
        tie_in_pattern: tieInPattern,
        row_delay_ms: Number(rowDelayMs),
        hole_delay_ms: Number(holeDelayMs),
        monitor_distance_m: Number(monitorDistM),
      });
      if (!guard.isCurrent(token)) return;
      setBlastRes(res);
      setBlastPreviewHoles?.(res.holes || []);
      const x80 = res.kuz_ram?.x80_mm ? ` · X80 ${res.kuz_ram.x80_mm}mm` : '';
      showToast(`Designed ${res.total_holes} blast holes (${res.powder_factor_kg_bcm} kg/BCM${x80})`, 'success');
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Blast pattern calculation failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleRunPitOptimizer = async () => {
    if (!currentSiteId || !pitDesignAPI?.runPitOptimizer) return;
    const token = guard.begin('runPitOptimizer');
    setBusy(true);
    try {
      const res = await pitDesignAPI.runPitOptimizer({
        site_id: currentSiteId,
        coal_price_per_t: Number(optPrice),
        waste_mining_cost_per_bcm: Number(optWasteCost),
        coal_mining_cost_per_t: Number(optCoalCost),
        chpp_yield_pct: Number(optYield),
        overall_slope_angle_deg: Number(optSlopeDeg),
        bench_height_m: Number(benchHeight),
        discount_rate_pct: Number(optDiscount),
      });
      if (!guard.isCurrent(token)) return;
      setOptRes(res);
      setSelectedRf(res.optimal_rf || 1.0);
      showToast(`Solved 9 nested RF shells (Optimal ${res.optimal_shell_id})`, 'success');
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Pit optimization failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleMaterializeOptShell = async (threePhase = false) => {
    const sh = optRes?.shells?.find((s) => s.rf === selectedRf);
    if (!currentSiteId || !sh?.crest_vertices?.length) {
      showToast('Select a solved shell with valid crest boundary first', 'warning');
      return;
    }
    const token = guard.begin('materializeOptShell');
    setBusy(true);
    try {
      const solvedBenchHeight = Number(sh.bench_height_m ?? optRes?.parameters?.bench_height_m ?? benchHeight);
      const solvedNumBenches = sh.num_benches != null ? Number(sh.num_benches) : undefined;
      const solvedBaseRl = sh.base_rl != null ? Number(sh.base_rl) : undefined;
      const res = await pitDesignAPI.materializePitShell({
        site_id: currentSiteId,
        crest_vertices: sh.crest_vertices,
        rf: sh.rf,
        bench_height_m: solvedBenchHeight,
        num_benches: solvedNumBenches,
        base_rl: solvedBaseRl,
        batter_angle_deg: Number(batterAngle),
        berm_width_m: Number(bermWidth),
        ramp_width_m: Number(rampWidth),
        top_surface_id: topoSurfaceId || undefined,
        three_phase_pushbacks: threePhase,
      });
      if (!guard.isCurrent(token)) return;
      const carvedId = res?.carved_surface_id || res?.pit_shell?.carved_surface_id;
      const sourceTopoId = res?.carved_from_surface_id || topoSurfaceId;
      if (carvedId && sourceTopoId) {
        setSurfaceHidden?.(sourceTopoId, true);
        setSurfaceHidden?.(carvedId, false);
      }
      loadDesignAssets();
      bumpSceneRevision();
      showToast(`Materialized ${sh.shell_id} into 3D Model Space${threePhase ? ' + 3 Pushbacks' : ''}`, 'success');
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Shell materialization failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleExportBlastCsv = () => {
    if (!blastRes?.holes?.length) return;
    const hdr = 'Hole_ID,Row,Col,Easting,Northing,Collar_Z,Toe_Z,Depth_m,Charge_kg\n';
    const body = blastRes.holes
      .map((h) => `${h.hole_id},${h.row},${h.col},${h.x},${h.y},${h.collar_z},${h.toe_z},${h.depth_m},${h.charge_kg}`)
      .join('\n');
    const blob = new Blob([hdr + body], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `blast_pattern_${currentSiteId?.slice(0, 8) || 'block'}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <Pickaxe className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-semibold">3D Mine Design &amp; Mining Model Studio</span>
          <div className="ml-1 flex items-center gap-0.5 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-0)] p-0.5">
            {SUB_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setSubTab(t.id)}
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                  subTab === t.id
                    ? 'bg-[var(--accent-primary)] text-white'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-2 text-[11px]">
          <span className="text-[var(--text-muted)]">Active Boundary:</span>
          <select
            aria-label="Design boundary polygon"
            value={selectedStringId}
            onChange={(e) => setSelectedStringId(e.target.value)}
            className="h-6 max-w-[200px] rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5"
          >
            {draftStringPoints?.length >= 3 ? (
              <option value="__draft__">Active 3D Sketch ({draftStringPoints.length} pts)</option>
            ) : cadStrings.length === 0 ? (
              <option value="">No closed strings drawn yet</option>
            ) : (
              cadStrings.map((s) => (
                <option key={s.string_id} value={s.string_id}>
                  {s.name} ({(s.vertices || s.vertex_data || []).length} pts)
                </option>
              ))
            )}
          </select>
        </div>
      </div>

      {/* Sub-Tab: Ultimate Pit Optimizer (Max-Flow/Min-Cut Nested Shells) */}
      {subTab === 'pit-opt' && (
        <div className="flex-1 overflow-auto p-3 space-y-2.5 tabular-nums">
          <div className="flex flex-wrap items-end gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2 text-[11px]">
            <label className="space-y-0.5"><span className="block text-[10px] text-[var(--text-secondary)]">Coal Price ($/t)</span><input type="number" value={optPrice} onChange={(e) => setOptPrice(e.target.value)} className="h-6 w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
            <label className="space-y-0.5"><span className="block text-[10px] text-[var(--text-secondary)]">Waste ($/BCM)</span><input type="number" step="0.1" value={optWasteCost} onChange={(e) => setOptWasteCost(e.target.value)} className="h-6 w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
            <label className="space-y-0.5"><span className="block text-[10px] text-[var(--text-secondary)]">Coal Mine ($/t)</span><input type="number" step="0.1" value={optCoalCost} onChange={(e) => setOptCoalCost(e.target.value)} className="h-6 w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
            <label className="space-y-0.5"><span className="block text-[10px] text-[var(--text-secondary)]">CHPP Yield (%)</span><input type="number" step="0.5" value={optYield} onChange={(e) => setOptYield(e.target.value)} className="h-6 w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
            <label className="space-y-0.5"><span className="block text-[10px] text-[var(--text-secondary)]">Slope Angle (°)</span><input type="number" value={optSlopeDeg} onChange={(e) => setOptSlopeDeg(e.target.value)} className="h-6 w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
            <label className="space-y-0.5"><span className="block text-[10px] text-[var(--text-secondary)]">Discount (%)</span><input type="number" step="0.5" value={optDiscount} onChange={(e) => setOptDiscount(e.target.value)} className="h-6 w-14 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
            <button type="button" onClick={handleRunPitOptimizer} disabled={busy} className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-3 font-medium text-white disabled:opacity-40">
              <Mountain className="h-3 w-3" /> Run Max-Flow Pit Optimizer
            </button>
            {optRes && (
              <>
                <button type="button" onClick={() => handleMaterializeOptShell(false)} disabled={busy} className="inline-flex h-6 items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-2.5 text-emerald-300 font-medium">
                  Materialize {`RF ${Math.round(selectedRf * 100)}`} in 3D
                </button>
                <button type="button" onClick={() => handleMaterializeOptShell(true)} disabled={busy} className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2">
                  + 3-Phase Pushbacks
                </button>
              </>
            )}
          </div>

          {optRes?.shells?.length > 0 ? (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-2.5">
              {/* Pit-by-Pit Nested RF Graph */}
              <div className="lg:col-span-6 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2.5">
                <div className="flex items-center justify-between mb-1">
                  <span className="font-semibold text-[11px]">Pit-by-Pit Nested Revenue Factors (Optimal: {optRes.optimal_shell_id})</span>
                  <span className="text-[10px] text-[var(--text-muted)]">{optRes.grid_dimensions?.total_blocks?.toLocaleString()} blocks solved</span>
                </div>
                <svg viewBox="0 0 540 165" className="w-full h-40" role="img" aria-label="Pit-by-Pit Revenue Factor Optimization Chart">
                  {(() => {
                    const shs = optRes.shells;
                    const maxTon = Math.max(1, ...shs.map((s) => (s.coal_tonnes + s.waste_bcm * 2.3) / 1e6));
                    const maxNpv = Math.max(1, ...shs.map((s) => Math.max(s.best_case_npv, s.specified_case_npv, s.worst_case_npv)));
                    const slotW = 470 / shs.length;
                    const ptBest = shs.map((s, i) => `${40 + i * slotW + slotW * 0.45},${132 - Math.max(0, s.best_case_npv / maxNpv) * 105}`).join(' ');
                    const ptSpec = shs.map((s, i) => `${40 + i * slotW + slotW * 0.45},${132 - Math.max(0, s.specified_case_npv / maxNpv) * 105}`).join(' ');
                    const ptWorst = shs.map((s, i) => `${40 + i * slotW + slotW * 0.45},${132 - Math.max(0, s.worst_case_npv / maxNpv) * 105}`).join(' ');
                    return (
                      <g>
                        <line x1="36" y1="132" x2="516" y2="132" stroke="currentColor" strokeOpacity="0.2" />
                        {shs.map((s, i) => {
                          const x0 = 40 + i * slotW;
                          const bw = Math.max(12, slotW * 0.62);
                          const cH = ((s.coal_tonnes / 1e6) / maxTon) * 100;
                          const wH = (((s.waste_bcm * 2.3) / 1e6) / maxTon) * 100;
                          const isSel = s.rf === selectedRf;
                          return (
                            <g key={s.shell_id} onClick={() => setSelectedRf(s.rf)} className="cursor-pointer">
                              <rect x={x0} y={132 - cH} width={bw} height={cH} fill="#10b981" fillOpacity={isSel ? 0.95 : 0.65} />
                              <rect x={x0} y={132 - cH - wH} width={bw} height={wH} fill="#64748b" fillOpacity={isSel ? 0.8 : 0.45} />
                              <text x={x0 + bw / 2} y="145" fontSize="8" textAnchor="middle" fill="currentColor" fontWeight={isSel ? '700' : '400'}>
                                {s.rf.toFixed(2)}
                              </text>
                            </g>
                          );
                        })}
                        <polyline fill="none" stroke="#38bdf8" strokeWidth="2" points={ptBest} />
                        <polyline fill="none" stroke="#f59e0b" strokeWidth="2" points={ptSpec} />
                        <polyline fill="none" stroke="#f43f5e" strokeWidth="1.5" strokeDasharray="3 2" points={ptWorst} />
                        <rect x="42" y="6" width="8" height="6" fill="#10b981" /><text x="53" y="12" fontSize="8" fill="currentColor">Coal Mt</text>
                        <rect x="98" y="6" width="8" height="6" fill="#64748b" /><text x="109" y="12" fontSize="8" fill="currentColor">Waste Mt</text>
                        <line x1="162" y1="9" x2="176" y2="9" stroke="#38bdf8" strokeWidth="2" /><text x="180" y="12" fontSize="8" fill="currentColor">Best NPV</text>
                        <line x1="232" y1="9" x2="246" y2="9" stroke="#f59e0b" strokeWidth="2" /><text x="250" y="12" fontSize="8" fill="currentColor">Spec NPV</text>
                        <line x1="304" y1="9" x2="318" y2="9" stroke="#f43f5e" strokeWidth="1.5" strokeDasharray="3 2" /><text x="322" y="12" fontSize="8" fill="currentColor">Worst NPV</text>
                      </g>
                    );
                  })()}
                </svg>
              </div>

              {/* Shell Matrix Table */}
              <div className="lg:col-span-6 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 overflow-auto max-h-48">
                <table className="w-full text-left text-[10px]">
                  <thead className="border-b border-[var(--border-hairline)] text-[var(--text-muted)] bg-[var(--surface-0)]">
                    <tr>
                      <th className="py-1 px-1.5">Shell</th>
                      <th className="py-1 px-1.5 text-right">Area (ha)</th>
                      <th className="py-1 px-1.5 text-right">Coal (Mt)</th>
                      <th className="py-1 px-1.5 text-right">Waste (Mbcm)</th>
                      <th className="py-1 px-1.5 text-right">SR</th>
                      <th className="py-1 px-1.5 text-right">Best NPV</th>
                      <th className="py-1 px-1.5 text-right">Spec NPV</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-hairline)]/40">
                    {optRes.shells.map((sh) => (
                      <tr
                        key={sh.shell_id}
                        onClick={() => setSelectedRf(sh.rf)}
                        className={`cursor-pointer ${sh.rf === selectedRf ? 'bg-[var(--accent-primary)]/15 font-semibold' : 'hover:bg-[var(--surface-2)]'}`}
                      >
                        <td className="py-1 px-1.5">{sh.shell_id}{sh.rf === optRes.optimal_rf ? ' ★' : ''}</td>
                        <td className="py-1 px-1.5 text-right">{sh.footprint_ha}</td>
                        <td className="py-1 px-1.5 text-right text-emerald-400">{(sh.coal_tonnes / 1e6).toFixed(1)}</td>
                        <td className="py-1 px-1.5 text-right">{(sh.waste_bcm / 1e6).toFixed(1)}</td>
                        <td className="py-1 px-1.5 text-right text-amber-400">{sh.strip_ratio}</td>
                        <td className="py-1 px-1.5 text-right text-sky-400">
                          {Math.abs(sh.best_case_npv) >= 1e9 ? `$${(sh.best_case_npv / 1e9).toFixed(2)}B` : `$${(sh.best_case_npv / 1e6).toFixed(0)}M`}
                        </td>
                        <td className="py-1 px-1.5 text-right">
                          {Math.abs(sh.specified_case_npv) >= 1e9 ? `$${(sh.specified_case_npv / 1e9).toFixed(2)}B` : `$${(sh.specified_case_npv / 1e6).toFixed(0)}M`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <div className="rounded-lg border border-dashed border-[var(--border-hairline)] p-5 text-center text-[var(--text-muted)]">
              Run <strong>Max-Flow Pit Optimizer</strong> to solve exact 3D Ultimate Pit limits across Revenue Factors 0.40–1.20 with Best-Case / Worst-Case / Specified-Case NPV curves and 1-click 3D shell materialization.
            </div>
          )}
        </div>
      )}

      {/* Sub-Tab: Pit & Slope Domains Designer */}
      {subTab === 'pit' && (
        <div className="flex-1 overflow-auto p-3 grid grid-cols-1 lg:grid-cols-3 gap-3">
          <div className="lg:col-span-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-3 space-y-2.5">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
              Multi-Bench Slope Geometry &amp; Spiral Haul Ramp
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Projection Dir</span>
                <select value={direction} onChange={(e) => setDirection(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                  <option value="down">Down from Crest (Excavation)</option>
                  <option value="up">Up from Toe (Pushback / Fill)</option>
                </select>
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Benches</span>
                <input type="number" min={1} max={30} value={numBenches} onChange={(e) => setNumBenches(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Bench H (m)</span>
                <input type="number" step="0.5" value={benchHeight} onChange={(e) => setBenchHeight(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Batter (°)</span>
                <input type="number" step="1" value={batterAngle} onChange={(e) => setBatterAngle(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Catch Berm (m)</span>
                <input type="number" step="0.5" value={bermWidth} onChange={(e) => setBermWidth(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 items-end">
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Ramp Width (m)</span>
                <input type="number" value={rampWidth} onChange={(e) => setRampWidth(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Ramp Grade (%)</span>
                <input type="number" step="0.5" value={rampGrad} onChange={(e) => setRampGrad(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Pit Name</span>
                <input type="text" value={pitPrefix} onChange={(e) => setPitPrefix(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" />
              </label>
              <label className="flex items-center gap-1.5 h-6 text-[11px]">
                <input type="checkbox" checked={rampClockwise} onChange={(e) => setRampClockwise(e.target.checked)} className="accent-[var(--accent-primary)]" />
                Clockwise Ramp
              </label>
              <label className="flex items-center gap-1.5 h-6 text-[11px]">
                <input type="checkbox" checked={clipToTopo} onChange={(e) => setClipToTopo(e.target.checked)} className="accent-[var(--accent-primary)]" />
                Clip to Topo
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="button"
                onClick={handleProjectPit}
                disabled={busy}
                className="inline-flex h-7 items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
              >
                <Layers className="h-3.5 w-3.5" /> Project 3D Pit Shell &amp; Ramp
              </button>
              <label className="inline-flex items-center gap-1.5 text-[11px] cursor-pointer ml-1">
                <input type="checkbox" checked={useSlopeDomains} onChange={(e) => setUseSlopeDomains(e.target.checked)} className="accent-[var(--accent-primary)]" />
                Multi-Sector Slope Domains
              </label>
              <span className="text-[10px] text-[var(--text-muted)]">
                Generates crest/toe CAD strings, helical haul ramp string, and PIT_DESIGN TIN surface.
              </span>
            </div>

            {useSlopeDomains && (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 pt-1 border-t border-[var(--border-hairline)]/60 text-[10px] tabular-nums">
                {slopeSectors.map((sec, idx) => (
                  <div key={sec.label} className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5 space-y-1">
                    <div className="font-medium truncate">{sec.label}</div>
                    <div className="flex gap-1">
                      <input
                        type="number"
                        value={sec.batter_angle_deg}
                        onChange={(e) => {
                          const next = [...slopeSectors];
                          next[idx] = { ...next[idx], batter_angle_deg: Number(e.target.value) };
                          setSlopeSectors(next);
                        }}
                        title="Sector Batter deg"
                        className="h-5 w-1/2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1"
                      />
                      <input
                        type="number"
                        value={sec.berm_width_m}
                        onChange={(e) => {
                          const next = [...slopeSectors];
                          next[idx] = { ...next[idx], berm_width_m: Number(e.target.value) };
                          setSlopeSectors(next);
                        }}
                        title="Sector Berm m"
                        className="h-5 w-1/2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1"
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-3 space-y-1.5 tabular-nums">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
              Pit Shell Geotechnical Report
            </div>
            {pitResult ? (
              <div className="space-y-1 text-[11px]">
                <div className="flex justify-between"><span>Overall Slope Angle:</span><strong>{pitResult.overall_slope_angle_deg}°</strong></div>
                <div className="flex justify-between"><span>Total Pit Depth:</span><strong>{pitResult.pit_depth_m} m</strong></div>
                <div className="flex justify-between"><span>Crest Footprint:</span><strong>{pitResult.top_area_ha} ha</strong></div>
                <div className="flex justify-between"><span>Pit Base Area:</span><strong>{pitResult.base_area_ha} ha</strong></div>
                <div className="flex justify-between"><span>Shell Volume:</span><strong className="text-[var(--accent-primary)]">{pitResult.excavation_volume_bcm?.toLocaleString()} BCM</strong></div>
                <div className="flex justify-between"><span>Benches Projected:</span><strong>{pitResult.benches_projected} / {pitResult.requested_benches ?? pitResult.benches_projected}{pitResult.pinched_out ? ' (pinched)' : ''}</strong></div>
                <div className="flex justify-between"><span>Haul Ramp Length:</span><strong>{pitResult.ramp_length_m?.toLocaleString()} m @ {pitResult.ramp_gradient_pct}%</strong></div>
                {pitResult.ramp_audit && !pitResult.ramp_audit.emitted && (
                  <div className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[10px] text-amber-300">
                    Ramp suppressed: {pitResult.ramp_audit.rejection_reason}
                  </div>
                )}
                {pitResult.geometry_audit && (
                  <div className="flex justify-between text-[var(--text-muted)]">
                    <span>Terrain Audit:</span>
                    <span>
                      {pitResult.geometry_audit.vertices_above_terrain === 0 ? 'Bounded' : `${pitResult.geometry_audit.vertices_above_terrain} above`}
                      {pitResult.geometry_audit.triangles_dropped_outside_terrain > 0 ? ` · ${pitResult.geometry_audit.triangles_dropped_outside_terrain} clipped` : ''}
                    </span>
                  </div>
                )}
                <div className="flex justify-between text-[var(--text-muted)]"><span>Mesh / Strings:</span><span>{pitResult.triangle_count} tris · {pitResult.strings_created} strings</span></div>
              </div>
            ) : (
              <div className="text-[11px] text-[var(--text-muted)] leading-relaxed">
                Click <strong>Project 3D Pit Shell &amp; Ramp</strong> to generate bench strings, triangulate the pit wireframe, and inspect OSA &amp; BCM volume.
              </div>
            )}
          </div>
        </div>
      )}

      {/* Sub-Tab 2: Geo-Model -> Mining Model */}
      {subTab === 'mining-model' && (
        <div className="flex-1 overflow-auto p-3 grid grid-cols-1 lg:grid-cols-3 gap-3">
          <div className="lg:col-span-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                Geo-Model → Mining Model Slicer ({seams.length} geological seams detected)
              </span>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Topography TIN</span>
                <select value={topoSurfaceId} onChange={(e) => setTopoSurfaceId(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                  <option value="">Auto-detect Topo</option>
                  {surfaces.map((s) => (
                    <option key={s.surface_id} value={s.surface_id}>{s.name}</option>
                  ))}
                </select>
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Strip Azimuth (°)</span>
                <input type="number" value={azimuthDeg} onChange={(e) => setAzimuthDeg(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Strip Width (m)</span>
                <input type="number" value={stripWidth} onChange={(e) => setStripWidth(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Block Length (m)</span>
                <input type="number" value={blockLength} onChange={(e) => setBlockLength(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">OB Bench H (m)</span>
                <input type="number" value={mmBenchH} onChange={(e) => setMmBenchH(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Min Seam Thk (m)</span>
                <input type="number" step="0.1" value={minCoalThk} onChange={(e) => setMinCoalThk(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Roof Loss (m)</span>
                <input type="number" step="0.01" value={roofLoss} onChange={(e) => setRoofLoss(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Floor Loss (m)</span>
                <input type="number" step="0.01" value={floorLoss} onChange={(e) => setFloorLoss(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Roof Dilution (m)</span>
                <input type="number" step="0.01" value={roofDil} onChange={(e) => setRoofDil(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Floor Dilution (m)</span>
                <input type="number" step="0.01" value={floorDil} onChange={(e) => setFloorDil(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <label className="flex items-center gap-1.5 text-[11px]">
                <input type="checkbox" checked={replaceExisting} onChange={(e) => setReplaceExisting(e.target.checked)} className="accent-[var(--accent-primary)]" />
                Replace existing blocks
              </label>
              <label className="flex items-center gap-1.5 text-[11px]">
                <input type="checkbox" checked={autoPrec} onChange={(e) => setAutoPrec(e.target.checked)} className="accent-[var(--accent-primary)]" />
                Auto-generate precedence DAG
              </label>
              <button
                type="button"
                onClick={handleGenerateMiningModel}
                disabled={busy}
                className="ml-auto inline-flex h-7 items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
              >
                <Scissors className="h-3.5 w-3.5" /> Generate Mining Model Blocks
              </button>
            </div>
          </div>

          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-3 flex flex-col justify-between tabular-nums">
            {mmResult ? (
              <div className="space-y-1 text-[11px]">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  Mining Model Reserve Output
                </div>
                <div className="flex justify-between"><span>Blocks Created:</span><strong>{mmResult.blocks_created} ({mmResult.coal_blocks} coal · {mmResult.waste_blocks} waste)</strong></div>
                <div className="flex justify-between"><span>Waste Volume:</span><strong>{mmResult.total_waste_bcm?.toLocaleString()} BCM</strong></div>
                <div className="flex justify-between"><span>Diluted Coal ROM:</span><strong className="text-[var(--status-ok-text)]">{mmResult.total_coal_tonnes?.toLocaleString()} t</strong></div>
                <div className="flex justify-between"><span>Avg Strip Ratio:</span><strong>{mmResult.avg_strip_ratio} BCM/t</strong></div>
                <div className="flex justify-between"><span>Diluted Quality:</span><strong>{mmResult.avg_ash_pct}% Ash · {mmResult.avg_cv_mj_kg} MJ/kg</strong></div>
                <div className="flex justify-between text-[var(--text-muted)]"><span>Precedence Links:</span><span>{mmResult.precedence_rules_created} rules</span></div>
              </div>
            ) : (
              <div className="text-[11px] text-[var(--text-muted)] leading-relaxed">
                Clips the selected pit polygon against your modeled stratigraphic seam grids &amp; DTM topography to build real multi-bench Waste + Coal solids ready for OR-Tools scheduling.
              </div>
            )}
            <button
              type="button"
              onClick={() => setActiveMode('schedule')}
              className="mt-2 inline-flex h-6 items-center justify-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]"
            >
              Open in Production Schedule <ArrowRight className="h-3 w-3" />
            </button>
          </div>
        </div>
      )}

      {/* Sub-Tab 3: Waste Dump & Cut/Fill Volume */}
      {subTab === 'cutfill' && (
        <div className="flex-1 overflow-auto p-3 grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-3 space-y-2">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
              <Calculator className="h-3.5 w-3.5" /> Surface-to-Surface Cut &amp; Fill Volume
            </div>
            <div className="grid grid-cols-3 gap-2">
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Base Surface</span>
                <select value={baseSurfId} onChange={(e) => setBaseSurfId(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                  <option value="">Select…</option>
                  {surfaces.map((s) => (
                    <option key={s.surface_id} value={s.surface_id}>{s.name}</option>
                  ))}
                </select>
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Design Surface</span>
                <select value={designSurfId} onChange={(e) => setDesignSurfId(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                  <option value="">Select…</option>
                  {surfaces.map((s) => (
                    <option key={s.surface_id} value={s.surface_id}>{s.name}</option>
                  ))}
                </select>
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Grid (m)</span>
                <input type="number" value={cutFillGrid} onChange={(e) => setCutFillGrid(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
            </div>
            <button type="button" onClick={handleComputeCutFill} disabled={busy} className="inline-flex h-7 items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 font-medium text-white disabled:opacity-40">
              <Compass className="h-3.5 w-3.5" /> Compute Cut / Fill Volume
            </button>
            {cutFillResult && (
              <div className="grid grid-cols-2 gap-x-4 gap-y-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-2 text-[11px] tabular-nums">
                <div>Cut: <strong>{cutFillResult.cut_volume_bcm?.toLocaleString()} BCM</strong></div>
                <div>Fill: <strong>{cutFillResult.fill_volume_bcm?.toLocaleString()} BCM</strong></div>
                <div>Net: <strong>{cutFillResult.net_volume_bcm?.toLocaleString()} BCM</strong></div>
                <div>Max Cut Depth: <strong>{cutFillResult.max_cut_depth_m} m</strong></div>
              </div>
            )}
          </div>

          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-3 space-y-2">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
              <Mountain className="h-3.5 w-3.5" /> Waste Dump Lift Projection
            </div>
            <div className="grid grid-cols-4 gap-2">
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Lifts</span>
                <input type="number" value={dumpLifts} onChange={(e) => setDumpLifts(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Lift H (m)</span>
                <input type="number" value={dumpLiftH} onChange={(e) => setDumpLiftH(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Batter°</span>
                <input type="number" value={dumpBatter} onChange={(e) => setDumpBatter(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
              <label className="space-y-0.5">
                <span className="text-[10px] text-[var(--text-secondary)]">Swell</span>
                <input type="number" step="0.05" value={dumpSwell} onChange={(e) => setDumpSwell(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
              </label>
            </div>
            <button type="button" onClick={handleDesignDump} disabled={busy} className="inline-flex h-7 items-center gap-1.5 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-3 font-medium hover:bg-[var(--surface-3)] disabled:opacity-40">
              <Layers className="h-3.5 w-3.5" /> Project Dump Shell
            </button>
            {dumpResult && (
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-2 text-[11px] tabular-nums">
                Loose Cap: <strong>{dumpResult.total_loose_m3?.toLocaleString()} m³</strong> · Bank Eq:{' '}
                <strong>{dumpResult.total_bank_m3?.toLocaleString()} BCM</strong>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Sub-Tab: Pushback Phases Designer */}
      {subTab === 'pushbacks' && (
        <div className="flex-1 overflow-auto p-3 space-y-2.5 tabular-nums">
          <div className="flex flex-wrap items-end gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 text-[11px]">
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Pushback Phases</span>
              <input type="number" min={2} max={8} value={numPhases} onChange={(e) => setNumPhases(e.target.value)} className="h-6 w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Starter Box-Cut %</span>
              <input type="number" min={20} max={85} value={starterScalePct} onChange={(e) => setStarterScalePct(e.target.value)} className="h-6 w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Prefix</span>
              <input value={phasePrefix} onChange={(e) => setPhasePrefix(e.target.value)} className="h-6 w-24 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" />
            </label>
            <button type="button" onClick={handleGeneratePushbacks} disabled={busy} className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-3 font-medium text-white disabled:opacity-40">
              <Layers className="h-3 w-3" /> Generate Nested Pushbacks
            </button>
          </div>

          {pushbackRes?.phases?.length > 0 ? (
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/45 overflow-auto">
              <table className="w-full text-left text-[11px]">
                <thead className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                  <tr>
                    <th className="py-1 px-2">Phase</th>
                    <th className="py-1 px-2 text-right">Area (ha)</th>
                    <th className="py-1 px-2 text-right">Incr. Coal (Mt)</th>
                    <th className="py-1 px-2 text-right">Incr. Waste (Mbcm)</th>
                    <th className="py-1 px-2 text-right">Incr. SR</th>
                    <th className="py-1 px-2 text-right">Cum. Coal (Mt)</th>
                    <th className="py-1 px-2 text-right">Cum. SR</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]/50">
                  {pushbackRes.phases.map((ph) => (
                    <tr key={ph.phase_index}>
                      <td className="py-1 px-2 font-semibold inline-flex items-center gap-1.5">
                        <span className="h-2 w-2 rounded-full" style={{ background: ph.color }} />
                        {ph.name}
                      </td>
                      <td className="py-1 px-2 text-right">{ph.area_ha}</td>
                      <td className="py-1 px-2 text-right text-emerald-400">{(ph.incremental_coal_tonnes / 1e6).toFixed(2)}</td>
                      <td className="py-1 px-2 text-right">{(ph.incremental_waste_bcm / 1e6).toFixed(2)}</td>
                      <td className="py-1 px-2 text-right text-amber-400">{ph.incremental_sr_bcm_t}</td>
                      <td className="py-1 px-2 text-right">{(ph.cumulative_coal_tonnes / 1e6).toFixed(2)}</td>
                      <td className="py-1 px-2 text-right font-semibold">{ph.cumulative_sr_bcm_t}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="rounded-lg border border-dashed border-[var(--border-hairline)] p-5 text-center text-[var(--text-muted)]">
              Click <strong>Generate Nested Pushbacks</strong> to slice the ultimate pit into starter-to-final shells with incremental strip ratios.
            </div>
          )}
        </div>
      )}

      {/* Sub-Tab: Drill & Blast + Kuz-Ram Fragmentation Studio */}
      {subTab === 'blast' && (
        <div className="flex-1 overflow-auto p-3 grid grid-cols-1 lg:grid-cols-12 gap-2.5 tabular-nums">
          <div className="lg:col-span-5 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 space-y-2">
            <div className="font-semibold text-[11px] text-[var(--text-muted)] uppercase flex items-center gap-1.5">
              <Flame className="h-3.5 w-3.5 text-amber-400" /> Bench Pattern, Tie-In Timing &amp; Rock Mass
            </div>
            <div className="grid grid-cols-3 sm:grid-cols-4 gap-1.5 text-[10px]">
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Bench H (m)</span><input type="number" value={blastBenchH} onChange={(e) => setBlastBenchH(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Burden B (m)</span><input type="number" step="0.2" value={blastBurden} onChange={(e) => setBlastBurden(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Spacing S (m)</span><input type="number" step="0.2" value={blastSpacing} onChange={(e) => setBlastSpacing(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Pattern</span>
                <select aria-label="Blast pattern geometry" value={blastType} onChange={(e) => setBlastType(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1">
                  <option value="staggered">Staggered</option>
                  <option value="rectangular">Rectangular</option>
                </select>
              </label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Hole Ø (mm)</span><input type="number" value={blastDiam} onChange={(e) => setBlastDiam(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Subdrill (m)</span><input type="number" step="0.2" value={blastSubdrill} onChange={(e) => setBlastSubdrill(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Stemming (m)</span><input type="number" step="0.2" value={blastStemming} onChange={(e) => setBlastStemming(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Rock Factor A</span>
                <select aria-label="Rock mass factor" value={rockFactorA} onChange={(e) => setRockFactorA(Number(e.target.value))} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1">
                  <option value={6}>6 (Soft/Fractured)</option>
                  <option value={8}>8 (Sedimentary)</option>
                  <option value={11}>11 (Hard/Jointed)</option>
                  <option value={14}>14 (Massive Hard)</option>
                </select>
              </label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Tie-In Timing</span>
                <select aria-label="Detonation tie-in" value={tieInPattern} onChange={(e) => setTieInPattern(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1">
                  <option value="v_cut">V-Cut</option>
                  <option value="echelon">Echelon</option>
                  <option value="row_by_row">Row-by-Row</option>
                </select>
              </label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Row/Hole ms</span>
                <div className="flex gap-0.5">
                  <input type="number" value={rowDelayMs} onChange={(e) => setRowDelayMs(e.target.value)} className="h-6 w-1/2 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1" />
                  <input type="number" value={holeDelayMs} onChange={(e) => setHoleDelayMs(e.target.value)} className="h-6 w-1/2 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1" />
                </div>
              </label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">RWS / Dist m</span>
                <div className="flex gap-0.5">
                  <input type="number" value={explosiveRws} onChange={(e) => setExplosiveRws(e.target.value)} className="h-6 w-1/2 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1" />
                  <input type="number" value={monitorDistM} onChange={(e) => setMonitorDistM(e.target.value)} className="h-6 w-1/2 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1" />
                </div>
              </label>
              <label className="space-y-0.5"><span className="text-[var(--text-muted)] block">Azimuth (°)</span><input type="number" value={blastAz} onChange={(e) => setBlastAz(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <button type="button" onClick={handleDesignBlast} disabled={busy} className="inline-flex h-7 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white disabled:opacity-40">
                <Calculator className="h-3.5 w-3.5" /> Generate Blast Pattern
              </button>
              {blastRes && (
                <>
                  <button type="button" onClick={handleExportBlastCsv} className="inline-flex h-7 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[10px]">
                    <Download className="h-3 w-3" /> CSV
                  </button>
                  <button type="button" onClick={() => setBlastPreviewHoles?.(blastRes.holes || [])} className="inline-flex h-7 items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2 text-[10px] text-amber-300">
                    <Eye className="h-3 w-3" /> 3D Preview
                  </button>
                </>
              )}
            </div>
          </div>

          <div className="lg:col-span-7 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5">
            {blastRes ? (
              <div className="grid grid-cols-1 md:grid-cols-12 gap-2.5 items-center">
                <div className="md:col-span-4 space-y-1 text-[10px]">
                  <div className="flex justify-between"><span>Holes / Drill:</span><strong>{blastRes.total_holes.toLocaleString()} · {Math.round(blastRes.total_drill_metres).toLocaleString()}m</strong></div>
                  <div className="flex justify-between"><span>Powder Factor:</span><strong className="text-amber-400">{blastRes.powder_factor_kg_bcm} kg/BCM</strong></div>
                  <div className="flex justify-between"><span>Blast Cost:</span><strong className="text-emerald-400">${blastRes.unit_cost_per_bcm}/BCM</strong></div>
                  {blastRes.kuz_ram && (
                    <div className="pt-1 border-t border-[var(--border-hairline)] space-y-0.5">
                      <div className="flex justify-between"><span>Kuz-Ram X50 / X80:</span><strong className="text-sky-400">{blastRes.kuz_ram.x50_mm} / {blastRes.kuz_ram.x80_mm} mm</strong></div>
                      <div className="flex justify-between"><span>Uniformity n:</span><strong>{blastRes.kuz_ram.uniformity_index_n}</strong></div>
                      <div className="flex justify-between"><span>Oversize &gt;800mm:</span><strong className={blastRes.kuz_ram.pct_oversize_over_800mm > 12 ? 'text-rose-400' : 'text-emerald-400'}>{blastRes.kuz_ram.pct_oversize_over_800mm}%</strong></div>
                    </div>
                  )}
                  {blastRes.timing_and_vibration && (
                    <div className="pt-1 border-t border-[var(--border-hairline)] space-y-0.5">
                      <div className="flex justify-between"><span>MIC (8ms):</span><strong>{blastRes.timing_and_vibration.mic_kg_8ms} kg</strong></div>
                      <div className="flex justify-between">
                        <span>USBM PPV:</span>
                        <strong className={blastRes.timing_and_vibration.ppv_compliant ? 'text-emerald-400' : 'text-rose-400'}>
                          {blastRes.timing_and_vibration.ppv_mm_s} mm/s
                        </strong>
                      </div>
                    </div>
                  )}
                </div>

                {/* Aspect-Ratio-Preserved 2D Timing Hole Map */}
                <svg viewBox="0 0 220 140" className="md:col-span-4 w-full h-36 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)]" role="img" aria-label="Blast Hole Pattern Map">
                  {(() => {
                    const [bx0, by0, bx1, by1] = blastRes.bounds || [0, 0, 100, 100];
                    const w = Math.max(1, bx1 - bx0);
                    const h = Math.max(1, by1 - by0);
                    const scale = Math.min(190 / w, 112 / h);
                    const ox = (220 - w * scale) / 2;
                    const oy = (140 + h * scale) / 2;
                    const maxT = Math.max(1, blastRes.timing_and_vibration?.max_fire_time_ms || 100);
                    const bPts = (blastRes.boundary_vertices || []).map((v) => `${(ox + (v[0] - bx0) * scale).toFixed(1)},${(oy - (v[1] - by0) * scale).toFixed(1)}`).join(' ');
                    return (
                      <g>
                        {bPts && <polygon points={bPts} fill="#38bdf8" fillOpacity="0.08" stroke="#38bdf8" strokeWidth="1" />}
                        {(() => {
                          const allH = blastRes.holes || [];
                          const step = Math.max(1, Math.ceil(allH.length / 450));
                          return allH.filter((_, idx) => idx % step === 0).map((pt) => {
                            const cx = ox + (pt.x - bx0) * scale;
                            const cy = oy - (pt.y - by0) * scale;
                            const frac = Math.min(1, Math.max(0, (pt.fire_time_ms || 0) / maxT));
                            const col = frac < 0.35 ? '#38bdf8' : frac < 0.7 ? '#f59e0b' : '#ef4444';
                            return <circle key={pt.hole_id} cx={cx} cy={cy} r="2.2" fill={col} />;
                          });
                        })()}
                        <text x="8" y="12" fontSize="8" fill="currentColor" opacity="0.75">0ms Cyan → {Math.round(maxT)}ms Red</text>
                      </g>
                    );
                  })()}
                </svg>

                {/* Rosin-Rammler Fragmentation PSD Curve */}
                <svg viewBox="0 0 220 140" className="md:col-span-4 w-full h-36 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)]" role="img" aria-label="Kuz-Ram Fragmentation PSD Curve">
                  {(() => {
                    const curve = blastRes.kuz_ram?.psd_curve || [];
                    if (!curve.length) return null;
                    const maxMm = 1250;
                    const pts = curve.map((c) => `${(24 + (c.size_mm / maxMm) * 184).toFixed(1)},${(118 - (c.pct_passing / 100) * 96).toFixed(1)}`).join(' ');
                    const x80 = 24 + (Math.min(maxMm, blastRes.kuz_ram?.x80_mm || 400) / maxMm) * 184;
                    return (
                      <g>
                        <line x1="24" y1="118" x2="210" y2="118" stroke="currentColor" strokeOpacity="0.25" />
                        <line x1="24" y1="22" x2="24" y2="118" stroke="currentColor" strokeOpacity="0.25" />
                        <line x1="24" y1="41.2" x2="210" y2="41.2" stroke="#10b981" strokeDasharray="3 2" strokeOpacity="0.5" />
                        <line x1={x80} y1="22" x2={x80} y2="118" stroke="#f59e0b" strokeDasharray="3 2" strokeOpacity="0.7" />
                        <polyline fill="none" stroke="#38bdf8" strokeWidth="2" points={pts} />
                        <text x="26" y="13" fontSize="8" fill="currentColor">Kuz-Ram PSD (% Passing)</text>
                        <text x="155" y="131" fontSize="8" fill="currentColor" opacity="0.7">1250 mm</text>
                        <text x={Math.min(165, x80 + 3)} y="34" fontSize="8" fill="#f59e0b">X80 {blastRes.kuz_ram?.x80_mm}</text>
                      </g>
                    );
                  })()}
                </svg>
              </div>
            ) : (
              <div className="text-[11px] text-[var(--text-muted)] text-center p-5">
                Configure pattern, Rock Factor A &amp; Tie-In timing, then click <strong>Generate Blast Pattern</strong> for Cunningham Kuz-Ram PSD, 2D detonation timing map &amp; USBM vibration compliance.
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
