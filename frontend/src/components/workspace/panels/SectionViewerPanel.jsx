import React, { useEffect, useState } from 'react';
import { ArrowLeft, ArrowRight, RefreshCw, SlidersHorizontal } from 'lucide-react';
import { blockModelAPI, pitDesignAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const SURFACE_COLORS = {
  terrain: '#22c55e',
  pit_design: '#38bdf8',
  seam_roof: '#f59e0b',
  seam_floor: '#f97316',
  dump_design: '#a855f7',
};

export default function SectionViewerPanel() {
  const { currentSiteId } = useSite();
  const sectionLine = useWorkspaceStore((s) => s.sectionLine);
  const setSectionLine = useWorkspaceStore((s) => s.setSectionLine);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const sceneRevision = useWorkspaceStore((s) => s.sceneRevision);

  const worldOrigin = useWorkspaceStore((s) => s.worldOrigin);
  const [swathWidth, setSwathWidth] = useState(250);
  const [sliceData, setSliceData] = useState(null);
  const [loading, setLoading] = useState(false);

  const cx = worldOrigin?.x || 0;
  const cy = worldOrigin?.y || 0;
  const activeLine = sectionLine || {
    start: [cx - 900, cy],
    end: [cx + 900, cy],
    swathWidth: 250,
  };

  const setOrientation = (mode) => {
    if (mode === 'ns') {
      setSectionLine({ start: [cx, cy - 900], end: [cx, cy + 900], swathWidth });
    } else if (mode === 'diag') {
      setSectionLine({ start: [cx - 700, cy - 700], end: [cx + 700, cy + 700], swathWidth });
    } else {
      setSectionLine({ start: [cx - 900, cy], end: [cx + 900, cy], swathWidth });
    }
  };

  const fetchSlice = async (line, swath) => {
    if (!currentSiteId) return;
    setLoading(true);
    try {
      const bms = await blockModelAPI.listBySite(currentSiteId).catch(() => []);
      const res = await pitDesignAPI.sectionSlice({
        site_id: currentSiteId,
        start: line.start,
        end: line.end,
        swath_width_m: Number(swath) || 40,
        block_model_id: bms?.[0]?.model_id || null,
      });
      setSliceData(res);
    } catch {
      setSliceData(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (currentSiteId) {
      fetchSlice(activeLine, swathWidth);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentSiteId, sectionLine, sceneRevision]);

  const stepSection = (dirM) => {
    const dx = activeLine.end[0] - activeLine.start[0];
    const dy = activeLine.end[1] - activeLine.start[1];
    const len = Math.hypot(dx, dy) || 1;
    const nx = (-dy / len) * dirM;
    const ny = (dx / len) * dirM;
    const next = {
      start: [activeLine.start[0] + nx, activeLine.start[1] + ny],
      end: [activeLine.end[0] + nx, activeLine.end[1] + ny],
      swathWidth,
    };
    setSectionLine(next);
  };

  const W = 760;
  const H = 190;
  const padL = 46;
  const padR = 16;
  const padT = 14;
  const padB = 22;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const lengthM = sliceData?.length_m || 120;
  const zMin = sliceData?.z_min ?? -20;
  const zMax = sliceData?.z_max ?? 40;
  const zSpan = zMax - zMin || 1;

  const mapX = (ch) => padL + (ch / lengthM) * plotW;
  const mapY = (z) => padT + ((zMax - z) / zSpan) * plotH;

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium">2D Geological &amp; Pit Cross-Section</span>
          {sliceData && (
            <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
              {sliceData.length_m}m · {sliceData.boreholes?.length || 0} BH ·{' '}
              {sliceData.surfaces?.length || 0} Surfaces
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <button type="button" onClick={() => setOrientation('ew')} className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]">E–W Pit</button>
          <button type="button" onClick={() => setOrientation('ns')} className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]">N–S Pit</button>
          <button type="button" onClick={() => setOrientation('diag')} className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]">NW–SE</button>
          <label className="flex items-center gap-1 text-[var(--text-secondary)]">
            Swath ±m
            <input
              type="number"
              value={swathWidth}
              onChange={(e) => setSwathWidth(Number(e.target.value) || 40)}
              className="h-6 w-14 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5 tabular-nums"
            />
          </label>
          <button
            type="button"
            onClick={() => stepSection(-25)}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]"
          >
            <ArrowLeft className="h-3 w-3" /> Step -25m
          </button>
          <button
            type="button"
            onClick={() => stepSection(25)}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]"
          >
            Step +25m <ArrowRight className="h-3 w-3" />
          </button>
          <button
            type="button"
            onClick={() => fetchSlice(activeLine, swathWidth)}
            className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2 text-white"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} /> Slice
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-auto p-2 flex items-center justify-center bg-[var(--surface-0)]/40">
        {!sliceData ? (
          <div className="text-[var(--text-muted)]">
            Select Section Cut in the CAD toolbar or click Slice to view cross-section.
          </div>
        ) : (
          <svg
            viewBox={`0 0 ${W} ${H}`}
            className="h-full w-full max-h-[220px]"
            role="img"
            aria-label="2D Cross Section Slice"
          >
            {/* Gridlines */}
            {[0, 0.25, 0.5, 0.75, 1].map((f) => {
              const y = padT + f * plotH;
              const zVal = zMax - f * zSpan;
              return (
                <g key={f}>
                  <line
                    x1={padL}
                    x2={W - padR}
                    y1={y}
                    y2={y}
                    stroke="var(--border-hairline)"
                    strokeDasharray="3,3"
                  />
                  <text
                    x={padL - 5}
                    y={y + 3}
                    textAnchor="end"
                    fontSize="9"
                    fill="var(--text-muted)"
                  >
                    {zVal.toFixed(0)}m
                  </text>
                </g>
              );
            })}

            {/* Mining Block Polygons */}
            {(sliceData.mining_blocks || []).map((b) => (
              <rect
                key={b.area_id}
                x={mapX(b.ch_min)}
                y={mapY(b.z_max)}
                width={Math.max(3, mapX(b.ch_max) - mapX(b.ch_min))}
                height={Math.max(3, mapY(b.z_min) - mapY(b.z_max))}
                fill="rgba(56, 189, 248, 0.18)"
                stroke="#38bdf8"
                strokeWidth="1"
              />
            ))}

            {/* Surface Profile Curves */}
            {(sliceData.surfaces || []).map((s) => {
              const d = s.points
                .map((p, idx) => `${idx === 0 ? 'M' : 'L'} ${mapX(p.chainage).toFixed(1)} ${mapY(p.z).toFixed(1)}`)
                .join(' ');
              const stroke = SURFACE_COLORS[s.surface_type] || '#94a3b8';
              return (
                <path
                  key={s.surface_id}
                  d={d}
                  fill="none"
                  stroke={stroke}
                  strokeWidth="2"
                />
              );
            })}

            {/* Boreholes + Lithology Intervals */}
            {(sliceData.boreholes || []).map((bh) => {
              const x = mapX(bh.chainage);
              return (
                <g
                  key={bh.collar_id}
                  className="cursor-pointer"
                  onClick={() =>
                    setSelectedEntity({
                      type: 'Borehole',
                      id: bh.collar_id,
                      label: bh.hole_id,
                      data: bh,
                    })
                  }
                >
                  <line
                    x1={x}
                    x2={x}
                    y1={mapY(bh.collar_z)}
                    y2={mapY(bh.bottom_z)}
                    stroke="#94a3b8"
                    strokeWidth="2"
                  />
                  {bh.intervals.map((iv, idx) => (
                    <rect
                      key={idx}
                      x={x - 4}
                      y={mapY(iv.z_top)}
                      width={8}
                      height={Math.max(2, mapY(iv.z_bottom) - mapY(iv.z_top))}
                      fill={iv.seam_name ? '#f59e0b' : /sand/i.test(iv.lithology || '') ? '#d4a373' : '#64748b'}
                    />
                  ))}
                  <text
                    x={x}
                    y={mapY(bh.collar_z) - 4}
                    textAnchor="middle"
                    fontSize="9"
                    fontWeight="600"
                    fill="var(--text-primary)"
                  >
                    {bh.hole_id}
                  </text>
                </g>
              );
            })}
          </svg>
        )}
      </div>
    </div>
  );
}
