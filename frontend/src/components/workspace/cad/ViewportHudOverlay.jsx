import React from 'react';
import { SlidersHorizontal } from 'lucide-react';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { SOURCE_LABELS } from '../../../cad/pointerTracker';
import { EXCAVATION_PALETTE } from '../../../cad/miningGeometry';

function formatCoord(n, hasDisplayValue) {
  if (!hasDisplayValue) return '—';
  return typeof n === 'number' && Number.isFinite(n) ? n.toFixed(2) : '0.00';
}

export function ViewportCursorCoordsHud() {
  const cursorCoords = useWorkspaceStore((s) => s.cursorCoords);
  const cursorMeta = useWorkspaceStore((s) => s.cursorMeta);

  const inViewport = Boolean(cursorMeta?.inViewport);
  const snapped = Boolean(cursorMeta?.snapped);
  const snapKind = cursorMeta?.snapKind;
  const sourceKey = cursorMeta?.source || 'idle';
  const sourceLabel = SOURCE_LABELS[sourceKey] || '3D SPACE';
  const hasDisplayValue =
    Boolean(cursorMeta?.hasValue) ||
    cursorCoords.x !== 0 ||
    cursorCoords.y !== 0 ||
    cursorCoords.z !== 0;

  const badgeText = inViewport
    ? snapped && snapKind
      ? `SNAP · ${String(snapKind).toUpperCase()}`
      : sourceLabel
    : hasDisplayValue
      ? 'LAST'
      : '3D POINTER';

  return (
    <div
      data-testid="viewport-cursor-coords"
      aria-label="3D pointer coordinates"
      className="pointer-events-none rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/92 backdrop-blur-md px-2.5 py-1.5 text-[10px] shadow-md min-w-[206px]"
    >
      <div className="flex items-center justify-between gap-2 pb-1 mb-1 border-b border-[var(--border-hairline)]">
        <span className="inline-flex items-center gap-1.5 font-semibold tracking-wider text-[9px] text-[var(--text-secondary)]">
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              inViewport
                ? snapped
                  ? 'bg-emerald-400 shadow-[0_0_6px_rgba(52,211,153,0.9)]'
                  : 'bg-[var(--accent-primary)] shadow-[0_0_6px_rgba(56,189,248,0.85)]'
                : 'bg-slate-500'
            }`}
          />
          {badgeText}
        </span>
        <span className="text-[9px] text-[var(--text-muted)] font-medium">m / mRL</span>
      </div>

      <div className="grid grid-cols-[auto_1fr] gap-x-2.5 gap-y-0.5 tabular-nums font-mono text-[11px] leading-tight">
        <span className="font-semibold text-rose-400" title="Easting (X)">X</span>
        <span className="text-right font-medium text-[var(--text-primary)]">
          {formatCoord(cursorCoords.x, hasDisplayValue)}
        </span>
        <span className="font-semibold text-emerald-400" title="Northing (Y)">Y</span>
        <span className="text-right font-medium text-[var(--text-primary)]">
          {formatCoord(cursorCoords.y, hasDisplayValue)}
        </span>
        <span className="font-semibold text-sky-400" title="Elevation RL (Z)">Z</span>
        <span className="text-right font-medium text-[var(--text-primary)]">
          {formatCoord(cursorCoords.z, hasDisplayValue)}
        </span>
      </div>
    </div>
  );
}

function chooseBarLengthMeters(worldWidthEstimate) {
  const target = Math.max(10, worldWidthEstimate * 0.14);
  const mag = Math.pow(10, Math.floor(Math.log10(target)));
  const norm = target / mag;
  if (norm <= 1.5) return 1 * mag;
  if (norm <= 3.5) return 2 * mag;
  if (norm <= 7.5) return 5 * mag;
  return 10 * mag;
}

export default function ViewportHudOverlay({
  azimuthDeg = 45,
  pxPerMeter = 0.08,
  colorBy = 'progress',
  minedOutStyle = 'eop_void',
  viewMode = 'pit',
  heatmapMeta = null,
  terrainBounds = null,
  activeContours = null,
  siteSeams = [],
  periodLabel = null,
  vex = 3,
  onSetVex,
  onSnapCamera,
  clippingBox,
  onChangeClipping,
  onSyncSection2D,
}) {
  const safePpm = Math.max(0.002, pxPerMeter);
  const estWorldW = 900 / safePpm;
  const barMeters = chooseBarLengthMeters(estWorldW);
  const barPx = Math.max(44, Math.min(180, Math.round(barMeters * safePpm)));
  const barLabel = barMeters >= 1000 ? `${(barMeters / 1000).toFixed(1)} km` : `${barMeters} m`;

  const minZ = terrainBounds?.min_rl ?? 1005;
  const maxZ = terrainBounds?.max_rl ?? 1230;

  const isHigherBetter =
    heatmapMeta?.attribute === 'thickness_m' || heatmapMeta?.attribute === 'cv_mj_kg';
  const midVal =
    heatmapMeta && Number.isFinite(heatmapMeta.p5) && Number.isFinite(heatmapMeta.p95)
      ? ((heatmapMeta.p5 + heatmapMeta.p95) * 0.5).toFixed(1)
      : '—';

  return (
    <>
      {/* Bottom-Left Engineering Color Legend + Dynamic Scale Bar */}
      <div className="pointer-events-none absolute left-3 bottom-12 z-10 flex flex-col gap-1.5">
        <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-1)]/92 backdrop-blur-md px-2.5 py-1.5 text-[10px] text-[var(--text-secondary)] shadow-md">
          {viewMode === 'heatmap' && heatmapMeta ? (
            <div className="flex flex-col gap-1 min-w-[168px]">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[var(--text-primary)]">{heatmapMeta.label}</span>
                <span className="text-[9px] text-[var(--text-muted)]">{heatmapMeta.unit}</span>
              </div>
              <div
                className={`h-2.5 w-full rounded ${
                  isHigherBetter
                    ? 'bg-gradient-to-r from-[#ef4444] via-[#f59e0b] to-[#10b981]'
                    : 'bg-gradient-to-r from-[#10b981] via-[#f59e0b] to-[#ef4444]'
                }`}
              />
              <div className="flex justify-between tabular-nums text-[9px]">
                <span>{Number(heatmapMeta.p5 ?? heatmapMeta.min_val).toFixed(1)}</span>
                <span>{midVal}</span>
                <span>{Number(heatmapMeta.p95 ?? heatmapMeta.max_val).toFixed(1)}+</span>
              </div>
            </div>
          ) : colorBy === 'ash' ? (
            <div className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-primary)]">Ash Content (% ADB)</span>
              <div className="h-2 w-32 rounded bg-gradient-to-r from-[#22c55e] via-[#eab308] to-[#ef4444]" />
              <div className="flex justify-between tabular-nums text-[9px]">
                <span>4%</span>
                <span>14%</span>
                <span>24%+</span>
              </div>
            </div>
          ) : colorBy === 'cv' ? (
            <div className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-primary)]">Calorific Value (MJ/kg)</span>
              <div className="h-2 w-32 rounded bg-gradient-to-r from-[#ef4444] via-[#eab308] to-[#22c55e]" />
              <div className="flex justify-between tabular-nums text-[9px]">
                <span>16</span>
                <span>20</span>
                <span>24+</span>
              </div>
            </div>
          ) : colorBy === 'progress' ? (
            <div className="flex flex-col gap-1 min-w-[186px]">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[var(--text-primary)]">4D Excavation State</span>
                <span className="text-[9px] text-[var(--text-muted)] uppercase">
                  {minedOutStyle === 'eop_void' ? 'EOP Void' : minedOutStyle === 'ghost' ? 'Ghost' : 'Seq Wave'}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-x-3 gap-y-0.5">
                <span className="inline-flex items-center gap-1">
                  <span className="h-2 w-2 rounded-sm" style={{ background: EXCAVATION_PALETTE.activeCoalFill }} /> Active Coal
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-2 w-2 rounded-sm" style={{ background: EXCAVATION_PALETTE.activeWasteFill }} /> Active Waste
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-2 w-2 rounded-sm border border-[#fca5a5]" style={{ background: 'linear-gradient(180deg, rgba(239,68,68,0.4) 45%, #f59e0b 45%)' }} /> Partial Cut
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-2 w-2 rounded-sm border border-[#64748b]" style={{ background: minedOutStyle === 'sequence_wave' ? '#2563eb' : EXCAVATION_PALETTE.minedVoidFloor }} /> Mined Out
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-2 w-2 rounded-sm border border-[#475569] opacity-60" style={{ background: EXCAVATION_PALETTE.futureWasteFill }} /> Future Bench
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-2 w-2 rounded-sm bg-[#f59e0b]" /> Haul Ramp
                </span>
              </div>
              {periodLabel && (
                <div className="mt-0.5 border-t border-[var(--border-hairline)] pt-0.5 text-[9px] text-[var(--accent-primary)] tabular-nums truncate max-w-[210px]">
                  Period: {periodLabel}
                </div>
              )}
            </div>
          ) : colorBy === 'period' ? (
            <div className="flex flex-col gap-1 min-w-[168px]">
              <span className="font-semibold text-[var(--text-primary)]">Mining Period Sequence</span>
              <div className="h-2.5 w-full rounded bg-gradient-to-r from-[#312e81] via-[#2563eb] to-[#14b8a6]" />
              <div className="flex justify-between tabular-nums text-[9px]">
                <span>Early</span>
                <span>Mid-Life</span>
                <span>Late</span>
              </div>
            </div>
          ) : colorBy === 'resource' ? (
            <div className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-primary)]">Assigned Fleet / Resource</span>
              <span className="text-[9px] text-[var(--text-muted)]">Unique color per excavator / equipment unit</span>
            </div>
          ) : (
            <div className="flex flex-col gap-1">
              <div className="flex items-center justify-between gap-3">
                <span className="font-semibold text-[var(--text-primary)]">Stratigraphy &amp; CAD</span>
                <span className="tabular-nums text-[9px] text-[var(--text-muted)]">
                  DTM {Math.round(minZ)}–{Math.round(maxZ)} mRL
                </span>
              </div>
              <div className="grid grid-cols-2 gap-x-3 gap-y-0.5">
                {Array.isArray(siteSeams) && siteSeams.length > 0 ? (
                  siteSeams.slice(0, 4).map((sm) => (
                    <span key={sm.name} className="inline-flex items-center gap-1 truncate max-w-[100px]">
                      <span className="h-2 w-2 rounded-full shrink-0" style={{ background: sm.color }} />
                      <span className="truncate">{sm.name}</span>
                    </span>
                  ))
                ) : (
                  <span className="inline-flex items-center gap-1 col-span-2 text-[var(--text-muted)]">
                    No seam horizons loaded yet
                  </span>
                )}
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-[#b08d6a]" /> Overburden</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-[#38bdf8]" /> Pit Shell</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-[#1e293b] border border-[#fbbf24]" /> Coal Block</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-[#f59e0b]" /> Haul Ramp</span>
              </div>
              {activeContours?.contour_count > 0 && (
                <div className="mt-0.5 border-t border-[var(--border-hairline)] pt-0.5 text-[9px] text-[var(--accent-primary)] tabular-nums">
                  Contours: {activeContours.attribute} ({activeContours.min_val}–{activeContours.max_val}{' '}
                  {activeContours.unit})
                </div>
              )}
            </div>
          )}
        </div>

        {/* Dynamic Metric Scale Bar */}
        <div className="inline-flex items-center gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-1)]/92 px-2.5 py-1 text-[10px] tabular-nums shadow">
          <div className="flex flex-col">
            <div className="flex items-end" style={{ width: `${barPx}px` }}>
              <div className="h-2 w-1/2 border-b-2 border-l-2 border-r border-[var(--text-primary)] bg-[var(--text-primary)]/20" />
              <div className="h-2 w-1/2 border-b-2 border-r-2 border-[var(--text-primary)]" />
            </div>
          </div>
          <span className="font-semibold text-[var(--text-primary)]">{barLabel}</span>
          <span className="text-[var(--text-muted)]">Z {vex}×</span>
        </div>
      </div>

      {/* Bottom-Right Live Rotating Compass Rose & Quick Z-Scale */}
      <div className="pointer-events-auto absolute right-3 bottom-12 z-10 flex flex-col items-end gap-1.5">
        {clippingBox?.enabled && (
          <div className="flex flex-col gap-1.5 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/95 backdrop-blur-md p-2 text-[10px] shadow-lg w-56">
            <div className="flex items-center justify-between font-semibold text-[var(--accent-primary)]">
              <span className="inline-flex items-center gap-1">
                <SlidersHorizontal className="h-3 w-3" /> 3D Section Slicer
              </span>
              <button
                type="button"
                onClick={onSyncSection2D}
                className="rounded bg-[var(--accent-primary)] px-1.5 py-0.5 text-[9px] font-medium text-white"
              >
                Open 2D Cut
              </button>
            </div>
            <div className="flex items-center gap-1.5">
              <select
                aria-label="Slicer orientation"
                value={clippingBox.mode}
                onChange={(e) => onChangeClipping({ mode: e.target.value })}
                className="h-5 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-[10px]"
              >
                <option value="ew">E–W Slice</option>
                <option value="ns">N–S Slice</option>
                <option value="z">Bench RL</option>
              </select>
              <input
                type="range"
                aria-label="Slice position"
                min={5}
                max={95}
                value={clippingBox.positionPct}
                onChange={(e) => onChangeClipping({ positionPct: Number(e.target.value) })}
                className="flex-1 accent-[var(--accent-primary)]"
              />
              <span className="tabular-nums w-7 text-right">{clippingBox.positionPct}%</span>
            </div>
          </div>
        )}

        <div className="flex items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-1)]/92 backdrop-blur-md p-1.5 shadow-md">
          <div className="flex flex-col gap-0.5 text-[9px] text-[var(--text-secondary)]">
            <span className="font-semibold text-[var(--text-primary)]">Z Scale</span>
            <select
              aria-label="Vertical exaggeration"
              value={vex}
              onChange={(e) => onSetVex(Number(e.target.value))}
              className="h-5 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-[10px] font-medium text-[var(--text-primary)]"
            >
              {[1, 2, 3, 5, 8, 10].map((v) => (
                <option key={v} value={v}>
                  {v}×
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={() => onSnapCamera('plan')}
            title="Click to snap North-Up Plan View"
            className="flex h-12 w-12 items-center justify-center rounded-full border border-[var(--border-hairline)] bg-[var(--surface-0)]/80 hover:border-[var(--accent-primary)]"
          >
            <svg width="40" height="40" viewBox="0 0 40 40" style={{ transform: `rotate(${-azimuthDeg}deg)` }}>
              <circle cx="20" cy="20" r="18" fill="none" stroke="rgba(148,163,184,0.3)" strokeWidth="1" />
              <polygon points="20,4 24,20 20,17 16,20" fill="#ef4444" />
              <polygon points="20,36 24,20 20,23 16,20" fill="#64748b" />
              <text x="20" y="13" textAnchor="middle" fontSize="7" fontWeight="700" fill="#f8fafc">
                N
              </text>
            </svg>
          </button>
        </div>
      </div>
    </>
  );
}
