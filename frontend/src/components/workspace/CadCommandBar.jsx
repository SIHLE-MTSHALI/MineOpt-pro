import React, { useState } from 'react';
import { Check, CornerDownLeft, RotateCcw, Terminal, X } from 'lucide-react';
import { useWorkspaceStore } from '../../store/workspaceStore';

/**
 * Interactive CAD Command Line Bar supporting absolute coordinates (x,y,z),
 * relative offsets (@dx,dy,dz), polar bearing/distance (@100<045), C/U/Enter/Esc.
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

  if (cadTool !== 'draw-string') return null;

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

    const last = draftStringPoints[draftStringPoints.length - 1] || [0, 0, 0];
    // Polar @distance<azimuthDegrees
    if (text.startsWith('@') && text.includes('<')) {
      const parts = text.slice(1).split('<');
      const dist = parseFloat(parts[0]);
      const az = parseFloat(parts[1]);
      if (Number.isFinite(dist) && Number.isFinite(az)) {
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
      const pt = isRel
        ? [last[0] + nums[0], last[1] + nums[1], last[2] + (nums[2] || 0)]
        : [nums[0], nums[1], nums[2] ?? last[2]];
      addDraftPoint(pt);
      setCmd('');
    }
  };

  return (
    <div className="pointer-events-auto absolute bottom-12 left-3 right-3 z-20 flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)]/95 backdrop-blur-md px-2.5 py-1.5 text-[11px] shadow-xl">
      <div className="flex items-center gap-1.5 text-[var(--accent-primary)] font-medium">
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
        className="flex flex-1 items-center gap-1 min-w-[200px]"
      >
        <input
          type="text"
          value={cmd}
          onChange={(e) => setCmd(e.target.value)}
          placeholder="Click 3D or type: x,y,z | @dx,dy,dz | @100<045"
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
        <RotateCcw className="h-3 w-3" /> Undo Pt
      </button>

      <button
        type="button"
        onClick={onCommitDraft}
        disabled={draftStringPoints.length < 2}
        className="inline-flex h-6 items-center gap-1 rounded bg-[var(--status-ok)] px-2.5 font-medium text-white disabled:opacity-40"
      >
        <Check className="h-3 w-3" /> Save String
      </button>

      <button
        type="button"
        onClick={() => {
          clearDraftPoints();
          setCadTool('orbit');
        }}
        className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] px-2 text-[var(--text-secondary)]"
      >
        <X className="h-3 w-3" />
      </button>
    </div>
  );
}
