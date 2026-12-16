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

const SUB_TABS = [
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
  const setActiveMode = useWorkspaceStore((s) => s.setActiveMode);
  const draftStringPoints = useWorkspaceStore((s) => s.draftStringPoints);
  const activeSubTabIntent = useWorkspaceStore((s) => s.activeSubTabIntent);
  const setBlastPreviewHoles = useWorkspaceStore((s) => s.setBlastPreviewHoles);

  const [subTab, setSubTab] = useState('pit');
  const [useSlopeDomains, setUseSlopeDomains] = useState(false);
  const [slopeSectors, setSlopeSectors] = useState(DEFAULT_SLOPE_SECTORS);

  // Pushback Phases state
  const [numPhases, setNumPhases] = useState(3);
  const [starterScalePct, setStarterScalePct] = useState(45);
  const [phasePrefix, setPhasePrefix] = useState('Phase');
  const [pushbackRes, setPushbackRes] = useState(null);

  // Drill & Blast state
  const [blastBenchH, setBlastBenchH] = useState(12);
  const [blastBurden, setBlastBurden] = useState(4.5);
  const [blastSpacing, setBlastSpacing] = useState(5.5);
  const [blastType, setBlastType] = useState('staggered');
  const [blastAz, setBlastAz] = useState(0);
  const [blastDiam, setBlastDiam] = useState(165);
  const [blastSubdrill, setBlastSubdrill] = useState(1.0);
  const [blastStemming, setBlastStemming] = useState(3.5);
  const [blastRes, setBlastRes] = useState(null);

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
  const [direction, setDirection] = useState('up');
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

  const loadDesignAssets = () => {
    if (!currentSiteId) return;
    Promise.allSettled([
      cadStringAPI?.listBySite ? cadStringAPI.listBySite(currentSiteId) : Promise.resolve([]),
      surfaceAPI?.listBySite ? surfaceAPI.listBySite(currentSiteId) : Promise.resolve([]),
      geologyStudioAPI?.listSeams ? geologyStudioAPI.listSeams(currentSiteId) : Promise.resolve([]),
    ]).then(([strRes, surfRes, seamRes]) => {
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
      const topo = surfs.find((s) => s.surface_type === 'terrain');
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
  }, [currentSiteId]);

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
        name_prefix: pitPrefix || 'Pit',
        ...(useSlopeDomains ? { slope_domains: slopeSectors } : {}),
      });
      setPitResult(res);
      setDesignSurfId(res.surface_id);
      loadDesignAssets();
      bumpSceneRevision();
      showToast(
        `Projected ${res.benches_projected}-bench pit shell (${res.overall_slope_angle_deg}° OSA, ${Math.round(res.excavation_volume_bcm).toLocaleString()} BCM)`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Pit shell projection failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateMiningModel = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed pit boundary polygon first', 'warning');
      return;
    }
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
      setMmResult(res);
      bumpSceneRevision();
      showToast(
        `Generated ${res.blocks_created} mining blocks (${res.coal_blocks} coal · SR ${res.avg_strip_ratio} BCM/t)`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Mining model generation failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleComputeCutFill = async () => {
    if (!currentSiteId || !baseSurfId || !designSurfId) {
      showToast('Select both Base (Topography) and Design (Pit/Dump) surfaces', 'warning');
      return;
    }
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
      setCutFillResult(res);
      showToast(
        `Cut: ${Math.round(res.cut_volume_bcm).toLocaleString()} BCM · Fill: ${Math.round(res.fill_volume_bcm).toLocaleString()} BCM`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Cut/fill calculation failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleDesignDump = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed dump footprint string first', 'warning');
      return;
    }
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
      setDumpResult(res);
      loadDesignAssets();
      bumpSceneRevision();
      showToast(
        `Projected ${res.lifts?.length || dumpLifts}-lift dump (${Math.round(res.total_loose_m3).toLocaleString()} LCM)`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Dump design failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleGeneratePushbacks = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed ultimate pit boundary polygon first', 'warning');
      return;
    }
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
      setPushbackRes(res);
      loadDesignAssets();
      bumpSceneRevision();
      showToast(`Generated ${res.phases_created} pushback shells (Ult SR ${res.ultimate_strip_ratio} BCM/t)`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Pushback generation failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleDesignBlast = async () => {
    const verts = getActivePolygon();
    if (!currentSiteId || !verts || verts.length < 3) {
      showToast('Select a closed blast block polygon first', 'warning');
      return;
    }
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
      });
      setBlastRes(res);
      setBlastPreviewHoles?.(res.holes || []);
      showToast(`Designed ${res.total_holes} blast holes (${res.powder_factor_kg_bcm} kg/BCM)`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Blast pattern calculation failed', 'error');
    } finally {
      setBusy(false);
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

      {/* Sub-Tab 1: Pit & Haul Ramp Designer */}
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
                  <option value="up">Up from Toe</option>
                  <option value="down">Down from Crest</option>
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
                <div className="flex justify-between"><span>Haul Ramp Length:</span><strong>{pitResult.ramp_length_m?.toLocaleString()} m @ {pitResult.ramp_gradient_pct}%</strong></div>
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

      {/* Sub-Tab: Drill & Blast Pattern Designer */}
      {subTab === 'blast' && (
        <div className="flex-1 overflow-auto p-3 grid grid-cols-1 lg:grid-cols-12 gap-3 tabular-nums">
          <div className="lg:col-span-6 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 space-y-2">
            <div className="font-semibold text-[11px] text-[var(--text-muted)] uppercase flex items-center gap-1.5">
              <Flame className="h-3.5 w-3.5 text-amber-400" /> Bench Drill &amp; Blast Layout Parameters
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
              <label className="space-y-0.5"><span className="text-[10px] text-[var(--text-muted)] block">Bench H (m)</span><input type="number" value={blastBenchH} onChange={(e) => setBlastBenchH(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[10px] text-[var(--text-muted)] block">Burden B (m)</span><input type="number" step="0.2" value={blastBurden} onChange={(e) => setBlastBurden(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[10px] text-[var(--text-muted)] block">Spacing S (m)</span><input type="number" step="0.2" value={blastSpacing} onChange={(e) => setBlastSpacing(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[10px] text-[var(--text-muted)] block">Pattern</span>
                <select aria-label="Blast pattern geometry" value={blastType} onChange={(e) => setBlastType(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1">
                  <option value="staggered">Staggered</option>
                  <option value="rectangular">Rectangular</option>
                </select>
              </label>
              <label className="space-y-0.5"><span className="text-[10px] text-[var(--text-muted)] block">Hole Ø (mm)</span><input type="number" value={blastDiam} onChange={(e) => setBlastDiam(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[10px] text-[var(--text-muted)] block">Subdrill (m)</span><input type="number" step="0.2" value={blastSubdrill} onChange={(e) => setBlastSubdrill(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[10px] text-[var(--text-muted)] block">Stemming (m)</span><input type="number" step="0.2" value={blastStemming} onChange={(e) => setBlastStemming(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
              <label className="space-y-0.5"><span className="text-[10px] text-[var(--text-muted)] block">Azimuth (°)</span><input type="number" value={blastAz} onChange={(e) => setBlastAz(e.target.value)} className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" /></label>
            </div>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button type="button" onClick={handleDesignBlast} disabled={busy} className="inline-flex h-7 items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 font-medium text-white disabled:opacity-40">
                <Calculator className="h-3.5 w-3.5" /> Generate Blast Pattern
              </button>
              {blastRes && (
                <>
                  <button type="button" onClick={handleExportBlastCsv} className="inline-flex h-7 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px]">
                    <Download className="h-3 w-3" /> Collar CSV
                  </button>
                  <button type="button" onClick={() => setBlastPreviewHoles?.(blastRes.holes || [])} className="inline-flex h-7 items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2 text-[11px] text-amber-300">
                    <Eye className="h-3 w-3" /> Show in 3D
                  </button>
                </>
              )}
            </div>
          </div>

          <div className="lg:col-span-6 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 flex flex-col justify-between">
            {blastRes ? (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 items-center">
                <div className="space-y-1 text-[11px]">
                  <div className="flex justify-between"><span>Blast Holes:</span><strong>{blastRes.total_holes.toLocaleString()} holes</strong></div>
                  <div className="flex justify-between"><span>Total Drilling:</span><strong>{blastRes.total_drill_metres.toLocaleString()} m</strong></div>
                  <div className="flex justify-between"><span>Powder Factor:</span><strong className="text-amber-400">{blastRes.powder_factor_kg_bcm} kg/BCM</strong></div>
                  <div className="flex justify-between"><span>Explosive Mass:</span><strong>{blastRes.total_explosive_kg.toLocaleString()} kg</strong></div>
                  <div className="flex justify-between"><span>Blast Cost:</span><strong className="text-emerald-400">${blastRes.total_blast_cost.toLocaleString()} (${blastRes.unit_cost_per_bcm}/BCM)</strong></div>
                </div>
                <svg viewBox="0 0 220 130" className="w-full h-32 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)]" role="img" aria-label="Blast Hole Pattern Map">
                  {(() => {
                    const [bx0, by0, bx1, by1] = blastRes.bounds || [0, 0, 100, 100];
                    const w = Math.max(1, bx1 - bx0);
                    const h = Math.max(1, by1 - by0);
                    return (blastRes.holes || []).slice(0, 450).map((pt) => {
                      const cx = 14 + ((pt.x - bx0) / w) * 192;
                      const cy = 116 - ((pt.y - by0) / h) * 102;
                      return <circle key={pt.hole_id} cx={cx} cy={cy} r="2" fill="#f59e0b" />;
                    });
                  })()}
                </svg>
              </div>
            ) : (
              <div className="text-[11px] text-[var(--text-muted)] text-center p-5">
                Configure burden, spacing, and hole diameter, then click <strong>Generate Blast Pattern</strong> to compute powder factor &amp; 3D blast hole collars.
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
