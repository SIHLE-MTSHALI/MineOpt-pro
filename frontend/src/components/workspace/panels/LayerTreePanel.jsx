import React from 'react';
import { Eye, EyeOff, Folder, Layers } from 'lucide-react';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const GROUPS = ['Geology', 'Design', 'Schedule', 'Flow & Plant'];

export default function LayerTreePanel() {
  const layers = useWorkspaceStore((s) => s.layers);
  const toggleLayer = useWorkspaceStore((s) => s.toggleLayer);
  const setActiveLayer = useWorkspaceStore((s) => s.setActiveLayer);
  const setLayerOpacity = useWorkspaceStore((s) => s.setLayerOpacity);
  const colorBy = useWorkspaceStore((s) => s.colorBy);

  const layerList = Object.values(layers);
  const activeLayer = layerList.find((l) => l.active) || layerList[0];

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-3 py-2">
        <span className="font-medium tracking-tight flex items-center gap-1.5">
          <Layers className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          Layer Control
        </span>
        <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
          {layerList.filter((l) => l.visible).length}/{layerList.length} on
        </span>
      </div>

      <div className="flex-1 overflow-y-auto p-2 space-y-3">
        {GROUPS.map((group) => {
          const items = layerList.filter((l) => l.group === group);
          if (items.length === 0) return null;
          return (
            <div key={group}>
              <div className="mb-1 flex items-center gap-1.5 px-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                <Folder className="h-3 w-3" />
                <span>{group}</span>
              </div>
              <div className="space-y-0.5">
                {items.map((layer) => (
                  <div
                    key={layer.id}
                    className={`flex items-center justify-between rounded-md px-2 py-1.5 transition-colors ${
                      layer.active
                        ? 'bg-[var(--accent-primary)]/12 text-[var(--text-primary)]'
                        : 'hover:bg-[var(--surface-2)] text-[var(--text-secondary)]'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => setActiveLayer(layer.id)}
                      className="flex flex-1 items-center gap-2 text-left min-w-0"
                    >
                      <span
                        className={`h-2 w-2 rounded-full shrink-0 ${
                          layer.active
                            ? 'bg-[var(--accent-primary)]'
                            : 'bg-[var(--border-strong)]'
                        }`}
                      />
                      <span className="truncate">{layer.label}</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => toggleLayer(layer.id)}
                      aria-label={`Toggle ${layer.label} visibility`}
                      className="ml-2 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    >
                      {layer.visible ? (
                        <Eye className="h-3.5 w-3.5" />
                      ) : (
                        <EyeOff className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                      )}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>

      {/* Active Layer Opacity & Attribute Legend */}
      <div className="border-t border-[var(--border-hairline)] p-3 space-y-3 bg-[var(--surface-0)]/50">
        {activeLayer && (
          <div>
            <div className="mb-1 flex items-center justify-between text-[11px]">
              <span className="text-[var(--text-secondary)] truncate">
                Opacity: {activeLayer.label}
              </span>
              <span className="tabular-nums text-[var(--text-primary)]">
                {Math.round(activeLayer.opacity * 100)}%
              </span>
            </div>
            <input
              type="range"
              aria-label="Active layer opacity"
              min="0.1"
              max="1"
              step="0.05"
              value={activeLayer.opacity}
              onChange={(e) => setLayerOpacity(activeLayer.id, parseFloat(e.target.value))}
              className="w-full accent-[var(--accent-primary)]"
            />
          </div>
        )}

        <div>
          <div className="mb-1 text-[11px] font-medium text-[var(--text-secondary)]">
            Legend ({colorBy})
          </div>
          <div className="grid grid-cols-2 gap-1 text-[11px] text-[var(--text-secondary)]">
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-[#2d3748]" /> Coal Seam
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-[#7c6f64]" /> Overburden
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-[#0a84ff]" /> Active Bench
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-[#ff9f0a]" /> ROM / CHPP
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
