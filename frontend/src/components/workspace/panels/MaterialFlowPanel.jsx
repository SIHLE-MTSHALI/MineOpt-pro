import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Background, Controls, MarkerType, MiniMap, ReactFlow } from '@xyflow/react';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ClipboardCheck,
  FileSpreadsheet,
  FlaskConical,
  GitBranch,
  Layers,
  LayoutGrid,
  Play,
  Plus,
  Settings2,
  Trash2,
  Upload,
  Users,
  X,
} from 'lucide-react';
import { flowAPI, washTableAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { useAsyncContextGuard } from '../../../hooks/useAsyncContextGuard';
import { useCommodityTerminology } from '../../../hooks/useCommodityTerminology';

const SUB_TABS = [
  { id: 'canvas', label: 'Network Canvas' },
  { id: 'washplant', label: 'Wash Plant & Cutpoints' },
  { id: 'stockpiles', label: 'Stockpiles & Blend' },
];

const OPS_MODULES = [
  { id: 'flow', label: 'Material Flow & CHPP', icon: GitBranch },
  { id: 'shifts', label: 'Shift Roster', icon: Users },
  { id: 'reconciliation', label: 'Reconciliation', icon: ClipboardCheck },
  { id: 'admin', label: 'SAMREC / JORC Reports', icon: FileSpreadsheet },
];

const NODE_BORDER = {
  Source: '#38bdf8',
  SourcePit: '#38bdf8',
  Crusher: '#fb7185',
  Stockpile: '#f59e0b',
  StagedStockpile: '#f59e0b',
  WashPlant: '#a855f7',
  CHPP: '#a855f7',
  ProductSink: '#10b981',
  Destination: '#10b981',
  Loadout: '#10b981',
  Dump: '#64748b',
};

const STAGE_COLUMN_X = {
  source: 30,
  sourcepit: 30,
  pit: 30,
  crusher: 265,
  stockpile: 510,
  stagedstockpile: 510,
  rom: 510,
  washplant: 770,
  chpp: 770,
  productsink: 1045,
  destination: 1045,
  loadout: 1045,
  dump: 770,
};

function computeStageLayout(nodes) {
  const lanes = {};
  const out = {};
  (nodes || []).forEach((n) => {
    const k = String(n.node_type || 'stockpile').toLowerCase().replace(/[_\s]/g, '');
    const colX = STAGE_COLUMN_X[k] ?? 510;
    const idx = lanes[colX] || 0;
    lanes[colX] = idx + 1;
    out[n.node_id] = {
      x: colX,
      y: k === 'dump' ? 255 + Math.max(0, idx - 1) * 115 : 40 + idx * 125,
    };
  });
  return out;
}

function formatTonnesShort(val) {
  const num = Number(val || 0);
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)} Mt`;
  if (num >= 1_000) return `${Math.round(num / 1000).toLocaleString()} kt`;
  return `${Math.round(num).toLocaleString()} t`;
}

export default function MaterialFlowPanel() {
  const { currentSiteId } = useSite();
  const terminology = useCommodityTerminology();
  const { showToast } = useToast();
  const [procCircuitType, setProcCircuitType] = useState('grade_recovery_curve');
  const [procFeedTonnes, setProcFeedTonnes] = useState('100000');
  const [procMassPull, setProcMassPull] = useState('65');
  const [procRecovery, setProcRecovery] = useState('84');
  const [procResult, setProcResult] = useState(null);
  const [procBusy, setProcBusy] = useState(false);
  const activeMode = useWorkspaceStore((s) => s.activeMode);
  const setActiveMode = useWorkspaceStore((s) => s.setActiveMode);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);
  const activeSubTabIntent = useWorkspaceStore((s) => s.activeSubTabIntent);

  const [networks, setNetworks] = useState([]);
  const [activeNetworkId, setActiveNetworkId] = useState(null);
  const [networkFull, setNetworkFull] = useState(null);
  const [dragPositions, setDragPositions] = useState({});
  const [rfInstance, setRfInstance] = useState(null);
  const [flowResults, setFlowResults] = useState(null);
  const [activeSubTab, setActiveSubTab] = useState('canvas');

  useEffect(() => {
    if (activeSubTabIntent?.mode === 'flow' && activeSubTabIntent?.subTab) {
      setActiveSubTab(activeSubTabIntent.subTab);
    }
  }, [activeSubTabIntent]);
  const [optMode, setOptMode] = useState('schedule_locked');
  const [isOptimizing, setIsOptimizing] = useState(false);
  const [lastOptMeta, setLastOptMeta] = useState(null);

  const [showAddForm, setShowAddForm] = useState(false);
  const [newNodeName, setNewNodeName] = useState('');
  const [newNodeType, setNewNodeType] = useState('Stockpile');
  const [showNewNetworkForm, setShowNewNetworkForm] = useState(false);
  const [newNetworkName, setNewNetworkName] = useState('Main Colliery CHPP Circuit');
  const [creatingNetwork, setCreatingNetwork] = useState(false);
  const [showArcForm, setShowArcForm] = useState(false);
  const [arcFromId, setArcFromId] = useState('');
  const [arcToId, setArcToId] = useState('');
  const [arcCap, setArcCap] = useState('1500000');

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
  const [circuitTargetRd, setCircuitTargetRd] = useState(1.5);
  const [circuitResult, setCircuitResult] = useState(null);
  const guard = useAsyncContextGuard(`${currentSiteId || ''}::${activeScheduleVersionId || ''}`);

  useEffect(() => {
    setIsOptimizing(false);
    setCreatingNetwork(false);
  }, [currentSiteId, activeScheduleVersionId]);

  const refreshResults = useCallback(async (versionId) => {
    if (!versionId || !flowAPI.getFlowResults) return;
    const token = guard.begin('refreshResults');
    const res = await flowAPI.getFlowResults(versionId).catch(() => null);
    if (res && guard.isCurrent(token)) setFlowResults(res);
  }, [guard]);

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
        if (!cancelled) {
          setNetworkFull(net || null);
          setDragPositions({});
        }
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

  const washOps = useMemo(
    () => activeResults?.wash_plant_operating_points || [],
    [activeResults]
  );
  const invBalances = useMemo(
    () => activeResults?.inventory_balances || [],
    [activeResults]
  );

  const rfGraph = useMemo(() => {
    if (!effectiveNetworkId || !networkFull) return { nodes: [], edges: [] };
    const rawNodes = networkFull.nodes || [];
    const fallbackLayout = computeStageLayout(rawNodes);

    const nodeInflow = {};
    const nodeOutflow = {};
    for (const a of networkFull.arcs || []) {
      const t = flowTonnesByArc[a.arc_id] || 0;
      nodeOutflow[a.from_node_id] = (nodeOutflow[a.from_node_id] || 0) + t;
      nodeInflow[a.to_node_id] = (nodeInflow[a.to_node_id] || 0) + t;
    }

    const closingByNode = {};
    for (const b of invBalances) {
      closingByNode[b.node_id || b.node_name] = b;
    }

    const chppSummary = {};
    for (const op of washOps) {
      const k = op.plant_name;
      const rec = chppSummary[k] || { feed: 0, prod: 0, rdSum: 0, cnt: 0 };
      rec.feed += Number(op.feed_tonnes || 0);
      rec.prod += Number(op.product_tonnes || 0);
      rec.rdSum += Number(op.selected_rd_cutpoint || 0);
      rec.cnt += 1;
      chppSummary[k] = rec;
    }

    const rfNodes = rawNodes.map((n) => {
      const dragged = dragPositions[n.node_id];
      const rawX = typeof n.position_x === 'number' ? n.position_x : null;
      const rawY = typeof n.position_y === 'number' ? n.position_y : null;
      const sanePos =
        rawX !== null && rawY !== null && Math.abs(rawX) <= 4500 && Math.abs(rawY) <= 4500
          ? { x: rawX, y: rawY }
          : fallbackLayout[n.node_id] || { x: 100, y: 100 };
      const pos = dragged || sanePos;

      const borderCol = NODE_BORDER[n.node_type] || 'var(--border-strong)';
      const throughput = Math.max(nodeInflow[n.node_id] || 0, nodeOutflow[n.node_id] || 0);
      const spBal = closingByNode[n.node_id] || closingByNode[n.name];
      const chppInfo = chppSummary[n.name];

      let metricLine = n.capacity_tonnes ? `Cap ${formatTonnesShort(n.capacity_tonnes)}` : 'Route Node';
      if (chppInfo && chppInfo.feed > 0) {
        const yPct = ((chppInfo.prod / chppInfo.feed) * 100).toFixed(1);
        const avgRd = (chppInfo.rdSum / Math.max(1, chppInfo.cnt)).toFixed(2);
        metricLine = `RD ${avgRd} · Yield ${yPct}% · ${formatTonnesShort(chppInfo.prod)}`;
      } else if (spBal) {
        metricLine = `Stock: ${formatTonnesShort(spBal.closing_tonnes)} (${spBal.utilization_percent ?? 0}%)`;
      } else if (throughput > 0) {
        metricLine = `Flow: ${formatTonnesShort(throughput)}`;
      }

      return {
        id: n.node_id,
        position: pos,
        sourcePosition: 'right',
        targetPosition: 'left',
        data: {
          label: (
            <div className="text-left leading-snug min-w-[155px]">
              <div className="flex items-center justify-between gap-2 mb-0.5">
                <span
                  className="rounded px-1.5 py-0.2 text-[9px] font-bold uppercase tracking-wider text-white"
                  style={{ backgroundColor: borderCol }}
                >
                  {n.node_type}
                </span>
                {throughput > 0 && (
                  <span className="text-[9px] font-semibold text-emerald-400 tabular-nums">
                    {formatTonnesShort(throughput)}
                  </span>
                )}
              </div>
              <div className="font-semibold text-[11px] text-[var(--text-primary)] truncate">
                {n.name}
              </div>
              <div className="text-[10px] text-[var(--text-secondary)] tabular-nums truncate">
                {metricLine}
              </div>
            </div>
          ),
          raw: n,
        },
        style: {
          background: 'var(--surface-1)',
          color: 'var(--text-primary)',
          border: `1.5px solid ${borderCol}`,
          borderRadius: '10px',
          padding: '7px 10px',
          boxShadow: '0 4px 12px rgba(0, 0, 0, 0.28)',
        },
      };
    });

    const rfEdges = (networkFull.arcs || []).map((a) => {
      const moved = flowTonnesByArc[a.arc_id];
      const capLabel = a.capacity_tonnes_per_period || a.max_throughput_tph;
      const edgeLabel = moved
        ? formatTonnesShort(moved)
        : capLabel
          ? `Max ${formatTonnesShort(capLabel)}`
          : undefined;
      return {
        id: a.arc_id,
        source: a.from_node_id,
        target: a.to_node_id,
        label: edgeLabel,
        animated: Boolean(moved && moved > 0),
        markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16, color: '#38bdf8' },
        style: {
          stroke: moved && moved > 0 ? '#38bdf8' : 'var(--accent-primary)',
          strokeWidth: moved && moved > 0 ? 2.2 : 1.5,
        },
        labelStyle: { fill: '#e2e8f0', fontSize: 10, fontWeight: 600 },
        labelBgStyle: { fill: '#0f172a', fillOpacity: 0.85 },
      };
    });

    return { nodes: rfNodes, edges: rfEdges };
  }, [effectiveNetworkId, networkFull, dragPositions, flowTonnesByArc, invBalances, washOps]);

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

  const handleNodesChange = useCallback((changes) => {
    const posUpdates = {};
    for (const ch of changes || []) {
      if (ch.type === 'position' && ch.position) {
        posUpdates[ch.id] = ch.position;
      }
    }
    if (Object.keys(posUpdates).length > 0) {
      setDragPositions((prev) => ({ ...prev, ...posUpdates }));
    }
  }, []);

  const handleNodeDragStop = useCallback(
    async (_, node) => {
      if (!effectiveNetworkId || !flowAPI?.saveLayout || !node?.id) return;
      try {
        await flowAPI.saveLayout(effectiveNetworkId, {
          nodes: [{ node_id: node.id, position_x: node.position.x, position_y: node.position.y }],
          arcs: [],
        });
      } catch {
        // Non-blocking background layout save
      }
    },
    [effectiveNetworkId]
  );

  const handleAutoLayout = async () => {
    if (!networkFull?.nodes?.length) return;
    const laid = computeStageLayout(networkFull.nodes);
    setDragPositions(laid);
    if (effectiveNetworkId && flowAPI?.saveLayout) {
      try {
        await flowAPI.saveLayout(effectiveNetworkId, {
          nodes: Object.entries(laid).map(([id, pt]) => ({
            node_id: id,
            position_x: pt.x,
            position_y: pt.y,
          })),
          arcs: [],
        });
      } catch {
        // Ignore if layout persist fails
      }
    }
    setTimeout(() => {
      rfInstance?.fitView?.({ padding: 0.16, duration: 250 });
    }, 30);
    showToast('Flowsheet staged cleanly (Source → CHPP → Product)', 'success');
  };

  const handleOptimizeFlow = async () => {
    if (!currentSiteId || !activeScheduleVersionId) {
      showToast('Select a site and active schedule version first', 'error');
      return;
    }
    const token = guard.begin('optimizeFlow');
    setIsOptimizing(true);
    try {
      const out = await flowAPI.optimizeFlow({
        site_id: currentSiteId,
        schedule_version_id: activeScheduleVersionId,
        network_id: effectiveNetworkId || undefined,
        mode: optMode,
      });
      if (!guard.isCurrent(token)) return;
      setLastOptMeta(out);
      await refreshResults(activeScheduleVersionId);
      if (!guard.isCurrent(token)) return;
      if (bumpSceneRevision) bumpSceneRevision();
      showToast(
        `Flow & CHPP optimized: ${Math.round(out.total_product_tonnes || 0).toLocaleString()} t product (mass error ${(out.mass_balance_error_tonnes ?? 0).toFixed(4)} t)`,
        out.success ? 'success' : 'warning'
      );
    } catch (err) {
      if (guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Flow optimization failed', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setIsOptimizing(false);
    }
  };

  const handleAddNode = async (e) => {
    e.preventDefault();
    if (!effectiveNetworkId || !newNodeName.trim() || !flowAPI.addNode) return;
    const token = guard.begin('addNode');
    try {
      const k = String(newNodeType).toLowerCase().replace(/[_\s]/g, '');
      const colX = STAGE_COLUMN_X[k] ?? 510;
      await flowAPI.addNode(effectiveNetworkId, {
        name: newNodeName.trim(),
        node_type: newNodeType,
        position_x: colX,
        position_y: 60 + ((rfGraph.nodes.length % 3) * 115),
      });
      if (!guard.isCurrent(token)) return;
      setNewNodeName('');
      setShowAddForm(false);
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      if (!guard.isCurrent(token)) return;
      setNetworkFull(refreshed);
      showToast('Added flow node', 'success');
    } catch (err) {
      if (guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Failed to add node', 'error');
      }
    }
  };

  const handleCreateNetwork = async (e, seedStandard = false) => {
    if (e?.preventDefault) e.preventDefault();
    if (!currentSiteId || !flowAPI?.createNetwork || !newNetworkName.trim()) return;
    const token = guard.begin('createNetwork');
    setCreatingNetwork(true);
    try {
      const created = await flowAPI.createNetwork(
        currentSiteId,
        newNetworkName.trim(),
        'Interactive Material Flow & CHPP Circuit'
      );
      if (!guard.isCurrent(token)) return;
      const netId = created.network_id;
      if (seedStandard && netId && flowAPI.addNode && flowAPI.createArc) {
        const src = await flowAPI.addNode(netId, { name: 'Pit ROM Source', node_type: 'Source', position_x: 60, position_y: 110, capacity_tonnes: 2000000 });
        const cr = await flowAPI.addNode(netId, { name: 'Primary Crusher', node_type: 'Crusher', position_x: 280, position_y: 110, capacity_tonnes: 1800000 });
        const spE = await flowAPI.addNode(netId, { name: 'East ROM Stockpile', node_type: 'Stockpile', position_x: 500, position_y: 45, capacity_tonnes: 450000 });
        const spW = await flowAPI.addNode(netId, { name: 'West ROM Stockpile', node_type: 'Stockpile', position_x: 500, position_y: 185, capacity_tonnes: 450000 });
        const wash = await flowAPI.addNode(netId, { name: 'Main CHPP Wash Plant', node_type: 'WashPlant', position_x: 730, position_y: 110, capacity_tonnes: 1500000, feed_capacity_tph: 950 });
        const exp = await flowAPI.addNode(netId, { name: 'Export Rail Siding', node_type: 'ProductSink', position_x: 960, position_y: 65, capacity_tonnes: 1200000 });
        const dmp = await flowAPI.addNode(netId, { name: 'Coarse Reject Dump', node_type: 'Dump', position_x: 960, position_y: 215, capacity_tonnes: 900000 });
        await flowAPI.createArc(netId, { from_node_id: src.node_id, to_node_id: cr.node_id, capacity_tonnes_per_period: 1800000, cost_per_tonne: 0.8 });
        await flowAPI.createArc(netId, { from_node_id: cr.node_id, to_node_id: spE.node_id, capacity_tonnes_per_period: 1200000, cost_per_tonne: 0.5 });
        await flowAPI.createArc(netId, { from_node_id: cr.node_id, to_node_id: spW.node_id, capacity_tonnes_per_period: 1200000, cost_per_tonne: 0.5 });
        await flowAPI.createArc(netId, { from_node_id: spE.node_id, to_node_id: wash.node_id, capacity_tonnes_per_period: 1200000, cost_per_tonne: 1.2 });
        await flowAPI.createArc(netId, { from_node_id: spW.node_id, to_node_id: wash.node_id, capacity_tonnes_per_period: 1200000, cost_per_tonne: 1.2 });
        await flowAPI.createArc(netId, { from_node_id: wash.node_id, to_node_id: exp.node_id, capacity_tonnes_per_period: 1200000, cost_per_tonne: 1.5, benefit_per_tonne: 85.0 });
        await flowAPI.createArc(netId, { from_node_id: wash.node_id, to_node_id: dmp.node_id, capacity_tonnes_per_period: 900000, cost_per_tonne: 2.1 });
      }
      if (!guard.isCurrent(token)) return;
      const list = await flowAPI.listNetworks(currentSiteId);
      if (!guard.isCurrent(token)) return;
      const arr = Array.isArray(list) ? list : [];
      setNetworks(arr);
      setActiveNetworkId(netId);
      const full = await flowAPI.getNetworkFull(netId);
      if (!guard.isCurrent(token)) return;
      setNetworkFull(full);
      setShowNewNetworkForm(false);
      showToast(seedStandard ? 'Created network with standard Pit → CHPP → Siding circuit' : `Created network "${created.name}"`, 'success');
    } catch (err) {
      if (guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Failed to create flow network', 'error');
      }
    } finally {
      if (guard.isCurrent(token)) setCreatingNetwork(false);
    }
  };

  const handleCreateArcSubmit = async (e) => {
    e.preventDefault();
    if (!effectiveNetworkId || !flowAPI?.createArc || !arcFromId || !arcToId || arcFromId === arcToId) {
      showToast('Select two distinct From / To nodes', 'warning');
      return;
    }
    const token = guard.begin('createArc');
    try {
      await flowAPI.createArc(effectiveNetworkId, {
        from_node_id: arcFromId,
        to_node_id: arcToId,
        capacity_tonnes_per_period: Number(arcCap) || 1000000,
        cost_per_tonne: 1.0,
      });
      if (!guard.isCurrent(token)) return;
      setShowArcForm(false);
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      if (!guard.isCurrent(token)) return;
      setNetworkFull(refreshed);
      showToast('Connected flow arc', 'success');
    } catch (err) {
      if (guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Failed to connect nodes', 'error');
      }
    }
  };

  const handleConnect = async (params) => {
    if (!effectiveNetworkId || !flowAPI?.createArc || !params.source || !params.target) return;
    const token = guard.begin('connectArc');
    try {
      await flowAPI.createArc(effectiveNetworkId, {
        from_node_id: params.source,
        to_node_id: params.target,
        capacity_tonnes_per_period: 50000,
        cost_per_tonne: 1.5,
      });
      if (!guard.isCurrent(token)) return;
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      if (!guard.isCurrent(token)) return;
      setNetworkFull(refreshed);
      showToast('Created material flow arc', 'success');
    } catch (err) {
      if (guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Failed to connect nodes', 'error');
      }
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
      const token = guard.begin('selectEdge');
      const objs = await flowAPI.getArcObjectives(edge.id).catch(() => []);
      if (guard.isCurrent(token)) {
        setArcObjectives(Array.isArray(objs) ? objs : []);
      }
    }
  };

  const handleSaveArc = async () => {
    if (!selectedArcId || !flowAPI?.updateArc) return;
    const token = guard.begin('saveArc');
    try {
      await flowAPI.updateArc(selectedArcId, {
        capacity_tonnes_per_period: Number(arcForm.capacity) || 0,
        cost_per_tonne: Number(arcForm.cost_per_tonne) || 0,
        benefit_per_tonne: Number(arcForm.benefit_per_tonne) || 0,
      });
      if (!guard.isCurrent(token)) return;
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      if (!guard.isCurrent(token)) return;
      setNetworkFull(refreshed);
      showToast('Updated flow arc limits & costs', 'success');
    } catch (err) {
      if (guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Failed to update arc', 'error');
      }
    }
  };

  const handleDeleteArc = async () => {
    if (!selectedArcId || !flowAPI?.deleteArc) return;
    const token = guard.begin('deleteArc');
    try {
      await flowAPI.deleteArc(selectedArcId);
      if (!guard.isCurrent(token)) return;
      setSelectedArcId(null);
      const refreshed = await flowAPI.getNetworkFull(effectiveNetworkId);
      if (!guard.isCurrent(token)) return;
      setNetworkFull(refreshed);
      showToast('Deleted flow arc', 'success');
    } catch (err) {
      if (guard.isCurrent(token)) {
        showToast(err?.response?.data?.detail || 'Failed to delete arc', 'error');
      }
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

  const handleSimulateCircuit = async (overrideRd = null) => {
    if (!flowAPI?.simulateCircuit) return;
    const rd = overrideRd != null ? Number(overrideRd) : Number(circuitTargetRd);
    try {
      const res = await flowAPI.simulateCircuit({
        feed_tonnes: Number(circuitFeedTonnes) || 10000,
        feed_ash: Number(circuitFeedAsh) || 24.0,
        feed_cv: Number(circuitFeedCv) || 21.5,
        wash_table_id: selectedTableId || undefined,
        stages: [
          { stage_name: 'Coarse DMC (50x16mm)', stream_type: 'dmc', feed_fraction: 0.48, cutpoint_rd: rd, tromp_ep: 0.025, product_moisture_pct: 7.0 },
          { stage_name: 'Middlings / Spirals (16x0.5mm)', stream_type: 'spirals', feed_fraction: 0.3, cutpoint_rd: Math.min(1.85, rd + 0.12), tromp_ep: 0.06, product_moisture_pct: 10.5 },
          { stage_name: 'Ultrafine Flotation (<0.5mm)', stream_type: 'flotation', feed_fraction: 0.12, cutpoint_rd: Math.max(1.3, rd - 0.05), tromp_ep: 0.085, product_moisture_pct: 18.0 },
          { stage_name: 'Raw Coal Bypass', stream_type: 'bypass', feed_fraction: 0.1, cutpoint_rd: null, tromp_ep: 0.0, product_moisture_pct: 6.5 },
        ],
      });
      setCircuitResult(res);
      showToast(
        `CHPP Circuit (RD ${rd.toFixed(2)}): ${res.overall_dry_yield_pct}% dry yield · Ash ${res.blended_product_ash_pct}%`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Circuit simulation failed', 'error');
    }
  };

  const massBalanced = kpis.massErr < 1.0;

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Ops Discipline Quick-Switcher Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/80 px-3 py-1">
        <div className="flex flex-wrap items-center gap-1">
          <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mr-1">
            5. Plant &amp; Ops:
          </span>
          {OPS_MODULES.map((m) => {
            const Icon = m.icon;
            const active = activeMode === m.id || (m.id === 'flow' && !['shifts', 'reconciliation', 'admin'].includes(activeMode));
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => setActiveMode(m.id)}
                className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                  active
                    ? 'bg-[var(--accent-primary)]/20 text-[var(--accent-primary)] border border-[var(--accent-primary)]/40'
                    : 'text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]'
                }`}
              >
                <Icon className="h-3 w-3" />
                {m.label}
              </button>
            );
          })}
        </div>

        <span className="text-[10px] text-[var(--text-muted)]">
          Drag nodes to customize circuit · Click edges for contract specs
        </span>
      </div>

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

          <button
            type="button"
            onClick={() => setShowNewNetworkForm((v) => !v)}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]"
          >
            <Plus className="h-3 w-3" /> New Network
          </button>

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
            <>
              <button
                type="button"
                onClick={() => setShowAddForm((v) => !v)}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]"
              >
                <Plus className="h-3 w-3" /> Add Node
              </button>
              <button
                type="button"
                onClick={() => setShowArcForm((v) => !v)}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]"
              >
                <ArrowRight className="h-3 w-3" /> Connect Arc
              </button>
              <button
                type="button"
                onClick={handleAutoLayout}
                title="Arrange flowsheet left-to-right cleanly"
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)]"
              >
                <LayoutGrid className="h-3 w-3" /> Auto-Layout
              </button>
            </>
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
            {showNewNetworkForm && currentSiteId && (
              <form
                onSubmit={(e) => handleCreateNetwork(e, false)}
                className="flex flex-wrap items-center gap-2 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/40 px-3 py-1.5 text-[11px]"
              >
                <input
                  type="text"
                  value={newNetworkName}
                  onChange={(e) => setNewNetworkName(e.target.value)}
                  placeholder="Network name…"
                  className="h-6 w-56 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2"
                />
                <button
                  type="submit"
                  disabled={creatingNetwork}
                  className="inline-flex h-6 items-center gap-1 rounded bg-[var(--surface-2)] border border-[var(--border-strong)] px-2.5 font-medium hover:bg-[var(--surface-3)] disabled:opacity-40"
                >
                  Create Empty Network
                </button>
                <button
                  type="button"
                  disabled={creatingNetwork}
                  onClick={(e) => handleCreateNetwork(e, true)}
                  className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white disabled:opacity-40"
                >
                  {creatingNetwork ? 'Building…' : 'Create Standard Pit → CHPP Circuit'}
                </button>
              </form>
            )}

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
                  <option value="Crusher">Crusher</option>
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

            {showArcForm && effectiveNetworkId && (
              <form
                onSubmit={handleCreateArcSubmit}
                className="flex flex-wrap items-center gap-2 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/40 px-3 py-1 text-[11px]"
              >
                <select value={arcFromId} onChange={(e) => setArcFromId(e.target.value)} className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5">
                  <option value="">From Node…</option>
                  {(networkFull?.nodes || []).map((n) => (
                    <option key={n.node_id} value={n.node_id}>{n.name}</option>
                  ))}
                </select>
                <ArrowRight className="h-3 w-3 text-[var(--text-muted)]" />
                <select value={arcToId} onChange={(e) => setArcToId(e.target.value)} className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5">
                  <option value="">To Node…</option>
                  {(networkFull?.nodes || []).map((n) => (
                    <option key={n.node_id} value={n.node_id}>{n.name}</option>
                  ))}
                </select>
                <input
                  type="number"
                  value={arcCap}
                  onChange={(e) => setArcCap(e.target.value)}
                  placeholder="Capacity t/period"
                  className="h-6 w-24 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 tabular-nums"
                />
                <button type="submit" className="h-6 rounded bg-[var(--accent-primary)] px-2.5 text-white font-medium">
                  Save Arc
                </button>
              </form>
            )}

            <div className="flex-1 min-h-[160px] flex">
              <div className="flex-1 min-w-0">
                {rfGraph.nodes.length === 0 ? (
                  <div className="flex h-full flex-col items-center justify-center gap-2.5 text-[var(--text-muted)]">
                    <div>
                      {!effectiveNetworkId
                        ? 'No material flow network created for this site yet.'
                        : 'No flow network nodes configured for this network yet.'}
                    </div>
                    {!effectiveNetworkId && currentSiteId && (
                      <button
                        type="button"
                        disabled={creatingNetwork}
                        onClick={(e) => handleCreateNetwork(e, true)}
                        className="inline-flex items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
                      >
                        <Plus className="h-3.5 w-3.5" />
                        {creatingNetwork ? 'Creating Circuit…' : 'Create Standard Pit → CHPP → Siding Flowsheet'}
                      </button>
                    )}
                  </div>
                ) : (
                  <ReactFlow
                    nodes={rfGraph.nodes}
                    edges={rfGraph.edges}
                    onInit={setRfInstance}
                    onNodesChange={handleNodesChange}
                    onNodeDragStop={handleNodeDragStop}
                    fitView
                    fitViewOptions={{ padding: 0.16 }}
                    minZoom={0.25}
                    onConnect={handleConnect}
                    onEdgeClick={handleSelectEdge}
                    onNodeClick={(_, node) =>
                      setSelectedEntity({
                        type: 'Flow Node',
                        id: node.id,
                        label: node.data?.raw?.name || 'Flow Node',
                        data: node.data?.raw || {},
                      })
                    }
                  >
                    <Background gap={22} size={1} color="rgba(148,163,184,0.16)" />
                    <MiniMap
                      pannable
                      zoomable
                      style={{ height: 68, width: 112, background: 'rgba(15,23,42,0.85)' }}
                      nodeColor={(n) => NODE_BORDER[n.data?.raw?.node_type] || '#38bdf8'}
                    />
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
            {/* Wave 51: Generalized Multi-Commodity Processing Circuit Simulator */}
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/45 p-2.5 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-[11px]">
                  {terminology.plant_label} — Generalized Processing Circuit Simulator
                </span>
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <select
                    aria-label="Processing Circuit Type"
                    value={procCircuitType}
                    onChange={(e) => setProcCircuitType(e.target.value)}
                    className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-[11px]"
                  >
                    <option value="gravity_dms_tromp">Gravity / DMS Tromp Partition</option>
                    <option value="grade_recovery_curve">Grade-Recovery Curve</option>
                    <option value="size_fraction_split">Size Fraction / Lump-Fines Split</option>
                    <option value="direct_shipping_blend">Direct Shipping / Crushing Blend</option>
                  </select>
                  <input
                    aria-label="Circuit Feed Tonnes"
                    type="number"
                    min="0"
                    value={procFeedTonnes}
                    onChange={(e) => setProcFeedTonnes(e.target.value)}
                    className="h-6 w-24 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-[11px] tabular-nums"
                  />
                  {procCircuitType === 'grade_recovery_curve' && (
                    <>
                      <input
                        aria-label="Mass Pull Percent"
                        type="number"
                        step="0.1"
                        value={procMassPull}
                        onChange={(e) => setProcMassPull(e.target.value)}
                        title="Mass Pull %"
                        className="h-6 w-16 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-[11px] tabular-nums"
                      />
                      <input
                        aria-label="Recovery Percent"
                        type="number"
                        step="0.1"
                        value={procRecovery}
                        onChange={(e) => setProcRecovery(e.target.value)}
                        title="Recovery %"
                        className="h-6 w-16 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-[11px] tabular-nums"
                      />
                    </>
                  )}
                  <button
                    type="button"
                    disabled={procBusy || !flowAPI.simulateProcessingCircuit}
                    onClick={async () => {
                      setProcBusy(true);
                      try {
                        const keyField = terminology.key_grade_field || 'Grade';
                        const feedT = Number(procFeedTonnes) || 0;
                        let parameters = {};
                        let feedQuality = { [keyField]: terminology.isCoal ? 23.0 : 42.0 };
                        if (procCircuitType === 'grade_recovery_curve') {
                          parameters = {
                            key_grade_field: keyField,
                            mass_pull_pct: Number(procMassPull) || 65,
                            recovery_pct: Number(procRecovery) || 84,
                          };
                        } else if (procCircuitType === 'gravity_dms_tromp') {
                          parameters = {
                            cutpoint_rd: terminology.isCoal ? 1.5 : 3.2,
                            ep_imperfection: 0.04,
                            invert_partition: !terminology.isCoal,
                            fractions: terminology.isCoal
                              ? [
                                  { rd: 1.35, mass_pct: 55, quality: { [keyField]: 26.5 } },
                                  { rd: 1.55, mass_pct: 25, quality: { [keyField]: 21.0 } },
                                  { rd: 1.90, mass_pct: 20, quality: { [keyField]: 11.0 } },
                                ]
                              : [
                                  { rd: 2.75, mass_pct: 35, quality: { [keyField]: 18.0 } },
                                  { rd: 3.30, mass_pct: 30, quality: { [keyField]: 36.0 } },
                                  { rd: 3.90, mass_pct: 35, quality: { [keyField]: 48.0 } },
                                ],
                          };
                        } else if (procCircuitType === 'size_fraction_split') {
                          parameters = {
                            streams: [
                              { name: 'Lump', mass_pct: 45, grade_factors: { [keyField]: 1.04 } },
                              { name: 'Fines', mass_pct: 40, grade_factors: { [keyField]: 0.98 } },
                              { name: 'Ultrafines', mass_pct: 15, is_reject: true, grade_factors: { [keyField]: 0.72 } },
                            ],
                          };
                        } else {
                          parameters = { dust_loss_pct: 1.5, moisture_delta_pct: 0.0 };
                        }
                        const res = await flowAPI.simulateProcessingCircuit({
                          site_id: currentSiteId || undefined,
                          circuit_type: procCircuitType,
                          feed_tonnes: feedT,
                          feed_quality: feedQuality,
                          parameters,
                        });
                        setProcResult(res);
                      } catch (err) {
                        showToast(err?.response?.data?.detail || 'Processing circuit simulation failed', 'error');
                      } finally {
                        setProcBusy(false);
                      }
                    }}
                    className="h-6 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white disabled:opacity-50"
                  >
                    {procBusy ? 'Running…' : 'Run Generalized Circuit'}
                  </button>
                </div>
              </div>
              {procResult && (
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] tabular-nums pt-1">
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">Yield / Mass Pull</div>
                    <div className="font-semibold text-emerald-400">{procResult.yield_pct}%</div>
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">{terminology.product_label}</div>
                    <div className="font-semibold">{Number(procResult.product_tonnes).toLocaleString()} t</div>
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">{terminology.reject_label}</div>
                    <div className="font-semibold">{Number(procResult.reject_tonnes).toLocaleString()} t</div>
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">Balance Error</div>
                    <div className="font-semibold">{procResult.mass_balance_error_t} t</div>
                  </div>
                </div>
              )}
            </div>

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
                  <svg viewBox="0 0 340 135" className="w-full h-32 rounded bg-[#090d16] border border-[var(--border-hairline)]">
                    <line x1="28" y1="15" x2="28" y2="112" stroke="#334155" strokeWidth="1" />
                    <line x1="28" y1="112" x2="322" y2="112" stroke="#334155" strokeWidth="1" />
                    {[0.25, 0.5, 0.75, 1.0].map((g) => (
                      <line key={g} x1="28" y1={112 - g * 92} x2="322" y2={112 - g * 92} stroke="#1e293b" strokeDasharray="3 3" strokeWidth="1" />
                    ))}
                    <polyline
                      fill="none"
                      stroke="#10b981"
                      strokeWidth="2.2"
                      points={washTableDetail.rows
                        .map((r, idx, arr) => {
                          const x = 28 + (idx / Math.max(1, arr.length - 1)) * 290;
                          const y = 112 - Math.min(1, Math.max(0, r.cumulative_yield || 0)) * 92;
                          return `${x},${y}`;
                        })
                        .join(' ')}
                    />
                    <polyline
                      fill="none"
                      stroke="#f59e0b"
                      strokeWidth="1.8"
                      strokeDasharray="4 2"
                      points={washTableDetail.rows
                        .map((r, idx, arr) => {
                          const x = 28 + (idx / Math.max(1, arr.length - 1)) * 290;
                          const ash = Number(r.product_quality?.Ash ?? 15);
                          const y = 112 - Math.min(1, Math.max(0, ash / 30)) * 92;
                          return `${x},${y}`;
                        })
                        .join(' ')}
                    />
                    {/* Live RD Cutpoint Marker */}
                    {(() => {
                      const rds = washTableDetail.rows.map((r) => Number(r.rd_cutpoint));
                      const minRd = Math.min(...rds);
                      const maxRd = Math.max(...rds);
                      const t = Math.max(0, Math.min(1, (circuitTargetRd - minRd) / Math.max(0.05, maxRd - minRd)));
                      const cx = 28 + t * 290;
                      return (
                        <g>
                          <line x1={cx} y1="14" x2={cx} y2="112" stroke="#38bdf8" strokeWidth="1.5" strokeDasharray="3 2" />
                          <text x={Math.min(268, cx + 4)} y="24" fill="#38bdf8" fontSize="8.5" fontWeight="700">
                            RD {circuitTargetRd.toFixed(2)}
                          </text>
                        </g>
                      );
                    })()}
                    <text x="32" y="12" fill="#10b981" fontSize="8.5">Yield %</text>
                    <text x="84" y="12" fill="#f59e0b" fontSize="8.5">Product Ash %</text>
                    {washTableDetail.rows.map((r, idx, arr) => {
                      const x = 28 + (idx / Math.max(1, arr.length - 1)) * 290;
                      return (
                        <text key={idx} x={x} y="126" textAnchor="middle" fill="#94a3b8" fontSize="8">
                          {Number(r.rd_cutpoint).toFixed(2)}
                        </text>
                      );
                    })}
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
                    onClick={() => handleSimulateCircuit()}
                    className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)]"
                  >
                    <FlaskConical className="h-3 w-3" /> Simulate Circuit
                  </button>
                </div>
                <div className="grid grid-cols-4 gap-2 text-[11px]">
                  <label className="block">
                    <span className="text-[var(--text-muted)]">Feed (t)</span>
                    <input type="number" value={circuitFeedTonnes} onChange={(e) => setCircuitFeedTonnes(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
                  </label>
                  <label className="block">
                    <span className="text-[var(--text-muted)]">ROM Ash %</span>
                    <input type="number" step="0.5" value={circuitFeedAsh} onChange={(e) => setCircuitFeedAsh(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
                  </label>
                  <label className="block">
                    <span className="text-[var(--text-muted)]">ROM CV</span>
                    <input type="number" step="0.5" value={circuitFeedCv} onChange={(e) => setCircuitFeedCv(e.target.value)} className="mt-0.5 h-6 w-full rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 tabular-nums" />
                  </label>
                  <label className="block">
                    <span className="text-[var(--text-muted)]">Cut RD: {circuitTargetRd.toFixed(2)}</span>
                    <input
                      type="range"
                      aria-label="DMC Cutpoint RD"
                      min="1.30"
                      max="1.75"
                      step="0.05"
                      value={circuitTargetRd}
                      onChange={(e) => setCircuitTargetRd(parseFloat(e.target.value))}
                      className="mt-1.5 w-full accent-[var(--accent-primary)]"
                    />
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
                    <tr key={op.operating_point_id} className="border-b border-[var(--border-hairline)]">
                      <td className="py-1.5 px-2 font-medium">{op.plant_name}</td>
                      <td className="py-1.5 px-2 text-violet-400 font-semibold">
                        RD {Number(op.selected_rd_cutpoint).toFixed(2)}
                      </td>
                      <td className="py-1.5 px-2 text-right">{Number(op.feed_tonnes || 0).toLocaleString()}</td>
                      <td className="py-1.5 px-2 text-right font-medium text-emerald-400">
                        {(Number(op.yield_fraction || 0) * 100).toFixed(1)}%
                      </td>
                      <td className="py-1.5 px-2 text-right">{Number(op.product_tonnes || 0).toLocaleString()}</td>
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
                    <tr key={b.balance_id} className="border-b border-[var(--border-hairline)]">
                      <td className="py-1.5 px-2 font-medium">{b.node_name}</td>
                      <td className="py-1.5 px-2 text-right">{Number(b.opening_tonnes || 0).toLocaleString()}</td>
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
                        <div className="inline-flex items-center gap-1.5">
                          <span>{b.utilization_percent != null ? `${b.utilization_percent}%` : '—'}</span>
                          {b.utilization_percent != null && (
                            <div className="h-1.5 w-12 rounded bg-[var(--surface-3)] overflow-hidden">
                              <div
                                className="h-full bg-amber-400"
                                style={{ width: `${Math.min(100, Math.max(0, Number(b.utilization_percent)))}%` }}
                              />
                            </div>
                          )}
                        </div>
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
