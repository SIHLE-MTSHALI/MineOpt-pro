import React, { useEffect, useState } from 'react';
import { Crosshair, Eye, Flame, Globe, Info, Layers, Mountain, X } from 'lucide-react';
import { boreholeAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

function Row({ label, value }) {
  return (
    <div className="flex items-center justify-between gap-2 py-1 border-b border-[var(--border-hairline)] last:border-b-0">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="font-medium tabular-nums text-[var(--text-primary)] text-right truncate">
        {value ?? '—'}
      </span>
    </div>
  );
}

const VIEW_MODES = [
  { id: 'pit', label: 'Carved Pit', desc: 'Open pit excavation & ramp', icon: Mountain },
  { id: 'xray', label: 'Subsurface X-Ray', desc: 'Translucent topo + coal seams', icon: Eye },
  { id: 'heatmap', label: 'Strip Ratio Map', desc: 'Minex gridded BCM/t & quality', icon: Flame },
  { id: 'fence', label: '3D Fence Cutaway', desc: 'Vertical seam correlation', icon: Layers },
  { id: 'lease', label: 'Full USGS Lease', desc: 'All drillholes & relief bounds', icon: Globe },
];

function miniLithColor(lith, seam) {
  if (seam) return '#f59e0b';
  const l = String(lith || '').toLowerCase();
  if (l.includes('coal')) return '#f59e0b';
  if (l.includes('sand')) return '#d4a373';
  if (l.includes('clink')) return '#dc2626';
  if (l.includes('clay')) return '#a78bfa';
  return '#64748b';
}

export default function PropertiesInspectorPanel() {
  const { currentSite } = useSite();
  const selectedEntity = useWorkspaceStore((s) => s.selectedEntity);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const viewMode = useWorkspaceStore((s) => s.viewMode);
  const setViewMode = useWorkspaceStore((s) => s.setViewMode);
  const sceneCatalog = useWorkspaceStore((s) => s.sceneCatalog);
  const requestCameraFocus = useWorkspaceStore((s) => s.requestCameraFocus);

  const [bhDetail, setBhDetail] = useState(null);

  const isBoreholeSelection =
    selectedEntity?.type === 'Borehole' || selectedEntity?.type === 'Borehole Interval';
  const selCollarId = isBoreholeSelection ? selectedEntity?.id : null;

  useEffect(() => {
    if (!selCollarId || !boreholeAPI?.getDetails) return undefined;
    let cancelled = false;
    boreholeAPI
      .getDetails(selCollarId)
      .then((res) => {
        if (!cancelled) setBhDetail(res);
      })
      .catch(() => {
        if (!cancelled) setBhDetail(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selCollarId]);

  const data = selectedEntity?.data || {};
  const counts = sceneCatalog?.counts || {};

  const focusPoint =
    bhDetail && Number.isFinite(bhDetail.easting)
      ? [bhDetail.easting, bhDetail.northing, bhDetail.elevation]
      : Number.isFinite(data.easting) && Number.isFinite(data.northing)
        ? [data.easting, data.northing, data.elevation ?? 1060]
        : Number.isFinite(data.easting_x) && Number.isFinite(data.northing_y)
          ? [data.easting_x, data.northing_y, data.elevation_z ?? 1060]
          : null;

  const activeBhIntervals = isBoreholeSelection && bhDetail?.collar_id === selCollarId ? bhDetail.intervals || [] : [];
  const maxTd = Math.max(10, Number(bhDetail?.total_depth || data.total_depth_m || 80));

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-3 py-2">
        <span className="font-medium tracking-tight flex items-center gap-1.5">
          <Info className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          Properties Inspector
        </span>
        {selectedEntity && (
          <button
            type="button"
            onClick={() => setSelectedEntity(null)}
            aria-label="Clear selection"
            className="text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-3 space-y-3">
        {!selectedEntity ? (
          <div className="space-y-3">
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5">
                Active Site Context
              </div>
              <Row label="Site Name" value={currentSite?.name} />
              <Row label="Time Zone" value={currentSite?.time_zone} />
              <Row label="Units" value={currentSite?.unit_system} />
              <Row label="CRS EPSG" value={currentSite?.crs_epsg} />
            </div>

            {/* Live Mine Telemetry Card */}
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5">
                3D Model Summary
              </div>
              <div className="grid grid-cols-2 gap-1.5 text-[11px]">
                <div className="rounded bg-[var(--surface-1)] px-2 py-1 border border-[var(--border-hairline)]">
                  <div className="text-[9px] text-[var(--text-muted)]">Boreholes</div>
                  <div className="font-semibold tabular-nums">{counts.boreholes ?? 0}</div>
                </div>
                <div className="rounded bg-[var(--surface-1)] px-2 py-1 border border-[var(--border-hairline)]">
                  <div className="text-[9px] text-[var(--text-muted)]">TIN Surfaces</div>
                  <div className="font-semibold tabular-nums">{counts.surfaces ?? 0}</div>
                </div>
                <div className="rounded bg-[var(--surface-1)] px-2 py-1 border border-[var(--border-hairline)]">
                  <div className="text-[9px] text-[var(--text-muted)]">Mining Blocks</div>
                  <div className="font-semibold tabular-nums">{counts.areas ?? 0}</div>
                </div>
                <div className="rounded bg-[var(--surface-1)] px-2 py-1 border border-[var(--border-hairline)]">
                  <div className="text-[9px] text-[var(--text-muted)]">Topo Relief</div>
                  <div className="font-semibold tabular-nums">
                    {counts.reliefM ? `${Math.round(counts.reliefM)} m` : '—'}
                  </div>
                </div>
              </div>
            </div>

            {/* Quick 3D Engineering Views */}
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5">
                3D Engineering Lenses
              </div>
              <div className="space-y-1">
                {VIEW_MODES.map((m) => {
                  const Icon = m.icon;
                  const active = viewMode === m.id;
                  return (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => setViewMode(m.id)}
                      className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors ${
                        active
                          ? 'bg-[var(--accent-primary)]/18 text-[var(--accent-primary)] border border-[var(--accent-primary)]/40'
                          : 'hover:bg-[var(--surface-2)] text-[var(--text-secondary)] border border-transparent'
                      }`}
                    >
                      <Icon className="h-3.5 w-3.5 shrink-0" />
                      <div className="min-w-0">
                        <div className="font-medium leading-tight">{m.label}</div>
                        <div className="text-[10px] text-[var(--text-muted)] truncate">{m.desc}</div>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="rounded-lg border border-[var(--accent-primary)]/30 bg-[var(--accent-primary)]/8 p-3">
              <div className="flex items-center justify-between gap-2">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--accent-primary)]">
                  {selectedEntity.type}
                </div>
                {focusPoint && (
                  <button
                    type="button"
                    onClick={() => requestCameraFocus({ mode: 'point', point: focusPoint, radius: 320 })}
                    className="inline-flex items-center gap-1 rounded bg-[var(--accent-primary)] px-2 py-0.5 text-[10px] font-medium text-white hover:opacity-90"
                  >
                    <Crosshair className="h-3 w-3" /> Zoom To
                  </button>
                )}
              </div>
              <div className="mt-0.5 text-sm font-semibold truncate">
                {selectedEntity.label || selectedEntity.id}
              </div>
            </div>

            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-2">
                Attributes
              </div>
              {Object.entries(data)
                .filter(([, v]) => v !== null && typeof v !== 'object')
                .slice(0, 14)
                .map(([k, v]) => (
                  <Row key={k} label={k.replace(/_/g, ' ')} value={String(v)} />
                ))}
            </div>

            {isBoreholeSelection && activeBhIntervals.length > 0 && (
              <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-1.5">
                  Downhole Strip Log ({bhDetail?.hole_id})
                </div>
                <svg viewBox="0 0 210 175" className="w-full h-40 rounded bg-[#090d16]">
                  {activeBhIntervals.slice(0, 32).map((iv, i) => {
                    const y0 = 8 + (Number(iv.from_depth || 0) / maxTd) * 155;
                    const y1 = 8 + (Number(iv.to_depth || 0) / maxTd) * 155;
                    const h = Math.max(2.5, y1 - y0);
                    const col = miniLithColor(iv.lithology_code, iv.seam_name);
                    return (
                      <g key={i}>
                        <rect x="34" y={y0} width="26" height={h} fill={col} />
                        {iv.seam_name && (
                          <text x="66" y={y0 + Math.min(9, h * 0.7)} fontSize="8" fill="#fde68a" fontWeight="600">
                            {iv.seam_name} ({(iv.to_depth - iv.from_depth).toFixed(1)}m)
                          </text>
                        )}
                      </g>
                    );
                  })}
                  <text x="4" y="15" fontSize="7" fill="#94a3b8">0m</text>
                  <text x="4" y="164" fontSize="7" fill="#94a3b8">{Math.round(maxTd)}m</text>
                </svg>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
