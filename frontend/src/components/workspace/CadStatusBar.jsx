import React from 'react';
import { useSite } from '../../context/SiteContext';
import { useWorkspaceStore } from '../../store/workspaceStore';

export default function CadStatusBar() {
  const { currentSite } = useSite();
  const cursorCoords = useWorkspaceStore((s) => s.cursorCoords);
  const snapMode = useWorkspaceStore((s) => s.snapMode);
  const displayMode = useWorkspaceStore((s) => s.displayMode);
  const cadTool = useWorkspaceStore((s) => s.cadTool);
  const activePeriodIndex = useWorkspaceStore((s) => s.activePeriodIndex);

  const fmt = (n) => (typeof n === 'number' && Number.isFinite(n) ? n.toFixed(2) : '0.00');
  const crsLabel = currentSite?.crs_epsg
    ? `EPSG:${currentSite.crs_epsg}${currentSite.crs_name ? ` (${currentSite.crs_name})` : ''}`
    : 'Local Cartesian (m)';

  return (
    <footer className="flex h-6 shrink-0 items-center justify-between border-t border-[var(--border-hairline)] bg-[var(--surface-1)] px-3 text-[11px] text-[var(--text-secondary)] select-none">
      <div className="flex items-center gap-4 tabular-nums">
        <span data-testid="cad-coords">
          X <strong className="font-medium text-[var(--text-primary)]">{fmt(cursorCoords.x)}</strong>
          {'  '}Y <strong className="font-medium text-[var(--text-primary)]">{fmt(cursorCoords.y)}</strong>
          {'  '}Z <strong className="font-medium text-[var(--text-primary)]">{fmt(cursorCoords.z)}</strong>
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
