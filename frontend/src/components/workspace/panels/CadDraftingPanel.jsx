import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  CheckCircle2,
  Compass,
  Download,
  Eye,
  Plus,
  RefreshCw,
  Save,
  Scissors,
  SlidersHorizontal,
  Trash2,
} from 'lucide-react';
import { cadStringAPI, pitDesignAPI, surfaceAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const SUB_TABS = [
  { id: 'strings', label: 'CAD Strings & Geometry' },
  { id: 'views', label: 'Saved Views & Clip Box' },
];

export default function CadDraftingPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();

  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);
  const sceneRevision = useWorkspaceStore((s) => s.sceneRevision);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const requestCameraFocus = useWorkspaceStore((s) => s.requestCameraFocus);
  const cameraPreset = useWorkspaceStore((s) => s.cameraPreset);
  const setCameraPreset = useWorkspaceStore((s) => s.setCameraPreset);
  const verticalExaggeration = useWorkspaceStore((s) => s.verticalExaggeration);
  const setVerticalExaggeration = useWorkspaceStore((s) => s.setVerticalExaggeration);
  const viewMode = useWorkspaceStore((s) => s.viewMode);
  const setViewMode = useWorkspaceStore((s) => s.setViewMode);
  const clippingBox = useWorkspaceStore((s) => s.clippingBox);
  const setClippingBox = useWorkspaceStore((s) => s.setClippingBox);
  const savedViewsBySite = useWorkspaceStore((s) => s.savedViewsBySite);
  const saveCameraView = useWorkspaceStore((s) => s.saveCameraView);
  const deleteCameraView = useWorkspaceStore((s) => s.deleteCameraView);
  const activeSubTabIntent = useWorkspaceStore((s) => s.activeSubTabIntent);

  const [subTab, setSubTab] = useState('strings');
  const [strings, setStrings] = useState([]);
  const [surfaces, setSurfaces] = useState([]);
  const [layerFilter, setLayerFilter] = useState('ALL');
  const [selectedId, setSelectedId] = useState('');
  const [metrics, setMetrics] = useState(null);
  const [rampAudit, setRampAudit] = useState(null);
  const [editVerts, setEditVerts] = useState([]);
  const [vertPage, setVertPage] = useState(0);
  const VERT_PAGE_SIZE = 60;
  const [busy, setBusy] = useState(false);

  // Geometry tool parameters
  const [offsetDist, setOffsetDist] = useState(20);
  const [offsetSide, setOffsetSide] = useState('left');
  const [filletRadius, setFilletRadius] = useState(15);
  const [simplifyTol, setSimplifyTol] = useState(2.5);
  const [densifySeg, setDensifySeg] = useState(25);
  const [drapeSurfaceId, setDrapeSurfaceId] = useState('');
  const [maxGradePct, setMaxGradePct] = useState(10);
  const [minTurnRadius, setMinTurnRadius] = useState(25);
  const [newViewName, setNewViewName] = useState('Main Pit Overlook');
  const [targetBoolId, setTargetBoolId] = useState('');

  useEffect(() => {
    if (activeSubTabIntent?.mode === 'cad' && activeSubTabIntent?.subTab) {
      setSubTab(activeSubTabIntent.subTab);
    }
  }, [activeSubTabIntent]);

  const loadAssets = async () => {
    if (!currentSiteId) return;
    const [stRes, sfRes] = await Promise.allSettled([
      cadStringAPI.listBySite(currentSiteId),
      surfaceAPI.listBySite(currentSiteId),
    ]);
    const list = stRes.status === 'fulfilled' && Array.isArray(stRes.value) ? stRes.value : [];
    setStrings(list);
    if (list.length > 0) {
      setSelectedId((prev) => (list.some((s) => s.string_id === prev) ? prev : list[0].string_id));
    } else {
      setSelectedId('');
    }
    const sfs = sfRes.status === 'fulfilled' && Array.isArray(sfRes.value) ? sfRes.value : [];
    setSurfaces(sfs);
    const topo = sfs.find((s) => s.surface_type === 'terrain') || sfs[0];
    if (topo) setDrapeSurfaceId((prev) => prev || topo.surface_id);
    return list;
  };

  useEffect(() => {
    loadAssets();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentSiteId, sceneRevision]);

  const selectedString = useMemo(
    () => strings.find((s) => s.string_id === selectedId) || null,
    [strings, selectedId]
  );

  const selectedIdRef = useRef('');

  useEffect(() => {
    if (!selectedString) {
      selectedIdRef.current = '';
      setMetrics(null);
      setEditVerts([]);
      setVertPage(0);
      setRampAudit(null);
      return;
    }
    const isNewSelection = selectedIdRef.current !== selectedString.string_id;
    selectedIdRef.current = selectedString.string_id;
    const rawVerts = selectedString.vertices || selectedString.vertex_data || [];
    const mapped = rawVerts.map((v) => [String(Number(v[0])), String(Number(v[1])), String(Number(v[2] ?? 0))]);
    setEditVerts(mapped);
    if (isNewSelection) {
      setVertPage(0);
    } else {
      setVertPage((p) => Math.min(p, Math.max(0, Math.ceil(mapped.length / VERT_PAGE_SIZE) - 1)));
    }
  }, [selectedString]);

  useEffect(() => {
    if (!selectedString) return undefined;
    let cancelled = false;
    cadStringAPI
      .getMetrics(selectedString.string_id, Number(maxGradePct) || 10)
      .then((res) => {
        if (!cancelled) setMetrics(res);
      })
      .catch(() => {
        if (!cancelled) setMetrics(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedString, maxGradePct]);

  const layers = useMemo(() => {
    const set = new Set(strings.map((s) => s.layer || 'DEFAULT'));
    return ['ALL', ...Array.from(set)];
  }, [strings]);

  const filteredStrings = useMemo(
    () => (layerFilter === 'ALL' ? strings : strings.filter((s) => (s.layer || 'DEFAULT') === layerFilter)),
    [strings, layerFilter]
  );

  const otherStrings = useMemo(
    () => strings.filter((s) => s.string_id !== selectedId),
    [strings, selectedId]
  );

  useEffect(() => {
    if (otherStrings.length > 0 && !otherStrings.some((s) => s.string_id === targetBoolId)) {
      setTargetBoolId(otherStrings[0].string_id);
    } else if (otherStrings.length === 0) {
      setTargetBoolId('');
    }
  }, [otherStrings, targetBoolId]);

  const handleBooleanOp = async (operation) => {
    if (!currentSiteId || !selectedString || !targetBoolId || !cadStringAPI?.booleanOp) return;
    setBusy(true);
    try {
      const res = await cadStringAPI.booleanOp({
        site_id: currentSiteId,
        string_id_1: selectedString.string_id,
        string_id_2: targetBoolId,
        operation,
      });
      const freshList = await loadAssets();
      if (res?.string?.string_id && freshList?.some((s) => s.string_id === res.string.string_id)) {
        setSelectedId(res.string.string_id);
      }
      bumpSceneRevision();
      showToast(`Boolean ${operation}: ${res?.string?.name || 'Result'} (${res?.area_ha ?? 0} ha)`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || `Boolean ${operation} failed`, 'error');
    } finally {
      setBusy(false);
    }
  };

  const runStringOp = async (label, fn) => {
    if (!selectedString) return;
    setBusy(true);
    try {
      await fn();
      await loadAssets();
      bumpSceneRevision();
      showToast(`${label} applied cleanly`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || `${label} failed`, 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleAuditRamp = async () => {
    if (!currentSiteId || !selectedString) return;
    setBusy(true);
    try {
      const res = await pitDesignAPI.auditRamp({
        site_id: currentSiteId,
        string_id: selectedString.string_id,
        max_grade_pct: Number(maxGradePct) || 10,
        min_turn_radius_m: Number(minTurnRadius) || 25,
      });
      setRampAudit(res);
      showToast(
        res.compliant
          ? `Ramp compliant (Max ${res.max_abs_grade_pct}%)`
          : `Ramp flagged: ${res.grade_violations} grade / ${res.radius_violations} turn violations`,
        res.compliant ? 'success' : 'warning'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Ramp audit failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveVertices = async () => {
    if (!selectedString || editVerts.length < 2) return;
    const numericVerts = [];
    for (let i = 0; i < editVerts.length; i += 1) {
      const row = editVerts[i];
      const parsed = row.map((cell) => {
        if (cell === '' || cell === null || cell === undefined) return NaN;
        return Number(cell);
      });
      if (!parsed.every((n) => Number.isFinite(n))) {
        showToast(`Vertex #${i + 1} has an empty or invalid coordinate.`, 'warning');
        return;
      }
      numericVerts.push(parsed);
    }
    await runStringOp('Vertices updated', () =>
      cadStringAPI.setVertices(selectedString.string_id, numericVerts)
    );
  };

  const siteViews = savedViewsBySite?.[currentSiteId] || [];

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-semibold">CAD Drafting &amp; String Engineering</span>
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

        <div className="flex items-center gap-1.5 text-[11px]">
          <button
            type="button"
            onClick={loadAssets}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]"
          >
            <RefreshCw className="h-3 w-3" /> Refresh ({strings.length})
          </button>
          {currentSiteId && (
            <button
              type="button"
              onClick={async () => {
                try {
                  const filters = layerFilter && layerFilter !== 'ALL' ? { layer: layerFilter } : {};
                  await cadStringAPI.downloadSiteExport(currentSiteId, 'dxf', filters);
                  showToast('Exported CAD Strings (.DXF)', 'success');
                } catch (err) {
                  showToast(
                    err?.response?.data?.detail || err?.message || 'Failed to export CAD strings (.DXF)',
                    'error'
                  );
                }
              }}
              className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]"
            >
              <Download className="h-3 w-3" /> Export DXF
            </button>
          )}
        </div>
      </div>

      {subTab === 'strings' && (
        <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-2.5 p-2.5 overflow-auto">
          {/* Left: String List & Layer Filter */}
          <div className="lg:col-span-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2 flex flex-col min-h-[180px]">
            <div className="flex items-center justify-between gap-1 mb-1.5">
              <span className="font-semibold text-[11px]">Strings ({filteredStrings.length})</span>
              <select
                aria-label="Filter CAD string layer"
                value={layerFilter}
                onChange={(e) => setLayerFilter(e.target.value)}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1 text-[10px]"
              >
                {layers.map((ly) => (
                  <option key={ly} value={ly}>
                    {ly}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex-1 overflow-auto space-y-1">
              {filteredStrings.length === 0 ? (
                <div className="text-[11px] text-[var(--text-muted)] p-3 text-center">
                  No CAD strings in this layer yet.
                </div>
              ) : (
                filteredStrings.map((s) => {
                  const pts = s.vertices || s.vertex_data || [];
                  const active = s.string_id === selectedId;
                  return (
                    <button
                      key={s.string_id}
                      type="button"
                      onClick={() => {
                        setSelectedId(s.string_id);
                        setSelectedEntity({
                          type: 'CAD String',
                          id: s.string_id,
                          label: s.name,
                          data: { ...s, raw_vertices: pts },
                        });
                        if (pts.length > 0) {
                          requestCameraFocus({ mode: 'point', point: pts[0], radius: 900 });
                        }
                      }}
                      className={`w-full rounded border px-2 py-1 text-left transition-colors ${
                        active
                          ? 'border-[var(--accent-primary)] bg-[var(--accent-primary)]/15'
                          : 'border-[var(--border-hairline)]/60 bg-[var(--surface-1)] hover:border-[var(--border-strong)]'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="font-medium truncate text-[11px]">{s.name}</span>
                        <span className="text-[9px] text-[var(--text-muted)] tabular-nums">{pts.length} pts</span>
                      </div>
                      <div className="flex items-center justify-between text-[9px] text-[var(--text-muted)]">
                        <span>{s.layer}</span>
                        <span>{s.is_closed ? 'Closed' : 'Open'} · {s.string_type}</span>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </div>

          {/* Center: Geometry Transform Strip + Metrics & Ramp Audit */}
          <div className="lg:col-span-5 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2.5 space-y-2.5">
            <div className="font-semibold text-[11px] text-[var(--text-muted)] uppercase">
              String Geometry &amp; Surface Drape Operations
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5 text-[11px]">
              <div className="flex items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1">
                <input
                  type="number"
                  aria-label="Offset distance"
                  value={offsetDist}
                  onChange={(e) => setOffsetDist(e.target.value)}
                  className="h-5 w-11 rounded bg-[var(--surface-0)] px-1 tabular-nums"
                />
                <select aria-label="Offset side" value={offsetSide} onChange={(e) => setOffsetSide(e.target.value)} className="h-5 rounded bg-[var(--surface-0)] px-1 text-[10px]">
                  <option value="left">L</option>
                  <option value="right">R</option>
                </select>
                <button type="button" disabled={!selectedString || busy} onClick={() => runStringOp('Parallel Offset', () => cadStringAPI.offset(selectedString.string_id, Number(offsetDist), offsetSide))} className="h-5 flex-1 rounded bg-[var(--accent-primary)]/15 px-1 text-[10px] font-medium text-[var(--accent-primary)] hover:bg-[var(--accent-primary)] hover:text-white disabled:opacity-40">
                  Offset
                </button>
              </div>

              <div className="flex items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1">
                <input
                  type="number"
                  aria-label="Fillet radius"
                  value={filletRadius}
                  onChange={(e) => setFilletRadius(e.target.value)}
                  className="h-5 w-11 rounded bg-[var(--surface-0)] px-1 tabular-nums"
                />
                <button type="button" disabled={!selectedString || busy} onClick={() => runStringOp('Corner Fillet', () => cadStringAPI.fillet(selectedString.string_id, Number(filletRadius), 4))} className="h-5 flex-1 rounded bg-[var(--surface-2)] px-1 text-[10px] hover:bg-[var(--surface-3)] disabled:opacity-40">
                  Fillet (m)
                </button>
              </div>

              <div className="flex items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1">
                <input
                  type="number"
                  aria-label="Densify max segment"
                  value={densifySeg}
                  onChange={(e) => setDensifySeg(e.target.value)}
                  className="h-5 w-11 rounded bg-[var(--surface-0)] px-1 tabular-nums"
                />
                <button type="button" disabled={!selectedString || busy} onClick={() => runStringOp('Densify String', () => cadStringAPI.densify(selectedString.string_id, Number(densifySeg)))} className="h-5 flex-1 rounded bg-[var(--surface-2)] px-1 text-[10px] hover:bg-[var(--surface-3)] disabled:opacity-40">
                  Densify
                </button>
              </div>

              <div className="flex items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1">
                <input
                  type="number"
                  aria-label="Simplify tolerance"
                  value={simplifyTol}
                  onChange={(e) => setSimplifyTol(e.target.value)}
                  className="h-5 w-11 rounded bg-[var(--surface-0)] px-1 tabular-nums"
                />
                <button type="button" disabled={!selectedString || busy} onClick={() => runStringOp('Simplify String', () => cadStringAPI.simplify(selectedString.string_id, Number(simplifyTol)))} className="h-5 flex-1 rounded bg-[var(--surface-2)] px-1 text-[10px] hover:bg-[var(--surface-3)] disabled:opacity-40">
                  Simplify
                </button>
              </div>

              <button type="button" disabled={!selectedString || busy} onClick={() => runStringOp('Smooth String', () => cadStringAPI.smooth(selectedString.string_id, 0.5))} className="h-7 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2 text-[11px] hover:bg-[var(--surface-2)] disabled:opacity-40">
                Smooth Curve
              </button>

              <button type="button" disabled={!selectedString || busy} onClick={() => runStringOp(selectedString.is_closed ? 'Open String' : 'Close String', () => (selectedString.is_closed ? cadStringAPI.open(selectedString.string_id) : cadStringAPI.close(selectedString.string_id)))} className="h-7 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2 text-[11px] hover:bg-[var(--surface-2)] disabled:opacity-40">
                {selectedString?.is_closed ? 'Open String' : 'Close Polygon'}
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <select
                aria-label="Surface for draping"
                value={drapeSurfaceId}
                onChange={(e) => setDrapeSurfaceId(e.target.value)}
                className="h-6 flex-1 min-w-[140px] rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5"
              >
                {surfaces.length === 0 ? <option value="">No surfaces available</option> : surfaces.map((sf) => (
                  <option key={sf.surface_id} value={sf.surface_id}>{sf.name}</option>
                ))}
              </select>
              <button
                type="button"
                disabled={!selectedString || !drapeSurfaceId || busy}
                onClick={() => runStringOp('Drape onto TIN Surface', () => cadStringAPI.drape(selectedString.string_id, drapeSurfaceId, 0))}
                className="h-6 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white disabled:opacity-40"
              >
                Drape to DTM
              </button>
              <button
                type="button"
                disabled={!selectedString || busy}
                onClick={() => runStringOp('Reverse Direction', () => cadStringAPI.reverse(selectedString.string_id))}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 disabled:opacity-40"
              >
                Reverse
              </button>
            </div>

            {/* Polygon Boolean Operations (2D Footprint Union / Intersect / Subtract) */}
            <div className="flex flex-wrap items-center gap-1.5 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5 text-[10px]">
              <span className="font-semibold text-[var(--text-muted)]">Boolean B:</span>
              <select
                aria-label="Boolean target string B"
                value={targetBoolId}
                onChange={(e) => setTargetBoolId(e.target.value)}
                className="h-6 flex-1 min-w-[120px] rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[10px]"
              >
                {otherStrings.length === 0 ? (
                  <option value="">Need ≥2 strings</option>
                ) : (
                  otherStrings.map((s) => (
                    <option key={s.string_id} value={s.string_id}>
                      {s.name}
                    </option>
                  ))
                )}
              </select>
              <button
                type="button"
                disabled={!selectedString || !targetBoolId || busy}
                onClick={() => handleBooleanOp('union')}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 font-medium hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                Union
              </button>
              <button
                type="button"
                disabled={!selectedString || !targetBoolId || busy}
                onClick={() => handleBooleanOp('intersection')}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 font-medium hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                Intersect
              </button>
              <button
                type="button"
                disabled={!selectedString || !targetBoolId || busy}
                onClick={() => handleBooleanOp('difference')}
                className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 font-medium hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                Subtract
              </button>
            </div>

            {/* String Geometry Metrics & Haul Ramp Audit */}
            {metrics && (
              <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-2 space-y-1.5 tabular-nums">
                <div className="grid grid-cols-3 gap-2 text-[11px]">
                  <div><span className="text-[9px] text-[var(--text-muted)] block">3D Length</span><strong>{metrics.length_3d_m.toLocaleString()} m</strong></div>
                  <div><span className="text-[9px] text-[var(--text-muted)] block">Enclosed Area</span><strong>{metrics.area_ha} ha</strong></div>
                  <div>
                    <span className="text-[9px] text-[var(--text-muted)] block">Grade Range</span>
                    <strong className={metrics.grade_compliant ? 'text-emerald-400' : 'text-amber-400'}>
                      {metrics.min_grade_pct}% .. {metrics.max_grade_pct}%
                    </strong>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-[var(--border-hairline)]/60">
                  <label className="flex items-center gap-1 text-[10px]">Max Gr%:
                    <input type="number" value={maxGradePct} onChange={(e) => setMaxGradePct(e.target.value)} className="h-5 w-11 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1" />
                  </label>
                  <label className="flex items-center gap-1 text-[10px]">Min Turn m:
                    <input type="number" value={minTurnRadius} onChange={(e) => setMinTurnRadius(e.target.value)} className="h-5 w-11 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1" />
                  </label>
                  <button type="button" onClick={handleAuditRamp} disabled={busy} className="inline-flex h-5 items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-2 text-[10px] font-medium text-emerald-300">
                    <CheckCircle2 className="h-3 w-3" /> Audit Ramp
                  </button>
                  {rampAudit && (
                    <span className="text-[10px] ml-auto">
                      {rampAudit.compliant ? 'PASS' : `${rampAudit.grade_violations}G/${rampAudit.radius_violations}R flags`} · ΔZ {rampAudit.elevation_change_m}m
                    </span>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Right: Precision Vertex Editor Table */}
          <div className="lg:col-span-4 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2 flex flex-col min-h-[180px]">
            <div className="flex items-center justify-between gap-1 mb-1.5">
              <span className="font-semibold text-[11px]">Vertex Coordinate Table ({editVerts.length})</span>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={!selectedString}
                  onClick={() => {
                    const last = editVerts[editVerts.length - 1] || ['0', '0', '0'];
                    const nextX = Number.isFinite(Number(last[0])) ? Number(last[0]) + 50 : 50;
                    const next = [...editVerts, [String(nextX), String(last[1] ?? '0'), String(last[2] ?? '0')]];
                    setEditVerts(next);
                    setVertPage(Math.floor((next.length - 1) / VERT_PAGE_SIZE));
                  }}
                  className="inline-flex h-5 items-center gap-0.5 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-1.5 text-[10px]"
                >
                  <Plus className="h-2.5 w-2.5" /> Pt
                </button>
                <button
                  type="button"
                  disabled={!selectedString || editVerts.length < 2 || busy}
                  onClick={handleSaveVertices}
                  className="inline-flex h-5 items-center gap-1 rounded bg-[var(--accent-primary)] px-2 text-[10px] font-medium text-white disabled:opacity-40"
                >
                  <Save className="h-2.5 w-2.5" /> Save Coords
                </button>
              </div>
            </div>
            {editVerts.length > VERT_PAGE_SIZE && (
              <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-1.5 py-1 text-[10px] text-[var(--text-secondary)]">
                <span>
                  Showing {vertPage * VERT_PAGE_SIZE + 1}–{Math.min(editVerts.length, (vertPage + 1) * VERT_PAGE_SIZE)} of {editVerts.length}
                </span>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    disabled={vertPage <= 0}
                    onClick={() => setVertPage((p) => Math.max(0, p - 1))}
                    className="rounded border border-[var(--border-hairline)] px-1.5 py-0.5 disabled:opacity-40"
                  >
                    Prev
                  </button>
                  <button
                    type="button"
                    disabled={(vertPage + 1) * VERT_PAGE_SIZE >= editVerts.length}
                    onClick={() => setVertPage((p) => p + 1)}
                    className="rounded border border-[var(--border-hairline)] px-1.5 py-0.5 disabled:opacity-40"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
            <div className="flex-1 overflow-auto">
              <table className="w-full text-left text-[10px] tabular-nums">
                <thead className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                  <tr><th className="py-1 px-1">#</th><th className="py-1 px-1">Easting (X)</th><th className="py-1 px-1">Northing (Y)</th><th className="py-1 px-1">Elev (Z)</th></tr>
                </thead>
                <tbody>
                  {editVerts
                    .slice(vertPage * VERT_PAGE_SIZE, (vertPage + 1) * VERT_PAGE_SIZE)
                    .map((pt, localIdx) => {
                      const globalIdx = vertPage * VERT_PAGE_SIZE + localIdx;
                      return (
                        <tr key={globalIdx} className="border-b border-[var(--border-hairline)]/40">
                          <td className="py-0.5 px-1 text-[var(--text-muted)]">{globalIdx + 1}</td>
                          {[0, 1, 2].map((ax) => (
                            <td key={ax} className="py-0.5 px-0.5">
                              <input
                                type="number"
                                step="0.1"
                                value={pt[ax]}
                                onChange={(e) => {
                                  const next = [...editVerts];
                                  const row = [...next[globalIdx]];
                                  row[ax] = e.target.value;
                                  next[globalIdx] = row;
                                  setEditVerts(next);
                                }}
                                className="h-5 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1 text-[10px]"
                              />
                            </td>
                          ))}
                        </tr>
                      );
                    })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {subTab === 'views' && (
        <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-2 gap-3 p-3 overflow-auto">
          {/* Saved 3D Engineering Views */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-3 space-y-2.5">
            <div className="flex items-center gap-1.5 font-semibold text-[11px]">
              <Compass className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
              Saved 3D Inspection Viewpoints
            </div>
            <div className="flex items-center gap-1.5">
              <input
                value={newViewName}
                onChange={(e) => setNewViewName(e.target.value)}
                placeholder="Viewpoint name…"
                className="h-7 flex-1 rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-2 text-xs"
              />
              <button
                type="button"
                disabled={!currentSiteId || !newViewName.trim()}
                onClick={() => {
                  saveCameraView(currentSiteId, {
                    name: newViewName.trim(),
                    cameraPreset,
                    viewMode,
                    verticalExaggeration,
                  });
                  showToast(`Saved 3D view "${newViewName.trim()}"`, 'success');
                }}
                className="inline-flex h-7 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white disabled:opacity-40"
              >
                <Save className="h-3 w-3" /> Bookmark Current View
              </button>
            </div>
            <div className="space-y-1.5">
              {siteViews.length === 0 ? (
                <div className="text-[11px] text-[var(--text-muted)] py-3 text-center">
                  No saved camera views yet.
                </div>
              ) : (
                siteViews.map((v) => (
                  <div key={v.id} className="flex items-center justify-between rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2.5 py-1.5">
                    <div>
                      <div className="font-medium text-[11px]">{v.name}</div>
                      <div className="text-[10px] text-[var(--text-muted)]">
                        Camera: {v.cameraPreset} · Lens: {v.viewMode} · Z: {v.verticalExaggeration}×
                      </div>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => {
                          setCameraPreset(v.cameraPreset || 'iso');
                          setViewMode(v.viewMode || 'pit');
                          setVerticalExaggeration(v.verticalExaggeration || 3);
                        }}
                        className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] px-2 text-[10px] hover:bg-[var(--surface-2)]"
                      >
                        <Eye className="h-3 w-3" /> Apply
                      </button>
                      <button
                        type="button"
                        onClick={() => deleteCameraView(currentSiteId, v.id)}
                        className="inline-flex h-6 items-center rounded border border-[var(--border-hairline)] px-1.5 text-[var(--status-err)] hover:bg-rose-500/10"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Interactive 3D Section Clip Box */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-3 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 font-semibold text-[11px]">
                <Scissors className="h-3.5 w-3.5 text-amber-400" /> Interactive 3D Section Clip Box
              </span>
              <label className="inline-flex items-center gap-1.5 text-[11px] cursor-pointer">
                <input
                  type="checkbox"
                  checked={clippingBox.enabled}
                  onChange={(e) => setClippingBox({ enabled: e.target.checked })}
                  className="accent-[var(--accent-primary)]"
                />
                Enable 3D Slice Corridor
              </label>
            </div>
            <div className="grid grid-cols-3 gap-2 text-[11px]">
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--text-muted)] block">Corridor Axis</span>
                <select
                  value={clippingBox.mode}
                  onChange={(e) => setClippingBox({ mode: e.target.value })}
                  className="h-7 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2"
                >
                  <option value="ew">East-West Swath</option>
                  <option value="ns">North-South Swath</option>
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--text-muted)] block">Position ({clippingBox.positionPct}%)</span>
                <input
                  type="range"
                  min={5}
                  max={95}
                  value={clippingBox.positionPct}
                  onChange={(e) => setClippingBox({ positionPct: Number(e.target.value) })}
                  className="w-full accent-[var(--accent-primary)]"
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--text-muted)] block">Corridor Width (m)</span>
                <input
                  type="number"
                  min={40}
                  max={2500}
                  value={clippingBox.thicknessM}
                  onChange={(e) => setClippingBox({ thicknessM: Number(e.target.value) })}
                  className="h-7 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2 tabular-nums"
                />
              </label>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
