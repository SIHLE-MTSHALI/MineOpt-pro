import React from 'react';
import { Info, X } from 'lucide-react';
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

export default function PropertiesInspectorPanel() {
  const { currentSite } = useSite();
  const selectedEntity = useWorkspaceStore((s) => s.selectedEntity);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);

  const data = selectedEntity?.data || {};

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

      <div className="flex-1 overflow-y-auto p-3 space-y-4">
        {!selectedEntity ? (
          <div className="space-y-3">
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-2">
                Active Site Context
              </div>
              <Row label="Site Name" value={currentSite?.name} />
              <Row label="Time Zone" value={currentSite?.time_zone} />
              <Row label="Units" value={currentSite?.unit_system} />
              <Row label="CRS EPSG" value={currentSite?.crs_epsg} />
            </div>
            <p className="text-[11px] leading-relaxed text-[var(--text-muted)]">
              Click any mining block, borehole, stockpile, schedule task, or flow node to inspect its spatial, quality, and capacity attributes.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="rounded-lg border border-[var(--accent-primary)]/30 bg-[var(--accent-primary)]/8 p-3">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--accent-primary)]">
                {selectedEntity.type}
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
          </div>
        )}
      </div>
    </div>
  );
}
