import React, { useEffect, useState } from 'react';
import { Box, Compass, Layers, Play, Plus, Upload } from 'lucide-react';
import { blockModelAPI, boreholeAPI, surfaceAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

export default function GeologyToolsPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);

  const [boreholes, setBoreholes] = useState([]);
  const [models, setModels] = useState([]);
  const [surfaces, setSurfaces] = useState([]);
  const [selectedModelId, setSelectedModelId] = useState('');
  const [qualityField, setQualityField] = useState('Ash');
  const [minCutoff, setMinCutoff] = useState(0);
  const [busy, setBusy] = useState(false);

  const refreshData = () => {
    if (!currentSiteId) return;
    Promise.allSettled([
      boreholeAPI.list(currentSiteId),
      blockModelAPI.listBySite(currentSiteId),
      surfaceAPI.listBySite(currentSiteId),
    ]).then(([bhRes, bmRes, surfRes]) => {
      setBoreholes(bhRes.status === 'fulfilled' && Array.isArray(bhRes.value) ? bhRes.value : []);
      const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
      setModels(bmList);
      if (bmList.length > 0 && !bmList.some((m) => m.model_id === selectedModelId)) {
        setSelectedModelId(bmList[0].model_id);
      }
      setSurfaces(surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : []);
    });
  };

  useEffect(() => {
    if (!currentSiteId) return undefined;
    let cancelled = false;
    Promise.allSettled([
      boreholeAPI.list(currentSiteId),
      blockModelAPI.listBySite(currentSiteId),
      surfaceAPI.listBySite(currentSiteId),
    ]).then(([bhRes, bmRes, surfRes]) => {
      if (cancelled) return;
      setBoreholes(bhRes.status === 'fulfilled' && Array.isArray(bhRes.value) ? bhRes.value : []);
      const bmList = bmRes.status === 'fulfilled' && Array.isArray(bmRes.value) ? bmRes.value : [];
      setModels(bmList);
      if (bmList.length > 0) {
        setSelectedModelId((prev) =>
          bmList.some((m) => m.model_id === prev) ? prev : bmList[0].model_id
        );
      }
      setSurfaces(surfRes.status === 'fulfilled' && Array.isArray(surfRes.value) ? surfRes.value : []);
    });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId]);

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

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <Compass className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">Geology & 3D Block Modeling</span>
          <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
            {activeBoreholes.length} BH · {activeModels.length} Models · {activeSurfaces.length} Surfaces
          </span>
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

      <div className="flex-1 overflow-auto p-3 grid grid-cols-1 md:grid-cols-3 gap-3">
        {/* Estimation & Area Generation */}
        <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5 space-y-2">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
            <Box className="h-3 w-3" /> 3D Kriging & Bench Slicing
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
            Borehole Collars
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
            <Layers className="h-3 w-3" /> TIN Surfaces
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
    </div>
  );
}
