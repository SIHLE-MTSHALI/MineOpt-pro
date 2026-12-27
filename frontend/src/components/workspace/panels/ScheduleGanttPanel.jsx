import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  BarChart2,
  CalendarClock,
  CheckCircle2,
  Download,
  GitBranch,
  Lock,
  Pin,
  Play,
  Plus,
  ShieldAlert,
  Sparkles,
  X,
} from 'lucide-react';
import ScheduleExportModal from '../modals/ScheduleExportModal';
import {
  calendarAPI,
  configAPI,
  optimizationAPI,
  precedenceAPI,
  resourcesAPI,
  scheduleAPI,
} from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

const SUB_TABS = [
  { id: 'gantt', label: 'Gantt Timeline' },
  { id: 'tasks', label: 'Task Table' },
  { id: 'quality', label: 'Quality & Blending' },
  { id: 'explanations', label: 'Explanations & Constraints' },
];

export default function ScheduleGanttPanel() {
  const { currentSiteId } = useSite();
  const [exportModalOpen, setExportModalOpen] = useState(false);
  const { showToast } = useToast();

  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);
  const setActiveScheduleVersionId = useWorkspaceStore((s) => s.setActiveScheduleVersionId);
  const activePeriodIndex = useWorkspaceStore((s) => s.activePeriodIndex);
  const setActivePeriodIndex = useWorkspaceStore((s) => s.setActivePeriodIndex);
  const selectedEntity = useWorkspaceStore((s) => s.selectedEntity);
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const bumpSceneRevision = useWorkspaceStore((s) => s.bumpSceneRevision);
  const activeSubTabIntent = useWorkspaceStore((s) => s.activeSubTabIntent);

  const [versions, setVersions] = useState([]);
  const [tasks, setTasks] = useState([]);
  const [calendars, setCalendars] = useState([]);
  const [selectedCalendarId, setSelectedCalendarId] = useState('');
  const [horizonStartPeriodId, setHorizonStartPeriodId] = useState('');
  const [horizonEndPeriodId, setHorizonEndPeriodId] = useState('');
  const [periods, setPeriods] = useState([]);
  const [resources, setResources] = useState([]);
  const [areas, setAreas] = useState([]);
  const [diagnostics, setDiagnostics] = useState(null);
  const [activeSubTab, setActiveSubTab] = useState('gantt');
  const [solverMode, setSolverMode] = useState('fast');
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [activeJob, setActiveJob] = useState(null);
  const [lastOptMeta, setLastOptMeta] = useState(null);
  const [compareOpen, setCompareOpen] = useState(false);
  const [compareData, setCompareData] = useState(null);
  const [comparing, setComparing] = useState(false);

  useEffect(() => {
    if (activeSubTabIntent?.mode === 'schedule' && activeSubTabIntent?.subTab) {
      setActiveSubTab(activeSubTabIntent.subTab);
    }
  }, [activeSubTabIntent]);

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
        setCalendars(cals);
        const preferredCal =
          cals.find((c) => c.calendar_id === selectedCalendarId) ||
          cals.find((c) => c.is_default) ||
          cals[0] ||
          null;
        if (preferredCal && calendarAPI.getPeriods) {
          setSelectedCalendarId(preferredCal.calendar_id);
          const perData = await calendarAPI.getPeriods(preferredCal.calendar_id).catch(() => []);
          setPeriods(Array.isArray(perData) ? perData : []);
        } else {
          setSelectedCalendarId('');
          setPeriods([]);
        }
      } finally {
        setLoading(false);
      }
    },
    [activeScheduleVersionId, selectedCalendarId, setActiveScheduleVersionId]
  );

  const handleSelectCalendar = useCallback(async (calId) => {
    setSelectedCalendarId(calId);
    setHorizonStartPeriodId('');
    setHorizonEndPeriodId('');
    if (!calId || !calendarAPI.getPeriods) {
      setPeriods([]);
      return;
    }
    const perData = await calendarAPI.getPeriods(calId).catch(() => []);
    setPeriods(Array.isArray(perData) ? perData : []);
  }, []);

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
      setCalendars(cals);
      const preferredCal = cals.find((c) => c.is_default) || cals[0] || null;
      if (preferredCal && calendarAPI.getPeriods) {
        setSelectedCalendarId(preferredCal.calendar_id);
        setHorizonStartPeriodId('');
        setHorizonEndPeriodId('');
        const perData = await calendarAPI.getPeriods(preferredCal.calendar_id).catch(() => []);
        if (!cancelled) setPeriods(Array.isArray(perData) ? perData : []);
      } else if (!cancelled) {
        setSelectedCalendarId('');
        setHorizonStartPeriodId('');
        setHorizonEndPeriodId('');
        setPeriods([]);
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

  const ganttColumns = useMemo(() => {
    if (periods.length > 0) {
      let filtered = periods;
      if (horizonStartPeriodId) {
        const sIdx = periods.findIndex((p) => p.period_id === horizonStartPeriodId);
        if (sIdx >= 0) filtered = periods.slice(sIdx);
      }
      if (horizonEndPeriodId) {
        const eIdx = filtered.findIndex((p) => p.period_id === horizonEndPeriodId);
        if (eIdx >= 0) filtered = filtered.slice(0, eIdx + 1);
      }
      return filtered;
    }
    const uniquePids = [];
    const seen = new Set();
    for (const t of visibleTasks) {
      if (t.period_id && !seen.has(t.period_id)) {
        seen.add(t.period_id);
        uniquePids.push({ period_id: t.period_id, name: `P${uniquePids.length + 1}` });
      }
    }
    return uniquePids;
  }, [periods, visibleTasks, horizonStartPeriodId, horizonEndPeriodId]);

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

  const blendingRows = useMemo(() => {
    const areaMap = {};
    for (const a of areas || []) {
      areaMap[a.area_id] = a;
    }
    const perMap = {};
    for (const p of ganttColumns) {
      perMap[p.period_id] = {
        period_id: p.period_id,
        period_name: p.name || p.period_id.slice(0, 6),
        coal_t: 0,
        waste_t: 0,
        ash_weighted: 0,
        cv_weighted: 0,
      };
    }
    for (const t of visibleTasks) {
      const pid = t.period_id || ganttColumns[0]?.period_id;
      if (!pid || !perMap[pid]) continue;
      const qty = Number(t.planned_quantity || 0);
      const isCoal = Boolean(t.kpi_tags?.is_coal);
      if (isCoal) {
        const area = areaMap[t.activity_area_id];
        const slices = area?.slice_states || [];
        const rawSliceIdx = t.kpi_tags?.slice_index ?? t.slice_index;
        const matchedSlice =
          rawSliceIdx != null
            ? slices.find((s) => Number(s.slice_index) === Number(rawSliceIdx)) || null
            : slices.length === 1
              ? slices[0]
              : null;
        let qv = {};
        if (matchedSlice) {
          qv = matchedSlice.quality_vector || {};
        } else {
          const kt = t.kpi_tags || {};
          const hasTagQuality =
            kt.Ash_ADB != null || kt.ash_pct != null || kt.Ash != null ||
            kt.CV_ARB != null || kt.cv_mj_kg != null || kt.CV != null;
          if (hasTagQuality) {
            qv = kt;
          } else {
            perMap[pid].unmatched_slices = (perMap[pid].unmatched_slices || 0) + 1;
          }
        }
        const rawAsh = qv.Ash_ADB ?? qv.ash_pct ?? qv.Ash;
        const rawCv = qv.CV_ARB ?? qv.cv_mj_kg ?? qv.CV;
        const ash = rawAsh != null && Number.isFinite(Number(rawAsh)) ? Number(rawAsh) : null;
        const cv = rawCv != null && Number.isFinite(Number(rawCv)) ? Number(rawCv) : null;
        perMap[pid].coal_t += qty;
        if (ash != null) {
          perMap[pid].ash_tonnes = (perMap[pid].ash_tonnes || 0) + qty;
          perMap[pid].ash_weighted += qty * ash;
        }
        if (cv != null) {
          perMap[pid].cv_tonnes = (perMap[pid].cv_tonnes || 0) + qty;
          perMap[pid].cv_weighted += qty * cv;
        }
      } else {
        perMap[pid].waste_t += qty;
      }
    }
    return Object.values(perMap).map((row) => {
      const ash = row.ash_tonnes > 0 ? row.ash_weighted / row.ash_tonnes : null;
      const cv = row.cv_tonnes > 0 ? row.cv_weighted / row.cv_tonnes : null;
      const sr = row.coal_t > 0 ? row.waste_t / row.coal_t : null;
      const hasMissing = row.coal_t > 0 && (ash == null || cv == null || (row.unmatched_slices || 0) > 0);
      const complianceStatus =
        row.coal_t === 0
          ? 'no_coal'
          : hasMissing
            ? 'unknown'
            : ash <= 14.5 && cv >= 21.0
              ? 'compliant'
              : 'breach';
      return {
        ...row,
        ash_pct: ash != null ? Number(ash.toFixed(2)) : null,
        cv_mj_kg: cv != null ? Number(cv.toFixed(2)) : null,
        strip_ratio: sr != null ? Number(sr.toFixed(2)) : null,
        compliance_status: complianceStatus,
        compliant: complianceStatus === 'compliant',
      };
    });
  }, [areas, ganttColumns, visibleTasks]);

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
        ...(selectedCalendarId ? { calendar_id: selectedCalendarId } : {}),
        ...(horizonStartPeriodId ? { horizon_start_period_id: horizonStartPeriodId } : {}),
        ...(horizonEndPeriodId ? { horizon_end_period_id: horizonEndPeriodId } : {}),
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
      setLastOptMeta({
        valuation_source: res.valuation_source ?? res.result?.valuation_source ?? null,
        mass_conservation_verified: res.mass_conservation_verified ?? res.result?.mass_conservation_verified ?? null,
        opening_tonnes: res.opening_tonnes ?? res.result?.opening_tonnes ?? null,
        unmined_closing_tonnes: res.unmined_closing_tonnes ?? res.result?.unmined_closing_tonnes ?? null,
        total_penalty: res.total_penalty ?? res.result?.total_penalty ?? null,
        effective_params: {
          calendar_id: selectedCalendarId || null,
          horizon_start_period_id: horizonStartPeriodId || null,
          horizon_end_period_id: horizonEndPeriodId || null,
        },
      });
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

  const handleAutoPrecedence = async () => {
    if (!currentSiteId || !precedenceAPI?.autoGenerate) return;
    try {
      const res = await precedenceAPI.autoGenerate({
        site_id: currentSiteId,
        advance_azimuth_deg: 90.0,
      });
      showToast(
        `Auto-Precedence: created ${res.rules_created || 0} rules (${res.vertical_rules || 0} bench, ${res.strip_rules || 0} strip)`,
        'success'
      );
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Auto-precedence generation failed', 'error');
    }
  };

  const handleAsyncSolve = async () => {
    if (!currentSiteId || !effectiveVersionId || isPublished || !optimizationAPI?.submitJob) {
      return;
    }
    setRunning(true);
    try {
      const job = await optimizationAPI.submitJob({
        site_id: currentSiteId,
        schedule_version_id: effectiveVersionId,
        mode: solverMode,
        ...(selectedCalendarId ? { calendar_id: selectedCalendarId } : {}),
        ...(horizonStartPeriodId ? { horizon_start_period_id: horizonStartPeriodId } : {}),
        ...(horizonEndPeriodId ? { horizon_end_period_id: horizonEndPeriodId } : {}),
      });
      setActiveJob(job);
      const poll = async () => {
        const cur = await optimizationAPI.getJob(job.job_id);
        setActiveJob(cur);
        if (cur.status === 'queued' || cur.status === 'running') {
          setTimeout(() => {
            poll().catch(() => setRunning(false));
          }, 500);
          return;
        }
        setRunning(false);
        if (cur.result) {
          setLastOptMeta({
            valuation_source: cur.result.valuation_source ?? null,
            mass_conservation_verified: cur.result.mass_conservation_verified ?? null,
            opening_tonnes: cur.result.opening_tonnes ?? null,
            unmined_closing_tonnes: cur.result.unmined_closing_tonnes ?? null,
            total_penalty: cur.result.total_penalty ?? null,
            effective_params: cur.effective_params || null,
          });
        }
        await loadVersionDetails(effectiveVersionId);
        await loadSiteContext(currentSiteId);
        bumpSceneRevision();
        showToast(
          cur.message || `Async solve ${cur.status}`,
          cur.status === 'completed' ? 'success' : 'warning'
        );
      };
      setTimeout(() => {
        poll().catch(() => setRunning(false));
      }, 350);
    } catch (err) {
      setRunning(false);
      showToast(err?.response?.data?.detail || 'Async job submission failed', 'error');
    }
  };

  const handleCancelJob = async () => {
    if (!activeJob?.job_id || !optimizationAPI?.cancelJob) return;
    try {
      const res = await optimizationAPI.cancelJob(activeJob.job_id);
      setActiveJob(res);
      setRunning(false);
      showToast('Optimization job cancelled', 'warning');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to cancel job', 'error');
    }
  };

  const handleUpdateTask = async (taskId, patch) => {
    if (!scheduleAPI?.updateTask || isPublished) return;
    try {
      const updated = await scheduleAPI.updateTask(taskId, patch);
      setTasks((prev) =>
        prev.map((item) => (item.task_id === taskId ? { ...item, ...updated } : item))
      );
      if (patch.status) {
        showToast(
          patch.status === 'Pinned'
            ? 'Task pinned (preserved during re-solve)'
            : 'Task unpinned',
          'success'
        );
      }
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Task update failed', 'error');
    }
  };

  const handleCompareScenarios = async () => {
    if (visibleVersions.length < 1 || !scheduleAPI?.compareVersions) return;
    setCompareOpen(true);
    setComparing(true);
    try {
      const ids = visibleVersions.slice(0, 4).map((v) => v.version_id);
      const data = await scheduleAPI.compareVersions(ids);
      setCompareData(data);
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Scenario comparison failed', 'error');
    } finally {
      setComparing(false);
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

          <button
            type="button"
            onClick={() => setExportModalOpen(true)}
            disabled={!effectiveVersionId}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--accent-primary)]/40 bg-[var(--accent-primary)]/12 px-2 text-[11px] font-medium text-[var(--accent-primary)] hover:bg-[var(--accent-primary)]/20 disabled:opacity-40"
          >
            <Download className="h-3 w-3" /> Export Pack
          </button>

          <button
            type="button"
            onClick={handleAutoPrecedence}
            disabled={!currentSiteId}
            title="Auto-generate bench & strip precedence rules from ActivityAreas"
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <Sparkles className="h-3 w-3 text-amber-400" /> Auto-Precedence
          </button>

          <button
            type="button"
            onClick={handleCompareScenarios}
            disabled={visibleVersions.length < 1}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <BarChart2 className="h-3 w-3 text-sky-400" /> Compare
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

        <div className="flex flex-wrap items-center gap-1.5">
          <select
            aria-label="Optimization calendar"
            value={selectedCalendarId}
            onChange={(e) => handleSelectCalendar(e.target.value)}
            className="h-6 max-w-[140px] rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 text-[11px]"
          >
            {calendars.length === 0 ? (
              <option value="">Default calendar</option>
            ) : (
              calendars.map((c) => (
                <option key={c.calendar_id} value={c.calendar_id}>
                  {c.name}{c.is_default ? ' ★' : ''}
                </option>
              ))
            )}
          </select>

          <select
            aria-label="Horizon start period"
            value={horizonStartPeriodId}
            onChange={(e) => setHorizonStartPeriodId(e.target.value)}
            className="h-6 max-w-[100px] rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-[11px]"
          >
            <option value="">Start: All</option>
            {periods.map((p) => (
              <option key={p.period_id} value={p.period_id}>
                {p.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Horizon end period"
            value={horizonEndPeriodId}
            onChange={(e) => setHorizonEndPeriodId(e.target.value)}
            className="h-6 max-w-[100px] rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-[11px]"
          >
            <option value="">End: All</option>
            {periods.map((p) => (
              <option key={p.period_id} value={p.period_id}>
                {p.name}
              </option>
            ))}
          </select>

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

          <button
            type="button"
            onClick={handleAsyncSolve}
            disabled={!effectiveVersionId || isPublished || running}
            title="Run non-blocking background OR-Tools job with live progress"
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <span>Async Job</span>
          </button>
        </div>
      </div>

      {activeJob && (activeJob.status === 'queued' || activeJob.status === 'running') && (
        <div className="flex items-center gap-3 border-b border-[var(--border-hairline)] bg-[var(--accent-primary)]/10 px-3 py-1 text-[11px]">
          <span className="font-medium text-[var(--accent-primary)]">{activeJob.message}</span>
          <div className="flex-1 h-1.5 rounded-full bg-black/20 overflow-hidden max-w-xs">
            <div
              style={{ width: `${Math.max(10, activeJob.progress_pct || 15)}%` }}
              className="h-full bg-[var(--accent-primary)] transition-all"
            />
          </div>
          <button
            type="button"
            onClick={handleCancelJob}
            className="rounded border border-rose-500/40 px-2 py-0.5 text-[10px] text-rose-400 hover:bg-rose-500/10"
          >
            Cancel
          </button>
        </div>
      )}

      {lastOptMeta && (lastOptMeta.valuation_source != null || lastOptMeta.mass_conservation_verified != null || lastOptMeta.total_penalty != null) && (
        <div className="flex flex-wrap items-center gap-2 border-b border-[var(--border-hairline)] bg-[var(--surface-1)] px-3 py-1 text-[10px] text-[var(--text-secondary)]">
          {lastOptMeta.valuation_source != null && (
            <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5">
              Valuation: <strong className="text-[var(--text-primary)]">{lastOptMeta.valuation_source}</strong>
            </span>
          )}
          {lastOptMeta.mass_conservation_verified != null && (
            <span className={`rounded px-1.5 py-0.5 ${lastOptMeta.mass_conservation_verified ? 'bg-emerald-500/15 text-emerald-400' : 'bg-amber-500/15 text-amber-400'}`}>
              {lastOptMeta.mass_conservation_verified ? 'Mass Balanced' : 'Unmined Remainder'}
            </span>
          )}
          {lastOptMeta.total_penalty != null && (
            <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5">
              Penalty: <strong className="text-[var(--text-primary)]">{Number(lastOptMeta.total_penalty).toLocaleString()}</strong>
            </span>
          )}
          {lastOptMeta.effective_params?.calendar_id && (
            <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5">
              Cal: <strong className="text-[var(--text-primary)]">
                {calendars.find((c) => c.calendar_id === lastOptMeta.effective_params.calendar_id)?.name || lastOptMeta.effective_params.calendar_id.slice(0, 8)}
              </strong>
              {lastOptMeta.effective_params.horizon_start_period_id || lastOptMeta.effective_params.horizon_end_period_id
                ? ` · ${periods.find((p) => p.period_id === lastOptMeta.effective_params.horizon_start_period_id)?.name || 'Start'}→${periods.find((p) => p.period_id === lastOptMeta.effective_params.horizon_end_period_id)?.name || 'End'}`
                : ''}
            </span>
          )}
        </div>
      )}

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
                                  const isPinned = (t.status || '').toLowerCase() === 'pinned';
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
                                      } ${isPinned ? 'ring-1 ring-amber-400' : ''} ${isSel ? 'ring-2 ring-[var(--accent-primary)]' : ''}`}
                                    >
                                      <div className="flex items-center justify-between gap-1">
                                        <span className="truncate flex items-center gap-1">
                                          {isPinned && <Pin className="h-2.5 w-2.5 shrink-0 text-amber-400" />}
                                          {areaName}
                                        </span>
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
                  <th className="py-1 px-2 font-medium">Period</th>
                  <th className="py-1 px-2 font-medium">Resource</th>
                  <th className="py-1 px-2 font-medium">Slice</th>
                  <th className="py-1 px-2 font-medium text-right">Planned (t)</th>
                  <th className="py-1 px-2 font-medium">Status / Lock</th>
                </tr>
              </thead>
              <tbody>
                {visibleTasks.map((t) => {
                  const isSel = selectedEntity?.id === (t.activity_area_id || t.task_id);
                  const isPinned = (t.status || '').toLowerCase() === 'pinned';
                  const areaLabel =
                    t.kpi_tags?.area_name ||
                    areaById[t.activity_area_id]?.name ||
                    t.activity_area_id?.slice(0, 8) ||
                    '—';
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
                      <td className="py-1 px-2" onClick={(e) => e.stopPropagation()}>
                        <select
                          aria-label={`Period for ${areaLabel}`}
                          disabled={isPublished}
                          value={t.period_id || ''}
                          onChange={(e) =>
                            handleUpdateTask(t.task_id, { period_id: e.target.value })
                          }
                          className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-[11px]"
                        >
                          {ganttColumns.map((p) => (
                            <option key={p.period_id} value={p.period_id}>
                              {p.name}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="py-1 px-2" onClick={(e) => e.stopPropagation()}>
                        <select
                          aria-label={`Resource for ${areaLabel}`}
                          disabled={isPublished}
                          value={t.resource_id || ''}
                          onChange={(e) =>
                            handleUpdateTask(t.task_id, { resource_id: e.target.value })
                          }
                          className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1 text-[11px]"
                        >
                          {ganttRows.map((r) => (
                            <option key={r.resource_id} value={r.resource_id}>
                              {r.name}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="py-1.5 px-2 text-[var(--text-secondary)]">
                        {t.kpi_tags?.slice_index ?? '—'}
                      </td>
                      <td className="py-1.5 px-2 text-right font-medium">
                        {Number(t.planned_quantity || 0).toLocaleString()}
                      </td>
                      <td className="py-1 px-2" onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          disabled={isPublished}
                          onClick={() =>
                            handleUpdateTask(t.task_id, {
                              status: isPinned ? 'Scheduled' : 'Pinned',
                            })
                          }
                          className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[10px] font-medium border ${
                            isPinned
                              ? 'border-amber-500/50 bg-amber-500/15 text-amber-300'
                              : 'border-[var(--border-hairline)] bg-[var(--surface-2)] text-[var(--text-secondary)]'
                          }`}
                        >
                          <Pin className="h-2.5 w-2.5" />
                          {isPinned ? 'Pinned' : 'Pin'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )
        ) : activeSubTab === 'explanations' ? (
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
        ) : null}

        {activeSubTab === 'quality' && (
          <div className="space-y-3 tabular-nums">
            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <span className="font-semibold text-[11px]">
                  Schedule ROM Quality Blending &amp; Spec Compliance (Max 14.5% Ash · Min 21.0 MJ/kg CV)
                </span>
                <span className="text-[10px] text-[var(--text-muted)]">
                  Blended from ActivityArea slice quality vectors across scheduled periods
                </span>
              </div>
              {blendingRows.some((r) => r.coal_t > 0) ? (
                <svg viewBox="0 0 640 165" className="w-full h-36" role="img" aria-label="Schedule Quality Blending Chart">
                  <line x1="42" y1="126" x2="594" y2="126" stroke="currentColor" strokeOpacity="0.22" />
                  {/* 14.5% Max Ash threshold dashed line (0..25% Ash scale) */}
                  <line x1="42" y1={126 - (14.5 / 25) * 96} x2="594" y2={126 - (14.5 / 25) * 96} stroke="#f43f5e" strokeWidth="1.2" strokeDasharray="4 3" />
                  <text x="46" y={122 - (14.5 / 25) * 96} fontSize="8" fill="#f43f5e">Max 14.5% Ash</text>
                  {/* 21.0 MJ/kg Min CV threshold dashed line (15..30 MJ/kg scale on right) */}
                  <line x1="42" y1={126 - ((21.0 - 15) / 15) * 96} x2="594" y2={126 - ((21.0 - 15) / 15) * 96} stroke="#38bdf8" strokeWidth="1" strokeDasharray="3 3" opacity="0.7" />
                  <text x="598" y="34" fontSize="8" fill="#38bdf8">30 MJ</text>
                  <text x="598" y="126" fontSize="8" fill="#38bdf8">15 MJ</text>
                  {blendingRows.map((r, idx) => {
                    const slotW = 544 / Math.max(1, blendingRows.length);
                    const x = 46 + idx * slotW;
                    const barW = Math.max(10, Math.min(28, slotW * 0.45));
                    const ashH = r.ash_pct != null ? (Math.min(25, r.ash_pct) / 25) * 96 : 0;
                    return (
                      <g key={r.period_id}>
                        <rect
                          x={x}
                          y={126 - ashH}
                          width={barW}
                          height={ashH}
                          fill={r.compliant ? '#10b981' : '#f43f5e'}
                          opacity="0.75"
                          rx="2"
                        />
                        <text x={x + barW / 2} y="140" fontSize="8" textAnchor="middle" fill="currentColor" opacity="0.7">
                          {r.period_name.slice(0, 7)}
                        </text>
                      </g>
                    );
                  })}
                  <polyline
                    fill="none"
                    stroke="#38bdf8"
                    strokeWidth="2"
                    points={blendingRows
                      .map((r, idx) => {
                        if (r.cv_mj_kg == null) return null;
                        const slotW = 544 / Math.max(1, blendingRows.length);
                        const x = 46 + idx * slotW + Math.max(5, Math.min(14, slotW * 0.225));
                        const y = 126 - (Math.max(0, Math.min(1, (r.cv_mj_kg - 15) / 15)) * 96);
                        return `${x.toFixed(1)},${y.toFixed(1)}`;
                      })
                      .filter(Boolean)
                      .join(' ')}
                  />
                  <text x="46" y="13" fontSize="8.5" fill="currentColor">Bars: Blended Ash % · Curve: Blended CV (MJ/kg)</text>
                </svg>
              ) : (
                <div className="text-[11px] text-[var(--text-muted)] py-6 text-center">
                  No coal production tasks scheduled yet. Run MILP optimization to compute period blending compliance.
                </div>
              )}
            </div>

            <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 overflow-auto max-h-52">
              <table className="w-full text-left text-[11px]">
                <thead className="bg-[var(--surface-0)] border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                  <tr>
                    <th className="py-1.5 px-2">Period</th>
                    <th className="py-1.5 px-2 text-right">ROM Coal (kt)</th>
                    <th className="py-1.5 px-2 text-right">Waste (kt)</th>
                    <th className="py-1.5 px-2 text-right">Strip Ratio</th>
                    <th className="py-1.5 px-2 text-right">Blended Ash %</th>
                    <th className="py-1.5 px-2 text-right">Blended CV (MJ/kg)</th>
                    <th className="py-1.5 px-2 text-right">Spec Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]/50">
                  {blendingRows.map((r) => (
                    <tr key={r.period_id} className="hover:bg-[var(--surface-2)]/60">
                      <td className="py-1.5 px-2 font-medium">{r.period_name}</td>
                      <td className="py-1.5 px-2 text-right">{(r.coal_t / 1000).toFixed(1)}</td>
                      <td className="py-1.5 px-2 text-right">{(r.waste_t / 1000).toFixed(1)}</td>
                      <td className="py-1.5 px-2 text-right">{r.strip_ratio ?? '—'}</td>
                      <td className={`py-1.5 px-2 text-right ${r.ash_pct != null && r.ash_pct > 14.5 ? 'text-rose-400 font-semibold' : ''}`}>
                        {r.ash_pct != null ? `${r.ash_pct}%` : '—'}
                      </td>
                      <td className={`py-1.5 px-2 text-right ${r.cv_mj_kg != null && r.cv_mj_kg < 21.0 ? 'text-amber-400 font-semibold' : 'text-sky-400'}`}>
                        {r.cv_mj_kg != null ? r.cv_mj_kg : '—'}
                      </td>
                      <td className="py-1.5 px-2 text-right">
                        {r.coal_t === 0 ? (
                          <span className="text-[var(--text-muted)]">Waste Only</span>
                        ) : r.compliance_status === 'unknown' ? (
                          <span className="text-amber-400 font-medium">Unknown</span>
                        ) : r.compliant ? (
                          <span className="text-emerald-400 font-medium">IN SPEC</span>
                        ) : (
                          <span className="text-rose-400 font-semibold">BLEND ALERT</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {compareOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div className="w-full max-w-3xl rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)] p-4 shadow-xl text-xs">
            <div className="flex items-center justify-between border-b border-[var(--border-hairline)] pb-2 mb-3">
              <div className="flex items-center gap-2 font-semibold text-sm">
                <BarChart2 className="h-4 w-4 text-[var(--accent-primary)]" />
                <span>Schedule Scenario Comparison</span>
              </div>
              <button
                type="button"
                aria-label="Close comparison"
                onClick={() => setCompareOpen(false)}
                className="rounded p-1 hover:bg-[var(--surface-2)]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {comparing ? (
              <div className="py-8 text-center text-[var(--text-muted)]">Comparing scenarios…</div>
            ) : !compareData?.versions?.length ? (
              <div className="py-8 text-center text-[var(--text-muted)]">No version comparison data available.</div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-[11px] tabular-nums">
                  <thead>
                    <tr className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                      <th className="py-1.5 px-2">Version</th>
                      <th className="py-1.5 px-2">Status</th>
                      <th className="py-1.5 px-2 text-right">Total (t)</th>
                      <th className="py-1.5 px-2 text-right">Coal (t)</th>
                      <th className="py-1.5 px-2 text-right">Waste (t)</th>
                      <th className="py-1.5 px-2 text-right">SR</th>
                      <th className="py-1.5 px-2 text-right">Pinned</th>
                      <th className="py-1.5 px-2 text-right">Δ vs Base</th>
                    </tr>
                  </thead>
                  <tbody>
                    {compareData.versions.map((v) => (
                      <tr key={v.version_id} className="border-b border-[var(--border-hairline)]">
                        <td className="py-1.5 px-2 font-semibold">{v.name}</td>
                        <td className="py-1.5 px-2">{v.status}</td>
                        <td className="py-1.5 px-2 text-right">{v.total_tonnes.toLocaleString()}</td>
                        <td className="py-1.5 px-2 text-right text-emerald-400">{v.coal_tonnes.toLocaleString()}</td>
                        <td className="py-1.5 px-2 text-right">{v.waste_tonnes.toLocaleString()}</td>
                        <td className="py-1.5 px-2 text-right">{v.stripping_ratio ?? '—'}</td>
                        <td className="py-1.5 px-2 text-right">{v.pinned_count}</td>
                        <td className="py-1.5 px-2 text-right text-[var(--text-secondary)]">
                          {v.delta_vs_baseline?.total_tonnes >= 0 ? '+' : ''}
                          {(v.delta_vs_baseline?.total_tonnes ?? 0).toLocaleString()} t
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      <ScheduleExportModal
        open={exportModalOpen}
        onClose={() => setExportModalOpen(false)}
        versionId={effectiveVersionId}
        versionName={activeVersion?.name || 'Schedule'}
        periods={periods}
      />
    </div>
  );
}
