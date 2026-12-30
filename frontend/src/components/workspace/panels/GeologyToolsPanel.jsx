import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Box,
  Compass,
  Database,
  Download,
  Eye,
  Grid,
  Layers,
  ListChecks,
  Play,
  Plus,
  Search,
  Upload,
} from 'lucide-react';
import {
  blockModelAPI,
  boreholeAPI,
  geologyStudioAPI,
  surfaceAPI,
} from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { useAsyncContextGuard, isAbortError } from '../../../hooks/useAsyncContextGuard';
import { useCommodityTerminology } from '../../../hooks/useCommodityTerminology';

const SUB_TABS = [
  { id: 'modeling', label: 'Block Model & Kriging' },
  { id: 'boreholes', label: 'Boreholes & Strip Log' },
  { id: 'seams', label: 'Stratigraphic Modeling' },
  { id: 'grid-math', label: 'Grid Math & Cut-Off' },
  { id: 'correlation', label: 'Seam Correlation' },
  { id: 'fence', label: 'Fence Correlation' },
  { id: 'variography', label: 'Variography & Reserves' },
  { id: 'quality-analytics', label: 'Quality Analytics' },
];

const SEAM_PALETTE = {
  ANDERSON: '#f59e0b',
  'DIETZ 2': '#fb923c',
  'DIETZ 3': '#ef4444',
  CANYON: '#ec4899',
  'LOWER CANYON': '#c084fc',
  SMITH: '#38bdf8',
  ROLAND: '#2dd4bf',
};

function lithFill(lith, seam) {
  if (seam) {
    return SEAM_PALETTE[String(seam).toUpperCase().trim()] || '#f59e0b';
  }
  const l = String(lith || '').toLowerCase();
  if (l.includes('coal')) return '#f59e0b';
  if (l.includes('sand')) return '#d4a373';
  if (l.includes('clink')) return '#dc2626';
  if (l.includes('clay')) return '#a78bfa';
  if (l.includes('silt')) return '#94a3b8';
  if (l.includes('soil')) return '#92400e';
  return '#64748b';
}

export default function GeologyToolsPanel() {
  const { currentSiteId } = useSite();
  const terminology = useCommodityTerminology();
  const { showToast } = useToast();
  const [qaXField, setQaXField] = useState('');
  const [qaYField, setQaYField] = useState('');
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);
  const sceneRevision = useWorkspaceStore((s) => s.sceneRevision);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const setActiveContours = useWorkspaceStore((s) => s.setActiveContours);
  const workflowStage = useWorkspaceStore((s) => s.workflowStage);
  const inspectedBoreholeId = useWorkspaceStore((s) => s.inspectedBoreholeId);
  const setInspectedBoreholeId = useWorkspaceStore((s) => s.setInspectedBoreholeId);
  const activeSubTabIntent = useWorkspaceStore((s) => s.activeSubTabIntent);
  const setCustomHeatmapData = useWorkspaceStore((s) => s.setCustomHeatmapData);
  const setViewMode = useWorkspaceStore((s) => s.setViewMode);

  const [subTab, setSubTab] = useState('modeling');
  const prevStageRef = useRef(workflowStage);

  useEffect(() => {
    if (activeSubTabIntent?.mode === 'geology' && activeSubTabIntent?.subTab) {
      setSubTab(activeSubTabIntent.subTab);
    }
  }, [activeSubTabIntent]);

  useEffect(() => {
    if (prevStageRef.current === workflowStage) return;
    prevStageRef.current = workflowStage;
    if (workflowStage === 'data') {
      setSubTab('boreholes');
    } else if (workflowStage === 'geomodel') {
      setSubTab('seams');
    }
  }, [workflowStage]);
  const [boreholes, setBoreholes] = useState([]);
  const [models, setModels] = useState([]);
  const [surfaces, setSurfaces] = useState([]);
  const [selectedModelId, setSelectedModelId] = useState('');
  const [qualityField, setQualityField] = useState('Ash_ADB');
  const [minCutoff, setMinCutoff] = useState(0);
  const [rotationDeg, setRotationDeg] = useState(0);
  const [busy, setBusy] = useState(false);

  // Paginated boreholes, QA/QC & Graphic Strip Log
  const [bhSearch, setBhSearch] = useState('');
  const [bhPage, setBhPage] = useState(0);
  const [bhPaged, setBhPaged] = useState({ total: 0, items: [] });
  const [qaqcData, setQaqcData] = useState(null);
  const [stripLogHole, setStripLogHole] = useState(null);

  // Stratigraphic Seam Modeling & Multi-Seam Reserve Engine
  const [seams, setSeams] = useState([]);
  const [selectedSeam, setSelectedSeam] = useState('');
  const [bowDepth, setBowDepth] = useState(4.0);
  const [gridSpacing, setGridSpacing] = useState(140);
  const [topSurfaceId, setTopSurfaceId] = useState('');
  const [seamBuildResult, setSeamBuildResult] = useState(null);
  const [stratSummary, setStratSummary] = useState(null);
  const [minMiningThk, setMinMiningThk] = useState(0.6);
  const [lossTotalM, setLossTotalM] = useState(0.1);
  const [dilTotalM, setDilTotalM] = useState(0.1);
  const [contourAttr, setContourAttr] = useState('elevation');
  const [contourInterval, setContourInterval] = useState(15);

  // Fence Correlation Diagram
  const [fenceData, setFenceData] = useState(null);
  const [fenceSwath, setFenceSwath] = useState(400);

  // Variography, Swath & Reserves
  const [variogram, setVariogram] = useState(null);
  const [swathData, setSwathData] = useState(null);
  const [reserves, setReserves] = useState(null);

  // Stratigraphic Grid Math & Seam Correlation Matrix
  const [gmOp, setGmOp] = useState('economic_sr_mask');
  const [gmSeamA, setGmSeamA] = useState('');
  const [gmSeamB, setGmSeamB] = useState('');
  const [gmMaxSr, setGmMaxSr] = useState(8.0);
  const [gmMinThk, setGmMinThk] = useState(0.6);
  const [gmResult, setGmResult] = useState(null);
  const [corrMatrix, setCorrMatrix] = useState(null);
  const [qaAnalytics, setQaAnalytics] = useState(null);
  const [qaSeamFilter, setQaSeamFilter] = useState('');
  const [qaSwathAxis, setQaSwathAxis] = useState('ew');
  const guard = useAsyncContextGuard(currentSiteId || '');

  useEffect(() => {
    setBusy(false);
  }, [currentSiteId]);

  const handleLoadQualityAnalytics = async (seam = qaSeamFilter, xOverride = qaXField, yOverride = qaYField) => {
    if (!currentSiteId || !geologyStudioAPI?.getQualityAnalytics) return;
    const token = guard.begin('qaAnalytics');
    setBusy(true);
    try {
      const opts = {};
      if (xOverride) opts.x_field = xOverride;
      if (yOverride) opts.y_field = yOverride;
      const res = await geologyStudioAPI.getQualityAnalytics(currentSiteId, seam || undefined, opts);
      if (guard.isCurrent(token)) {
        setQaAnalytics(res);
        if (!xOverride && res?.x_field) setQaXField(res.x_field);
        if (!yOverride && res?.y_field) setQaYField(res.y_field);
      }
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || `Failed to load ${terminology.ore_label.toLowerCase()} quality analytics`, 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleEvaluateGridMath = async () => {
    if (!currentSiteId || !geologyStudioAPI?.evaluateGridMath) return;
    const token = guard.begin('gridMath');
    setBusy(true);
    try {
      const res = await geologyStudioAPI.evaluateGridMath({
        site_id: currentSiteId,
        operation: gmOp,
        seam_a: gmSeamA || seams[0]?.seam_name || null,
        seam_b: gmSeamB || seams[1]?.seam_name || seams[0]?.seam_name || null,
        max_strip_ratio: Number(gmMaxSr) || 8.0,
        min_thickness_m: Number(gmMinThk) || 0.6,
      });
      if (!guard.isCurrent(token)) return;
      setGmResult(res);
      showToast(`${res.label}: Mean ${res.mean_val} ${res.unit} · Econ ${res.economic_pct}%`, 'success');
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Grid math evaluation failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  const handleLoadCorrelation = async () => {
    if (!currentSiteId || !geologyStudioAPI?.getSeamCorrelation) return;
    const token = guard.begin('correlation');
    setBusy(true);
    try {
      const res = await geologyStudioAPI.getSeamCorrelation(currentSiteId, 60);
      if (guard.isCurrent(token)) setCorrMatrix(res);
    } catch (err) {
      if (!isAbortError(err) && guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Failed to load seam correlation matrix', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setBusy(false);
    }
  };

  useEffect(() => {
    if (subTab === 'correlation' && currentSiteId && !corrMatrix) {
      handleLoadCorrelation();
    }
    if (subTab === 'quality-analytics' && currentSiteId && !qaAnalytics) {
      handleLoadQualityAnalytics(qaSeamFilter);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subTab, currentSiteId]);

  const refreshData = () => {
    if (!currentSiteId) return;
    const token = guard.begin('refreshData');
    Promise.allSettled([
      boreholeAPI.list(currentSiteId),
      blockModelAPI.listBySite(currentSiteId),
      surfaceAPI.listBySite(currentSiteId),
      geologyStudioAPI?.listSeams ? geologyStudioAPI.listSeams(currentSiteId) : Promise.resolve([]),
      geologyStudioAPI?.getStratigraphySummary
        ? geologyStudioAPI.getStratigraphySummary(currentSiteId)
        : Promise.resolve(null),
    ]).then(([bhRes, bmRes, surfRes, seamRes, stratRes]) => {
      if (!guard.isCurrent(token)) return;
      const bhList = bhRes.status === 'fulfilled' && Array.isArray(bhRes.value) ? bhRes.value : [];
      setBoreholes(bhList);
      if (bhList.length > 0 && !inspectedBoreholeId) {
        setInspectedBoreholeId(bhList[0].collar_id);
      }
      const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
      setModels(bmList);
      if (bmList.length > 0 && !bmList.some((m) => m.model_id === selectedModelId)) {
        setSelectedModelId(bmList[0].model_id);
      }
      const sList = surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : [];
      setSurfaces(sList);
      const topo = sList.find((s) => s.surface_type === 'terrain');
      if (topo && !topSurfaceId) setTopSurfaceId(topo.surface_id);
      const smList = seamRes.status === 'fulfilled' && Array.isArray(seamRes.value) ? seamRes.value : [];
      setSeams(smList);
      if (smList.length > 0 && !selectedSeam) {
        setSelectedSeam(smList[0].seam_name);
      }
      if (stratRes.status === 'fulfilled' && stratRes.value?.seams_modeled > 0) {
        setStratSummary(stratRes.value);
      }
    });
  };

  useEffect(() => {
    if (!currentSiteId) return undefined;
    let cancelled = false;
    Promise.allSettled([
      boreholeAPI.list(currentSiteId),
      blockModelAPI.listBySite(currentSiteId),
      surfaceAPI.listBySite(currentSiteId),
      geologyStudioAPI?.listSeams ? geologyStudioAPI.listSeams(currentSiteId) : Promise.resolve([]),
      geologyStudioAPI?.getStratigraphySummary
        ? geologyStudioAPI.getStratigraphySummary(currentSiteId)
        : Promise.resolve(null),
    ]).then(([bhRes, bmRes, surfRes, seamRes, stratRes]) => {
      if (cancelled) return;
      const bhList = bhRes.status === 'fulfilled' && Array.isArray(bhRes.value) ? bhRes.value : [];
      setBoreholes(bhList);
      if (bhList.length > 0 && !useWorkspaceStore.getState().inspectedBoreholeId) {
        setInspectedBoreholeId(bhList[0].collar_id);
      }
      const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
      setModels(bmList);
      if (bmList.length > 0) {
        setSelectedModelId((prev) =>
          bmList.some((m) => m.model_id === prev) ? prev : bmList[0].model_id
        );
      }
      const sList = surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : [];
      setSurfaces(sList);
      const topo = sList.find((s) => s.surface_type === 'terrain');
      if (topo) setTopSurfaceId((prev) => prev || topo.surface_id);
      const smList = seamRes.status === 'fulfilled' && Array.isArray(seamRes.value) ? seamRes.value : [];
      setSeams(smList);
      if (smList.length > 0) {
        setSelectedSeam((prev) => prev || smList[0].seam_name);
      }
      if (stratRes.status === 'fulfilled' && stratRes.value?.seams_modeled > 0) {
        setStratSummary(stratRes.value);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, sceneRevision, setInspectedBoreholeId]);

  // Fetch Graphic Strip Log details whenever inspectedBoreholeId changes
  useEffect(() => {
    if (!inspectedBoreholeId || !boreholeAPI?.getDetails) return undefined;
    let cancelled = false;
    boreholeAPI
      .getDetails(inspectedBoreholeId)
      .then((res) => {
        if (!cancelled && res) setStripLogHole(res);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [inspectedBoreholeId]);

  const handleLoadFence = async (orientation = 'ew') => {
    if (!currentSiteId || !boreholeAPI?.fenceCorrelation) return;
    setBusy(true);
    try {
      const bhs = activeBoreholes;
      let start = null;
      let end = null;
      if (bhs.length >= 2) {
        const minE = Math.min(...bhs.map((h) => h.easting));
        const maxE = Math.max(...bhs.map((h) => h.easting));
        const minN = Math.min(...bhs.map((h) => h.northing));
        const maxN = Math.max(...bhs.map((h) => h.northing));
        const midE = 0.5 * (minE + maxE);
        const midN = 0.5 * (minN + maxN);
        if (orientation === 'ns') {
          start = [midE, minN];
          end = [midE, maxN];
        } else {
          start = [minE, midN];
          end = [maxE, midN];
        }
      }
      const res = await boreholeAPI.fenceCorrelation({
        site_id: currentSiteId,
        start,
        end,
        swath_width_m: Number(fenceSwath) || 400,
        max_holes: 14,
      });
      setFenceData(res);
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Fence correlation failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (subTab === 'fence' && !fenceData && currentSiteId && boreholes.length >= 2) {
      handleLoadFence('ew');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subTab, currentSiteId, boreholes.length]);

  useEffect(() => {
    if (!currentSiteId || subTab !== 'boreholes' || !boreholeAPI?.listPaged) return;
    boreholeAPI
      .listPaged(currentSiteId, {
        search: bhSearch || undefined,
        limit: 50,
        offset: bhPage * 50,
      })
      .then((res) => setBhPaged(res || { total: 0, items: [] }))
      .catch(() => {});
  }, [currentSiteId, subTab, bhSearch, bhPage]);

  const activeBoreholes = currentSiteId ? boreholes : [];
  const activeModels = currentSiteId ? models : [];
  const activeSurfaces = currentSiteId ? surfaces : [];

  const handleCollarUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file || !currentSiteId) return;
    setBusy(true);
    try {
      const form = new FormData();
      form.append('site_id', currentSiteId);
      form.append('collar_file', file);
      const res = await boreholeAPI.importFiles(form);
      showToast(`Imported ${res.collars_imported || 0} borehole collars`, 'success');
      refreshData();
      bumpSceneRevision();
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Borehole import failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleCreateModel = async () => {
    if (!currentSiteId) return;
    setBusy(true);
    try {
      const res = await blockModelAPI.create({
        site_id: currentSiteId,
        name: `BM_${activeModels.length + 1}`,
        collar_ids: activeBoreholes.map((b) => b.collar_id),
        block_size_x: 20,
        block_size_y: 20,
        block_size_z: 5,
        rotation: Number(rotationDeg) || 0,
      });
      setSelectedModelId(res.model_id);
      showToast(`Created 3D block model (${res.blocks_created} blocks)`, 'success');
      refreshData();
      bumpSceneRevision();
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Block model creation failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleEstimate3D = async () => {
    if (!selectedModelId || activeBoreholes.length === 0) return;
    setBusy(true);
    try {
      const res = await blockModelAPI.estimate(selectedModelId, {
        collar_ids: activeBoreholes.map((b) => b.collar_id),
        quality_field: qualityField,
        method: 'kriging',
        variogram_model: 'spherical',
        auto_fit_variogram: true,
      });
      showToast(`Estimated ${res.blocks_estimated} blocks via 3D Kriging`, 'success');
      refreshData();
      bumpSceneRevision();
    } catch (err) {
      showToast(err?.response?.data?.detail || '3D Kriging failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleCreateAreas = async () => {
    if (!selectedModelId) return;
    setBusy(true);
    try {
      const res = await blockModelAPI.createActivityAreas(selectedModelId, {
        min_value: Number(minCutoff),
        activity_type: 'Coal Mining',
      });
      showToast(`Generated ${res.count || 0} mining areas from blocks`, 'success');
      bumpSceneRevision();
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to generate mining areas', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleRunQaqc = async () => {
    if (!currentSiteId || !boreholeAPI?.getQaqc) return;
    setBusy(true);
    try {
      const res = await boreholeAPI.getQaqc(currentSiteId, topSurfaceId || null);
      setQaqcData(res);
      showToast(`QA/QC scanned ${res.total_holes} holes (${res.issue_count} findings)`, 'info');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'QA/QC scan failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleBuildSeam = async () => {
    if (!currentSiteId || !selectedSeam || !geologyStudioAPI?.buildSeamSurfaces) return;
    setBusy(true);
    try {
      const res = await geologyStudioAPI.buildSeamSurfaces({
        site_id: currentSiteId,
        seam_name: selectedSeam,
        grid_spacing_m: Number(gridSpacing) || 25,
        top_surface_id: topSurfaceId || null,
        bow_depth_m: Number(bowDepth) || 0,
      });
      setSeamBuildResult(res);
      refreshData();
      bumpSceneRevision();
      showToast(
        `Built "${selectedSeam}" seam surfaces (${Math.round(res.in_situ_tonnes).toLocaleString()} t)`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Seam modeling failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleBuildMultiSeamStratigraphy = async () => {
    if (!currentSiteId || !geologyStudioAPI?.buildStratigraphy) return;
    setBusy(true);
    try {
      const halfLoss = (Number(lossTotalM) || 0) * 0.5;
      const halfDil = (Number(dilTotalM) || 0) * 0.5;
      const res = await geologyStudioAPI.buildStratigraphy({
        site_id: currentSiteId,
        grid_spacing_m: Number(gridSpacing) || 140,
        top_surface_id: topSurfaceId || null,
        bow_depth_m: Number(bowDepth) || 4.0,
        min_mining_thickness_m: Number(minMiningThk) || 0.6,
        roof_loss_m: halfLoss,
        floor_loss_m: halfLoss,
        roof_dilution_m: halfDil,
        floor_dilution_m: halfDil,
        save_surfaces: true,
      });
      setStratSummary(res);
      refreshData();
      bumpSceneRevision();
      showToast(
        `Built stratigraphic stack (${res.seams_modeled} seams · ${Math.round(res.totals?.rom_tonnes || 0).toLocaleString()} t ROM · SR ${res.totals?.overall_strip_ratio_bcm_t})`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Stratigraphic model build failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateContours = async () => {
    if (!currentSiteId || !geologyStudioAPI?.generateContours) return;
    setBusy(true);
    try {
      const res = await geologyStudioAPI.generateContours({
        site_id: currentSiteId,
        attribute: contourAttr,
        seam_name: selectedSeam || undefined,
        interval: Number(contourInterval) || 10,
      });
      setActiveContours(res);
      showToast(
        `Generated ${res.contour_count} ${res.attribute} contours (${res.min_val}–${res.max_val} ${res.unit}) on 3D Viewport`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Contour generation failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleRunVariographyAndReserves = async () => {
    if (!currentSiteId || !blockModelAPI?.computeVariogram) return;
    setBusy(true);
    try {
      const [varRes, swathRes, resvRes] = await Promise.allSettled([
        blockModelAPI.computeVariogram({
          site_id: currentSiteId,
          quality_field: qualityField,
          seam_name: selectedSeam || null,
          n_lags: 8,
        }),
        selectedModelId && blockModelAPI.getSwathValidation
          ? blockModelAPI.getSwathValidation(selectedModelId, qualityField, 'x', 8)
          : Promise.resolve(null),
        selectedModelId && blockModelAPI.interrogateReserves
          ? blockModelAPI.interrogateReserves(selectedModelId, { cutoff_field: qualityField })
          : Promise.resolve(null),
      ]);
      if (varRes.status === 'fulfilled') setVariogram(varRes.value);
      if (swathRes.status === 'fulfilled') setSwathData(swathRes.value);
      if (resvRes.status === 'fulfilled') setReserves(resvRes.value);
      showToast('Updated variogram, swath validation & reserve statement', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Geostatistics analysis failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleExportReservesCsv = () => {
    if (!reserves?.benches?.length) return;
    const header = 'Bench,RL_m,Blocks,Insitu_BCM,Insitu_Tonnes,Recoverable_Tonnes\n';
    const rows = reserves.benches
      .map(
        (b) =>
          `${b.bench_k},${b.elevation_rl},${b.block_count},${b.insitu_volume_bcm},${b.insitu_tonnes},${b.recoverable_tonnes}`
      )
      .join('\n');
    const blob = new Blob([header + rows], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${reserves.model_name || 'reserves'}_statement.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2 min-w-0">
          <Compass className="h-3.5 w-3.5 shrink-0 text-[var(--accent-primary)]" />
          <span className="font-medium shrink-0">Geology &amp; 3D Modeling</span>
          <div className="ml-1 flex items-center gap-0.5 overflow-x-auto rounded-md border border-[var(--border-hairline)] bg-[var(--surface-0)] p-0.5">
            {SUB_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setSubTab(t.id)}
                className={`rounded px-2 py-0.5 text-[11px] font-medium whitespace-nowrap transition-colors ${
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

        {(subTab === 'modeling' || subTab === 'boreholes') && (
          <div className="flex items-center gap-1.5">
            <label className="inline-flex h-6 cursor-pointer items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]">
              <Upload className="h-3 w-3" />
              <span>Import Collars</span>
              <input
                type="file"
                accept=".csv,.txt"
                onChange={handleCollarUpload}
                disabled={!currentSiteId || busy}
                className="hidden"
              />
            </label>
            {subTab === 'modeling' && (
              <>
                <input
                  type="number"
                  aria-label="Grid Rotation"
                  value={rotationDeg}
                  onChange={(e) => setRotationDeg(e.target.value)}
                  title="Block model rotation (deg)"
                  className="h-6 w-12 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-[11px] tabular-nums"
                />
                <button
                  type="button"
                  onClick={handleCreateModel}
                  disabled={!currentSiteId || busy}
                  className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
                >
                  <Plus className="h-3 w-3" /> New Block Model
                </button>
              </>
            )}
          </div>
        )}
      </div>

      {subTab === 'modeling' && (
        <div className="flex-1 overflow-auto p-3 grid grid-cols-1 md:grid-cols-3 gap-3">
          {/* Estimation & Area Generation */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 space-y-2">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
              <Box className="h-3 w-3" /> 3D Kriging &amp; Bench Slicing
            </div>
            <div className="flex items-center gap-1.5">
              <select
                aria-label="Select block model"
                value={selectedModelId}
                onChange={(e) => setSelectedModelId(e.target.value)}
                className="h-6 flex-1 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 text-[11px]"
              >
                {activeModels.length === 0 ? (
                  <option value="">No block models</option>
                ) : (
                  activeModels.map((m) => (
                    <option key={m.model_id} value={m.model_id}>
                      {m.name} ({m.block_count} blks)
                    </option>
                  ))
                )}
              </select>
              <input
                type="text"
                aria-label="Quality field"
                value={qualityField}
                onChange={(e) => setQualityField(e.target.value)}
                className="h-6 w-20 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 text-[11px]"
              />
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={handleEstimate3D}
                disabled={!selectedModelId || activeBoreholes.length === 0 || busy}
                className="inline-flex h-6 flex-1 items-center justify-center gap-1 whitespace-nowrap shrink-0 rounded bg-[var(--accent-primary)] px-2 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
              >
                <Play className="h-3 w-3" /> Run 3D Kriging
              </button>
              <input
                type="number"
                aria-label="Minimum grade cutoff"
                value={minCutoff}
                onChange={(e) => setMinCutoff(e.target.value)}
                className="h-6 w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5 text-[11px] tabular-nums"
                title="Min grade cutoff"
              />
              <button
                type="button"
                onClick={handleCreateAreas}
                disabled={!selectedModelId || busy}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                Generate Blocks
              </button>
            </div>
          </div>

          {/* Borehole Summary */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 overflow-auto">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5">
              Borehole Collars ({activeBoreholes.length})
            </div>
            {activeBoreholes.length === 0 ? (
              <div className="text-[11px] text-[var(--text-muted)]">No boreholes imported.</div>
            ) : (
              <div className="space-y-1">
                {activeBoreholes.slice(0, 6).map((bh) => (
                  <button
                    key={bh.collar_id}
                    type="button"
                    onClick={() =>
                      setSelectedEntity({
                        type: 'Borehole',
                        id: bh.collar_id,
                        label: bh.hole_id,
                        data: bh,
                      })
                    }
                    className="flex w-full items-center justify-between rounded px-1.5 py-0.5 text-[11px] hover:bg-[var(--surface-2)] tabular-nums"
                  >
                    <span className="font-medium">{bh.hole_id}</span>
                    <span className="text-[var(--text-secondary)]">
                      RL {bh.elevation ?? '—'}m · {bh.total_depth ?? '—'}m
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* TIN Surfaces */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 overflow-auto">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5">
              <Layers className="h-3 w-3" /> TIN Surfaces ({activeSurfaces.length})
            </div>
            {activeSurfaces.length === 0 ? (
              <div className="text-[11px] text-[var(--text-muted)]">No surfaces created.</div>
            ) : (
              <div className="space-y-1">
                {activeSurfaces.map((s) => (
                  <button
                    key={s.surface_id}
                    type="button"
                    onClick={() =>
                      setSelectedEntity({
                        type: 'TIN Surface',
                        id: s.surface_id,
                        label: s.name,
                        data: s,
                      })
                    }
                    className="flex w-full items-center justify-between rounded px-1.5 py-0.5 text-[11px] hover:bg-[var(--surface-2)] tabular-nums"
                  >
                    <span className="font-medium truncate">{s.name}</span>
                    <span className="text-[var(--text-secondary)]">{s.triangle_count} tris</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {subTab === 'boreholes' && (
        <div className="flex-1 overflow-auto p-3 grid grid-cols-1 lg:grid-cols-3 gap-3">
          <div className="lg:col-span-2 space-y-2 flex flex-col min-h-0">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 py-0.5">
                <Search className="h-3 w-3 text-[var(--text-muted)]" />
                <input
                  value={bhSearch}
                  onChange={(e) => {
                    setBhSearch(e.target.value);
                    setBhPage(0);
                  }}
                  placeholder="Search HoleID (handles 5,000+ holes)…"
                  className="bg-transparent text-[11px] focus:outline-none w-48"
                />
              </div>
              <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
                Total: {bhPaged.total} collars (Page {bhPage + 1})
              </span>
              <button
                type="button"
                disabled={bhPage === 0}
                onClick={() => setBhPage((p) => Math.max(0, p - 1))}
                className="rounded border border-[var(--border-hairline)] px-2 py-0.5 text-[11px] disabled:opacity-40"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={(bhPage + 1) * 50 >= bhPaged.total}
                onClick={() => setBhPage((p) => p + 1)}
                className="rounded border border-[var(--border-hairline)] px-2 py-0.5 text-[11px] disabled:opacity-40"
              >
                Next
              </button>
              <button
                type="button"
                onClick={handleRunQaqc}
                className="ml-auto inline-flex items-center gap-1 rounded bg-[var(--surface-2)] border border-[var(--border-strong)] px-2.5 py-0.5 text-[11px]"
              >
                <AlertTriangle className="h-3 w-3 text-[var(--status-warn-text)]" /> Run QA/QC Scan
              </button>
            </div>

            {qaqcData && (
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] p-2 text-[11px]">
                <strong>QA/QC:</strong> {qaqcData.total_holes} holes · {qaqcData.total_intervals} intervals ·{' '}
                <span className="text-[var(--status-warn-text)]">{qaqcData.issue_count} issue(s)</span>
              </div>
            )}

            <div className="rounded border border-[var(--border-hairline)] overflow-auto flex-1 max-h-56">
              <table className="w-full text-left text-[11px] tabular-nums">
                <thead className="bg-[var(--surface-0)] text-[var(--text-muted)] border-b border-[var(--border-hairline)]">
                  <tr>
                    <th className="px-2 py-1">Hole ID</th>
                    <th className="px-2 py-1">Easting</th>
                    <th className="px-2 py-1">Northing</th>
                    <th className="px-2 py-1">RL (m)</th>
                    <th className="px-2 py-1">Depth (m)</th>
                    <th className="px-2 py-1">Intervals</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {(bhPaged.items || []).map((c) => (
                    <tr
                      key={c.collar_id}
                      onClick={() => {
                        setInspectedBoreholeId(c.collar_id);
                        setSelectedEntity({
                          type: 'Borehole',
                          id: c.collar_id,
                          label: c.hole_id,
                          data: c,
                        });
                      }}
                      className={`hover:bg-[var(--surface-2)] cursor-pointer ${
                        inspectedBoreholeId === c.collar_id ? 'bg-[var(--accent-primary)]/12' : ''
                      }`}
                    >
                      <td className="px-2 py-1 font-medium">{c.hole_id}</td>
                      <td className="px-2 py-1">{c.easting?.toFixed(2)}</td>
                      <td className="px-2 py-1">{c.northing?.toFixed(2)}</td>
                      <td className="px-2 py-1">{c.elevation?.toFixed(2)}</td>
                      <td className="px-2 py-1">{c.total_depth ? Number(c.total_depth).toFixed(1) : '—'}</td>
                      <td className="px-2 py-1">{c.interval_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Interactive Graphic Strip Log */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/70 p-2.5 flex flex-col">
            <div className="flex items-center justify-between border-b border-[var(--border-hairline)] pb-1 mb-1.5">
              <span className="font-semibold text-[11px]">
                Graphic Strip Log: {stripLogHole?.hole_id || 'Select Borehole'}
              </span>
              {stripLogHole && (
                <span className="text-[10px] text-[var(--text-muted)] tabular-nums">
                  RL {stripLogHole.elevation?.toFixed(1)}m · TD {stripLogHole.total_depth?.toFixed(1)}m
                </span>
              )}
            </div>
            {stripLogHole?.intervals?.length ? (
              <div className="overflow-auto flex-1">
                <svg
                  viewBox="0 0 320 210"
                  className="w-full h-48"
                  role="img"
                  aria-label="Graphic Borehole Strip Log"
                >
                  {(() => {
                    const maxD = Math.max(
                      stripLogHole.total_depth || 60,
                      ...stripLogHole.intervals.map((i) => i.to_depth)
                    );
                    const mapY = (d) => 10 + (d / Math.max(1, maxD)) * 188;
                    const visibleIntervals = stripLogHole.intervals.filter((iv) => iv.to_depth > iv.from_depth);
                    return (
                      <g>
                        {[0, 0.25, 0.5, 0.75, 1].map((f) => {
                          const d = f * maxD;
                          const y = mapY(d);
                          return (
                            <g key={f}>
                              <line x1="34" x2="310" y1={y} y2={y} stroke="var(--border-hairline)" strokeDasharray="2,2" />
                              <text x="30" y={y + 3} textAnchor="end" fontSize="8" fill="var(--text-muted)">
                                {d.toFixed(0)}m
                              </text>
                            </g>
                          );
                        })}
                        {visibleIntervals.map((iv, idx) => {
                          const y0 = mapY(iv.from_depth);
                          const h = Math.max(2, mapY(iv.to_depth) - y0);
                          const ash = iv.quality_vector?.Ash_ADB ?? iv.quality_vector?.Ash;
                          const cv = iv.quality_vector?.CV_ARB ?? iv.quality_vector?.CV;
                          const isCoal = Boolean(iv.seam_name) || /coal/i.test(iv.lithology_code || '');
                          return (
                            <g key={iv.interval_id || idx}>
                              <rect
                                x="38"
                                y={y0}
                                width="28"
                                height={h}
                                fill={lithFill(iv.lithology_code, iv.seam_name)}
                                stroke="#0f172a"
                                strokeWidth="0.4"
                              />
                              {isCoal && ash != null && (
                                <rect
                                  x="148"
                                  y={y0}
                                  width={Math.min(60, Math.max(4, Number(ash) * 2.2))}
                                  height={h}
                                  fill="#f97316"
                                  opacity="0.85"
                                />
                              )}
                              {isCoal && cv != null && (
                                <rect
                                  x="225"
                                  y={y0}
                                  width={Math.min(65, Math.max(4, Number(cv) * 2.6))}
                                  height={h}
                                  fill="#22c55e"
                                  opacity="0.85"
                                />
                              )}
                              {(isCoal && h >= 4) && (
                                <text x="70" y={y0 + Math.min(9, h * 0.8)} fontSize="8" fontWeight="600" fill="var(--text-primary)">
                                  {iv.seam_name || iv.lithology_code} ({(iv.to_depth - iv.from_depth).toFixed(1)}m)
                                </text>
                              )}
                            </g>
                          );
                        })}
                        <text x="52" y="8" textAnchor="middle" fontSize="7.5" fill="var(--text-muted)">Lith/Seam</text>
                        <text x="175" y="8" textAnchor="middle" fontSize="7.5" fill="var(--text-muted)">Ash %</text>
                        <text x="255" y="8" textAnchor="middle" fontSize="7.5" fill="var(--text-muted)">CV MJ/kg</text>
                      </g>
                    );
                  })()}
                </svg>
              </div>
            ) : (
              <div className="flex-1 flex items-center justify-center text-[11px] text-[var(--text-muted)]">
                Click any borehole in 3D or the table to inspect lithology &amp; quality logs.
              </div>
            )}
          </div>
        </div>
      )}

      {subTab === 'seams' && (
        <div className="flex-1 overflow-auto p-3 space-y-2.5">
          {/* Stratigraphic Controls Bar */}
          <div className="flex flex-wrap items-end gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Single Seam</span>
              <select value={selectedSeam} onChange={(e) => setSelectedSeam(e.target.value)} className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                {seams.length === 0 ? (
                  <option value="">No named seams</option>
                ) : (
                  seams.map((s) => (
                    <option key={s.seam_name} value={s.seam_name}>
                      {s.seam_name} ({s.hole_count} BH · {s.avg_thickness_m}m)
                    </option>
                  ))
                )}
              </select>
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Topography DTM</span>
              <select value={topSurfaceId} onChange={(e) => setTopSurfaceId(e.target.value)} className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                <option value="">Auto Collar Topo</option>
                {activeSurfaces.map((s) => (
                  <option key={s.surface_id} value={s.surface_id}>{s.name}</option>
                ))}
              </select>
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">BOW m</span>
              <input type="number" step="0.5" value={bowDepth} onChange={(e) => setBowDepth(e.target.value)} className="h-6 w-12 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1 tabular-nums" />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Grid m</span>
              <input type="number" value={gridSpacing} onChange={(e) => setGridSpacing(e.target.value)} className="h-6 w-14 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1 tabular-nums" />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Min Thk</span>
              <input type="number" step="0.1" value={minMiningThk} onChange={(e) => setMinMiningThk(e.target.value)} className="h-6 w-12 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1 tabular-nums" />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Loss m</span>
              <input type="number" step="0.02" value={lossTotalM} onChange={(e) => setLossTotalM(e.target.value)} className="h-6 w-12 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1 tabular-nums" />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-secondary)]">Dil m</span>
              <input type="number" step="0.02" value={dilTotalM} onChange={(e) => setDilTotalM(e.target.value)} className="h-6 w-12 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1 tabular-nums" />
            </label>
            <button type="button" onClick={handleBuildMultiSeamStratigraphy} disabled={seams.length === 0 || busy} className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white disabled:opacity-40">
              <Database className="h-3 w-3" /> Build Multi-Seam Stratigraphy
            </button>
            <button type="button" onClick={handleBuildSeam} disabled={!selectedSeam || busy} className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-2 text-[11px] disabled:opacity-40">
              Build Single Seam
            </button>
          </div>

          {/* 3D Contour Controls */}
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span className="font-semibold text-[var(--text-secondary)]">3D Contours:</span>
            <select aria-label="Contour attribute" value={contourAttr} onChange={(e) => setContourAttr(e.target.value)} className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5">
              <option value="elevation">Topography Elevation (mRL)</option>
              <option value="roof_rl">Seam Roof Structure (mRL)</option>
              <option value="thickness_m">Seam Isopach Thickness (m)</option>
              <option value="overburden_m">Overburden Cover Depth (m)</option>
              <option value="strip_ratio">Cumulative Strip Ratio (BCM/t)</option>
              <option value="ash_pct">ROM Ash (%)</option>
              <option value="cv_mj_kg">ROM CV (MJ/kg)</option>
            </select>
            <label className="flex items-center gap-1">
              Interval:
              <input type="number" step="0.5" value={contourInterval} onChange={(e) => setContourInterval(e.target.value)} className="h-6 w-14 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1 tabular-nums" />
            </label>
            <button type="button" onClick={handleGenerateContours} disabled={busy} className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-2.5 hover:bg-[var(--surface-3)]">
              Generate 3D Contours
            </button>
            {stratSummary?.totals && (
              <span className="ml-auto tabular-nums text-[11px] text-[var(--text-secondary)]">
                Total ROM: <strong className="text-[var(--status-ok-text)]">{Math.round(stratSummary.totals.rom_tonnes).toLocaleString()} t</strong> ·
                Waste: <strong>{Math.round(stratSummary.totals.total_waste_bcm).toLocaleString()} BCM</strong> ·
                Overall SR: <strong>{stratSummary.totals.overall_strip_ratio_bcm_t} BCM/t</strong>
              </span>
            )}
          </div>

          {seamBuildResult && (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2.5 py-1.5 tabular-nums text-[11px]">
              <div><span className="text-[var(--text-muted)]">Seam Area:</span> <strong>{seamBuildResult.area_m2.toLocaleString()} m²</strong></div>
              <div><span className="text-[var(--text-muted)]">Avg Thickness:</span> <strong>{seamBuildResult.avg_thickness_m} m</strong></div>
              <div><span className="text-[var(--text-muted)]">Volume:</span> <strong>{seamBuildResult.volume_m3.toLocaleString()} m³</strong></div>
              <div><span className="text-[var(--text-muted)]">In-Situ:</span> <strong className="text-[var(--status-ok-text)]">{seamBuildResult.in_situ_tonnes.toLocaleString()} t</strong></div>
            </div>
          )}

          {/* Multi-Seam Reserve & JORC Statement Table */}
          {stratSummary?.seams?.length > 0 && (
            <div className="rounded border border-[var(--border-hairline)] overflow-auto max-h-44">
              <table className="w-full text-left text-[11px] tabular-nums">
                <thead className="bg-[var(--surface-0)] text-[var(--text-muted)] border-b border-[var(--border-hairline)]">
                  <tr>
                    <th className="px-2 py-1">Seam</th>
                    <th className="px-2 py-1">BH</th>
                    <th className="px-2 py-1">Thk (m)</th>
                    <th className="px-2 py-1">Cover (m)</th>
                    <th className="px-2 py-1">In-Situ (kt)</th>
                    <th className="px-2 py-1">ROM (kt)</th>
                    <th className="px-2 py-1">SR (BCM/t)</th>
                    <th className="px-2 py-1">Ash / CV</th>
                    <th className="px-2 py-1">Meas / Ind (kt)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {stratSummary.seams.map((s) => (
                    <tr key={s.seam_name} className="hover:bg-[var(--surface-2)]">
                      <td className="px-2 py-1 font-semibold inline-flex items-center gap-1.5">
                        <span className="h-2 w-2 rounded-full" style={{ background: lithFill('', s.seam_name) }} />
                        {s.seam_name}
                      </td>
                      <td className="px-2 py-1">{s.intercept_holes}</td>
                      <td className="px-2 py-1">{s.avg_thickness_m}</td>
                      <td className="px-2 py-1">{s.avg_cover_m}</td>
                      <td className="px-2 py-1">{Math.round(s.insitu_tonnes / 1000).toLocaleString()}</td>
                      <td className="px-2 py-1 font-semibold text-[var(--status-ok-text)]">{Math.round(s.rom_tonnes / 1000).toLocaleString()}</td>
                      <td className="px-2 py-1">{s.incremental_sr_bcm_t}</td>
                      <td className="px-2 py-1">{s.rom_ash_pct}% · {s.rom_cv_mj_kg}</td>
                      <td className="px-2 py-1">{Math.round(s.measured_tonnes / 1000).toLocaleString()} / {Math.round(s.indicated_tonnes / 1000).toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {subTab === 'fence' && (
        <div className="flex-1 overflow-auto p-3 flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span className="font-semibold">Multi-Borehole Stratigraphic Fence Diagram</span>
            <label className="flex items-center gap-1 text-[var(--text-secondary)]">
              Swath (m):
              <input type="number" value={fenceSwath} onChange={(e) => setFenceSwath(e.target.value)} className="h-6 w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5 tabular-nums" />
            </label>
            <button type="button" onClick={() => handleLoadFence('ew')} disabled={busy} className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white">
              West → East Fence
            </button>
            <button type="button" onClick={() => handleLoadFence('ns')} disabled={busy} className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-2.5">
              South → North Fence
            </button>
            {fenceData && (
              <span className="ml-auto text-[var(--text-muted)] tabular-nums">
                {fenceData.holes?.length || 0} holes · {Math.round(fenceData.total_length_m)}m length · RL {fenceData.z_min}–{fenceData.z_max}m
              </span>
            )}
          </div>

          <div className="flex-1 min-h-[190px] rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2 flex items-center justify-center">
            {fenceData?.holes?.length >= 2 ? (
              <svg viewBox="0 0 920 220" className="h-full w-full max-h-[240px]" role="img" aria-label="Stratigraphic Fence Correlation Diagram">
                {(() => {
                  const W = 920;
                  const H = 220;
                  const pL = 46;
                  const pR = 16;
                  const pT = 18;
                  const pB = 22;
                  const pw = W - pL - pR;
                  const ph = H - pT - pB;
                  const len = Math.max(1, fenceData.total_length_m);
                  const z0 = fenceData.z_min;
                  const z1 = fenceData.z_max;
                  const zSpan = Math.max(1, z1 - z0);
                  const mx = (ch) => pL + (ch / len) * pw;
                  const my = (z) => pT + ((z1 - z) / zSpan) * ph;

                  const topoD = (fenceData.terrain_profile || [])
                    .map((tp, i) => `${i === 0 ? 'M' : 'L'} ${mx(tp.chainage_m).toFixed(1)} ${my(tp.elevation_m).toFixed(1)}`)
                    .join(' ');

                  return (
                    <g>
                      {[0, 0.25, 0.5, 0.75, 1].map((f) => {
                        const y = pT + f * ph;
                        const rl = z1 - f * zSpan;
                        return (
                          <g key={f}>
                            <line x1={pL} x2={W - pR} y1={y} y2={y} stroke="var(--border-hairline)" strokeDasharray="3,3" />
                            <text x={pL - 5} y={y + 3} textAnchor="end" fontSize="8.5" fill="var(--text-muted)">
                              {rl.toFixed(0)}
                            </text>
                          </g>
                        );
                      })}

                      {/* Correlated Seam Ribbons */}
                      {(fenceData.seam_correlations || []).map((sc) => {
                        const col = lithFill('', sc.seam_name);
                        return (
                          <g key={sc.seam_name}>
                            {sc.segments.map((seg, i) => {
                              const pts = `${mx(seg.ch0).toFixed(1)},${my(seg.roof0).toFixed(1)} ${mx(seg.ch1).toFixed(1)},${my(seg.roof1).toFixed(1)} ${mx(seg.ch1).toFixed(1)},${my(seg.floor1).toFixed(1)} ${mx(seg.ch0).toFixed(1)},${my(seg.floor0).toFixed(1)}`;
                              return (
                                <polygon
                                  key={i}
                                  points={pts}
                                  fill={col}
                                  fillOpacity={seg.pinched_gap ? 0.16 : 0.34}
                                  stroke={col}
                                  strokeWidth="1.1"
                                  strokeDasharray={seg.pinched_gap ? '4,3' : undefined}
                                />
                              );
                            })}
                          </g>
                        );
                      })}

                      {/* Terrain Surface Line */}
                      {topoD && <path d={topoD} fill="none" stroke="#22c55e" strokeWidth="1.8" />}

                      {/* Borehole Sticks */}
                      {fenceData.holes.map((h) => {
                        const x = mx(h.chainage_m);
                        return (
                          <g
                            key={h.collar_id}
                            className="cursor-pointer"
                            onClick={() => {
                              setInspectedBoreholeId(h.collar_id);
                              setSelectedEntity({ type: 'Borehole', id: h.collar_id, label: h.hole_id, data: h });
                            }}
                          >
                            <line x1={x} x2={x} y1={my(h.elevation)} y2={my(h.elevation - h.total_depth)} stroke="#64748b" strokeWidth="1.5" />
                            {(h.intervals || []).map((iv, idx) => (
                              <rect
                                key={idx}
                                x={x - 3.5}
                                y={my(iv.top_rl)}
                                width="7"
                                height={Math.max(1.5, my(iv.bot_rl) - my(iv.top_rl))}
                                fill={lithFill(iv.lithology, iv.seam)}
                              />
                            ))}
                            <text x={x} y={my(h.elevation) - 4} textAnchor="middle" fontSize="8" fontWeight="600" fill="var(--text-primary)">
                              {h.hole_id}
                            </text>
                          </g>
                        );
                      })}
                    </g>
                  );
                })()}
              </svg>
            ) : (
              <div className="text-[var(--text-muted)]">Click West → East Fence to correlate boreholes across stratigraphy.</div>
            )}
          </div>
        </div>
      )}

      {subTab === 'variography' && (
        <div className="flex-1 overflow-auto p-3 space-y-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleRunVariographyAndReserves}
              disabled={!currentSiteId || busy}
              className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white disabled:opacity-40"
            >
              <Activity className="h-3 w-3" /> Compute Variogram, Swath &amp; Reserves
            </button>
            {reserves?.benches?.length > 0 && (
              <button
                type="button"
                onClick={handleExportReservesCsv}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-strong)] bg-[var(--surface-2)] px-2 text-[11px]"
              >
                <Download className="h-3 w-3" /> Export Reserve CSV
              </button>
            )}
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-2.5">
              <div className="font-semibold text-[11px] mb-1 flex items-center gap-1">
                <BarChart3 className="h-3 w-3 text-[var(--accent-primary)]" /> Variogram ({qualityField})
              </div>
              {variogram?.lags?.length ? (
                <div className="space-y-1 text-[11px] tabular-nums">
                  <div className="text-[var(--text-muted)]">
                    Spherical Fit: Nugget {variogram.fitted?.nugget} · Sill {variogram.fitted?.sill} · Range {variogram.fitted?.range}m
                  </div>
                  <svg viewBox="0 0 280 90" className="w-full h-24 bg-[var(--surface-1)] rounded border border-[var(--border-hairline)]">
                    {(() => {
                      const maxD = Math.max(...variogram.lags.map((l) => l.distance), 1);
                      const maxG = Math.max(...variogram.lags.map((l) => Math.max(l.semivariance, l.model_semivariance)), 0.01);
                      const pathD = variogram.lags
                        .map((l, i) => `${i === 0 ? 'M' : 'L'} ${(15 + (l.distance / maxD) * 250).toFixed(1)} ${(80 - (l.model_semivariance / maxG) * 65).toFixed(1)}`)
                        .join(' ');
                      return (
                        <g>
                          <path d={pathD} fill="none" stroke="#0a84ff" strokeWidth="1.5" />
                          {variogram.lags.map((l) => (
                            <circle
                              key={l.lag}
                              cx={15 + (l.distance / maxD) * 250}
                              cy={80 - (l.semivariance / maxG) * 65}
                              r="3"
                              fill="#30d158"
                            />
                          ))}
                        </g>
                      );
                    })()}
                  </svg>
                </div>
              ) : (
                <div className="text-[var(--text-muted)]">Click Compute to plot empirical vs model variogram.</div>
              )}
            </div>

            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-2.5">
              <div className="font-semibold text-[11px] mb-1">
                Reserve Statement &amp; Swath Summary
              </div>
              {reserves ? (
                <div className="space-y-1 text-[11px] tabular-nums">
                  <div>
                    In-Situ: <strong>{reserves.total_insitu_tonnes.toLocaleString()} t</strong> · Recoverable:{' '}
                    <strong className="text-[var(--status-ok-text)]">{reserves.total_recoverable_tonnes.toLocaleString()} t</strong>
                  </div>
                  <div className="text-[var(--text-muted)]">
                    Measured: {reserves.classification_tonnes?.Measured?.toLocaleString()} t · Indicated:{' '}
                    {reserves.classification_tonnes?.Indicated?.toLocaleString()} t · Inferred:{' '}
                    {reserves.classification_tonnes?.Inferred?.toLocaleString()} t
                  </div>
                  {swathData?.summary && (
                    <div className="text-[var(--text-muted)]">
                      Swath Mean Check: Sample {swathData.summary.sample_global_mean ?? '—'} vs Block {swathData.summary.block_global_mean ?? '—'}
                    </div>
                  )}
                </div>
              ) : (
                <div className="text-[var(--text-muted)]">Select a block model and click Compute to generate reserves.</div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Sub-Tab: Stratigraphic Grid Math & Cut-Off Evaluator */}
      {subTab === 'grid-math' && (
        <div className="flex-1 overflow-auto p-3 space-y-2.5 tabular-nums">
          <div className="flex flex-wrap items-end gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 text-[11px]">
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-muted)]">Grid Operation</span>
              <select aria-label="Grid Math operation" value={gmOp} onChange={(e) => setGmOp(e.target.value)} className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                <option value="economic_sr_mask">Economic Strip Ratio Corridor</option>
                <option value="interburden">Interburden / Parting Thickness</option>
                <option value="cumulative_coal">Cumulative Coal Isopach</option>
                <option value="overburden_ratio">First-Seam Insitu Strip Ratio</option>
              </select>
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-muted)]">Upper Seam</span>
              <select value={gmSeamA || seams[0]?.seam_name || ''} onChange={(e) => setGmSeamA(e.target.value)} className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                {seams.map((s) => <option key={s.seam_name} value={s.seam_name}>{s.seam_name}</option>)}
              </select>
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-muted)]">Lower Seam</span>
              <select value={gmSeamB || seams[1]?.seam_name || seams[0]?.seam_name || ''} onChange={(e) => setGmSeamB(e.target.value)} className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5">
                {seams.map((s) => <option key={s.seam_name} value={s.seam_name}>{s.seam_name}</option>)}
              </select>
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-muted)]">Max SR Cut-Off</span>
              <input type="number" step="0.5" value={gmMaxSr} onChange={(e) => setGmMaxSr(e.target.value)} className="h-6 w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-[var(--text-muted)]">Min Thk (m)</span>
              <input type="number" step="0.1" value={gmMinThk} onChange={(e) => setGmMinThk(e.target.value)} className="h-6 w-14 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5" />
            </label>
            <button type="button" onClick={handleEvaluateGridMath} disabled={busy || !currentSiteId} className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white disabled:opacity-40">
              <Grid className="h-3 w-3" /> Evaluate Grid Math
            </button>
            {gmResult && (
              <button
                type="button"
                onClick={() => {
                  setCustomHeatmapData?.(gmResult);
                  setViewMode?.('heatmap');
                  showToast('Draped Grid Math result onto 3D Terrain', 'success');
                }}
                className="inline-flex h-6 items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-2.5 font-medium text-emerald-300"
              >
                <Eye className="h-3 w-3" /> Overlay on 3D Terrain
              </button>
            )}
          </div>

          {gmResult ? (
            <div className="grid grid-cols-2 sm:grid-cols-6 gap-2">
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                <div className="text-[9px] text-[var(--text-muted)] uppercase">Range ({gmResult.unit})</div>
                <div className="font-semibold">{gmResult.min_val} – {gmResult.max_val}</div>
              </div>
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                <div className="text-[9px] text-[var(--text-muted)] uppercase">Mean Value</div>
                <div className="font-semibold text-sky-400">{gmResult.mean_val} {gmResult.unit}</div>
              </div>
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                <div className="text-[9px] text-[var(--text-muted)] uppercase">Economic Area</div>
                <div className="font-semibold">{gmResult.economic_area_ha} ha ({gmResult.economic_pct}%)</div>
              </div>
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                <div className="text-[9px] text-[var(--text-muted)] uppercase">Cut-Off Coal</div>
                <div className="font-semibold text-emerald-400">{(gmResult.economic_coal_tonnes / 1e6).toFixed(2)} Mt</div>
              </div>
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                <div className="text-[9px] text-[var(--text-muted)] uppercase">Overburden</div>
                <div className="font-semibold">{(gmResult.economic_waste_bcm / 1e6).toFixed(2)} Mbcm</div>
              </div>
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                <div className="text-[9px] text-[var(--text-muted)] uppercase">Avg Econ SR</div>
                <div className="font-semibold text-amber-400">{gmResult.economic_avg_sr} BCM/t</div>
              </div>
            </div>
          ) : (
            <div className="rounded-lg border border-dashed border-[var(--border-hairline)] p-5 text-center text-[var(--text-muted)]">
              Select a multi-seam grid algebra operation (Economic Cut-Off SR Corridor, Interburden Parting, or Cumulative Coal) and click <strong>Evaluate Grid Math</strong>.
            </div>
          )}
        </div>
      )}

      {/* Sub-Tab: Borehole-by-Borehole Seam Correlation Matrix */}
      {subTab === 'correlation' && (
        <div className="flex-1 overflow-auto p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-[11px] flex items-center gap-1.5">
              <ListChecks className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
              Stratigraphic Seam Intercept Correlation Matrix ({corrMatrix?.hole_count || 0} holes)
            </span>
            <button type="button" onClick={handleLoadCorrelation} className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px]">
              Refresh Matrix
            </button>
          </div>
          {corrMatrix?.rows?.length > 0 ? (
            <div className="rounded border border-[var(--border-hairline)] overflow-auto max-h-56">
              <table className="w-full text-left text-[10px] tabular-nums">
                <thead className="bg-[var(--surface-0)] border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                  <tr>
                    <th className="py-1 px-2">Hole ID</th>
                    <th className="py-1 px-2 text-right">Collar RL</th>
                    {(corrMatrix.seams || []).map((sn) => (
                      <th key={sn} className="py-1 px-2">{sn} (Roof/Thk)</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]/50">
                  {corrMatrix.rows.map((r) => (
                    <tr key={r.collar_id} onClick={() => setInspectedBoreholeId(r.collar_id)} className="cursor-pointer hover:bg-[var(--surface-2)]">
                      <td className="py-1 px-2 font-semibold">{r.hole_id}</td>
                      <td className="py-1 px-2 text-right">{r.collar_rl} m</td>
                      {(corrMatrix.seams || []).map((sn) => {
                        const cell = r.seams?.[sn];
                        return (
                          <td key={sn} className="py-1 px-2">
                            {cell ? (
                              <span>
                                <strong>{cell.roof_rl}m</strong> · {cell.thickness_m}m
                                {cell.ash_pct != null ? ` · ${cell.ash_pct}% Ash` : ''}
                              </span>
                            ) : (
                              <span className="text-[var(--text-muted)]">—</span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="text-[var(--text-muted)] text-center p-4">No correlated seam intercepts found.</div>
          )}
        </div>
      )}

      {/* Sub-Tab: Coal Quality Analytics (Ash vs CV Regression + Directional Swath Validation) */}
      {subTab === 'quality-analytics' && (
        <div className="flex-1 min-h-0 overflow-auto p-3 space-y-2.5 tabular-nums">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <BarChart3 className="h-3.5 w-3.5 text-amber-400" />
              <span className="font-semibold text-[11px]">
                {terminology.ore_label} Quality Analytics — Dynamic Regression, Correlation &amp; Swath Validation
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {(qaAnalytics?.available_fields || []).length > 0 && (
                <>
                  <select
                    aria-label="X-Axis Quality Field"
                    value={qaXField || qaAnalytics?.x_field || ''}
                    onChange={(e) => {
                      const val = e.target.value;
                      setQaXField(val);
                      handleLoadQualityAnalytics(qaSeamFilter, val, qaYField);
                    }}
                    className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
                  >
                    {qaAnalytics.available_fields.map((f) => (
                      <option key={`x-${f}`} value={f}>X: {f}</option>
                    ))}
                  </select>
                  <select
                    aria-label="Y-Axis Quality Field"
                    value={qaYField || qaAnalytics?.y_field || ''}
                    onChange={(e) => {
                      const val = e.target.value;
                      setQaYField(val);
                      handleLoadQualityAnalytics(qaSeamFilter, qaXField, val);
                    }}
                    className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
                  >
                    {qaAnalytics.available_fields.map((f) => (
                      <option key={`y-${f}`} value={f}>Y: {f}</option>
                    ))}
                  </select>
                </>
              )}
              <select
                aria-label="Quality analytics seam filter"
                value={qaSeamFilter}
                onChange={(e) => {
                  const val = e.target.value;
                  setQaSeamFilter(val);
                  handleLoadQualityAnalytics(val);
                }}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
              >
                <option value="">All {terminology.unit_plural}</option>
                {seams.map((s) => (
                  <option key={s.seam_name} value={s.seam_name}>
                    {s.seam_name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={busy}
                onClick={() => handleLoadQualityAnalytics(qaSeamFilter)}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]"
              >
                Analyze Quality
              </button>
            </div>
          </div>

          {qaAnalytics ? (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">Assay Pairs</div>
                  <div className="text-sm font-semibold">{qaAnalytics.regression?.sample_count ?? 0}</div>
                </div>
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">
                    OLS Slope ({qaAnalytics.y_field || 'Y'} / {qaAnalytics.x_field || 'X'})
                  </div>
                  <div className="text-sm font-semibold text-amber-400">{qaAnalytics.regression?.slope ?? 0}</div>
                </div>
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">Intercept ({qaAnalytics.y_field || 'Y'})</div>
                  <div className="text-sm font-semibold text-sky-400">{qaAnalytics.regression?.intercept ?? 0}</div>
                </div>
                <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] text-[var(--text-muted)] uppercase">Linearity R² / r</div>
                  <div className="text-sm font-semibold text-emerald-400">
                    {qaAnalytics.regression?.r_squared ?? 0}
                    {qaAnalytics.regression?.pearson_r != null ? ` (${qaAnalytics.regression.pearson_r})` : ''}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-12 gap-2.5">
                {/* Dynamic X vs Y Scatter + OLS Line */}
                <div className="lg:col-span-6 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2.5">
                  <div className="flex items-center justify-between mb-1">
                    <span className="font-semibold text-[11px]">
                      {qaAnalytics.x_field || 'Ash %'} vs {qaAnalytics.y_field || 'CV (MJ/kg)'} Scatter &amp; OLS Fit
                    </span>
                    <span className="text-[10px] text-[var(--text-muted)]">
                      R² = {qaAnalytics.regression?.r_squared ?? 0}
                    </span>
                  </div>
                  {(() => {
                    const pts = qaAnalytics.scatter || [];
                    if (pts.length === 0) {
                      return <div className="text-[11px] text-[var(--text-muted)] p-6 text-center">No paired assay samples logged.</div>;
                    }
                    const getX = (p) => (p.x != null ? p.x : p.ash_pct ?? 0);
                    const getY = (p) => (p.y != null ? p.y : p.cv_mj_kg ?? 0);
                    const xs = pts.map(getX);
                    const ys = pts.map(getY);
                    const minX = Math.min(...xs);
                    const maxX = Math.max(minX + 1e-3, Math.max(...xs));
                    const minY = Math.min(...ys);
                    const maxY = Math.max(minY + 1e-3, Math.max(...ys));
                    const padX = (maxX - minX) * 0.08 || 1;
                    const padY = (maxY - minY) * 0.08 || 1;
                    const loX = minX - padX;
                    const hiX = maxX + padX;
                    const loY = minY - padY;
                    const hiY = maxY + padY;
                    const xOf = (a) => 42 + ((a - loX) / (hiX - loX)) * 300;
                    const yOf = (c) => 152 - ((c - loY) / (hiY - loY)) * 126;
                    const reg = qaAnalytics.regression || { slope: 0, intercept: 0 };
                    const y1 = reg.slope * loX + reg.intercept;
                    const y2 = reg.slope * hiX + reg.intercept;
                    return (
                      <svg
                        viewBox="0 0 360 180"
                        className="w-full h-44"
                        role="img"
                        aria-label={
                          terminology.isCoal && (!qaAnalytics.x_field || qaAnalytics.x_field.toLowerCase().startsWith('ash'))
                            ? 'Ash vs CV Regression Chart'
                            : `${qaAnalytics.x_field || 'X'} vs ${qaAnalytics.y_field || 'Y'} Regression Chart`
                        }
                      >
                        <line x1="42" y1="152" x2="342" y2="152" stroke="currentColor" strokeOpacity="0.25" />
                        <line x1="42" y1="26" x2="42" y2="152" stroke="currentColor" strokeOpacity="0.25" />
                        <text x="38" y="30" fontSize="8" textAnchor="end" fill="currentColor" opacity="0.65">{hiY.toFixed(1)}</text>
                        <text x="38" y="152" fontSize="8" textAnchor="end" fill="currentColor" opacity="0.65">{loY.toFixed(1)}</text>
                        <text x="42" y="166" fontSize="8" fill="currentColor" opacity="0.65">{loX.toFixed(1)} {qaAnalytics.x_field || 'X'}</text>
                        <text x="342" y="166" fontSize="8" textAnchor="end" fill="currentColor" opacity="0.65">{hiX.toFixed(1)}</text>
                        <line
                          x1={xOf(loX)}
                          y1={Math.max(20, Math.min(155, yOf(y1)))}
                          x2={xOf(hiX)}
                          y2={Math.max(20, Math.min(155, yOf(y2)))}
                          stroke="#f59e0b"
                          strokeWidth="1.8"
                          strokeDasharray="4 2"
                        />
                        {pts.slice(0, 120).map((p, idx) => (
                          <circle
                            key={`${p.hole_id}-${idx}`}
                            cx={xOf(getX(p))}
                            cy={yOf(getY(p))}
                            r="3"
                            fill={lithFill('coal', p.seam_name)}
                            opacity="0.82"
                          />
                        ))}
                      </svg>
                    );
                  })()}
                </div>

                {/* Directional Swath Validation */}
                <div className="lg:col-span-6 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2.5">
                  <div className="flex items-center justify-between mb-1">
                    <span className="font-semibold text-[11px]">Spatial Swath Quality Profile</span>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setQaSwathAxis('ew')}
                        className={`rounded px-1.5 py-0.5 text-[10px] ${qaSwathAxis === 'ew' ? 'bg-[var(--accent-primary)] text-white' : 'bg-[var(--surface-2)]'}`}
                      >
                        E–W Swath
                      </button>
                      <button
                        type="button"
                        onClick={() => setQaSwathAxis('ns')}
                        className={`rounded px-1.5 py-0.5 text-[10px] ${qaSwathAxis === 'ns' ? 'bg-[var(--accent-primary)] text-white' : 'bg-[var(--surface-2)]'}`}
                      >
                        N–S Swath
                      </button>
                    </div>
                  </div>
                  {(() => {
                    const swath = (qaSwathAxis === 'ew' ? qaAnalytics.ew_swath : qaAnalytics.ns_swath) || [];
                    if (swath.length === 0) {
                      return <div className="text-[11px] text-[var(--text-muted)] p-6 text-center">No swath bins available.</div>;
                    }
                    const maxAsh = Math.max(20, ...swath.map((s) => s.mean_ash || 0));
                    const maxCv = Math.max(28, ...swath.map((s) => s.mean_cv || 0));
                    const slotW = 286 / swath.length;
                    return (
                      <svg viewBox="0 0 360 180" className="w-full h-44" role="img" aria-label="Directional Swath Quality Chart">
                        <line x1="38" y1="150" x2="324" y2="150" stroke="currentColor" strokeOpacity="0.25" />
                        <text x="34" y="30" fontSize="8" textAnchor="end" fill="#f59e0b">{maxAsh.toFixed(0)}%</text>
                        <text x="328" y="30" fontSize="8" fill="#38bdf8">{maxCv.toFixed(0)}MJ</text>
                        {swath.map((s, idx) => {
                          const x = 40 + idx * slotW;
                          const h = ((s.mean_ash || 0) / maxAsh) * 116;
                          return (
                            <g key={idx}>
                              <rect x={x} y={150 - h} width={Math.max(10, slotW * 0.52)} height={h} fill="#f59e0b" opacity="0.6" rx="1.5" />
                              <text x={x + slotW * 0.26} y="164" fontSize="7.5" textAnchor="middle" fill="currentColor" opacity="0.7">
                                {Math.round(s.bin_center)}
                              </text>
                            </g>
                          );
                        })}
                        <polyline
                          fill="none"
                          stroke="#38bdf8"
                          strokeWidth="2"
                          points={swath
                            .map((s, idx) => {
                              const x = 40 + idx * slotW + slotW * 0.26;
                              const y = 150 - ((s.mean_cv || 0) / maxCv) * 116;
                              return `${x.toFixed(1)},${y.toFixed(1)}`;
                            })
                            .join(' ')}
                        />
                        <text x="40" y="14" fontSize="8.5" fill="currentColor">Bars: Mean Ash % · Line: Mean CV (MJ/kg)</text>
                      </svg>
                    );
                  })()}
                </div>
              </div>

              {/* Grade-Tonnage Cutoff Table & Correlation Summary */}
              {qaAnalytics.grade_tonnage?.length > 0 && (
                <div className="rounded border border-[var(--border-hairline)] overflow-auto max-h-36">
                  <div className="bg-[var(--surface-0)] border-b border-[var(--border-hairline)] px-2 py-1 text-[10px] font-semibold">
                    Grade-Tonnage Cutoff Profile ({qaAnalytics.cutoff_field || qaAnalytics.y_field || 'Grade'})
                  </div>
                  <table className="w-full text-left text-[10px] tabular-nums">
                    <thead className="bg-[var(--surface-0)] text-[var(--text-muted)]">
                      <tr>
                        <th className="py-1 px-2">Cutoff &ge;</th>
                        <th className="py-1 px-2 text-right">Samples</th>
                        <th className="py-1 px-2 text-right">% Above</th>
                        <th className="py-1 px-2 text-right">Mean Grade</th>
                        <th className="py-1 px-2 text-right">Avg Thk (m)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-hairline)]/50">
                      {qaAnalytics.grade_tonnage.map((gt) => (
                        <tr key={gt.cutoff}>
                          <td className="py-1 px-2 font-medium">{gt.cutoff}</td>
                          <td className="py-1 px-2 text-right">{gt.sample_count}</td>
                          <td className="py-1 px-2 text-right">{gt.pct_above}%</td>
                          <td className="py-1 px-2 text-right text-sky-400">{gt.mean_grade}</td>
                          <td className="py-1 px-2 text-right">{gt.mean_thickness_m}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {/* Unit Quality Table (dynamic multi-quality columns) */}
              {qaAnalytics.seam_stats?.length > 0 && (() => {
                const dynCols = (qaAnalytics.available_fields || []).slice(0, 6);
                return (
                  <div className="rounded border border-[var(--border-hairline)] overflow-auto max-h-44">
                    <table className="w-full text-left text-[10px] tabular-nums">
                      <thead className="bg-[var(--surface-0)] border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                        <tr>
                          <th className="py-1 px-2">{terminology.unit_label}</th>
                          <th className="py-1 px-2 text-right">Samples</th>
                          <th className="py-1 px-2 text-right">Avg Thk (m)</th>
                          {dynCols.length > 0 ? (
                            dynCols.map((col) => (
                              <th key={col} className="py-1 px-2 text-right">{col}</th>
                            ))
                          ) : (
                            <>
                              <th className="py-1 px-2 text-right">Mean Ash (%)</th>
                              <th className="py-1 px-2 text-right">Mean CV (MJ/kg)</th>
                              <th className="py-1 px-2 text-right">Mean Sulphur (%)</th>
                              <th className="py-1 px-2 text-right">Mean RD</th>
                            </>
                          )}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-hairline)]/50">
                        {qaAnalytics.seam_stats.map((row) => (
                          <tr key={row.seam_name} className="hover:bg-[var(--surface-2)]/60">
                            <td className="py-1 px-2 font-semibold">{row.seam_name}</td>
                            <td className="py-1 px-2 text-right">{row.sample_count ?? row.samples}</td>
                            <td className="py-1 px-2 text-right">{row.mean_thickness_m ?? '—'}</td>
                            {dynCols.length > 0 ? (
                              dynCols.map((col) => (
                                <td key={col} className="py-1 px-2 text-right">
                                  {row.field_means?.[col] ?? '—'}
                                </td>
                              ))
                            ) : (
                              <>
                                <td className="py-1 px-2 text-right">{row.mean_ash_pct ?? '—'}</td>
                                <td className="py-1 px-2 text-right text-sky-400">{row.mean_cv_mj_kg ?? '—'}</td>
                                <td className="py-1 px-2 text-right">{row.mean_sulphur_pct ?? '—'}</td>
                                <td className="py-1 px-2 text-right">{row.mean_rd ?? '—'}</td>
                              </>
                            )}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                );
              })()}
            </>
          ) : (
            <div className="text-[11px] text-[var(--text-muted)] text-center p-6">Loading {terminology.ore_label.toLowerCase()} quality analytics…</div>
          )}
        </div>
      )}
    </div>
  );
}
