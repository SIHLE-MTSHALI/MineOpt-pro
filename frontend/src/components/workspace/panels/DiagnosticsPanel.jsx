import React, { useEffect, useState } from 'react';
import { Activity } from 'lucide-react';
import { healthAPI, optimizationAPI } from '../../../services/api';
import { useWorkspaceStore } from '../../../store/workspaceStore';

export default function DiagnosticsPanel() {
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const [readiness, setReadiness] = useState(null);
  const [explanations, setExplanations] = useState([]);

  useEffect(() => {
    let cancelled = false;
    healthAPI
      .ready()
      .then((res) => {
        if (!cancelled) setReadiness(res);
      })
      .catch(() => {
        if (!cancelled) setReadiness({ status: 'not_ready' });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!activeScheduleVersionId) {
      return undefined;
    }
    let cancelled = false;
    optimizationAPI
      .getExplanations(activeScheduleVersionId)
      .then((res) => {
        if (!cancelled) setExplanations(Array.isArray(res) ? res : []);
      })
      .catch(() => {
        if (!cancelled) setExplanations([]);
      });
    return () => {
      cancelled = true;
    };
  }, [activeScheduleVersionId]);

  const visibleExplanations = activeScheduleVersionId ? explanations : [];

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-3 py-1.5">
        <span className="flex items-center gap-2 font-medium">
          <Activity className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          System & Optimizer Diagnostics
        </span>
        <span
          className={`text-[11px] font-medium ${
            readiness?.status === 'ready' ? 'text-[var(--status-ok)]' : 'text-[var(--status-warn)]'
          }`}
        >
          API: {readiness?.status || 'checking...'}
        </span>
      </div>

      <div className="flex-1 overflow-auto p-3 space-y-2">
        {visibleExplanations.length === 0 ? (
          <div className="text-[var(--text-muted)]">
            No solver decision explanations recorded for the active schedule version.
          </div>
        ) : (
          visibleExplanations.map((ex, i) => (
            <div
              key={ex.explanation_id || i}
              className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2.5"
            >
              <div className="font-medium">{ex.decision_type || 'Decision'}</div>
              <div className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
                {ex.summary_text || ex.binding_constraints || '—'}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
