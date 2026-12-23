import React from 'react';
import { useSite } from '../../context/SiteContext';
import { useWorkspaceStore } from '../../store/workspaceStore';
import { SOURCE_LABELS } from '../../cad/pointerTracker';

export default function CadStatusBar() {
  const { currentSite } = useSite();
  const cursorCoords = useWorkspaceStore((s) => s.cursorCoords);
  const cursorMeta = useWorkspaceStore((s) => s.cursorMeta);
  const snapMode = useWorkspaceStore((s) => s.snapMode);
  const displayMode = useWorkspaceStore((s) => s.displayMode);
  const cadTool = useWorkspaceStore((s) => s.cadTool);
  const activePeriodIndex = useWorkspaceStore((s) => s.activePeriodIndex);

  const fmt = (n) => (typeof n === 'number' && Number.isFinite(n) ? n.toFixed(2) : '0.00');
  const crsLabel = currentSite?.crs_epsg
    ? `EPSG:${currentSite.crs_epsg}${currentSite.crs_name ? ` (${currentSite.crs_name})` : ''}`
    : 'Local Cartesian (m)';

  const inViewport = Boolean(cursorMeta?.inViewport);
  const snapped = Boolean(cursorMeta?.snapped);
  const sourceLabel = SOURCE_LABELS[cursorMeta?.source || 'idle'] || '3D SPACE';
  const badgeText =
    snapped && cursorMeta?.snapKind
      ? `SNAP · ${String(cursorMeta.snapKind).toUpperCase()}`
      : sourceLabel;

  return (
    <footer className="flex h-6 shrink-0 items-center justify-between border-t border-[var(--border-hairline)] bg-[var(--surface-1)] px-3 text-[11px] text-[var(--text-secondary)] select-none">
      <div className="flex items-center gap-4 tabular-nums">
        <span data-testid="cad-coords" className="inline-flex items-center gap-2">
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              inViewport
                ? snapped
                  ? 'bg-emerald-400'
                  : 'bg-[var(--accent-primary)]'
                : 'bg-slate-500/70'
            }`}
            aria-hidden="true"
          />
          <span>
            <span title="Easting (m)">X</span>{' '}
            <strong className="font-medium text-[var(--text-primary)]">{fmt(cursorCoords.x)}</strong>
            {'  '}
            <span title="Northing (m)">Y</span>{' '}
            <strong className="font-medium text-[var(--text-primary)]">{fmt(cursorCoords.y)}</strong>
            {'  '}
            <span title="Elevation RL (m)">Z</span>{' '}
            <strong className="font-medium text-[var(--text-primary)]">{fmt(cursorCoords.z)}</strong>
          </span>
          {inViewport && (
            <span
              data-testid="cad-coord-source"
              className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 py-px text-[9px] font-semibold tracking-wider text-[var(--text-muted)]"
            >
              {badgeText}
            </span>
          )}
        </span>
        <span className="h-3 w-px bg-[var(--border-hairline)]" />
        <span>CRS: {crsLabel}</span>
      </div>

      <div className="flex items-center gap-3 uppercase tracking-wider text-[10px]">
        <span>Tool: {cadTool}</span>
        <span>Snap: {snapMode}</span>
        <span>Display: {displayMode}</span>
        <span className="tabular-nums">Period #{activePeriodIndex + 1}</span>
      </div>
    </footer>
  );
}
