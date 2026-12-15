import React, { useEffect, useState } from 'react';
import { Background, Controls, ReactFlow } from '@xyflow/react';
import { GitBranch } from 'lucide-react';
import { flowAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

export default function MaterialFlowPanel() {
  const { currentSiteId } = useSite();
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const [networks, setNetworks] = useState([]);
  const [activeNetworkId, setActiveNetworkId] = useState(null);
  const [nodes, setNodes] = useState([]);
  const [edges, setEdges] = useState([]);

  useEffect(() => {
    if (!currentSiteId) {
      return undefined;
    }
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

  const visibleNetworks = currentSiteId ? networks : [];
  const effectiveNetworkId = currentSiteId ? activeNetworkId : null;

  useEffect(() => {
    if (!effectiveNetworkId) {
      return undefined;
    }
    let cancelled = false;
    flowAPI
      .getNetworkFull(effectiveNetworkId)
      .then((net) => {
        if (cancelled) return;
        const rfNodes = (net.nodes || []).map((n, idx) => ({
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
            border: '1px solid var(--border-strong)',
            borderRadius: '10px',
            fontSize: '11px',
            padding: '8px 12px',
          },
        }));
        const rfEdges = (net.arcs || []).map((a) => ({
          id: a.arc_id,
          source: a.from_node_id,
          target: a.to_node_id,
          label: a.max_throughput_tph ? `${a.max_throughput_tph} t/h` : undefined,
          animated: true,
          style: { stroke: 'var(--accent-primary)' },
        }));
        setNodes(rfNodes);
        setEdges(rfEdges);
      })
      .catch(() => {
        if (!cancelled) {
          setNodes([]);
          setEdges([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [effectiveNetworkId]);

  const visibleNodes = effectiveNetworkId ? nodes : [];
  const visibleEdges = effectiveNetworkId ? edges : [];

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <GitBranch className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">Material Flow & CHPP Network</span>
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
        </div>
        <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
          {visibleNodes.length} nodes · {visibleEdges.length} arcs
        </span>
      </div>

      <div className="flex-1 min-h-0">
        {visibleNodes.length === 0 ? (
          <div className="flex h-full items-center justify-center text-[var(--text-muted)]">
            No flow network nodes configured for this site yet.
          </div>
        ) : (
          <ReactFlow
            nodes={visibleNodes}
            edges={visibleEdges}
            fitView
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
            <Controls />
          </ReactFlow>
        )}
      </div>
    </div>
  );
}
