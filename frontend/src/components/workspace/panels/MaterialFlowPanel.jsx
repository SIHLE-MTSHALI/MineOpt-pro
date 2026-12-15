import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Background, Controls, ReactFlow } from '@xyflow/react';
import {
  AlertTriangle,
  CheckCircle2,
  FlaskConical,
  GitBranch,
  Layers,
  Play,
  Plus,
  Settings2,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { flowAPI, washTableAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const SUB_TABS = [
  { id: 'canvas', label: 'Network Canvas' },
  { id: 'washplant', label: 'Wash Plant & Cutpoints' },
  { id: 'stockpiles', label: 'Stockpiles & Blend' },
];

const NODE_BORDER = {
  Source: '#38bdf8',
  SourcePit: '#38bdf8',
  Stockpile: '#f59e0b',
  StagedStockpile: '#f59e0b',
  WashPlant: '#a855f7',
  CHPP: '#a855f7',
  ProductSink: '#10b981',
  Destination: '#10b981',
  Loadout: '#10b981',
  Dump: '#64748b',
};

export default function MaterialFlowPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);

  const [networks, setNetworks] = useState([]);
  const [activeNetworkId, setActiveNetworkId] = useState(null);
  const [networkFull, setNetworkFull] = useState(null);
  const [flowResults, setFlowResults] = useState(null);
  const [activeSubTab, setActiveSubTab] = useState('canvas');
  const [optMode, setOptMode] = useState('schedule_locked');
  const [isOptimizing, setIsOptimizing] = useState(false);
  const [lastOptMeta, setLastOptMeta] = useState(null);

  const [showAddForm, setShowAddForm] = useState(false);
  const [newNodeName, setNewNodeName] = useState('');
  const [newNodeType, setNewNodeType] = useState('Stockpile');
  const [selectedArcId, setSelectedArcId] = useState(null);
  const [arcForm, setArcForm] = useState({ capacity: 50000, cost_per_tonne: 1.5, benefit_per_tonne: 0 });
  const [arcObjectives, setArcObjectives] = useState([]);
  const [objField, setObjField] = useState('Ash');
  const [objType, setObjType] = useState('Max');
  const [objVal, setObjVal] = useState('14.0');
  const [washTables, setWashTables] = useState([]);
  const [selectedTableId, setSelectedTableId] = useState('');
  const [washTableDetail, setWashTableDetail] = useState(null);
  const [circuitFeedTonnes, setCircuitFeedTonnes] = useState(12000);
  const [circuitFeedAsh, setCircuitFeedAsh] = useState(24.0);
  const [circuitFeedCv, setCircuitFeedCv] = useState(21.5);
  const [circuitResult, setCircuitResult] = useState(null);

  const refreshResults = useCallback(async (versionId) => {
    if (!versionId || !flowAPI.getFlowResults) return;
    const res = await flowAPI.getFlowResults(versionId).catch(() => null);
    if (res) setFlowResults(res);
  }, []);

  useEffect(() => {
    if (!currentSiteId) return undefined;
    let cancelled = false;
    flowAPI
      .listNetworks(currentSiteId)
      .then((list) => {
        if (cancelled) return;
        const arr = Array.isArray(list) ? list : [];
        setNetworks(arr);
        setActiveNetworkId(arr[0]?.network_id || null);
      })
      .catch(() => {
        if (!cancelled) setNetworks([]);
      });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId]);

  useEffect(() => {
    if (!currentSiteId || !washTableAPI?.listBySite) return undefined;
    let cancelled = false;
    washTableAPI
      .listBySite(currentSiteId)
      .then((res) => {
        if (cancelled) return;
        const list = res?.tables || [];
        setWashTables(list);
        if (list.length > 0 && !selectedTableId) {
          setSelectedTableId(list[0].table_id);
        }
      })
      .catch(() => {
        if (!cancelled) setWashTables([]);
      });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, selectedTableId]);

  useEffect(() => {
    if (!selectedTableId || !washTableAPI?.getTable) return undefined;
    let cancelled = false;
    washTableAPI
      .getTable(selectedTableId)
      .then((tbl) => {
        if (!cancelled) setWashTableDetail(tbl || null);
      })
      .catch(() => {
        if (!cancelled) setWashTableDetail(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedTableId]);

  const visibleNetworks = useMemo(
    () => (currentSiteId ? networks : []),
    [currentSiteId, networks]
  );
  const effectiveNetworkId = currentSiteId ? activeNetworkId : null;

  useEffect(() => {
    if (!effectiveNetworkId) return undefined;
    let cancelled = false;
    flowAPI
      .getNetworkFull(effectiveNetworkId)
      .then((net) => {
        if (!cancelled) setNetworkFull(net || null);
      })
      .catch(() => {
        if (!cancelled) setNetworkFull(null);
      });
    return () => {
      cancelled = true;
    };
  }, [effectiveNetworkId]);

  useEffect(() => {
    if (!activeScheduleVersionId || !flowAPI.getFlowResults) return undefined;
    let cancelled = false;
    flowAPI
      .getFlowResults(activeScheduleVersionId)
      .then((res) => {
        if (!cancelled) setFlowResults(res || null);
      })
      .catch(() => {
        if (!cancelled) setFlowResults(null);
      });
    return () => {
      cancelled = true;
    };
  }, [activeScheduleVersionId]);

  const activeResults = activeScheduleVersionId ? flowResults : null;
  const flowTonnesByArc = useMemo(() => {
    const map = {};
    for (const f of activeResults?.flows || []) {
      map[f.arc_id] = (map[f.arc_id] || 0) + Number(f.tonnes || 0);
    }
    return map;
  }, [activeResults]);

  const rfGraph = useMemo(() => {
    if (!effectiveNetworkId || !networkFull) return { nodes: [], edges: [] };
    const rfNodes = (networkFull.nodes || []).map((n, idx) => ({
      id: n.node_id,
      position: {
        x: typeof n.position_x === 'number' ? n.position_x : (idx % 4) * 210 + 30,
        y: typeof n.position_y === 'number' ? n.position_y : Math.floor(idx / 4) * 110 + 30,
      },
      data: {
        label: `${n.name} (${n.node_type})`,
        raw: n,
      },
      style: {
        background: 'var(--surface-2)',
        color: 'var(--text-primary)',
        border: `1.5px solid ${NODE_BORDER[n.node_type] || 'var(--border-strong)'}`,
        borderRadius: '10px',
        fontSize: '11px',
        padding: '6px 10px',
      },
    }));

    const rfEdges = (networkFull.arcs || []).map((a) => {
      const moved = flowTonnesByArc[a.arc_id];
      const capLabel = a.capacity_tonnes_per_period || a.max_throughput_tph;
      const edgeLabel = moved
        ? `${Math.round(moved).toLocaleString()} t`
        : capLabel
          ? `${capLabel} t/p`
          : undefined;
      return {
        id: a.arc_id,
        source: a.from_node_id,
        target: a.to_node_id,
        label: edgeLabel,
        animated: Boolean(moved && moved > 0),
        style: { stroke: 'var(--accent-primary)' },
      };
    });

    return { nodes: rfNodes, edges: rfEdges };
  }, [effectiveNetworkId, networkFull, flowTonnesByArc]);

  const washOps = useMemo(
    () => activeResults?.wash_plant_operating_points || [],
    [activeResults]
  );
  const invBalances = useMemo(
    () => activeResults?.inventory_balances || [],
    [activeResults]
  );

  const kpis = useMemo(() => {
    const prod =
      lastOptMeta?.total_product_tonnes ??
      washOps.reduce((s, o) => s + Number(o.product_tonnes || 0), 0);
    const rej =
      lastOptMeta?.total_reject_tonnes ??
      washOps.reduce((s, o) => s + Number(o.reject_tonnes || 0), 0);
    const totalFeed = washOps.reduce((s, o) => s + Number(o.feed_tonnes || 0), 0);
    const avgYield =
      totalFeed > 0
        ? Math.round(
            (washOps.reduce((s, o) => s + Number(o.product_tonnes || 0), 0) / totalFeed) *
              1000
          ) / 10
        : 0;
    const massErr = lastOptMeta?.mass_balance_error_tonnes ?? 0.0;
    return {
      productTonnes: Math.round(prod),
      rejectTonnes: Math.round(rej),
      avgYield,
      massErr,
    };
  }, [lastOptMeta, washOps]);

  const handleOptimizeFlow = async () => {
    if (!currentSiteId || !activeScheduleVersionId) {
      showToast('Select a site and active schedule version first', 'error');
      return;
    }
    setIsOptimizing(true);
    try {
      const out = await flowAPI.optimizeFlow({
        site_id: currentSiteId,
        schedule_version_id: activeScheduleVersionId,
        network_id: effectiveNetworkId || undefined,
        mode: optMode,
      });
      setLastOptMeta(out);
      await refreshResults(activeScheduleVersionId);
      if (bumpSceneRevision) bumpSceneRevision();
      showToast(
        `Flow & CHPP optimized: ${Math.round(out.total_product_tonnes || 0).toLocaleString()} t product (mass error ${(out.mass_balance_error_tonnes ?? 0).toFixed(4)} t)`,
        out.success ? 'success' : 'warning'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Flow optimization failed', 'error');
    } finally {
      setIsOptimizing(false);
    }
  };

  const handleAddNode = async (e) => {
    e.preventDefault();
    if (!effectiveNetworkId || !newNodeName.trim() || !flowAPI.addNode) return;
    try {
      await flowAPI.addNode(effectiveNetworkId, {
        name: newNodeName.trim(),
        node_type: newNodeType,
        position_x: 120 + rfGraph.nodes.length * 40,
        position_y: 120,
      });
      setNewNodeName('');
      setShowAddForm(false);
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      setNetworkFull(refreshed);
      showToast('Added flow node', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to add node', 'error');
    }
  };

  const handleConnect = async (params) => {
    if (!effectiveNetworkId || !flowAPI?.createArc || !params.source || !params.target) return;
    try {
      await flowAPI.createArc(effectiveNetworkId, {
        from_node_id: params.source,
        to_node_id: params.target,
        capacity_tonnes_per_period: 50000,
        cost_per_tonne: 1.5,
      });
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      setNetworkFull(refreshed);
      showToast('Created material flow arc', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to connect nodes', 'error');
    }
  };

  const handleSelectEdge = async (_, edge) => {
    setSelectedArcId(edge.id);
    const arcObj = (networkFull?.arcs || []).find((a) => a.arc_id === edge.id);
    if (arcObj) {
      setArcForm({
        capacity: arcObj.capacity_tonnes_per_period ?? arcObj.max_throughput_tph ?? 50000,
        cost_per_tonne: arcObj.cost_per_tonne ?? 0,
        benefit_per_tonne: arcObj.benefit_per_tonne ?? 0,
      });
    }
    if (flowAPI?.getArcObjectives) {
      const objs = await flowAPI.getArcObjectives(edge.id).catch(() => []);
      setArcObjectives(Array.isArray(objs) ? objs : []);
    }
  };

  const handleSaveArc = async () => {
    if (!selectedArcId || !flowAPI?.updateArc) return;
    try {
      await flowAPI.updateArc(selectedArcId, {
        capacity_tonnes_per_period: Number(arcForm.capacity) || 0,
        cost_per_tonne: Number(arcForm.cost_per_tonne) || 0,
        benefit_per_tonne: Number(arcForm.benefit_per_tonne) || 0,
      });
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      setNetworkFull(refreshed);
      showToast('Updated flow arc limits & costs', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to update arc', 'error');
    }
  };

  const handleDeleteArc = async () => {
    if (!selectedArcId || !flowAPI?.deleteArc) return;
    try {
      await flowAPI.deleteArc(selectedArcId);
      setSelectedArcId(null);
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      setNetworkFull(refreshed);
      showToast('Deleted flow arc', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to delete arc', 'error');
    }
  };

  const handleAddObjective = async (e) => {
    e.preventDefault();
    if (!selectedArcId || !flowAPI?.addArcObjective) return;
    try {
      const val = Number(objVal);
      const payload = {
        quality_field_id: objField,
        objective_type: objType,
        softness: 'Hard',
        hard_constraint: true,
        ...(objType === 'Max' ? { max_value: val } : { min_value: val }),
      };
      const created = await flowAPI.addArcObjective(selectedArcId, payload);
      setArcObjectives((prev) => [...prev, created]);
      showToast(`Added ${objType} ${objField} contract spec`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to add objective', 'error');
    }
  };

  const handleDeleteObjective = async (objectiveId) => {
    if (!flowAPI?.deleteObjective) return;
    try {
      await flowAPI.deleteObjective(objectiveId);
      setArcObjectives((prev) => prev.filter((o) => o.objective_id !== objectiveId));
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to delete objective', 'error');
    }
  };

  const handleUploadFloatSinkCsv = async (e) => {
    const file = e.target.files?.[0];
    if (!file || !currentSiteId) return;
    try {
      let targetTableId = selectedTableId;
      if (!targetTableId && washTableAPI?.createTable) {
        const created = await washTableAPI.createTable({
          site_id: currentSiteId,
          table_name: file.name.replace(/\.csv$/i, ''),
          table_type: 'Cumulative',
        });
        targetTableId = created.table_id;
        const listRes = await washTableAPI.listBySite(currentSiteId);
        setWashTables(listRes?.tables || []);
        setSelectedTableId(targetTableId);
      }
      if (!targetTableId || !washTableAPI?.importCsv) return;
      const fd = new FormData();
      fd.append('file', file);
      const res = await washTableAPI.importCsv(targetTableId, fd);
      const tbl = await washTableAPI.getTable(targetTableId);
      setWashTableDetail(tbl);
      showToast(`Imported ${res.rows_imported} float-sink rows`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Float-sink CSV import failed', 'error');
    } finally {
      e.target.value = '';
    }
  };

  const handleSimulateCircuit = async () => {
    if (!flowAPI?.simulateCircuit) return;
    try {
      const res = await flowAPI.simulateCircuit({
        feed_tonnes: Number(circuitFeedTonnes) || 10000,
        feed_ash: Number(circuitFeedAsh) || 24.0,
        feed_cv: Number(circuitFeedCv) || 21.5,
        wash_table_id: selectedTableId || undefined,
      });
      setCircuitResult(res);
      showToast(
        `CHPP Circuit: ${res.overall_dry_yield_pct}% dry yield · Ash ${res.blended_product_ash_pct}%`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Circuit simulation failed', 'error');
    }
  };

  const massBalanced = kpis.massErr < 1.0;

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Header Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <GitBranch className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">Material Flow &amp; CHPP Network</span>
          <select
            aria-label="Flow network"
            value={effectiveNetworkId || ''}
            onChange={(e) => setActiveNetworkId(e.target.value)}
            className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 text-xs"
          >
            {visibleNetworks.length === 0 ? (
              <option value="">No flow networks</option>
            ) : (
              visibleNetworks.map((n) => (
                <option key={n.network_id} value={n.network_id}>
                  {n.name}
                </option>
              ))
            )}
          </select>

          <div className="ml-1 flex items-center gap-0.5 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-0)] p-0.5">
            {SUB_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setActiveSubTab(t.id)}
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                  activeSubTab === t.id
                    ? 'bg-[var(--accent-primary)] text-white'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          {effectiveNetworkId && activeSubTab === 'canvas' && (
            <button
              type="button"
              onClick={() => setShowAddForm((v) => !v)}
              className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]"
            >
              <Plus className="h-3 w-3" /> Add Node
            </button>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <select
            aria-label="Flow optimization mode"
            value={optMode}
            onChange={(e) => setOptMode(e.target.value)}
            className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
          >
            <option value="schedule_locked">Schedule-Locked</option>
            <option value="co_optimized">Co-Optimized</option>
          </select>

          <button
            type="button"
            onClick={handleOptimizeFlow}
            disabled={!activeScheduleVersionId || isOptimizing}
            className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
          >
            <Play className="h-3 w-3" />
            <span>{isOptimizing ? 'Optimizing…' : 'Optimize Flow & CHPP'}</span>
          </button>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="flex items-center gap-4 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-3 py-1 text-[11px] tabular-nums">
        <span className="text-emerald-400">
          Product: <strong>{kpis.productTonnes.toLocaleString()} t</strong>
        </span>
        <span className="text-amber-400">
          CHPP Reject: <strong>{kpis.rejectTonnes.toLocaleString()} t</strong>
        </span>
        <span className="flex items-center gap-1 text-[var(--text-secondary)]">
          <FlaskConical className="h-3 w-3" /> Avg Yield:{' '}
          <strong className="text-[var(--text-primary)]">{kpis.avgYield}%</strong>
        </span>
        <span
          className={`flex items-center gap-1 ${
            massBalanced ? 'text-emerald-400' : 'text-rose-400'
          }`}
        >
          {massBalanced ? (
            <CheckCircle2 className="h-3 w-3" />
          ) : (
            <AlertTriangle className="h-3 w-3" />
          )}{' '}
          Mass Balance Δ: <strong>{kpis.massErr.toFixed(4)} t</strong>
        </span>
        <span className="ml-auto text-[var(--text-muted)]">
          {rfGraph.nodes.length} nodes · {rfGraph.edges.length} arcs
        </span>
      </div>

      {/* Tab Content */}
      <div className="flex-1 min-h-0 flex flex-col">
        {activeSubTab === 'canvas' && (
          <>
            {showAddForm && effectiveNetworkId && (
              <form
                onSubmit={handleAddNode}
                className="flex items-center gap-2 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/40 px-3 py-1"
              >
                <input
                  type="text"
                  placeholder="New node name…"
                  value={newNodeName}
                  onChange={(e) => setNewNodeName(e.target.value)}
                  className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 text-[11px]"
                />
                <select
                  value={newNodeType}
                  onChange={(e) => setNewNodeType(e.target.value)}
                  className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 text-[11px]"
                >
                  <option value="Source">Source</option>
                  <option value="Stockpile">Stockpile</option>
                  <option value="WashPlant">WashPlant</option>
                  <option value="ProductSink">ProductSink</option>
                  <option value="Dump">Dump</option>
                </select>
                <button
                  type="submit"
                  className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2 text-[11px] font-medium text-white"
                >
                  Save Node
                </button>
              </form>
            )}
            <div className="flex-1 min-h-[140px] flex">
              <div className="flex-1 min-w-0">
                {rfGraph.nodes.length === 0 ? (
                  <div className="flex h-full items-center justify-center text-[var(--text-muted)]">
                    No flow network nodes configured for this site yet.
                  </div>
                ) : (
                  <ReactFlow
                    nodes={rfGraph.nodes}
                    edges={rfGraph.edges}
                    fitView
                    fitViewOptions={{ padding: 0.2 }}
                    minZoom={0.25}
                    onConnect={handleConnect}
                    onEdgeClick={handleSelectEdge}
                    onNodeClick={(_, node) =>
                      setSelectedEntity({
                        type: 'Flow Node',
                        id: node.id,
                        label: node.data.label,
                        data: node.data.raw || {},
                      })
                    }
                  >
                    <Background gap={20} size={1} color="var(--border-hairline)" />
                    <Controls showInteractive={false} />
                  </ReactFlow>
                )}
              </div>

              {selectedArcId && (
                <aside className="w-72 border-l border-[var(--border-hairline)] bg-[var(--surface-0)]/80 p-2.5 overflow-y-auto space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold flex items-center gap-1">
                      <Settings2 className="h-3.5 w-3.5 text-[var(--accent-primary)]" /> Arc Inspector
                    </span>
                    <button type="button" onClick={() => setSelectedArcId(null)} className="p-0.5 hover:bg-[var(--surface-2)] rounded">
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <div className="space-y-1.5 text-[11px]">
                    <label className="block">
                      <span className="text-[var(--text-muted)]">Capacity (t/period)</span>
                      <input
                        type="number"
                        value={arcForm.capacity}
                        onChange={(e) => setArcForm((p) => ({ ...p, capacity: e.target.value }))}
                        className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2 tabular-nums"
                      />
                    </label>
                    <div className="grid grid-cols-2 gap-1.5">
                      <label className="block">
                        <span className="text-[var(--text-muted)]">Cost ($/t)</span>
                        <input
                          type="number"
                          step="0.1"
                          value={arcForm.cost_per_tonne}
                          onChange={(e) => setArcForm((p) => ({ ...p, cost_per_tonne: e.target.value }))}
                          className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2 tabular-nums"
                        />
                      </label>
                      <label className="block">
                        <span className="text-[var(--text-muted)]">Benefit ($/t)</span>
                        <input
                          type="number"
                          step="0.1"
                          value={arcForm.benefit_per_tonne}
                          onChange={(e) => setArcForm((p) => ({ ...p, benefit_per_tonne: e.target.value }))}
                          className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2 tabular-nums"
                        />
                      </label>
                    </div>
                    <div className="flex gap-1.5 pt-1">
                      <button type="button" onClick={handleSaveArc} className="flex-1 h-6 rounded bg-[var(--accent-primary)] text-white font-medium">
                        Save Arc
                      </button>
                      <button type="button" onClick={handleDeleteArc} className="h-6 px-2 rounded border border-rose-500/40 text-rose-400">
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>

                  <div className="border-t border-[var(--border-hairline)] pt-2 space-y-2">
                    <div className="font-semibold text-[11px]">Blend Quality Contracts</div>
                    {arcObjectives.map((obj) => (
                      <div key={obj.objective_id} className="flex items-center justify-between rounded bg-[var(--surface-2)] px-2 py-1 text-[10px]">
                        <span>
                          {obj.quality_field_id} {obj.max_value != null ? `≤ ${obj.max_value}` : `≥ ${obj.min_value}`}
                        </span>
                        <button type="button" onClick={() => handleDeleteObjective(obj.objective_id)} className="text-rose-400">
                          <Trash2 className="h-2.5 w-2.5" />
                        </button>
                      </div>
                    ))}
                    <form onSubmit={handleAddObjective} className="grid grid-cols-3 gap-1 text-[10px]">
                      <input value={objField} onChange={(e) => setObjField(e.target.value)} className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1" />
                      <select value={objType} onChange={(e) => setObjType(e.target.value)} className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1">
                        <option value="Max">Max</option>
                        <option value="Min">Min</option>
                      </select>
                      <input type="number" step="0.1" value={objVal} onChange={(e) => setObjVal(e.target.value)} className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1" />
                      <button type="submit" className="col-span-3 h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] font-medium hover:bg-[var(--surface-3)]">
                        + Add Quality Objective
                      </button>
                    </form>
                  </div>
                </aside>
              )}
            </div>
          </>
        )}

        {activeSubTab === 'washplant' && (
          <div className="flex-1 overflow-auto p-3 space-y-3">
            {/* Multi-Stage CHPP Circuit & Float-Sink Washability Workbench */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-[11px]">Float-Sink Washability Curve</span>
                  <div className="flex items-center gap-1.5">
                    <select
                      aria-label="Wash table"
                      value={selectedTableId}
                      onChange={(e) => setSelectedTableId(e.target.value)}
                      className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-[11px]"
                    >
                      {washTables.length === 0 ? (
                        <option value="">Default Empirical Curve</option>
                      ) : (
                        washTables.map((wt) => (
                          <option key={wt.table_id} value={wt.table_id}>
                            {wt.table_name} ({wt.row_count})
                          </option>
                        ))
                      )}
                    </select>
                    <label className="inline-flex h-6 cursor-pointer items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[10px] hover:bg-[var(--surface-3)]">
                      <Upload className="h-3 w-3 text-[var(--accent-primary)]" />
                      <span>Import CSV</span>
                      <input type="file" accept=".csv" onChange={handleUploadFloatSinkCsv} className="hidden" />
                    </label>
                  </div>
                </div>
                {washTableDetail?.rows?.length >= 2 ? (
                  <svg viewBox="0 0 320 120" className="w-full h-28 rounded bg-black/15 border border-[var(--border-hairline)]">
                    <polyline
                      fill="none"
                      stroke="#10b981"
                      strokeWidth="2"
                      points={washTableDetail.rows
                        .map((r, idx, arr) => {
                          const x = 20 + (idx / Math.max(1, arr.length - 1)) * 280;
                          const y = 105 - Math.min(1, Math.max(0, r.cumulative_yield || 0)) * 90;
                          return `${x},${y}`;
                        })
                        .join(' ')}
                    />
                    <polyline
                      fill="none"
                      stroke="#f59e0b"
                      strokeWidth="1.5"
                      strokeDasharray="3 2"
                      points={washTableDetail.rows
                        .map((r, idx, arr) => {
                          const x = 20 + (idx / Math.max(1, arr.length - 1)) * 280;
                          const ash = Number(r.product_quality?.Ash ?? 15);
                          const y = 105 - Math.min(1, Math.max(0, ash / 40)) * 90;
                          return `${x},${y}`;
                        })
                        .join(' ')}
                    />
                    <text x="22" y="14" fill="#10b981" fontSize="9">Yield %</text>
                    <text x="72" y="14" fill="#f59e0b" fontSize="9">Product Ash %</text>
                  </svg>
                ) : (
                  <div className="rounded border border-dashed border-[var(--border-hairline)] p-4 text-center text-[11px] text-[var(--text-muted)]">
                    Upload a Float-Sink CSV (`rd_cutpoint, cumulative_yield, product_ash, product_cv`) to inspect lab washability curves.
                  </div>
                )}
              </div>

              <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-[11px]">Multi-Stage CHPP Circuit (DMC + Spirals + Flotation)</span>
                  <button
                    type="button"
                    onClick={handleSimulateCircuit}
                    className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)]"
                  >
                    <FlaskConical className="h-3 w-3" /> Simulate Circuit
                  </button>
                </div>
                <div className="grid grid-cols-3 gap-2 text-[11px]">
                  <label className="block">
                    <span className="text-[var(--text-muted)]">Feed (t)</span>
                    <input type="number" value={circuitFeedTonnes} onChange={(e) => setCircuitFeedTonnes(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
                  </label>
                  <label className="block">
                    <span className="text-[var(--text-muted)]">ROM Ash %</span>
                    <input type="number" step="0.5" value={circuitFeedAsh} onChange={(e) => setCircuitFeedAsh(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
                  </label>
                  <label className="block">
                    <span className="text-[var(--text-muted)]">ROM CV MJ/kg</span>
                    <input type="number" step="0.5" value={circuitFeedCv} onChange={(e) => setCircuitFeedCv(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
                  </label>
                </div>
                {circuitResult && (
                  <div className="space-y-1.5 text-[11px] tabular-nums">
                    <div className="flex flex-wrap gap-3 text-emerald-400">
                      <span>Dry Yield: <strong>{circuitResult.overall_dry_yield_pct}%</strong></span>
                      <span>Product (AR): <strong>{circuitResult.product_tonnes_ar.toLocaleString()} t</strong></span>
                      <span>Ash: <strong>{circuitResult.blended_product_ash_pct}%</strong></span>
                      <span>CV: <strong>{circuitResult.blended_product_cv_mj_kg} MJ/kg</strong></span>
                      <span className="text-[var(--text-muted)]">Δ: {circuitResult.dry_mass_balance_error_tonnes} t</span>
                    </div>
                    <div className="space-y-0.5 text-[10px]">
                      {circuitResult.stages.map((st, idx) => (
                        <div key={idx} className="flex justify-between border-b border-[var(--border-hairline)]/50 py-0.5">
                          <span>{st.stage_name} ({st.feed_share_pct}%)</span>
                          <span>Yield {st.yield_dry_pct}% · Ash {st.product_ash_pct}% · Moist {st.product_moisture_pct}%</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>

            {washOps.length === 0 ? (
              <div className="rounded-lg border border-dashed border-[var(--border-hairline)] p-6 text-center text-[var(--text-muted)]">
                Run <strong>Optimize Flow &amp; CHPP</strong> to view Tromp-Ep cutpoints, yields, and product qualities.
              </div>
            ) : (
              <table className="w-full border-collapse text-left text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                    <th className="py-1.5 px-2 font-medium">Plant</th>
                    <th className="py-1.5 px-2 font-medium">Cutpoint RD</th>
                    <th className="py-1.5 px-2 font-medium text-right">Feed (t)</th>
                    <th className="py-1.5 px-2 font-medium text-right">Yield %</th>
                    <th className="py-1.5 px-2 font-medium text-right">Product (t)</th>
                    <th className="py-1.5 px-2 font-medium text-right">Reject (t)</th>
                    <th className="py-1.5 px-2 font-medium">Product Quality</th>
                  </tr>
                </thead>
                <tbody>
                  {washOps.map((op) => (
                    <tr
                      key={op.operating_point_id}
                      className="border-b border-[var(--border-hairline)]"
                    >
                      <td className="py-1.5 px-2 font-medium">{op.plant_name}</td>
                      <td className="py-1.5 px-2 text-violet-400 font-semibold">
                        RD {Number(op.selected_rd_cutpoint).toFixed(2)}
                      </td>
                      <td className="py-1.5 px-2 text-right">
                        {Number(op.feed_tonnes || 0).toLocaleString()}
                      </td>
                      <td className="py-1.5 px-2 text-right font-medium text-emerald-400">
                        {(Number(op.yield_fraction || 0) * 100).toFixed(1)}%
                      </td>
                      <td className="py-1.5 px-2 text-right">
                        {Number(op.product_tonnes || 0).toLocaleString()}
                      </td>
                      <td className="py-1.5 px-2 text-right text-amber-400">
                        {Number(op.reject_tonnes || 0).toLocaleString()}
                      </td>
                      <td className="py-1.5 px-2 text-[var(--text-secondary)]">
                        {Object.entries(op.product_quality_vector || {})
                          .map(([k, v]) => `${k}: ${Number(v).toFixed(1)}`)
                          .join(' · ') || '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}

        {activeSubTab === 'stockpiles' && (
          <div className="flex-1 overflow-auto p-3">
            {invBalances.length === 0 ? (
              <div className="rounded-lg border border-dashed border-[var(--border-hairline)] p-6 text-center text-[var(--text-muted)]">
                <Layers className="mx-auto mb-1.5 h-4 w-4 opacity-50" />
                Run <strong>Optimize Flow &amp; CHPP</strong> to inspect multi-period stockpile carryover balances and blend qualities.
              </div>
            ) : (
              <table className="w-full border-collapse text-left text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                    <th className="py-1.5 px-2 font-medium">Stockpile</th>
                    <th className="py-1.5 px-2 font-medium text-right">Opening (t)</th>
                    <th className="py-1.5 px-2 font-medium text-right">Additions (t)</th>
                    <th className="py-1.5 px-2 font-medium text-right">Reclaim (t)</th>
                    <th className="py-1.5 px-2 font-medium text-right">Closing (t)</th>
                    <th className="py-1.5 px-2 font-medium text-right">Util %</th>
                    <th className="py-1.5 px-2 font-medium">Closing Grade</th>
                  </tr>
                </thead>
                <tbody>
                  {invBalances.map((b) => (
                    <tr
                      key={b.balance_id}
                      className="border-b border-[var(--border-hairline)]"
                    >
                      <td className="py-1.5 px-2 font-medium">{b.node_name}</td>
                      <td className="py-1.5 px-2 text-right">
                        {Number(b.opening_tonnes || 0).toLocaleString()}
                      </td>
                      <td className="py-1.5 px-2 text-right text-emerald-400">
                        +{Number(b.additions_tonnes || 0).toLocaleString()}
                      </td>
                      <td className="py-1.5 px-2 text-right text-amber-400">
                        -{Number(b.reclaim_tonnes || 0).toLocaleString()}
                      </td>
                      <td className="py-1.5 px-2 text-right font-semibold">
                        {Number(b.closing_tonnes || 0).toLocaleString()}
                      </td>
                      <td className="py-1.5 px-2 text-right">
                        {b.utilization_percent != null ? `${b.utilization_percent}%` : '—'}
                      </td>
                      <td className="py-1.5 px-2 text-[var(--text-secondary)]">
                        {Object.entries(b.closing_quality_vector || {})
                          .map(([k, v]) => `${k}: ${Number(v).toFixed(1)}`)
                          .join(' · ') || '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
