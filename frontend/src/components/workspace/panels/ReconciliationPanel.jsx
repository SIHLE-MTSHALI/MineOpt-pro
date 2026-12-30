import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  Scale,
  Shovel,
  Upload,
} from 'lucide-react';
import {
  flowAPI,
  reconciliationAPI,
  surfaceAPI,
} from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { useAsyncContextGuard } from '../../../hooks/useAsyncContextGuard';

export default function ReconciliationPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);

  const [kpis, setKpis] = useState(null);
  const [surfaces, setSurfaces] = useState([]);
  const [stockpiles, setStockpiles] = useState([]);
  const [selectedSurfaceId, setSelectedSurfaceId] = useState('');
  const [density, setDensity] = useState(1.45);
  const [adjNodeId, setAdjNodeId] = useState('');
  const [adjTonnes, setAdjTonnes] = useState('');
  const [adjReason, setAdjReason] = useState('Monthly drone volume survey');
  const [loading, setLoading] = useState(false);
  const asyncGuard = useAsyncContextGuard(`${currentSiteId || ''}::${activeScheduleVersionId || ''}`);

  const refresh = useCallback(async (expectedSite = currentSiteId, expectedVersion = activeScheduleVersionId) => {
    if (!expectedSite) {
      asyncGuard.abort('refresh');
      setLoading(false);
      return;
    }
    const tok = asyncGuard.begin('refresh');
    setLoading(true);
    try {
      const [kpiRes, surfRes, netRes] = await Promise.allSettled([
        reconciliationAPI.getKpis(expectedSite, expectedVersion),
        surfaceAPI?.listBySite ? surfaceAPI.listBySite(expectedSite) : Promise.resolve([]),
        flowAPI?.listNetworks ? flowAPI.listNetworks(expectedSite) : Promise.resolve([]),
      ]);
      if (!asyncGuard.isCurrent(tok)) return;
      if (kpiRes.status === 'fulfilled') setKpis(kpiRes.value);
      else setKpis(null);
      if (surfRes.status === 'fulfilled' && Array.isArray(surfRes.value)) {
        const list = surfRes.value;
        setSurfaces(list);
        setSelectedSurfaceId((prev) => (list.some((s) => s.surface_id === prev) ? prev : (list[0]?.surface_id || '')));
      } else {
        setSurfaces([]);
        setSelectedSurfaceId('');
      }
      if (netRes.status === 'fulfilled' && Array.isArray(netRes.value) && netRes.value.length > 0) {
        const netFull = await flowAPI.getNetworkFull(netRes.value[0].network_id).catch(() => null);
        if (!asyncGuard.isCurrent(tok)) return;
        const sps = (netFull?.nodes || []).filter((n) =>
          (n.node_type || '').toLowerCase().includes('stockpile')
        );
        setStockpiles(sps);
        setAdjNodeId((prev) => (sps.some((s) => s.node_id === prev) ? prev : (sps[0]?.node_id || '')));
      } else {
        setStockpiles([]);
        setAdjNodeId('');
      }
    } finally {
      if (asyncGuard.isCurrent(tok)) setLoading(false);
    }
  }, [currentSiteId, activeScheduleVersionId, asyncGuard.begin, asyncGuard.isCurrent, asyncGuard.abort]);

  useEffect(() => {
    setLoading(false);
    setKpis(null);
    setSurfaces([]);
    setStockpiles([]);
    setSelectedSurfaceId('');
    setAdjNodeId('');
    setAdjTonnes('');
    refresh(currentSiteId, activeScheduleVersionId);
  }, [currentSiteId, activeScheduleVersionId, refresh]);

  const handleSurveyDeplete = async () => {
    if (!currentSiteId || !selectedSurfaceId) {
      showToast('Select a surveyed DTM surface first', 'error');
      return;
    }
    const reqSite = currentSiteId;
    const reqVer = activeScheduleVersionId;
    const tok = asyncGuard.begin('survey');
    try {
      const res = await reconciliationAPI.surveyDeplete({
        site_id: reqSite,
        surface_id: selectedSurfaceId,
        density_t_m3: Number(density) || 1.45,
      });
      if (!asyncGuard.isCurrent(tok)) return;
      await refresh(reqSite, reqVer);
      if (!asyncGuard.isCurrent(tok)) return;
      if (bumpSceneRevision) bumpSceneRevision();
      showToast(
        `Survey depleted ${res.blocks_depleted || 0} blocks (${Math.round(res.total_depleted_tonnes || 0).toLocaleString()} t)`,
        'success'
      );
    } catch (err) {
      if (!asyncGuard.isCurrent(tok)) return;
      showToast(err?.response?.data?.detail || 'Survey depletion failed', 'error');
    }
  };

  const handleActualsUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file || !currentSiteId) return;
    const reqSite = currentSiteId;
    const reqVer = activeScheduleVersionId;
    const tok = asyncGuard.begin('actuals');
    try {
      const fd = new FormData();
      fd.append('file', file);
      const res = await reconciliationAPI.importActualsCsv(reqSite, fd);
      if (!asyncGuard.isCurrent(tok)) return;
      await refresh(reqSite, reqVer);
      if (!asyncGuard.isCurrent(tok)) return;
      showToast(`Imported ${res.records_imported || 0} operational actual records`, 'success');
    } catch (err) {
      if (!asyncGuard.isCurrent(tok)) return;
      showToast(err?.response?.data?.detail || 'Actuals CSV import failed', 'error');
    } finally {
      e.target.value = '';
    }
  };

  const handleStockpileAdjust = async (e) => {
    e.preventDefault();
    if (!adjNodeId || adjTonnes === '') return;
    const reqSite = currentSiteId;
    const reqVer = activeScheduleVersionId;
    const tok = asyncGuard.begin('stockpile');
    try {
      const res = await reconciliationAPI.adjustStockpile({
        node_id: adjNodeId,
        surveyed_tonnes: Number(adjTonnes),
        reason: adjReason || 'Survey volume adjustment',
      });
      if (!asyncGuard.isCurrent(tok)) return;
      setAdjTonnes('');
      await refresh(reqSite, reqVer);
      if (!asyncGuard.isCurrent(tok)) return;
      showToast(
        `Adjusted ${res.node_name} (${res.delta_tonnes >= 0 ? '+' : ''}${res.delta_tonnes} t)`,
        'success'
      );
    } catch (err) {
      if (!asyncGuard.isCurrent(tok)) return;
      showToast(err?.response?.data?.detail || 'Stockpile adjustment failed', 'error');
    }
  };

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <Scale className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">Planned-vs-Actual Reconciliation &amp; Survey Depletion</span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Survey DTM surface"
            value={selectedSurfaceId}
            onChange={(e) => setSelectedSurfaceId(e.target.value)}
            className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 text-[11px]"
          >
            {surfaces.length === 0 ? (
              <option value="">No survey surfaces</option>
            ) : (
              surfaces.map((s) => (
                <option key={s.surface_id} value={s.surface_id}>
                  {s.name} ({s.surface_type})
                </option>
              ))
            )}
          </select>
          <input
            type="number"
            step="0.05"
            aria-label="In-situ SG"
            value={density}
            onChange={(e) => setDensity(e.target.value)}
            title="Cut density (t/m³)"
            className="h-6 w-14 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-right text-[11px] tabular-nums"
          />
          <button
            type="button"
            onClick={handleSurveyDeplete}
            disabled={!selectedSurfaceId}
            className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
          >
            <Shovel className="h-3 w-3" /> Survey Auto-Deplete
          </button>

          <label className="inline-flex h-6 cursor-pointer items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]">
            <Upload className="h-3 w-3 text-[var(--accent-primary)]" />
            <span>Import Actuals CSV</span>
            <input type="file" accept=".csv" onChange={handleActualsUpload} className="hidden" />
          </label>
        </div>
      </div>

      {/* F1 / F2 / F3 KPI Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-3 py-2 text-[11px] tabular-nums">
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2.5 py-1.5">
          <div className="text-[10px] text-[var(--text-muted)]">F1 (Model → Mine)</div>
          <div className="text-sm font-semibold text-sky-400">
            {kpis?.f1_model_to_mine != null ? `${(kpis.f1_model_to_mine * 100).toFixed(1)}%` : '—'}
          </div>
        </div>
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2.5 py-1.5">
          <div className="text-[10px] text-[var(--text-muted)]">F2 (Mine → Plant)</div>
          <div className="text-sm font-semibold text-amber-400">
            {kpis?.f2_mine_to_plant != null ? `${(kpis.f2_mine_to_plant * 100).toFixed(1)}%` : '—'}
          </div>
        </div>
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2.5 py-1.5">
          <div className="text-[10px] text-[var(--text-muted)]">F3 (Overall Factor)</div>
          <div className="text-sm font-semibold text-emerald-400">
            {kpis?.f3_model_to_plant != null ? `${(kpis.f3_model_to_plant * 100).toFixed(1)}%` : '—'}
          </div>
        </div>
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2.5 py-1.5">
          <div className="text-[10px] text-[var(--text-muted)]">Planned / Mine Actual</div>
          <div className="font-semibold">
            {Math.round(kpis?.planned_tonnes || 0).toLocaleString()} / {Math.round(kpis?.mine_actual_tonnes || 0).toLocaleString()} t
          </div>
        </div>
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2.5 py-1.5">
          <div className="text-[10px] text-[var(--text-muted)]">Spatial Compliance</div>
          <div className="flex items-center gap-1 text-sm font-semibold text-emerald-400">
            <CheckCircle2 className="h-3.5 w-3.5" />
            {kpis?.spatial_compliance_pct != null ? `${kpis.spatial_compliance_pct}%` : '—'}
          </div>
        </div>
      </div>

      {/* Main Content */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-3 gap-3 overflow-auto p-3">
        <div className="lg:col-span-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 flex flex-col">
          <div className="flex items-center justify-between mb-2">
            <span className="font-semibold flex items-center gap-1.5">
              <Activity className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
              Operational Actuals &amp; Survey Log ({kpis?.recent_records?.length || 0})
            </span>
            {loading && <span className="text-[10px] text-[var(--text-muted)]">Refreshing…</span>}
          </div>
          {!kpis?.recent_records?.length ? (
            <div className="flex flex-1 items-center justify-center rounded border border-dashed border-[var(--border-hairline)] p-6 text-center text-[var(--text-muted)]">
              Import weighbridge/plant CSV (`record_date, source_type, area_or_node, tonnes, ash, cv`) or run Survey Auto-Deplete.
            </div>
          ) : (
            <div className="overflow-auto">
              <table className="w-full border-collapse text-left text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                    <th className="py-1 px-2">Source</th>
                    <th className="py-1 px-2">Date</th>
                    <th className="py-1 px-2 text-right">Tonnes</th>
                    <th className="py-1 px-2">Quality</th>
                    <th className="py-1 px-2">Notes</th>
                  </tr>
                </thead>
                <tbody>
                  {kpis.recent_records.map((r) => (
                    <tr key={r.record_id} className="border-b border-[var(--border-hairline)]/60">
                      <td className="py-1 px-2 font-medium capitalize">{r.source_type.replace('_', ' ')}</td>
                      <td className="py-1 px-2 text-[var(--text-secondary)]">
                        {r.record_date ? r.record_date.slice(0, 10) : '—'}
                      </td>
                      <td className="py-1 px-2 text-right font-semibold">
                        {Number(r.actual_tonnes || 0).toLocaleString()} t
                      </td>
                      <td className="py-1 px-2 text-[var(--text-secondary)]">
                        {Object.entries(r.actual_quality_vector || {})
                          .map(([k, v]) => `${k}: ${v}`)
                          .join(' · ') || '—'}
                      </td>
                      <td className="py-1 px-2 text-[var(--text-muted)] truncate max-w-[200px]">
                        {r.notes || '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Audited Stockpile Survey Adjustment */}
        <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 space-y-2.5">
          <div className="font-semibold">Audited Stockpile Survey Adjustment</div>
          <form onSubmit={handleStockpileAdjust} className="space-y-2 text-[11px]">
            <label className="block">
              <span className="text-[var(--text-muted)]">Stockpile Node</span>
              <select
                value={adjNodeId}
                onChange={(e) => setAdjNodeId(e.target.value)}
                className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2"
              >
                {stockpiles.length === 0 ? (
                  <option value="">No stockpile nodes in flow network</option>
                ) : (
                  stockpiles.map((sp) => (
                    <option key={sp.node_id} value={sp.node_id}>
                      {sp.name} (cur: {Math.round(sp.current_inventory || 0).toLocaleString()} t)
                    </option>
                  ))
                )}
              </select>
            </label>
            <label className="block">
              <span className="text-[var(--text-muted)]">Surveyed Tonnes</span>
              <input
                type="number"
                step="10"
                required
                placeholder="e.g. 18500"
                value={adjTonnes}
                onChange={(e) => setAdjTonnes(e.target.value)}
                className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2 tabular-nums"
              />
            </label>
            <label className="block">
              <span className="text-[var(--text-muted)]">Audit Reason</span>
              <input
                type="text"
                required
                value={adjReason}
                onChange={(e) => setAdjReason(e.target.value)}
                className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2"
              />
            </label>
            <button
              type="submit"
              disabled={!adjNodeId || adjTonnes === ''}
              className="w-full h-7 rounded bg-[var(--accent-primary)] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
            >
              Commit Audited Survey Adjustment
            </button>
          </form>

          {kpis?.quality_comparison && (
            <div className="border-t border-[var(--border-hairline)] pt-2 space-y-1 text-[11px] tabular-nums">
              <div className="font-semibold">Plan vs Actual Quality</div>
              <div className="flex justify-between">
                <span className="text-[var(--text-muted)]">Ash % (Plan / Act):</span>
                <span>
                  {kpis.quality_comparison.planned_ash_pct ?? '—'} / {kpis.quality_comparison.actual_ash_pct ?? '—'}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-[var(--text-muted)]">CV MJ/kg (Plan / Act):</span>
                <span>
                  {kpis.quality_comparison.planned_cv_mj_kg ?? '—'} / {kpis.quality_comparison.actual_cv_mj_kg ?? '—'}
                </span>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
