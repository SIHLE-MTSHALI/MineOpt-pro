import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Play,
  Plus,
  Printer,
  Trash2,
  Users,
  Wrench,
} from 'lucide-react';
import { calendarAPI, scheduleAPI, shiftSchedulingAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { useAsyncContextGuard, isAbortError } from '../../../hooks/useAsyncContextGuard';
import { renderBrandedPrintDocument } from '../../../utils/brandPrint';

const SUB_TABS = [
  { id: 'matrix', label: 'Roster Matrix' },
  { id: 'templates', label: 'Templates & Crews' },
  { id: 'personnel', label: 'Personnel & Units' },
  { id: 'windows', label: 'Leave & PM' },
];

export default function ShiftRosterPanel() {
  const { currentSiteId } = useSite();
  const { showSuccess, showError } = useToast();
  const setSelectedEntity = useWorkspaceStore((s) => s.setSelectedEntity);
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);

  const [calendars, setCalendars] = useState([]);
  const [selectedCalendarId, setSelectedCalendarId] = useState('');
  const [versions, setVersions] = useState([]);
  const [selectedVersionId, setSelectedVersionId] = useState('');
  const [hydratedSiteId, setHydratedSiteId] = useState(null);
  const [overview, setOverview] = useState(null);
  const [activeSubTab, setActiveSubTab] = useState('matrix');
  const [respectCrewRosters, setRespectCrewRosters] = useState(true);
  const [isSolving, setIsSolving] = useState(false);

  const guard = useAsyncContextGuard(currentSiteId || '');
  const versionGuard = useAsyncContextGuard(`${currentSiteId || ''}::${selectedCalendarId || ''}::${selectedVersionId || ''}`);

  useEffect(() => {
    setIsSolving(false);
  }, [currentSiteId, selectedCalendarId, selectedVersionId]);

  // Quick-create state for Templates & Crews
  const [tplName, setTplName] = useState('');
  const [tplPattern, setTplPattern] = useState('Day,Day,Night,Night,Off,Off,Off,Off');
  const [tplShiftHrs, setTplShiftHrs] = useState('12');
  const [tplLossHrs, setTplLossHrs] = useState('0.5');

  const [crewName, setCrewName] = useState('');
  const [crewTplId, setCrewTplId] = useState('');
  const [crewOffset, setCrewOffset] = useState('0');

  // Quick-create state for Personnel & Equipment Unit
  const [empCode, setEmpCode] = useState('');
  const [empName, setEmpName] = useState('');
  const [empCrewId, setEmpCrewId] = useState('');

  const [unitCode, setUnitCode] = useState('');
  const [unitName, setUnitName] = useState('');
  const [unitResourceId, setUnitResourceId] = useState('');

  // Quick-create state for Leave & PM windows
  const [winType, setWinType] = useState('equipment');
  const [winTargetId, setWinTargetId] = useState('');
  const [winStart, setWinStart] = useState('');
  const [winEnd, setWinEnd] = useState('');
  const [winReason, setWinReason] = useState('');

  const loadRoster = useCallback(
    async (siteId, calId = null, verId = null) => {
      if (!siteId) return;
      const effectiveVer = verId !== null ? verId : selectedVersionId;
      const token = versionGuard.begin('overview');
      const [calsRes, ovRes] = await Promise.allSettled([
        calendarAPI.getCalendars(siteId),
        shiftSchedulingAPI.getRosterOverview(
          siteId,
          calId || undefined,
          effectiveVer || null,
          { signal: token.signal }
        ),
      ]);
      if (!versionGuard.isCurrent(token)) return;
      if (calsRes.status === 'fulfilled' && Array.isArray(calsRes.value)) {
        setCalendars(calsRes.value);
      }
      if (ovRes.status === 'fulfilled' && ovRes.value) {
        setOverview(ovRes.value);
        if (!calId && ovRes.value.calendar_id) {
          setSelectedCalendarId(ovRes.value.calendar_id);
        }
      } else if (ovRes.status === 'rejected' && !isAbortError(ovRes.reason)) {
        setOverview(null);
      }
    },
    [selectedVersionId, versionGuard]
  );

  useEffect(() => {
    setCalendars([]);
    setSelectedCalendarId('');
    setOverview(null);
    setVersions([]);
    setSelectedVersionId('');
    setHydratedSiteId(null);
    if (!currentSiteId) return undefined;
    const token = guard.begin('initSite');
    Promise.allSettled([
      calendarAPI.getCalendars(currentSiteId),
      scheduleAPI?.listVersions ? scheduleAPI.listVersions(currentSiteId) : Promise.resolve([]),
    ]).then(([calsRes, verRes]) => {
      if (!guard.isCurrent(token)) return;
      if (calsRes.status === 'fulfilled' && Array.isArray(calsRes.value)) {
        setCalendars(calsRes.value);
      }
      if (verRes.status === 'fulfilled' && Array.isArray(verRes.value)) {
        setVersions(verRes.value);
        if (
          activeScheduleVersionId &&
          verRes.value.some((v) => v.version_id === activeScheduleVersionId)
        ) {
          setSelectedVersionId(activeScheduleVersionId);
        }
      }
      setHydratedSiteId(currentSiteId);
    });
    return () => guard.abort('initSite');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentSiteId]);

  useEffect(() => {
    // M1: Wait until site-reset effect commits before fetching so previous site's calendar/version
    // IDs are never sent against the new site_id.
    if (!currentSiteId || hydratedSiteId !== currentSiteId) return undefined;
    const token = versionGuard.begin('overview');
    shiftSchedulingAPI
      .getRosterOverview(
        currentSiteId,
        selectedCalendarId || undefined,
        selectedVersionId || null,
        { signal: token.signal }
      )
      .then((ov) => {
        if (!versionGuard.isCurrent(token)) return;
        setOverview(ov || null);
        if (!selectedCalendarId && ov?.calendar_id) {
          setSelectedCalendarId(ov.calendar_id);
        }
      })
      .catch((err) => {
        if (!isAbortError(err) && versionGuard.isCurrent(token)) {
          setOverview(null);
        }
      });
    return () => versionGuard.abort('overview');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentSiteId, hydratedSiteId, selectedCalendarId, selectedVersionId]);

  const effectiveCalendars = useMemo(
    () => (currentSiteId ? calendars : []),
    [currentSiteId, calendars]
  );
  const effectiveOverview = currentSiteId ? overview : null;

  const activeCalId =
    selectedCalendarId || effectiveOverview?.calendar_id || effectiveCalendars[0]?.calendar_id || '';

  const resources = useMemo(() => effectiveOverview?.resources || [], [effectiveOverview]);
  const periods = useMemo(() => effectiveOverview?.periods || [], [effectiveOverview]);
  const templates = useMemo(() => effectiveOverview?.templates || [], [effectiveOverview]);
  const crews = useMemo(() => effectiveOverview?.crews || [], [effectiveOverview]);
  const personnel = useMemo(() => effectiveOverview?.personnel || [], [effectiveOverview]);
  const equipmentUnits = useMemo(
    () => effectiveOverview?.equipment_units || [],
    [effectiveOverview]
  );
  const qualifications = useMemo(
    () => effectiveOverview?.qualifications || [],
    [effectiveOverview]
  );
  const windows = useMemo(() => effectiveOverview?.windows || [], [effectiveOverview]);
  const assignments = useMemo(() => effectiveOverview?.assignments || [], [effectiveOverview]);
  const capacityRollup = useMemo(
    () => effectiveOverview?.capacity_rollup || [],
    [effectiveOverview]
  );

  const personnelById = useMemo(() => {
    const map = {};
    for (const p of personnel) map[p.personnel_id] = p;
    return map;
  }, [personnel]);

  const qualById = useMemo(() => {
    const map = {};
    for (const q of qualifications) map[q.qualification_id] = q;
    return map;
  }, [qualifications]);

  const assignmentGrid = useMemo(() => {
    const grid = {};
    for (const a of assignments) {
      const key = `${a.equipment_unit_id}::${a.period_id}`;
      if (!grid[key]) grid[key] = [];
      grid[key].push(a);
    }
    return grid;
  }, [assignments]);

  const rollupByResource = useMemo(() => {
    const map = {};
    for (const r of capacityRollup) {
      if (!map[r.resource_id]) map[r.resource_id] = [];
      map[r.resource_id].push(r);
    }
    return map;
  }, [capacityRollup]);

  const stats = useMemo(() => {
    let manned = 0;
    let maint = 0;
    let unmanned = 0;
    const seen = new Set();
    for (const a of assignments) {
      const k = `${a.equipment_unit_id}::${a.period_id}`;
      if (seen.has(k)) continue;
      seen.add(k);
      if (a.status === 'Assigned') manned += 1;
      else if (a.status === 'Maintenance') maint += 1;
      else if (a.status === 'Unmanned') unmanned += 1;
    }
    const availTotal = manned + unmanned;
    const coveragePct = availTotal > 0 ? Math.round((manned / availTotal) * 1000) / 10 : 0;
    return { manned, maint, unmanned, coveragePct };
  }, [assignments]);

  const handleSolveRoster = async () => {
    if (!currentSiteId || !activeCalId) {
      showError('Select a site and calendar with shift periods before solving.');
      return;
    }
    const token = versionGuard.begin('solveRoster');
    setIsSolving(true);
    try {
      const payload = {
        site_id: currentSiteId,
        calendar_id: activeCalId,
        schedule_version_id: selectedVersionId || null,
        respect_crew_rosters: respectCrewRosters,
        persist: true,
        roll_up_capacity: true,
      };
      const res = await shiftSchedulingAPI.solve(payload);
      if (!versionGuard.isCurrent(token)) return;
      await loadRoster(currentSiteId, activeCalId, selectedVersionId);
      if (!versionGuard.isCurrent(token)) return;
      showSuccess(
        `Shift roster solved (${res.status}): ${res.coverage_pct}% manned coverage, ${res.capacity_updates} resource capacity updates.`
      );
    } catch (err) {
      if (!isAbortError(err) && versionGuard.isCurrent(token)) {
        showError(err?.response?.data?.detail || err?.message || 'Shift solver failed');
      }
    } finally {
      if (versionGuard.isCurrent(token)) setIsSolving(false);
    }
  };

  const handleReassignOperator = async (assignmentId, newPersonnelId) => {
    if (!newPersonnelId || !shiftSchedulingAPI?.reassignAssignment) return;
    const token = versionGuard.begin('reassign');
    try {
      const res = await shiftSchedulingAPI.reassignAssignment(assignmentId, {
        personnel_id: newPersonnelId,
      });
      if (!versionGuard.isCurrent(token)) return;
      await loadRoster(currentSiteId, activeCalId, selectedVersionId);
      if (!versionGuard.isCurrent(token)) return;
      if (res?.warnings?.length) {
        showError(`Reassigned ${res.personnel_name}: ${res.warnings.join('; ')}`);
      } else {
        showSuccess(`Reassigned shift operator to ${res.personnel_name}`);
      }
    } catch (err) {
      if (!isAbortError(err) && versionGuard.isCurrent(token)) {
        showError(err?.response?.data?.detail || 'Operator reassignment failed');
      }
    }
  };

  const handleExportHandoverSheet = () => {
    const esc = (v) =>
      String(v ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    const unitMap = {};
    for (const u of equipmentUnits) unitMap[u.unit_id] = `${u.unit_code} (${u.name})`;
    const perMap = {};
    for (const p of periods) perMap[p.period_id] = p.name;

    const rowsHtml = assignments
      .map((a) => {
        const op = personnelById[a.personnel_id]?.full_name || a.status || 'Unmanned';
        return `<tr><td>${esc(perMap[a.period_id] || a.period_id)}</td><td>${esc(unitMap[a.equipment_unit_id] || a.equipment_unit_id)}</td><td>${esc(op)}</td><td>${esc(a.planned_productive_hours || 0)}h</td><td>${esc(a.status)}</td></tr>`;
      })
      .join('');
    const html = renderBrandedPrintDocument({
      title: 'Shift Supervisor Handover Sheet',
      category: 'Workforce & Fleet Roster',
      subtitle: `Coverage: ${stats.coveragePct}% · Manned: ${stats.manned} · PM: ${stats.maint} · Unmanned: ${stats.unmanned}`,
      docRef: `Site ${(currentSiteId || 'site').slice(0, 8).toUpperCase()}`,
      bodyHtml: `<table><thead><tr><th>Period</th><th>Equipment Unit</th><th>Assigned Operator</th><th>Hours</th><th>Status</th></tr></thead><tbody>${rowsHtml || '<tr><td colspan="5">No shift assignments generated</td></tr>'}</tbody></table>`,
    });

    const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `shift_handover_${(currentSiteId || 'site').slice(0, 8)}.html`;
    link.click();
    URL.revokeObjectURL(url);
    showSuccess('Exported printable shift handover sheet');
  };

  const handleCreateTemplate = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !tplName.trim()) return;
    const tokens = tplPattern
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    if (tokens.length === 0) return;
    const token = versionGuard.begin('createTemplate');
    try {
      await shiftSchedulingAPI.createTemplate({
        site_id: currentSiteId,
        name: tplName.trim(),
        shift_duration_hours: parseFloat(tplShiftHrs) || 12.0,
        changeover_loss_hours: parseFloat(tplLossHrs) || 0.5,
        pattern: tokens,
      });
      if (!versionGuard.isCurrent(token)) return;
      setTplName('');
      await loadRoster(currentSiteId, activeCalId, selectedVersionId);
      if (versionGuard.isCurrent(token)) showSuccess('Custom roster template created');
    } catch (err) {
      if (!isAbortError(err) && versionGuard.isCurrent(token)) {
        showError(err?.response?.data?.detail || 'Failed to create roster template');
      }
    }
  };

  const handleCreateCrew = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !crewName.trim()) return;
    const token = versionGuard.begin('createCrew');
    try {
      await shiftSchedulingAPI.createCrew({
        site_id: currentSiteId,
        name: crewName.trim(),
        roster_template_id: crewTplId || templates[0]?.template_id || null,
        cycle_offset_days: parseInt(crewOffset, 10) || 0,
      });
      if (!versionGuard.isCurrent(token)) return;
      setCrewName('');
      await loadRoster(currentSiteId, activeCalId, selectedVersionId);
      if (versionGuard.isCurrent(token)) showSuccess('Crew added');
    } catch (err) {
      if (!isAbortError(err) && versionGuard.isCurrent(token)) {
        showError(err?.response?.data?.detail || 'Failed to add crew');
      }
    }
  };

  const handleCreatePersonnel = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !empCode.trim() || !empName.trim()) return;
    const token = versionGuard.begin('createPersonnel');
    try {
      await shiftSchedulingAPI.createPersonnel({
        site_id: currentSiteId,
        employee_code: empCode.trim(),
        full_name: empName.trim(),
        crew_id: empCrewId || null,
      });
      if (!versionGuard.isCurrent(token)) return;
      setEmpCode('');
      setEmpName('');
      await loadRoster(currentSiteId, activeCalId, selectedVersionId);
      if (versionGuard.isCurrent(token)) showSuccess('Operator registered');
    } catch (err) {
      if (!isAbortError(err) && versionGuard.isCurrent(token)) {
        showError(err?.response?.data?.detail || 'Failed to add operator');
      }
    }
  };

  const handleCreateUnit = async (e) => {
    e.preventDefault();
    const resId = unitResourceId || resources[0]?.resource_id;
    if (!currentSiteId || !unitCode.trim() || !unitName.trim() || !resId) return;
    const token = versionGuard.begin('createUnit');
    try {
      await shiftSchedulingAPI.createEquipmentUnit({
        site_id: currentSiteId,
        resource_id: resId,
        unit_code: unitCode.trim(),
        name: unitName.trim(),
      });
      if (!versionGuard.isCurrent(token)) return;
      setUnitCode('');
      setUnitName('');
      await loadRoster(currentSiteId, activeCalId, selectedVersionId);
      if (versionGuard.isCurrent(token)) showSuccess('Equipment unit registered');
    } catch (err) {
      if (!isAbortError(err) && versionGuard.isCurrent(token)) {
        showError(err?.response?.data?.detail || 'Failed to add equipment unit');
      }
    }
  };

  const handleCreateWindow = async (e) => {
    e.preventDefault();
    if (!currentSiteId || !winTargetId || !winStart || !winEnd) return;
    const token = versionGuard.begin('createWindow');
    try {
      await shiftSchedulingAPI.createWindow({
        site_id: currentSiteId,
        target_type: winType,
        target_id: winTargetId,
        start_datetime: new Date(winStart).toISOString(),
        end_datetime: new Date(winEnd).toISOString(),
        reason: winReason || null,
      });
      if (!versionGuard.isCurrent(token)) return;
      setWinReason('');
      await loadRoster(currentSiteId, activeCalId, selectedVersionId);
      if (versionGuard.isCurrent(token)) showSuccess('Leave / PM window added');
    } catch (err) {
      if (!isAbortError(err) && versionGuard.isCurrent(token)) {
        showError(err?.response?.data?.detail || 'Failed to create window');
      }
    }
  };

  const handleDeleteWindow = async (windowId) => {
    const token = versionGuard.begin('deleteWindow');
    try {
      await shiftSchedulingAPI.removeWindow(windowId);
      if (!versionGuard.isCurrent(token)) return;
      await loadRoster(currentSiteId, activeCalId, selectedVersionId);
    } catch (err) {
      if (!isAbortError(err) && versionGuard.isCurrent(token)) {
        showError(err?.response?.data?.detail || 'Failed to remove window');
      }
    }
  };

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Header Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <Users className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
          <span className="font-medium tracking-tight">Shift &amp; Crew Roster</span>
          <div className="ml-2 flex items-center gap-0.5 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-0)] p-0.5">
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

        <div className="flex items-center gap-2">
          <select
            aria-label="Shift Schedule Version"
            value={selectedVersionId}
            onChange={(e) => {
              const nextVer = e.target.value;
              setSelectedVersionId(nextVer);
            }}
            className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]"
          >
            <option value="">Site Default (Legacy)</option>
            {versions.map((v) => (
              <option key={v.version_id} value={v.version_id}>
                {v.name || v.version_id.slice(0, 8)} {v.status ? `(${v.status})` : ''}
              </option>
            ))}
          </select>

          <select
            aria-label="Shift Calendar"
            value={activeCalId}
            onChange={(e) => {
              const nextCal = e.target.value;
              setSelectedCalendarId(nextCal);
            }}
            className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]"
          >
            {effectiveCalendars.length === 0 ? (
              <option value="">No calendars</option>
            ) : (
              effectiveCalendars.map((c) => (
                <option key={c.calendar_id} value={c.calendar_id}>
                  {c.name}
                </option>
              ))
            )}
          </select>

          <label className="flex items-center gap-1 text-[11px] text-[var(--text-secondary)] select-none">
            <input
              type="checkbox"
              checked={respectCrewRosters}
              onChange={(e) => setRespectCrewRosters(e.target.checked)}
              className="accent-[var(--accent-primary)]"
            />
            Enforce crew pattern
          </label>

          <button
            type="button"
            onClick={handleSolveRoster}
            disabled={isSolving || !activeCalId}
            className="inline-flex items-center gap-1.5 rounded-md bg-[var(--accent-primary)] px-2.5 py-1 text-[11px] font-medium text-white hover:opacity-90 disabled:opacity-50"
          >
            <Play className="h-3 w-3" />
            {isSolving ? 'Solving…' : 'Solve Shift Roster'}
          </button>

          <button
            type="button"
            onClick={handleExportHandoverSheet}
            title="Download printable shift handover sheet"
            className="inline-flex items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 py-1 text-[11px] hover:bg-[var(--surface-3)]"
          >
            <Printer className="h-3 w-3" /> Handover Sheet
          </button>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="flex items-center gap-4 border-b border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-3 py-1 text-[11px] tabular-nums">
        <span className="text-[var(--text-secondary)]">
          Coverage:{' '}
          <strong className="text-[var(--text-primary)]">{stats.coveragePct}%</strong>
        </span>
        <span className="flex items-center gap-1 text-[var(--status-ok-text)]">
          <CheckCircle2 className="h-3 w-3" /> {stats.manned} manned
        </span>
        <span className="flex items-center gap-1 text-[var(--status-warn-text)]">
          <Wrench className="h-3 w-3" /> {stats.maint} PM
        </span>
        <span className="flex items-center gap-1 text-[var(--status-err-text)]">
          <AlertTriangle className="h-3 w-3" /> {stats.unmanned} unmanned
        </span>
        <span className="ml-auto text-[var(--text-muted)]">
          {equipmentUnits.length} units · {personnel.length} operators · {crews.length} crews ·{' '}
          {capacityRollup.length} fleet roll-ups
        </span>
      </div>

      {/* Main Content */}
      <div className="flex-1 overflow-auto p-3">
        {activeSubTab === 'matrix' && (
          <div className="space-y-3">
            {equipmentUnits.length === 0 ? (
              <div className="rounded-lg border border-dashed border-[var(--border-hairline)] p-6 text-center text-[var(--text-muted)]">
                No equipment units configured for shift rostering yet. Add units in the{' '}
                <strong>Personnel &amp; Units</strong> tab or inspect fleet resources below ({resources.length}{' '}
                fleets).
              </div>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-[var(--border-hairline)]">
                <table className="w-full border-collapse text-left text-[11px] tabular-nums">
                  <thead>
                    <tr className="border-b border-[var(--border-hairline)] bg-[var(--surface-0)] text-[var(--text-muted)]">
                      <th className="py-1.5 px-2 font-medium sticky left-0 bg-[var(--surface-0)]">
                        Equipment Unit
                      </th>
                      {periods.slice(0, 14).map((p) => (
                        <th key={p.period_id} className="py-1.5 px-2 font-medium whitespace-nowrap">
                          {p.name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {equipmentUnits.map((unit) => (
                      <tr
                        key={unit.unit_id}
                        onClick={() =>
                          setSelectedEntity({
                            type: 'equipment_unit',
                            id: unit.unit_id,
                            label: `${unit.unit_code} — ${unit.name}`,
                            data: {
                              ...unit,
                              rollups: rollupByResource[unit.resource_id]?.length || 0,
                            },
                          })
                        }
                        className="border-b border-[var(--border-hairline)] hover:bg-[var(--surface-0)]/60 cursor-pointer"
                      >
                        <td className="py-1.5 px-2 font-medium sticky left-0 bg-[var(--surface-1)] whitespace-nowrap">
                          <div>{unit.unit_code}</div>
                          <div className="text-[10px] text-[var(--text-muted)]">{unit.name}</div>
                        </td>
                        {periods.slice(0, 14).map((p) => {
                          const cellRows =
                            assignmentGrid[`${unit.unit_id}::${p.period_id}`] || [];
                          if (cellRows.length === 0) {
                            return (
                              <td
                                key={p.period_id}
                                className="py-1.5 px-2 text-[var(--text-muted)]"
                              >
                                —
                              </td>
                            );
                          }
                          const first = cellRows[0];
                          if (first.status === 'Maintenance') {
                            return (
                              <td key={p.period_id} className="py-1.5 px-2">
                                <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-[var(--status-warn-text)]">
                                  PM
                                </span>
                              </td>
                            );
                          }
                          if (first.status === 'Unmanned') {
                            return (
                              <td key={p.period_id} className="py-1.5 px-2">
                                <span
                                  title={(first.conflict_flags || []).join(', ')}
                                  className="inline-flex items-center gap-1 rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-medium text-[var(--status-err-text)]"
                                >
                                  Unmanned
                                </span>
                              </td>
                            );
                          }
                          return (
                            <td key={p.period_id} className="py-1.5 px-2" onClick={(e) => e.stopPropagation()}>
                              <div className="flex flex-col gap-0.5">
                                {cellRows.map((a) => {
                                  const person = personnelById[a.personnel_id];
                                  return (
                                    <span
                                      key={a.assignment_id}
                                      className="inline-flex items-center justify-between gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-[var(--status-ok-text)] whitespace-nowrap"
                                    >
                                      {personnel.length > 0 && shiftSchedulingAPI?.reassignAssignment ? (
                                        <select
                                          aria-label={`Operator for ${unit.unit_code} ${p.name}`}
                                          value={a.personnel_id || ''}
                                          onChange={(e) =>
                                            handleReassignOperator(a.assignment_id, e.target.value)
                                          }
                                          className="bg-transparent text-[10px] font-medium focus:outline-none cursor-pointer"
                                        >
                                          {personnel.map((op) => (
                                            <option
                                              key={op.personnel_id}
                                              value={op.personnel_id}
                                              className="bg-[var(--surface-1)] text-[var(--text-primary)]"
                                            >
                                              {op.full_name}
                                            </option>
                                          ))}
                                        </select>
                                      ) : (
                                        <span>{person ? person.full_name : a.role}</span>
                                      )}
                                      <span className="opacity-70">
                                        {a.planned_productive_hours}h
                                      </span>
                                    </span>
                                  );
                                })}
                              </div>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {/* Capacity Roll-Up Summary */}
            {capacityRollup.length > 0 && (
              <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/40 p-2.5">
                <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  <CalendarClock className="h-3 w-3 text-[var(--accent-primary)]" />
                  Resource Capacity Roll-Up (Fed into Production Schedule)
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {capacityRollup.slice(0, 12).map((r) => (
                    <span
                      key={`${r.resource_id}::${r.period_id}`}
                      className="inline-flex items-center gap-1.5 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-2 py-0.5 text-[11px] tabular-nums"
                    >
                      <span className="font-medium">{r.resource_name}</span>
                      <span className="text-[var(--text-muted)]">{r.period_name}</span>
                      <span className="font-semibold text-[var(--accent-primary)]">
                        {Math.round(r.availability_fraction * 100)}%
                      </span>
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {activeSubTab === 'templates' && (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="rounded-lg border border-[var(--border-hairline)] p-3 space-y-2">
              <div className="font-semibold text-[var(--text-primary)]">
                Custom Roster Templates ({templates.length})
              </div>
              <form onSubmit={handleCreateTemplate} className="grid grid-cols-2 gap-2">
                <input
                  type="text"
                  placeholder="Template name (e.g. 4-Panel 2D/2N/4O)"
                  value={tplName}
                  onChange={(e) => setTplName(e.target.value)}
                  className="col-span-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <input
                  type="text"
                  placeholder="Comma pattern: Day,Day,Night,Night,Off,Off,Off,Off"
                  value={tplPattern}
                  onChange={(e) => setTplPattern(e.target.value)}
                  className="col-span-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <input
                  type="number"
                  step="0.5"
                  placeholder="Shift hours"
                  value={tplShiftHrs}
                  onChange={(e) => setTplShiftHrs(e.target.value)}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <input
                  type="number"
                  step="0.1"
                  placeholder="Changeover loss (h)"
                  value={tplLossHrs}
                  onChange={(e) => setTplLossHrs(e.target.value)}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <button
                  type="submit"
                  className="col-span-2 inline-flex items-center justify-center gap-1 rounded bg-[var(--accent-primary)] py-1 font-medium text-white"
                >
                  <Plus className="h-3 w-3" /> Add Roster Template
                </button>
              </form>
              <div className="space-y-1 pt-1">
                {templates.map((t) => (
                  <div
                    key={t.template_id}
                    className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-2 py-1"
                  >
                    <div className="font-medium">
                      {t.name} ({t.cycle_length_days}d · {t.shift_duration_hours}h)
                    </div>
                    <div className="text-[10px] text-[var(--text-muted)]">
                      {(t.pattern || []).join(' · ')}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-lg border border-[var(--border-hairline)] p-3 space-y-2">
              <div className="font-semibold text-[var(--text-primary)]">
                Crews &amp; Offsets ({crews.length})
              </div>
              <form onSubmit={handleCreateCrew} className="grid grid-cols-2 gap-2">
                <input
                  type="text"
                  placeholder="Crew name (e.g. Crew Alpha)"
                  value={crewName}
                  onChange={(e) => setCrewName(e.target.value)}
                  className="col-span-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <select
                  value={crewTplId}
                  onChange={(e) => setCrewTplId(e.target.value)}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                >
                  <option value="">Default template</option>
                  {templates.map((t) => (
                    <option key={t.template_id} value={t.template_id}>
                      {t.name}
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  placeholder="Cycle offset (days)"
                  value={crewOffset}
                  onChange={(e) => setCrewOffset(e.target.value)}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <button
                  type="submit"
                  className="col-span-2 inline-flex items-center justify-center gap-1 rounded bg-[var(--accent-primary)] py-1 font-medium text-white"
                >
                  <Plus className="h-3 w-3" /> Add Crew
                </button>
              </form>
              <div className="space-y-1 pt-1">
                {crews.map((c) => (
                  <div
                    key={c.crew_id}
                    className="flex items-center justify-between rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-2 py-1"
                  >
                    <span className="font-medium">{c.name}</span>
                    <span className="text-[var(--text-muted)]">offset +{c.cycle_offset_days}d</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {activeSubTab === 'personnel' && (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="rounded-lg border border-[var(--border-hairline)] p-3 space-y-2">
              <div className="font-semibold">Personnel ({personnel.length})</div>
              <form onSubmit={handleCreatePersonnel} className="grid grid-cols-3 gap-1.5">
                <input
                  type="text"
                  placeholder="Code"
                  value={empCode}
                  onChange={(e) => setEmpCode(e.target.value)}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <input
                  type="text"
                  placeholder="Full name"
                  value={empName}
                  onChange={(e) => setEmpName(e.target.value)}
                  className="col-span-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <select
                  value={empCrewId}
                  onChange={(e) => setEmpCrewId(e.target.value)}
                  className="col-span-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                >
                  <option value="">Unassigned crew</option>
                  {crews.map((c) => (
                    <option key={c.crew_id} value={c.crew_id}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <button
                  type="submit"
                  className="rounded bg-[var(--accent-primary)] px-2 py-1 font-medium text-white"
                >
                  Add
                </button>
              </form>
              <div className="space-y-1">
                {personnel.map((p) => {
                  const nowMs = Date.now();
                  const soonMs = 30 * 24 * 3600 * 1000;
                  const expiringSoon = (p.qualifications || []).some(
                    (q) => q.expiry_date && new Date(q.expiry_date).getTime() - nowMs < soonMs
                  );
                  return (
                    <div
                      key={p.personnel_id}
                      className="flex items-center justify-between rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-2 py-1"
                    >
                      <span>
                        <strong>{p.employee_code}</strong> · {p.full_name}
                        {expiringSoon && (
                          <span className="ml-1.5 rounded bg-amber-500/20 px-1 py-0.5 text-[9px] text-amber-300">
                            Cert Expiring
                          </span>
                        )}
                      </span>
                      <span className="text-[10px] text-[var(--text-muted)]">
                        {(p.qualifications || [])
                          .map((q) => qualById[q.qualification_id]?.code || 'CERT')
                          .join(', ') || 'No cert'}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="rounded-lg border border-[var(--border-hairline)] p-3 space-y-2">
              <div className="font-semibold">Equipment Units ({equipmentUnits.length})</div>
              <form onSubmit={handleCreateUnit} className="grid grid-cols-3 gap-1.5">
                <input
                  type="text"
                  placeholder="Unit code"
                  value={unitCode}
                  onChange={(e) => setUnitCode(e.target.value)}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <input
                  type="text"
                  placeholder="Unit name"
                  value={unitName}
                  onChange={(e) => setUnitName(e.target.value)}
                  className="col-span-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                />
                <select
                  value={unitResourceId}
                  onChange={(e) => setUnitResourceId(e.target.value)}
                  className="col-span-2 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
                >
                  {resources.map((r) => (
                    <option key={r.resource_id} value={r.resource_id}>
                      {r.name} ({r.resource_type})
                    </option>
                  ))}
                </select>
                <button
                  type="submit"
                  className="rounded bg-[var(--accent-primary)] px-2 py-1 font-medium text-white"
                >
                  Add
                </button>
              </form>
              <div className="space-y-1">
                {equipmentUnits.map((u) => (
                  <div
                    key={u.unit_id}
                    className="flex items-center justify-between rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-2 py-1"
                  >
                    <span>
                      <strong>{u.unit_code}</strong> · {u.name}
                    </span>
                    <span className="text-[10px] text-[var(--text-muted)]">
                      {u.rated_hours_per_shift}h/shift · {u.min_operators_required} op
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {activeSubTab === 'windows' && (
          <div className="space-y-3">
            <form
              onSubmit={handleCreateWindow}
              className="grid grid-cols-2 gap-2 rounded-lg border border-[var(--border-hairline)] p-3 md:grid-cols-6"
            >
              <select
                value={winType}
                onChange={(e) => {
                  setWinType(e.target.value);
                  setWinTargetId('');
                }}
                className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
              >
                <option value="equipment">Equipment PM</option>
                <option value="personnel">Personnel Leave</option>
              </select>
              <select
                value={winTargetId}
                onChange={(e) => setWinTargetId(e.target.value)}
                className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
              >
                <option value="">Select target…</option>
                {(winType === 'equipment' ? equipmentUnits : personnel).map((item) => (
                  <option
                    key={item.unit_id || item.personnel_id}
                    value={item.unit_id || item.personnel_id}
                  >
                    {item.unit_code || item.employee_code} · {item.name || item.full_name}
                  </option>
                ))}
              </select>
              <input
                type="datetime-local"
                value={winStart}
                onChange={(e) => setWinStart(e.target.value)}
                className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
              />
              <input
                type="datetime-local"
                value={winEnd}
                onChange={(e) => setWinEnd(e.target.value)}
                className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
              />
              <input
                type="text"
                placeholder="Reason (e.g. 500h PM)"
                value={winReason}
                onChange={(e) => setWinReason(e.target.value)}
                className="rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 py-1"
              />
              <button
                type="submit"
                className="rounded bg-[var(--accent-primary)] px-2 py-1 font-medium text-white"
              >
                Block Window
              </button>
            </form>

            <div className="space-y-1">
              {windows.map((w) => (
                <div
                  key={w.window_id}
                  className="flex items-center justify-between rounded border border-[var(--border-hairline)] bg-[var(--surface-0)]/50 px-3 py-1.5"
                >
                  <div>
                    <span className="font-medium uppercase text-[10px] mr-2 text-amber-400">
                      {w.target_type}
                    </span>
                    <span>{w.reason || w.target_id}</span>
                    <span className="ml-2 text-[var(--text-muted)] tabular-nums">
                      {w.start_datetime} → {w.end_datetime}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleDeleteWindow(w.window_id)}
                    aria-label={`Delete window ${w.window_id}`}
                    className="text-[var(--text-muted)] hover:text-rose-400"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
