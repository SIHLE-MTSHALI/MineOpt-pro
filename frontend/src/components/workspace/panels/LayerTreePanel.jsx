import React, { useState } from 'react';
import { ChevronDown, ChevronRight, Crosshair, Eye, EyeOff, Folder, Layers } from 'lucide-react';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const GROUPS = ['Geology', 'Design', 'Schedule', 'Flow & Plant'];

const SEAM_SWATCH = {
  ANDERSON: '#f59e0b',
  'DIETZ 2': '#fb923c',
  'DIETZ 3': '#ef4444',
  CANYON: '#ec4899',
  'LOWER CANYON': '#c084fc',
  SMITH: '#38bdf8',
  ROLAND: '#2dd4bf',
};

function surfaceSwatch(surf) {
  const st = surf.surface_type || 'terrain';
  if (st === 'pit_design') return '#38bdf8';
  if (st === 'dump_design') return '#a855f7';
  if (st === 'seam_roof' || st === 'seam_floor') {
    const key = String(surf.seam_name || '').toUpperCase().trim();
    return SEAM_SWATCH[key] || '#f59e0b';
  }
  return /excavated/i.test(surf.name || '') || surf.source_type === 'pit_carved'
    ? '#22c55e'
    : '#94a3b8';
}

export default function LayerTreePanel() {
  const layers = useWorkspaceStore((s) => s.layers);
  const toggleLayer = useWorkspaceStore((s) => s.toggleLayer);
  const setActiveLayer = useWorkspaceStore((s) => s.setActiveLayer);
  const setLayerOpacity = useWorkspaceStore((s) => s.setLayerOpacity);
  const colorBy = useWorkspaceStore((s) => s.colorBy);
  const sceneCatalog = useWorkspaceStore((s) => s.sceneCatalog);
  const hiddenSurfaceIds = useWorkspaceStore((s) => s.hiddenSurfaceIds);
  const toggleSurfaceVisibility = useWorkspaceStore((s) => s.toggleSurfaceVisibility);
  const requestCameraFocus = useWorkspaceStore((s) => s.requestCameraFocus);

  const [surfacesOpen, setSurfacesOpen] = useState(true);

  const layerList = Object.values(layers);
  const activeLayer = layerList.find((l) => l.active) || layerList[0];
  const surfaces = sceneCatalog?.surfaces || [];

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

        {/* Hierarchical Surfaces & Seams Explorer */}
        {surfaces.length > 0 && (
          <div className="border-t border-[var(--border-hairline)] pt-2">
            <button
              type="button"
              onClick={() => setSurfacesOpen((o) => !o)}
              className="mb-1 flex w-full items-center justify-between px-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            >
              <span className="flex items-center gap-1">
                {surfacesOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                Surfaces &amp; Seams
              </span>
              <span className="tabular-nums text-[10px]">
                {surfaces.filter((sf) => !hiddenSurfaceIds[sf.surface_id]).length}/{surfaces.length}
              </span>
            </button>

            {surfacesOpen && (
              <div className="space-y-0.5">
                {surfaces.map((surf) => {
                  const isHidden = Boolean(hiddenSurfaceIds[surf.surface_id]);
                  const col = surfaceSwatch(surf);
                  return (
                    <div
                      key={surf.surface_id}
                      className="flex items-center justify-between rounded-md px-2 py-1 hover:bg-[var(--surface-2)] text-[11px] text-[var(--text-secondary)]"
                    >
                      <button
                        type="button"
                        onClick={() =>
                          surf.surface_type === 'pit_design'
                            ? requestCameraFocus({ mode: 'pit' })
                            : surf.center
                              ? requestCameraFocus({ mode: 'point', point: surf.center, radius: surf.radius || 900 })
                              : requestCameraFocus({ mode: 'lease' })
                        }
                        title={`Zoom to ${surf.name}`}
                        className="flex flex-1 items-center gap-1.5 text-left min-w-0 group"
                      >
                        <span
                          className="h-2.5 w-2.5 rounded-sm shrink-0 border border-white/15"
                          style={{ backgroundColor: col, opacity: isHidden ? 0.35 : 1 }}
                        />
                        <span className={`truncate ${isHidden ? 'text-[var(--text-muted)] line-through' : ''}`}>
                          {surf.name}
                        </span>
                        <Crosshair className="h-2.5 w-2.5 opacity-0 group-hover:opacity-75 shrink-0 text-[var(--accent-primary)]" />
                      </button>

                      <button
                        type="button"
                        onClick={() => toggleSurfaceVisibility(surf.surface_id)}
                        aria-label={`Toggle surface ${surf.name}`}
                        className="ml-1.5 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      >
                        {!isHidden ? (
                          <Eye className="h-3.5 w-3.5" />
                        ) : (
                          <EyeOff className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                        )}
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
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
              <span className="h-2.5 w-2.5 rounded-sm bg-[#0f172a] border border-[#fbbf24]" /> Coal Seam
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-[#b08d6a]" /> Overburden
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-[#38bdf8]" /> Pit Shell
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-sm bg-[#f59e0b]" /> Haul / ROM
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
