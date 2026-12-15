import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Box,
  Compass,
  Database,
  Download,
  Layers,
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

const SUB_TABS = [
  { id: 'modeling', label: 'Block Model & Kriging' },
  { id: 'boreholes', label: 'Boreholes & QA/QC' },
  { id: 'seams', label: 'Seam Modeling' },
  { id: 'variography', label: 'Variography & Reserves' },
];

export default function GeologyToolsPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);

  const [subTab, setSubTab] = useState('modeling');
  const [boreholes, setBoreholes] = useState([]);
  const [models, setModels] = useState([]);
  const [surfaces, setSurfaces] = useState([]);
  const [selectedModelId, setSelectedModelId] = useState('');
  const [qualityField, setQualityField] = useState('Ash_ADB');
  const [minCutoff, setMinCutoff] = useState(0);
  const [rotationDeg, setRotationDeg] = useState(0);
  const [busy, setBusy] = useState(false);

  // Paginated boreholes & QA/QC (handles 5,000+ collars cleanly)
  const [bhSearch, setBhSearch] = useState('');
  const [bhPage, setBhPage] = useState(0);
  const [bhPaged, setBhPaged] = useState({ total: 0, items: [] });
  const [qaqcData, setQaqcData] = useState(null);

  // Stratigraphic Seam Modeling
  const [seams, setSeams] = useState([]);
  const [selectedSeam, setSelectedSeam] = useState('');
  const [bowDepth, setBowDepth] = useState(2.0);
  const [gridSpacing, setGridSpacing] = useState(25);
  const [topSurfaceId, setTopSurfaceId] = useState('');
  const [seamBuildResult, setSeamBuildResult] = useState(null);

  // Variography, Swath & Reserves
  const [variogram, setVariogram] = useState(null);
  const [swathData, setSwathData] = useState(null);
  const [reserves, setReserves] = useState(null);

  const refreshData = () => {
    if (!currentSiteId) return;
    Promise.allSettled([
      boreholeAPI.list(currentSiteId),
      blockModelAPI.listBySite(currentSiteId),
      surfaceAPI.listBySite(currentSiteId),
      geologyStudioAPI?.listSeams ? geologyStudioAPI.listSeams(currentSiteId) : Promise.resolve([]),
    ]).then(([bhRes, bmRes, surfRes, seamRes]) => {
      setBoreholes(bhRes.status === 'fulfilled' && Array.isArray(bhRes.value) ? bhRes.value : []);
      const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
      setModels(bmList);
      if (bmList.length > 0 && !bmList.some((m) => m.model_id === selectedModelId)) {
        setSelectedModelId(bmList[0].model_id);
      }
      const sList = surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : [];
      setSurfaces(sList);
      const smList = seamRes.status === 'fulfilled' && Array.isArray(seamRes.value) ? seamRes.value : [];
      setSeams(smList);
      if (smList.length > 0 && !selectedSeam) {
        setSelectedSeam(smList[0].seam_name);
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
    ]).then(([bhRes, bmRes, surfRes, seamRes]) => {
      if (cancelled) return;
      setBoreholes(bhRes.status === 'fulfilled' && Array.isArray(bhRes.value) ? bhRes.value : []);
      const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
      setModels(bmList);
      if (bmList.length > 0) {
        setSelectedModelId((prev) =>
          bmList.some((m) => m.model_id === prev) ? prev : bmList[0].model_id
        );
      }
      const sList = surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : [];
      setSurfaces(sList);
      const smList = seamRes.status === 'fulfilled' && Array.isArray(seamRes.value) ? seamRes.value : [];
      setSeams(smList);
      if (smList.length > 0) {
        setSelectedSeam((prev) => prev || smList[0].seam_name);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId]);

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
        <div className="flex items-center gap-2">
          <Compass className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">Geology &amp; 3D Modeling</span>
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
        </div>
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
        <div className="flex-1 overflow-auto p-3 space-y-2">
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

          <div className="rounded border border-[var(--border-hairline)] overflow-auto max-h-40">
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
                    onClick={() =>
                      setSelectedEntity({
                        type: 'Borehole',
                        id: c.collar_id,
                        label: c.hole_id,
                        data: c,
                      })
                    }
                    className="hover:bg-[var(--surface-2)] cursor-pointer"
                  >
                    <td className="px-2 py-1 font-medium">{c.hole_id}</td>
                    <td className="px-2 py-1">{c.easting?.toFixed(2)}</td>
                    <td className="px-2 py-1">{c.northing?.toFixed(2)}</td>
                    <td className="px-2 py-1">{c.elevation?.toFixed(2)}</td>
                    <td className="px-2 py-1">{c.total_depth ?? '—'}</td>
                    <td className="px-2 py-1">{c.interval_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {subTab === 'seams' && (
        <div className="flex-1 overflow-auto p-3 space-y-3">
          <div className="flex flex-wrap items-end gap-2">
            <label className="space-y-1">
              <span className="block text-[11px] text-[var(--text-secondary)]">Seam</span>
              <select
                value={selectedSeam}
                onChange={(e) => setSelectedSeam(e.target.value)}
                className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2"
              >
                {seams.length === 0 ? (
                  <option value="">No named seams in intervals</option>
                ) : (
                  seams.map((s) => (
                    <option key={s.seam_name} value={s.seam_name}>
                      {s.seam_name} ({s.hole_count} holes · avg {s.avg_thickness_m}m)
                    </option>
                  ))
                )}
              </select>
            </label>
            <label className="space-y-1">
              <span className="block text-[11px] text-[var(--text-secondary)]">Topography Clip</span>
              <select
                value={topSurfaceId}
                onChange={(e) => setTopSurfaceId(e.target.value)}
                className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2"
              >
                <option value="">None</option>
                {activeSurfaces.map((s) => (
                  <option key={s.surface_id} value={s.surface_id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="block text-[11px] text-[var(--text-secondary)]">BOW Depth (m)</span>
              <input
                type="number"
                step="0.5"
                value={bowDepth}
                onChange={(e) => setBowDepth(e.target.value)}
                className="h-6 w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5 tabular-nums"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-[11px] text-[var(--text-secondary)]">Grid (m)</span>
              <input
                type="number"
                value={gridSpacing}
                onChange={(e) => setGridSpacing(e.target.value)}
                className="h-6 w-16 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5 tabular-nums"
              />
            </label>
            <button
              type="button"
              onClick={handleBuildSeam}
              disabled={!selectedSeam || busy}
              className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white disabled:opacity-40"
            >
              <Database className="h-3 w-3" /> Build Seam Roof/Floor
            </button>
          </div>

          {seamBuildResult && (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)] p-2.5 tabular-nums">
              <div><span className="text-[var(--text-muted)]">Area:</span> <strong>{seamBuildResult.area_m2.toLocaleString()} m²</strong></div>
              <div><span className="text-[var(--text-muted)]">Avg Thickness:</span> <strong>{seamBuildResult.avg_thickness_m} m</strong></div>
              <div><span className="text-[var(--text-muted)]">Volume:</span> <strong>{seamBuildResult.volume_m3.toLocaleString()} m³</strong></div>
              <div><span className="text-[var(--text-muted)]">In-Situ Reserves:</span> <strong className="text-[var(--status-ok-text)]">{seamBuildResult.in_situ_tonnes.toLocaleString()} t</strong></div>
            </div>
          )}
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
    </div>
  );
}
