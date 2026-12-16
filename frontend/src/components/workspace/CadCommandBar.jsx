import React, { useState } from 'react';
import { Check, CornerDownLeft, Lock, RotateCcw, Terminal, Unlock, X } from 'lucide-react';
import { useWorkspaceStore } from '../../store/workspaceStore';

/**
 * Precision CAD Drafting Bar supporting:
 * - Absolute / relative command line (x,y,z | @dx,dy,dz | @100<045 | C | U)
 * - Direct precision inputs (Bearing Az° / Horizontal Dist m / Grade %)
 * - Lock Z elevation & Ortho 90° constraints
 */
export default function CadCommandBar({ onCommitDraft }) {
  const cadTool = useWorkspaceStore((s) => s.cadTool);
  const draftStringPoints = useWorkspaceStore((s) => s.draftStringPoints);
  const draftClosed = useWorkspaceStore((s) => s.draftClosed);
  const draftStringType = useWorkspaceStore((s) => s.draftStringType);
  const addDraftPoint = useWorkspaceStore((s) => s.addDraftPoint);
  const popDraftPoint = useWorkspaceStore((s) => s.popDraftPoint);
  const clearDraftPoints = useWorkspaceStore((s) => s.clearDraftPoints);
  const setDraftClosed = useWorkspaceStore((s) => s.setDraftClosed);
  const setDraftStringType = useWorkspaceStore((s) => s.setDraftStringType);
  const setCadTool = useWorkspaceStore((s) => s.setCadTool);

  const [cmd, setCmd] = useState('');
  const [azDeg, setAzDeg] = useState('090');
  const [distM, setDistM] = useState('150');
  const [gradePct, setGradePct] = useState('0');
  const [lockZ, setLockZ] = useState(false);
  const [ortho90, setOrtho90] = useState(false);

  if (cadTool !== 'draw-string') return null;

  const last = draftStringPoints[draftStringPoints.length - 1] || [355500, 4989200, 1020];

  const applyPolarStep = () => {
    let az = parseFloat(azDeg);
    const d = parseFloat(distM);
    const gr = parseFloat(gradePct) || 0;
    if (!Number.isFinite(az) || !Number.isFinite(d) || d === 0) return;
    if (ortho90) {
      az = Math.round(az / 90) * 90;
    }
    const rad = (az * Math.PI) / 180;
    const dz = lockZ ? 0 : d * (gr / 100);
    addDraftPoint([
      Number((last[0] + d * Math.sin(rad)).toFixed(2)),
      Number((last[1] + d * Math.cos(rad)).toFixed(2)),
      Number((last[2] + dz).toFixed(2)),
    ]);
  };

  const parseAndApply = (raw) => {
    const text = raw.trim();
    if (!text) {
      if (draftStringPoints.length >= 2) onCommitDraft();
      return;
    }
    const low = text.toLowerCase();
    if (low === 'c' || low === 'close') {
      setDraftClosed(!draftClosed);
      setCmd('');
      return;
    }
    if (low === 'u' || low === 'undo') {
      popDraftPoint();
      setCmd('');
      return;
    }
    if (low === 'esc' || low === 'cancel') {
      clearDraftPoints();
      setCadTool('orbit');
      setCmd('');
      return;
    }

    if (text.startsWith('@') && text.includes('<')) {
      const parts = text.slice(1).split('<');
      const dist = parseFloat(parts[0]);
      let az = parseFloat(parts[1]);
      if (Number.isFinite(dist) && Number.isFinite(az)) {
        if (ortho90) az = Math.round(az / 90) * 90;
        const rad = (az * Math.PI) / 180;
        addDraftPoint([
          last[0] + dist * Math.sin(rad),
          last[1] + dist * Math.cos(rad),
          last[2],
        ]);
        setCmd('');
      }
      return;
    }

    const isRel = text.startsWith('@');
    const nums = (isRel ? text.slice(1) : text)
      .split(/[,\s]+/)
      .map((n) => parseFloat(n))
      .filter((n) => Number.isFinite(n));
    if (nums.length >= 2) {
      let dx = nums[0];
      let dy = nums[1];
      if (isRel && ortho90) {
        if (Math.abs(dx) >= Math.abs(dy)) dy = 0;
        else dx = 0;
      }
      const pt = isRel
        ? [last[0] + dx, last[1] + dy, lockZ ? last[2] : last[2] + (nums[2] || 0)]
        : [dx, dy, lockZ ? last[2] : (nums[2] ?? last[2])];
      addDraftPoint(pt);
      setCmd('');
    }
  };

  return (
    <div className="pointer-events-auto absolute bottom-12 left-3 right-3 z-20 flex flex-wrap items-center gap-1.5 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/95 backdrop-blur-md px-2.5 py-1.5 text-[11px] shadow-xl">
      <div className="flex items-center gap-1 text-[var(--accent-primary)] font-semibold">
        <Terminal className="h-3.5 w-3.5" />
        <span>CAD ({draftStringPoints.length} pts)</span>
      </div>

      <select
        aria-label="String Type"
        value={draftStringType}
        onChange={(e) => setDraftStringType(e.target.value)}
        className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
      >
        <option value="pit_boundary">Pit Boundary</option>
        <option value="bench_toe">Bench Toe</option>
        <option value="bench_crest">Bench Crest</option>
        <option value="haul_road">Haul Road</option>
        <option value="ramp">Ramp</option>
        <option value="fault">Fault</option>
      </select>

      <div className="flex items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/70 px-1.5 py-0.5 tabular-nums">
        <span className="text-[10px] text-[var(--text-muted)]">Az°</span>
        <input aria-label="Azimuth degrees" value={azDeg} onChange={(e) => setAzDeg(e.target.value)} className="h-5 w-10 rounded bg-[var(--surface-1)] px-1 text-[11px]" />
        <span className="text-[10px] text-[var(--text-muted)]">Dist</span>
        <input aria-label="Distance meters" value={distM} onChange={(e) => setDistM(e.target.value)} className="h-5 w-11 rounded bg-[var(--surface-1)] px-1 text-[11px]" />
        <span className="text-[10px] text-[var(--text-muted)]">Gr%</span>
        <input aria-label="Grade percent" value={gradePct} onChange={(e) => setGradePct(e.target.value)} className="h-5 w-9 rounded bg-[var(--surface-1)] px-1 text-[11px]" />
        <button type="button" onClick={applyPolarStep} className="h-5 rounded bg-[var(--accent-primary)]/20 px-1.5 text-[10px] font-medium text-[var(--accent-primary)] hover:bg-[var(--accent-primary)] hover:text-white">
          +Pt
        </button>
      </div>

      <button
        type="button"
        onClick={() => setLockZ(!lockZ)}
        title="Lock Z elevation"
        className={`inline-flex h-6 items-center gap-1 rounded border px-1.5 text-[10px] ${
          lockZ ? 'border-[var(--accent-primary)] bg-[var(--accent-primary)]/15 text-[var(--accent-primary)]' : 'border-[var(--border-hairline)] text-[var(--text-secondary)]'
        }`}
      >
        {lockZ ? <Lock className="h-2.5 w-2.5" /> : <Unlock className="h-2.5 w-2.5" />} Lock Z
      </button>

      <button
        type="button"
        onClick={() => setOrtho90(!ortho90)}
        title="Orthogonal 90 deg step lock"
        className={`inline-flex h-6 items-center rounded border px-1.5 text-[10px] ${
          ortho90 ? 'border-[var(--accent-primary)] bg-[var(--accent-primary)]/15 text-[var(--accent-primary)]' : 'border-[var(--border-hairline)] text-[var(--text-secondary)]'
        }`}
      >
        Ortho 90°
      </button>

      <label className="flex items-center gap-1 select-none cursor-pointer">
        <input
          type="checkbox"
          checked={draftClosed}
          onChange={(e) => setDraftClosed(e.target.checked)}
          className="accent-[var(--accent-primary)]"
        />
        Closed
      </label>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          parseAndApply(cmd);
        }}
        className="flex flex-1 items-center gap-1 min-w-[165px]"
      >
        <input
          type="text"
          value={cmd}
          onChange={(e) => setCmd(e.target.value)}
          placeholder="x,y,z | @dx,dy,dz | @100<045"
          className="h-6 flex-1 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 text-[11px] focus:border-[var(--accent-primary)] focus:outline-none tabular-nums"
        />
        <button
          type="submit"
          title="Apply coordinate / command"
          className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]"
        >
          <CornerDownLeft className="h-3 w-3" />
        </button>
      </form>

      <button
        type="button"
        onClick={popDraftPoint}
        disabled={draftStringPoints.length === 0}
        className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] px-2 disabled:opacity-40"
      >
        <RotateCcw className="h-3 w-3" /> Undo
      </button>

      <button
        type="button"
        onClick={onCommitDraft}
        disabled={draftStringPoints.length < 2}
        className="inline-flex h-6 items-center gap-1 rounded bg-[var(--status-ok)] px-2.5 font-medium text-white disabled:opacity-40"
      >
        <Check className="h-3 w-3" /> Save
      </button>

      <button
        type="button"
        onClick={() => {
          clearDraftPoints();
          setCadTool('orbit');
        }}
        className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] px-1.5 text-[var(--text-secondary)]"
      >
        <X className="h-3 w-3" />
      </button>
    </div>
  );
}
