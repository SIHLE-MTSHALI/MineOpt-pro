import React, { useEffect, useState } from 'react';
import { CalendarClock, Play, Plus } from 'lucide-react';
import { optimizationAPI, scheduleAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

export default function ScheduleGanttPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();

  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const setActiveScheduleVersionId = useWorkspaceStore((s) => s.setActiveScheduleVersionId);
  const selectedEntity = useWorkspaceStore((s) => s.selectedEntity);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);

  const [versions, setVersions] = useState([]);
  const [tasks, setTasks] = useState([]);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    if (!currentSiteId) {
      return undefined;
    }
    let cancelled = false;
    Promise.resolve().then(() => {
      if (!cancelled) setLoading(true);
    });
    scheduleAPI
      .listVersions(currentSiteId)
      .then((data) => {
        if (cancelled) return;
        const list = Array.isArray(data) ? data : [];
        setVersions(list);
        if (list.length > 0 && !list.some((v) => v.version_id === activeScheduleVersionId)) {
          setActiveScheduleVersionId(list[0].version_id);
        }
      })
      .catch(() => {
        if (!cancelled) setVersions([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, activeScheduleVersionId, setActiveScheduleVersionId]);

  const visibleVersions = currentSiteId ? versions : [];
  const effectiveVersionId = currentSiteId ? activeScheduleVersionId : null;

  useEffect(() => {
    if (!effectiveVersionId) {
      return undefined;
    }
    let cancelled = false;
    scheduleAPI
      .getTasks(effectiveVersionId)
      .then((data) => {
        if (!cancelled) setTasks(Array.isArray(data) ? data : []);
      })
      .catch(() => {
        if (!cancelled) setTasks([]);
      });
    return () => {
      cancelled = true;
    };
  }, [effectiveVersionId]);

  const visibleTasks = effectiveVersionId ? tasks : [];

  const handleCreateDraft = async () => {
    if (!currentSiteId) return;
    try {
      const created = await scheduleAPI.createVersion(
        currentSiteId,
        `Plan ${versions.length + 1}`
      );
      setVersions((prev) => [...prev, created]);
      setActiveScheduleVersionId(created.version_id);
      showToast('Created draft schedule version', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to create schedule version', 'error');
    }
  };

  const handleRunFast = async () => {
    if (!currentSiteId || !activeScheduleVersionId) return;
    setRunning(true);
    try {
      const res = await optimizationAPI.runFast({
        site_id: currentSiteId,
        schedule_version_id: activeScheduleVersionId,
      });
      const updated = await scheduleAPI.getTasks(activeScheduleVersionId);
      setTasks(Array.isArray(updated) ? updated : []);
      showToast(
        `Scheduled ${res.tasks_created} tasks (${Math.round(res.total_tonnes).toLocaleString()} t)`,
        res.success ? 'success' : 'warning'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Optimization failed', 'error');
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <CalendarClock className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <select
            aria-label="Schedule version"
            value={effectiveVersionId || ''}
            onChange={(e) => setActiveScheduleVersionId(e.target.value)}
            className="h-6 rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 text-xs"
          >
            {visibleVersions.length === 0 ? (
              <option value="">No schedule versions</option>
            ) : (
              visibleVersions.map((v) => (
                <option key={v.version_id} value={v.version_id}>
                  {v.name} ({v.status})
                </option>
              ))
            )}
          </select>
          <button
            type="button"
            onClick={handleCreateDraft}
            disabled={!currentSiteId}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <Plus className="h-3 w-3" /> New Draft
          </button>
        </div>

        <button
          type="button"
          onClick={handleRunFast}
          disabled={!activeScheduleVersionId || running}
          className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
        >
          <Play className="h-3 w-3" />
          <span>{running ? 'Running...' : 'Optimize Schedule'}</span>
        </button>
      </div>

      <div className="flex-1 overflow-auto p-2">
        {loading ? (
          <div className="p-4 text-[var(--text-muted)]">Loading schedule tasks...</div>
        ) : visibleTasks.length === 0 ? (
          <div className="flex h-full items-center justify-center text-[var(--text-muted)]">
            No scheduled tasks in this version yet. Click Optimize Schedule or create tasks.
          </div>
        ) : (
          <table className="w-full border-collapse text-left text-[11px] tabular-nums">
            <thead>
              <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                <th className="py-1 px-2 font-medium">Task Type</th>
                <th className="py-1 px-2 font-medium">Area</th>
                <th className="py-1 px-2 font-medium">Resource</th>
                <th className="py-1 px-2 font-medium">Period</th>
                <th className="py-1 px-2 font-medium text-right">Planned (t)</th>
                <th className="py-1 px-2 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {visibleTasks.map((t) => {
                const isSel = selectedEntity?.id === (t.activity_area_id || t.task_id);
                return (
                  <tr
                    key={t.task_id}
                    onClick={() =>
                      setSelectedEntity({
                        type: 'Schedule Task',
                        id: t.activity_area_id || t.task_id,
                        label: `${t.task_type} (${Math.round(t.planned_quantity || 0)}t)`,
                        data: t,
                      })
                    }
                    className={`cursor-pointer border-b border-[var(--border-hairline)] transition-colors ${
                      isSel
                        ? 'bg-[var(--accent-primary)]/15'
                        : 'hover:bg-[var(--surface-2)]'
                    }`}
                  >
                    <td className="py-1.5 px-2 font-medium">{t.task_type}</td>
                    <td className="py-1.5 px-2 text-[var(--text-secondary)]">
                      {t.activity_area_id?.slice(0, 8) || '—'}
                    </td>
                    <td className="py-1.5 px-2 text-[var(--text-secondary)]">
                      {t.resource_id?.slice(0, 8) || '—'}
                    </td>
                    <td className="py-1.5 px-2 text-[var(--text-secondary)]">
                      {t.period_id?.slice(0, 8) || '—'}
                    </td>
                    <td className="py-1.5 px-2 text-right font-medium">
                      {Number(t.planned_quantity || 0).toLocaleString()}
                    </td>
                    <td className="py-1.5 px-2">{t.status}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
