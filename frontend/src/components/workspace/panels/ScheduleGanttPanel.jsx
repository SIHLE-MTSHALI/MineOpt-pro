import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  CalendarClock,
  CheckCircle2,
  GitBranch,
  Lock,
  Play,
  Plus,
  ShieldAlert,
} from 'lucide-react';
import {
  calendarAPI,
  configAPI,
  optimizationAPI,
  resourcesAPI,
  scheduleAPI,
} from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const SUB_TABS = [
  { id: 'gantt', label: 'Gantt Timeline' },
  { id: 'tasks', label: 'Task Table' },
  { id: 'explanations', label: 'Explanations & Constraints' },
];

export default function ScheduleGanttPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();

  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const setActiveScheduleVersionId = useWorkspaceStore((s) => s.setActiveScheduleVersionId);
  const activePeriodIndex = useWorkspaceStore((s) => s.activePeriodIndex);
  const setActivePeriodIndex = useWorkspaceStore((s) => s.setActivePeriodIndex);
  const selectedEntity = useWorkspaceStore((s) => s.selectedEntity);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);

  const [versions, setVersions] = useState([]);
  const [tasks, setTasks] = useState([]);
  const [periods, setPeriods] = useState([]);
  const [resources, setResources] = useState([]);
  const [areas, setAreas] = useState([]);
  const [diagnostics, setDiagnostics] = useState(null);
  const [activeSubTab, setActiveSubTab] = useState('gantt');
  const [solverMode, setSolverMode] = useState('fast');
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);

  const loadSiteContext = useCallback(
    async (siteId) => {
      if (!siteId) return;
      setLoading(true);
      try {
        const [versRes, resRes, areasRes, calsRes] = await Promise.allSettled([
          scheduleAPI.listVersions(siteId),
          resourcesAPI.listBySite(siteId),
          configAPI.getActivityAreas(siteId),
          calendarAPI.getCalendars(siteId),
        ]);
        const list =
          versRes.status === 'fulfilled' && Array.isArray(versRes.value)
            ? versRes.value
            : [];
        setVersions(list);
        if (list.length > 0 && !list.some((v) => v.version_id === activeScheduleVersionId)) {
          setActiveScheduleVersionId(list[0].version_id);
        }
        setResources(
          resRes.status === 'fulfilled' && Array.isArray(resRes.value) ? resRes.value : []
        );
        setAreas(
          areasRes.status === 'fulfilled' && Array.isArray(areasRes.value)
            ? areasRes.value
            : []
        );
        const cals =
          calsRes.status === 'fulfilled' && Array.isArray(calsRes.value) ? calsRes.value : [];
        if (cals.length > 0 && calendarAPI.getPeriods) {
          const perData = await calendarAPI.getPeriods(cals[0].calendar_id).catch(() => []);
          setPeriods(Array.isArray(perData) ? perData : []);
        } else {
          setPeriods([]);
        }
      } finally {
        setLoading(false);
      }
    },
    [activeScheduleVersionId, setActiveScheduleVersionId]
  );

  useEffect(() => {
    if (!currentSiteId) return undefined;
    let cancelled = false;
    Promise.allSettled([
      scheduleAPI.listVersions(currentSiteId),
      resourcesAPI.listBySite(currentSiteId),
      configAPI.getActivityAreas(currentSiteId),
      calendarAPI.getCalendars(currentSiteId),
    ]).then(async ([versRes, resRes, areasRes, calsRes]) => {
      if (cancelled) return;
      const list =
        versRes.status === 'fulfilled' && Array.isArray(versRes.value) ? versRes.value : [];
      setVersions(list);
      if (list.length > 0 && !list.some((v) => v.version_id === activeScheduleVersionId)) {
        setActiveScheduleVersionId(list[0].version_id);
      }
      setResources(
        resRes.status === 'fulfilled' && Array.isArray(resRes.value) ? resRes.value : []
      );
      setAreas(
        areasRes.status === 'fulfilled' && Array.isArray(areasRes.value)
          ? areasRes.value
          : []
      );
      const cals =
        calsRes.status === 'fulfilled' && Array.isArray(calsRes.value) ? calsRes.value : [];
      if (cals.length > 0 && calendarAPI.getPeriods) {
        const perData = await calendarAPI.getPeriods(cals[0].calendar_id).catch(() => []);
        if (!cancelled) setPeriods(Array.isArray(perData) ? perData : []);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [currentSiteId, activeScheduleVersionId, setActiveScheduleVersionId]);

  const visibleVersions = useMemo(
    () => (currentSiteId ? versions : []),
    [currentSiteId, versions]
  );
  const effectiveVersionId = currentSiteId ? activeScheduleVersionId : null;
  const activeVersion = useMemo(
    () => visibleVersions.find((v) => v.version_id === effectiveVersionId) || null,
    [visibleVersions, effectiveVersionId]
  );
  const isPublished = (activeVersion?.status || '').toLowerCase() === 'published';

  const loadVersionDetails = useCallback(async (versionId) => {
    if (!versionId) return;
    const [tasksRes, diagRes] = await Promise.allSettled([
      scheduleAPI.getTasks(versionId),
      scheduleAPI.getDiagnostics
        ? scheduleAPI.getDiagnostics(versionId)
        : Promise.resolve(null),
    ]);
    setTasks(
      tasksRes.status === 'fulfilled' && Array.isArray(tasksRes.value) ? tasksRes.value : []
    );
    setDiagnostics(diagRes.status === 'fulfilled' ? diagRes.value : null);
  }, []);

  useEffect(() => {
    if (!effectiveVersionId) return undefined;
    let cancelled = false;
    Promise.allSettled([
      scheduleAPI.getTasks(effectiveVersionId),
      scheduleAPI.getDiagnostics
        ? scheduleAPI.getDiagnostics(effectiveVersionId)
        : Promise.resolve(null),
    ]).then(([tasksRes, diagRes]) => {
      if (cancelled) return;
      setTasks(
        tasksRes.status === 'fulfilled' && Array.isArray(tasksRes.value)
          ? tasksRes.value
          : []
      );
      setDiagnostics(diagRes.status === 'fulfilled' ? diagRes.value : null);
    });
    return () => {
      cancelled = true;
    };
  }, [effectiveVersionId]);

  const visibleTasks = useMemo(
    () => (effectiveVersionId ? tasks : []),
    [effectiveVersionId, tasks]
  );

  const areaById = useMemo(() => {
    const map = {};
    for (const a of areas) map[a.area_id] = a;
    return map;
  }, [areas]);

  const resourceById = useMemo(() => {
    const map = {};
    for (const r of resources) map[r.resource_id] = r;
    return map;
  }, [resources]);

  const ganttColumns = useMemo(() => {
    if (periods.length > 0) return periods.slice(0, 14);
    const uniquePids = [];
    const seen = new Set();
    for (const t of visibleTasks) {
      if (t.period_id && !seen.has(t.period_id)) {
        seen.add(t.period_id);
        uniquePids.push({ period_id: t.period_id, name: `P${uniquePids.length + 1}` });
      }
    }
    return uniquePids;
  }, [periods, visibleTasks]);

  const ganttRows = useMemo(() => {
    const usedResIds = new Set(visibleTasks.map((t) => t.resource_id).filter(Boolean));
    const list = resources.filter((r) => usedResIds.has(r.resource_id) || resources.length <= 6);
    for (const rid of usedResIds) {
      if (!list.some((r) => r.resource_id === rid)) {
        list.push({ resource_id: rid, name: rid.slice(0, 8), resource_type: 'Resource' });
      }
    }
    return list;
  }, [resources, visibleTasks]);

  const taskCellMap = useMemo(() => {
    const map = {};
    let maxTonnes = 1;
    for (const t of visibleTasks) {
      const k = `${t.resource_id || 'none'}::${t.period_id || 'none'}`;
      if (!map[k]) map[k] = [];
      map[k].push(t);
    }
    for (const cell of Object.values(map)) {
      const sum = cell.reduce((acc, item) => acc + (item.planned_quantity || 0), 0);
      if (sum > maxTonnes) maxTonnes = sum;
    }
    return { map, maxTonnes };
  }, [visibleTasks]);

  const kpis = useMemo(() => {
    let totalTonnes = 0;
    let coalTonnes = 0;
    let wasteTonnes = 0;
    for (const t of visibleTasks) {
      const q = Number(t.planned_quantity || 0);
      totalTonnes += q;
      if (t.kpi_tags?.is_coal) coalTonnes += q;
      else wasteTonnes += q;
    }
    return {
      totalTonnes: Math.round(totalTonnes),
      coalTonnes: Math.round(coalTonnes),
      wasteTonnes: Math.round(wasteTonnes),
      taskCount: visibleTasks.length,
    };
  }, [visibleTasks]);

  const handleCreateDraft = async () => {
    if (!currentSiteId) return;
    try {
      const created = await scheduleAPI.createVersion(
        currentSiteId,
        `Plan ${visibleVersions.length + 1}`
      );
      setVersions((prev) => [created, ...prev]);
      setActiveScheduleVersionId(created.version_id);
      showToast('Created draft schedule version', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to create schedule version', 'error');
    }
  };

  const handleFork = async () => {
    if (!effectiveVersionId) return;
    try {
      const forked = await scheduleAPI.forkVersion(effectiveVersionId);
      setVersions((prev) => [forked, ...prev]);
      setActiveScheduleVersionId(forked.version_id);
      showToast(`Forked "${forked.name}" as Draft`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Fork failed', 'error');
    }
  };

  const handlePublish = async () => {
    if (!effectiveVersionId || isPublished) return;
    try {
      const pub = await scheduleAPI.publishVersion(effectiveVersionId);
      setVersions((prev) =>
        prev.map((v) =>
          v.version_id === effectiveVersionId
            ? { ...v, status: pub.status || 'Published', published_at: pub.published_at }
            : v
        )
      );
      showToast('Schedule version published (now immutable)', 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Publish failed', 'error');
    }
  };

  const handleRunOptimize = async () => {
    if (!currentSiteId || !effectiveVersionId || isPublished) return;
    setRunning(true);
    try {
      const payload = {
        site_id: currentSiteId,
        schedule_version_id: effectiveVersionId,
      };
      const res =
        solverMode === 'full'
          ? await optimizationAPI.runFull(payload)
          : await optimizationAPI.runFast(payload);

      await loadVersionDetails(effectiveVersionId);
      await loadSiteContext(currentSiteId);
      bumpSceneRevision();

      const tasksCreated = res.tasks_created ?? res.result?.tasks_created ?? 0;
      const totalTonnes = res.total_tonnes ?? res.result?.total_tonnes ?? 0;
      const ok = res.success ?? res.status === 'Complete';
      showToast(
        `OR-Tools MILP scheduled ${tasksCreated} tasks (${Math.round(totalTonnes).toLocaleString()} t)`,
        ok ? 'success' : 'warning'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Optimization failed', 'error');
    } finally {
      setRunning(false);
    }
  };

  const explanations = diagnostics?.decisions || [];
  const bindingConstraints = diagnostics?.bindingConstraints || [];

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Top Control Ribbon */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-2">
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

          {activeVersion && (
            <span
              className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium ${
                isPublished
                  ? 'bg-emerald-500/15 text-emerald-400'
                  : 'bg-sky-500/15 text-sky-400'
              }`}
            >
              {isPublished && <Lock className="h-2.5 w-2.5" />}
              {activeVersion.status}
            </span>
          )}

          <button
            type="button"
            onClick={handleCreateDraft}
            disabled={!currentSiteId}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <Plus className="h-3 w-3" /> New Draft
          </button>

          <button
            type="button"
            onClick={handleFork}
            disabled={!effectiveVersionId}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <GitBranch className="h-3 w-3" /> Fork
          </button>

          <button
            type="button"
            onClick={handlePublish}
            disabled={!effectiveVersionId || isPublished}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <CheckCircle2 className="h-3 w-3" /> Publish
          </button>

          <div className="ml-1 flex items-center gap-0.5 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-0)] p-0.5">
            {SUB_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setActiveSubTab(t.id)}
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                  activeSubTab === t.id
                    ? 'bg-[var(--accent-primary)] text-white'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <select
            aria-label="Solver mode"
            value={solverMode}
            onChange={(e) => setSolverMode(e.target.value)}
            className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
          >
            <option value="fast">Fast MILP</option>
            <option value="full">Full MILP</option>
          </select>

          <button
            type="button"
            onClick={handleRunOptimize}
            disabled={!effectiveVersionId || isPublished || running}
            title={isPublished ? 'Published schedule is immutable — fork to re-optimize' : ''}
            className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
          >
            <Play className="h-3 w-3" />
            <span>{running ? 'Solving…' : 'Optimize Schedule'}</span>
          </button>
        </div>
      </div>

      {/* KPI Summary Strip */}
      <div className="flex items-center gap-4 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-3 py-1 text-[11px] tabular-nums">
        <span>
          Total: <strong>{kpis.totalTonnes.toLocaleString()} t</strong>
        </span>
        <span className="text-[var(--status-ok-text)]">
          Coal: <strong>{kpis.coalTonnes.toLocaleString()} t</strong>
        </span>
        <span className="text-[var(--text-secondary)]">
          Waste: <strong>{kpis.wasteTonnes.toLocaleString()} t</strong>
        </span>
        <span className="ml-auto text-[var(--text-muted)]">
          {kpis.taskCount} tasks · Active 3D period: P{activePeriodIndex + 1}
        </span>
      </div>

      {/* Main Content */}
      <div className="flex-1 overflow-auto p-2">
        {loading ? (
          <div className="p-4 text-[var(--text-muted)]">Loading schedule workspace...</div>
        ) : activeSubTab === 'gantt' ? (
          ganttColumns.length === 0 || ganttRows.length === 0 ? (
            <div className="flex h-full items-center justify-center text-[var(--text-muted)]">
              No scheduled tasks or periods yet. Click Optimize Schedule to generate an OR-Tools MILP plan.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-[var(--border-hairline)]">
              <table className="w-full border-collapse text-left text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b border-[var(--border-hairline)] bg-[var(--surface-0)] text-[var(--text-muted)]">
                    <th className="py-1.5 px-2 font-medium sticky left-0 bg-[var(--surface-0)]">
                      Resource Fleet
                    </th>
                    {ganttColumns.map((p, idx) => {
                      const active = idx === activePeriodIndex;
                      return (
                        <th
                          key={p.period_id}
                          onClick={() => setActivePeriodIndex(idx)}
                          className={`py-1.5 px-2 font-medium whitespace-nowrap cursor-pointer transition-colors ${
                            active
                              ? 'bg-[var(--accent-primary)]/20 text-[var(--accent-primary)]'
                              : 'hover:text-[var(--text-primary)]'
                          }`}
                        >
                          {p.name}
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  {ganttRows.map((res) => (
                    <tr
                      key={res.resource_id}
                      className="border-b border-[var(--border-hairline)]"
                    >
                      <td className="py-1.5 px-2 font-medium sticky left-0 bg-[var(--surface-1)] whitespace-nowrap">
                        <div>{res.name}</div>
                        <div className="text-[10px] text-[var(--text-muted)]">
                          {res.resource_type}
                        </div>
                      </td>
                      {ganttColumns.map((p, idx) => {
                        const cellTasks =
                          taskCellMap.map[`${res.resource_id}::${p.period_id}`] || [];
                        const activeCol = idx === activePeriodIndex;
                        const totalQ = cellTasks.reduce(
                          (acc, item) => acc + Number(item.planned_quantity || 0),
                          0
                        );
                        const pct = Math.max(
                          12,
                          Math.min(100, Math.round((totalQ / taskCellMap.maxTonnes) * 100))
                        );

                        return (
                          <td
                            key={p.period_id}
                            className={`py-1.5 px-1.5 min-w-[110px] align-middle ${
                              activeCol ? 'bg-[var(--accent-primary)]/8' : ''
                            }`}
                          >
                            {cellTasks.length === 0 ? (
                              <span className="text-[var(--text-muted)]">—</span>
                            ) : (
                              <div className="space-y-1">
                                {cellTasks.map((t) => {
                                  const areaName =
                                    t.kpi_tags?.area_name ||
                                    areaById[t.activity_area_id]?.name ||
                                    t.activity_area_id?.slice(0, 8) ||
                                    'Task';
                                  const isCoal = Boolean(t.kpi_tags?.is_coal);
                                  const isSel =
                                    selectedEntity?.id === (t.activity_area_id || t.task_id);
                                  return (
                                    <button
                                      key={t.task_id}
                                      type="button"
                                      onClick={() => {
                                        setActivePeriodIndex(idx);
                                        setSelectedEntity({
                                          type: 'Schedule Task',
                                          id: t.activity_area_id || t.task_id,
                                          label: `${areaName} (${Math.round(
                                            t.planned_quantity || 0
                                          ).toLocaleString()} t)`,
                                          data: t,
                                        });
                                      }}
                                      className={`block w-full rounded px-1.5 py-0.5 text-left text-[10px] font-medium transition-all ${
                                        isCoal
                                          ? 'bg-emerald-500/15 text-[var(--status-ok-text)] border border-emerald-500/40'
                                          : 'bg-[var(--surface-2)] text-[var(--text-primary)] border border-[var(--border-strong)]'
                                      } ${isSel ? 'ring-1 ring-[var(--accent-primary)]' : ''}`}
                                    >
                                      <div className="flex items-center justify-between gap-1">
                                        <span className="truncate">{areaName}</span>
                                        <span className="shrink-0 opacity-80">
                                          {Math.round(t.planned_quantity || 0).toLocaleString()}t
                                        </span>
                                      </div>
                                      <div className="mt-0.5 h-1 w-full rounded-full bg-black/15 overflow-hidden">
                                        <div
                                          style={{ width: `${pct}%` }}
                                          className={`h-full rounded-full ${
                                            isCoal ? 'bg-[var(--status-ok)]' : 'bg-[var(--text-muted)]'
                                          }`}
                                        />
                                      </div>
                                    </button>
                                  );
                                })}
                              </div>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : activeSubTab === 'tasks' ? (
          visibleTasks.length === 0 ? (
            <div className="flex h-full items-center justify-center text-[var(--text-muted)]">
              No scheduled tasks in this version yet.
            </div>
          ) : (
            <table className="w-full border-collapse text-left text-[11px] tabular-nums">
              <thead>
                <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                  <th className="py-1 px-2 font-medium">Area / Bench</th>
                  <th className="py-1 px-2 font-medium">Resource</th>
                  <th className="py-1 px-2 font-medium">Slice</th>
                  <th className="py-1 px-2 font-medium text-right">Planned (t)</th>
                  <th className="py-1 px-2 font-medium">Status</th>
                </tr>
              </thead>
              <tbody>
                {visibleTasks.map((t) => {
                  const isSel = selectedEntity?.id === (t.activity_area_id || t.task_id);
                  const areaLabel =
                    t.kpi_tags?.area_name ||
                    areaById[t.activity_area_id]?.name ||
                    t.activity_area_id?.slice(0, 8) ||
                    '—';
                  const resLabel =
                    resourceById[t.resource_id]?.name || t.resource_id?.slice(0, 8) || '—';
                  return (
                    <tr
                      key={t.task_id}
                      onClick={() =>
                        setSelectedEntity({
                          type: 'Schedule Task',
                          id: t.activity_area_id || t.task_id,
                          label: `${areaLabel} (${Math.round(t.planned_quantity || 0)}t)`,
                          data: t,
                        })
                      }
                      className={`cursor-pointer border-b border-[var(--border-hairline)] transition-colors ${
                        isSel ? 'bg-[var(--accent-primary)]/15' : 'hover:bg-[var(--surface-2)]'
                      }`}
                    >
                      <td className="py-1.5 px-2 font-medium">{areaLabel}</td>
                      <td className="py-1.5 px-2 text-[var(--text-secondary)]">{resLabel}</td>
                      <td className="py-1.5 px-2 text-[var(--text-secondary)]">
                        {t.kpi_tags?.slice_index ?? '—'}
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
          )
        ) : (
          <div className="space-y-3 p-1">
            {explanations.length === 0 ? (
              <div className="rounded-lg border border-dashed border-[var(--border-hairline)] p-6 text-center text-[var(--text-muted)]">
                Run OR-Tools optimization to inspect decision explanations and binding capacity constraints.
              </div>
            ) : (
              explanations.map((exp) => (
                <div
                  key={exp.id}
                  className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/50 p-3 space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-[var(--accent-primary)]">
                      {exp.decisionType}
                    </span>
                    <span className="tabular-nums text-[var(--text-muted)]">
                      Penalty: {Number(exp.totalPenalty || 0).toLocaleString()}
                    </span>
                  </div>
                  <p className="text-[11px] leading-relaxed">{exp.summary}</p>
                  {exp.sensitivityNotes && (
                    <div className="text-[10px] text-[var(--text-muted)]">
                      {exp.sensitivityNotes}
                    </div>
                  )}
                </div>
              ))
            )}
            {bindingConstraints.length > 0 && (
              <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-3 space-y-1.5">
                <div className="flex items-center gap-1.5 font-semibold text-amber-400">
                  <ShieldAlert className="h-3.5 w-3.5" /> Binding Constraints (
                  {bindingConstraints.length})
                </div>
                {bindingConstraints.slice(0, 12).map((c, idx) => (
                  <div
                    key={idx}
                    className="flex items-center justify-between border-b border-[var(--border-hairline)] py-1 text-[11px] last:border-b-0"
                  >
                    <span>
                      {c.constraint} {c.resource ? `· ${c.resource}` : ''}{' '}
                      {c.period ? `@ ${c.period}` : ''}
                    </span>
                    <span className="tabular-nums text-[var(--text-secondary)]">
                      {c.used_tonnes != null
                        ? `${c.used_tonnes} / ${c.limit_tonnes} t`
                        : `${Math.round((c.availability_fraction ?? 1) * 100)}% avail`}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
