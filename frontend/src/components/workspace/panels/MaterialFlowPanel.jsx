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
} from 'lucide-react';
import { flowAPI } from '../../../services/api';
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
            <div className="flex-1 min-h-[140px]">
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
          </>
        )}

        {activeSubTab === 'washplant' && (
          <div className="flex-1 overflow-auto p-3">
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
