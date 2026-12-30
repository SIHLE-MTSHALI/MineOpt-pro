import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  Calculator,
  DollarSign,
  Download,
  GitBranch,
  Plus,
  Printer,
  RefreshCw,
  Save,
  TrendingUp,
  Layers,
  Activity,
} from 'lucide-react';
import { budgetAPI, calendarAPI, scheduleAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';
import { useAsyncContextGuard } from '../../../hooks/useAsyncContextGuard';
import ReportPrintModal from '../../common/ReportPrintModal';

const SUB_TABS = [
  { id: 'cashflow', label: 'LOM Cashflow & NPV' },
  { id: 'assumptions', label: 'Cost & Price Deck' },
  { id: 'sensitivity', label: 'Sensitivity & Scenarios' },
  { id: 'variance', label: 'Budget vs Actual' },
];

export default function BudgetingPanel() {
  const { currentSiteId } = useSite();
  const { showToast } = useToast();
  const activeSubTabIntent = useWorkspaceStore((s) => s.activeSubTabIntent);
  const activeScheduleVersionId = useWorkspaceStore((s) => s.activeScheduleVersionId);

  const [subTab, setSubTab] = useState('cashflow');
  const [scenarios, setScenarios] = useState([]);
  const [calendars, setCalendars] = useState([]);
  const [selectedCalendarId, setSelectedCalendarId] = useState('');
  const [scheduleVersions, setScheduleVersions] = useState([]);
  const [selectedId, setSelectedId] = useState('');
  const [draft, setDraft] = useState(null);
  const [evalRes, setEvalRes] = useState(null);
  const [busy, setBusy] = useState(false);
  const activeOpsRef = useRef(new Set());
  const nextOpIdRef = useRef(1);
  const beginBusy = () => {
    const token = nextOpIdRef.current++;
    activeOpsRef.current.add(token);
    setBusy(true);
    return token;
  };
  const endBusy = (token) => {
    activeOpsRef.current.delete(token);
    setBusy(activeOpsRef.current.size > 0);
  };
  const resetBusyOps = () => {
    activeOpsRef.current = new Set();
    setBusy(false);
  };
  const [mcRes, setMcRes] = useState(null);
  const [mcBusy, setMcBusy] = useState(false);
  const [compareRes, setCompareRes] = useState(null);
  const [compareBusy, setCompareBusy] = useState(false);
  const [printState, setPrintState] = useState({ open: false, loading: false, error: null, htmlContent: '' });

  const activeSiteRef = useRef(currentSiteId);
  const draftSignature = draft
    ? `${draft.schedule_version_id || ''}::${draft.updated_at || ''}::${draft.export_price_per_t ?? ''}::${draft.domestic_price_per_t ?? ''}::${draft.export_split_pct ?? ''}::${draft.chpp_yield_pct ?? ''}::${draft.waste_cost_per_bcm ?? ''}::${draft.coal_cost_per_t ?? ''}::${draft.chpp_cost_per_t ?? ''}::${draft.rail_cost_per_t ?? ''}::${draft.fixed_overhead_per_period ?? ''}::${draft.royalty_pct ?? ''}::${draft.corporate_tax_pct ?? ''}::${draft.discount_rate_pct ?? ''}::${JSON.stringify(draft.capex_schedule || [])}`
    : '';
  const mcContextKey = `${currentSiteId || ''}::${selectedId || ''}::${selectedCalendarId || ''}::${draftSignature}`;
  const mcContextKeyRef = useRef(mcContextKey);
  mcContextKeyRef.current = mcContextKey;
  const asyncGuard = useAsyncContextGuard(currentSiteId || '');
  // DEL-F04: Unified monotonic generation token across load, select, save, and fork.
  const scenarioOpSeqRef = useRef(0);
  const mcSeqRef = useRef(0);
  const compareSeqRef = useRef(0);
  const loadAbortRef = useRef(null);
  const mcAbortRef = useRef(null);
  const compareAbortRef = useRef(null);
  const forkAbortRef = useRef(null);
  const exportAbortRef = useRef(null);

  const resetMonteCarlo = () => {
    mcAbortRef.current?.abort();
    mcSeqRef.current += 1;
    setMcBusy(false);
    setMcRes(null);
  };

  const abortScenarioOps = () => {
    loadAbortRef.current?.abort();
    forkAbortRef.current?.abort();
    exportAbortRef.current?.abort();
    compareAbortRef.current?.abort();
    compareSeqRef.current += 1;
    setCompareBusy(false);
    // EXP-9-03: Invalidate Monte Carlo on every scenario/calendar/save/fork context mutation
    resetMonteCarlo();
  };

  const abortAllRequests = () => {
    abortScenarioOps();
    asyncGuard.abortAll();
  };

  useEffect(() => {
    if (activeSubTabIntent?.mode === 'budget' && activeSubTabIntent?.subTab) {
      setSubTab(activeSubTabIntent.subTab);
    }
  }, [activeSubTabIntent]);

  const isAbortErr = (err) =>
    err?.name === 'AbortError' || err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED';

  const evalConfig = (controller, calOverride = undefined) => {
    const calId = calOverride !== undefined ? calOverride : selectedCalendarId;
    return {
      signal: controller.signal,
      ...(calId ? { params: { calendar_id: calId } } : {}),
    };
  };

  const loadScenarios = async (calOverride = undefined, scenarioOverride = undefined) => {
    const reqSite = currentSiteId;
    const reqSeq = ++scenarioOpSeqRef.current;
    abortScenarioOps();
    const controller = new AbortController();
    loadAbortRef.current = controller;

    if (!reqSite || !budgetAPI?.listScenarios) {
      setScenarios([]);
      setCalendars([]);
      setSelectedCalendarId('');
      setScheduleVersions([]);
      setSelectedId('');
      setDraft(null);
      setEvalRes(null);
      setMcRes(null);
      setCompareRes(null);
      resetBusyOps();
      return;
    }
    const prevCalId = calOverride !== undefined ? calOverride : selectedCalendarId;
    const prevScId = scenarioOverride !== undefined ? scenarioOverride : selectedId;
    const opToken = beginBusy();
    try {
      const [list, calsRes, versRes] = await Promise.all([
        budgetAPI.listScenarios(reqSite, { signal: controller.signal }),
        calendarAPI?.getCalendars ? calendarAPI.getCalendars(reqSite).catch(() => []) : Promise.resolve([]),
        scheduleAPI?.listVersions ? scheduleAPI.listVersions(reqSite).catch(() => []) : Promise.resolve([]),
      ]);
      if (reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      const calsArr = Array.isArray(calsRes) ? calsRes : [];
      setCalendars(calsArr);
      const activeCalId =
        calsArr.some((c) => c.calendar_id === prevCalId) ? prevCalId : '';
      if (activeCalId !== prevCalId) setSelectedCalendarId(activeCalId);
      setScheduleVersions(Array.isArray(versRes) ? versRes : []);
      const arr = Array.isArray(list) ? list : [];
      setScenarios(arr);
      if (arr.length > 0) {
        const target = arr.find((s) => s.scenario_id === prevScId) || arr[0];
        setSelectedId(target.scenario_id);
        setDraft({ ...target });
        setMcRes(null);
        // Preserve scenarios & editable draft if evaluate returns 422 (missed budget gap)
        try {
          const ev = await budgetAPI.evaluate(target.scenario_id, evalConfig(controller, activeCalId));
          if (reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
          setEvalRes(ev);
        } catch (evalErr) {
          if (isAbortErr(evalErr) || reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
          setEvalRes(null);
          showToast(evalErr?.response?.data?.detail || 'Failed to evaluate budget scenario', 'error');
        }
      } else {
        setSelectedId('');
        setDraft(null);
        setEvalRes(null);
        setMcRes(null);
        setCompareRes(null);
      }
    } catch (err) {
      if (isAbortErr(err) || reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setScenarios([]);
      setSelectedId('');
      setDraft(null);
      setEvalRes(null);
      setMcRes(null);
      setCompareRes(null);
      showToast(err?.response?.data?.detail || 'Failed to load budget scenarios', 'error');
    } finally {
      endBusy(opToken);
    }
  };

  useEffect(() => {
    activeSiteRef.current = currentSiteId;
    abortAllRequests();
    scenarioOpSeqRef.current += 1;
    mcSeqRef.current += 1;
    compareSeqRef.current += 1;
    setScenarios([]);
    setCalendars([]);
    setSelectedCalendarId('');
    setScheduleVersions([]);
    setSelectedId('');
    setDraft(null);
    setEvalRes(null);
    setMcRes(null);
    setCompareRes(null);
    resetBusyOps();
    setMcBusy(false);
    setCompareBusy(false);
    setPrintState({ open: false, loading: false, error: null, htmlContent: '' });
    loadScenarios('', '');
    return () => {
      abortAllRequests();
      scenarioOpSeqRef.current += 1;
      mcSeqRef.current += 1;
      compareSeqRef.current += 1;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentSiteId]);

  const handleSelectScenario = async (id) => {
    const reqSite = currentSiteId;
    const reqSeq = ++scenarioOpSeqRef.current;
    abortScenarioOps();
    mcAbortRef.current?.abort();
    mcSeqRef.current += 1;
    setMcBusy(false);
    const controller = new AbortController();
    loadAbortRef.current = controller;
    setSelectedId(id);
    setMcRes(null);
    setEvalRes(null);
    const sc = scenarios.find((s) => s.scenario_id === id);
    if (sc) setDraft({ ...sc });
    if (!id || !reqSite) {
      return;
    }
    const opToken = beginBusy();
    try {
      const ev = await budgetAPI.evaluate(id, evalConfig(controller));
      if (reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setEvalRes(ev);
    } catch (err) {
      if (isAbortErr(err) || reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setEvalRes(null);
      showToast(err?.response?.data?.detail || 'Failed to evaluate budget scenario', 'error');
    } finally {
      endBusy(opToken);
    }
  };

  const handleSelectCalendar = async (calId) => {
    setSelectedCalendarId(calId);
    setCompareRes(null);
    if (!selectedId || !currentSiteId) return;
    const reqSite = currentSiteId;
    const reqSeq = ++scenarioOpSeqRef.current;
    abortScenarioOps();
    const controller = new AbortController();
    loadAbortRef.current = controller;
    const opToken = beginBusy();
    try {
      const ev = await budgetAPI.evaluate(selectedId, evalConfig(controller, calId));
      if (reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setEvalRes(ev);
    } catch (err) {
      if (isAbortErr(err) || reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setEvalRes(null);
      showToast(err?.response?.data?.detail || 'Failed to evaluate budget with selected calendar', 'error');
    } finally {
      endBusy(opToken);
    }
  };

  const contextReady = Boolean(
    currentSiteId && !busy && draft && (!draft.site_id || draft.site_id === currentSiteId)
  );

  const handleSaveAndEvaluate = async () => {
    if (!draft?.scenario_id || !currentSiteId || (draft.site_id && draft.site_id !== currentSiteId)) return;
    const reqSite = currentSiteId;
    const reqSeq = ++scenarioOpSeqRef.current;
    abortScenarioOps();
    const controller = new AbortController();
    loadAbortRef.current = controller;
    const opToken = beginBusy();
    try {
      const updated = await budgetAPI.updateScenario(
        draft.scenario_id,
        {
          ...draft,
          // Preserve explicit "Plan: Latest" (null) instead of falling back to activeScheduleVersionId
          schedule_version_id: draft.schedule_version_id ? draft.schedule_version_id : null,
        },
        { signal: controller.signal }
      );
      if (reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setDraft({ ...updated });
      setCompareRes(null);
      setScenarios((prev) => prev.map((s) => (s.scenario_id === updated.scenario_id ? updated : s)));
      const ev = await budgetAPI.evaluate(updated.scenario_id, evalConfig(controller));
      if (reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setEvalRes(ev);
      showToast(`Budget "${updated.name}" saved · NPV $${(ev.kpis.npv / 1e6).toFixed(2)}M`, 'success');
    } catch (err) {
      if (isAbortErr(err) || reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setEvalRes(null);
      showToast(err?.response?.data?.detail || 'Failed to update budget', 'error');
    } finally {
      endBusy(opToken);
    }
  };

  const handleForkScenario = async () => {
    if (!currentSiteId || !draft || (draft.site_id && draft.site_id !== currentSiteId)) return;
    const reqSite = currentSiteId;
    const reqSeq = ++scenarioOpSeqRef.current;
    abortScenarioOps();
    const controller = new AbortController();
    forkAbortRef.current = controller;
    const opToken = beginBusy();
    try {
      const created = await budgetAPI.createScenario(
        reqSite,
        {
          ...draft,
          name: `${draft.name} (Downside/Alt)`,
          scenario_id: undefined,
          created_at: undefined,
          updated_at: undefined,
          last_eval_summary: undefined,
        },
        { signal: controller.signal }
      );
      if (reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setScenarios((prev) => [...prev, created]);
      setSelectedId(created.scenario_id);
      setDraft({ ...created });
      const ev = await budgetAPI.evaluate(created.scenario_id, evalConfig(controller));
      if (reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setEvalRes(ev);
      showToast(`Forked scenario "${created.name}"`, 'success');
    } catch (err) {
      if (isAbortErr(err) || reqSeq !== scenarioOpSeqRef.current || activeSiteRef.current !== reqSite) return;
      setEvalRes(null);
      showToast(err?.response?.data?.detail || 'Scenario fork failed', 'error');
    } finally {
      endBusy(opToken);
    }
  };

  const triggerDownload = (content, fmt) => {
    const blob = new Blob([content], { type: fmt === 'html' ? 'text/html;charset=utf-8' : 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `mine_budget_${selectedId.slice(0, 8)}.${fmt}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  };

  const handleExport = async (fmt, print = false) => {
    if (!selectedId) return;
    const reqSite = currentSiteId;
    const reqSeq = scenarioOpSeqRef.current;
    exportAbortRef.current?.abort();
    const controller = new AbortController();
    exportAbortRef.current = controller;
    if (print && fmt === 'html') {
      setPrintState({ open: true, loading: true, error: null, htmlContent: '' });
      try {
        const content = await budgetAPI.exportReport(selectedId, 'html', evalConfig(controller));
        if (activeSiteRef.current !== reqSite || reqSeq !== scenarioOpSeqRef.current) {
          setPrintState({ open: false, loading: false, error: null, htmlContent: '' });
          return;
        }
        setPrintState({ open: true, loading: false, error: null, htmlContent: content });
      } catch (err) {
        if (isAbortErr(err) || activeSiteRef.current !== reqSite || reqSeq !== scenarioOpSeqRef.current) {
          // SIX-26: Never leave print modal stuck in loading spinner on abort/sequence change.
          setPrintState((prev) => (prev.loading ? { open: false, loading: false, error: null, htmlContent: '' } : prev));
          return;
        }
        const msg = err?.response?.data?.detail || err?.message || 'Failed to prepare printable budget report.';
        setPrintState({ open: true, loading: false, error: msg, htmlContent: '' });
        showToast(msg, 'error');
      }
      return;
    }
    try {
      const content = await budgetAPI.exportReport(selectedId, fmt, evalConfig(controller));
      if (activeSiteRef.current !== reqSite || reqSeq !== scenarioOpSeqRef.current) return;
      triggerDownload(content, fmt);
      showToast(`Exported Budget (.${fmt.toUpperCase()})`, 'success');
    } catch (err) {
      if (isAbortErr(err) || activeSiteRef.current !== reqSite || reqSeq !== scenarioOpSeqRef.current) return;
      showToast(err?.response?.data?.detail || `Failed to export .${fmt}`, 'error');
    }
  };

  const handleRunMonteCarlo = async () => {
    if (!selectedId || !currentSiteId || !budgetAPI?.runMonteCarlo) return;
    const reqSite = currentSiteId;
    const reqCtxKey = mcContextKeyRef.current;
    const reqScenarioName = draft?.name || selectedId.slice(0, 8);
    const reqCalObj = calendars.find((c) => c.calendar_id === selectedCalendarId);
    const reqCalLabel = reqCalObj ? reqCalObj.name : 'Default Calendar';
    const reqSeq = ++mcSeqRef.current;
    mcAbortRef.current?.abort();
    const controller = new AbortController();
    mcAbortRef.current = controller;
    setMcBusy(true);
    try {
      const res = await budgetAPI.runMonteCarlo(
        selectedId,
        {
          iterations: 1000,
          price_vol_pct: 15,
          opex_vol_pct: 12,
          yield_vol_pct: 4,
          capex_vol_pct: 15,
        },
        evalConfig(controller)
      );
      if (
        reqSeq !== mcSeqRef.current ||
        activeSiteRef.current !== reqSite ||
        mcContextKeyRef.current !== reqCtxKey
      ) {
        return;
      }
      setMcRes({
        ...res,
        _ctxKey: reqCtxKey,
        _scenarioName: reqScenarioName,
        _calendarLabel: reqCalLabel,
      });
      showToast(`Monte Carlo (1,000 trials) · P50 $${(res.p50_npv / 1e6).toFixed(2)}M`, 'success');
    } catch (err) {
      if (
        isAbortErr(err) ||
        reqSeq !== mcSeqRef.current ||
        activeSiteRef.current !== reqSite ||
        mcContextKeyRef.current !== reqCtxKey
      ) {
        return;
      }
      showToast(err?.response?.data?.detail || 'Monte Carlo simulation failed', 'error');
    } finally {
      if (reqSeq === mcSeqRef.current) setMcBusy(false);
    }
  };

  const handleCompareScenarios = async () => {
    if (!currentSiteId || !budgetAPI?.compareScenarios) return;
    const reqSite = currentSiteId;
    const reqSeq = ++compareSeqRef.current;
    compareAbortRef.current?.abort();
    const controller = new AbortController();
    compareAbortRef.current = controller;
    setCompareBusy(true);
    try {
      const res = await budgetAPI.compareScenarios(reqSite, evalConfig(controller));
      if (reqSeq !== compareSeqRef.current || activeSiteRef.current !== reqSite) return;
      setCompareRes(res);
    } catch (err) {
      if (isAbortErr(err) || reqSeq !== compareSeqRef.current || activeSiteRef.current !== reqSite) return;
      setCompareRes(null);
      showToast(err?.response?.data?.detail || 'Scenario comparison failed', 'error');
    } finally {
      if (reqSeq === compareSeqRef.current) setCompareBusy(false);
    }
  };

  const kpis = evalRes?.kpis;
  const periods = useMemo(() => evalRes?.periods || [], [evalRes]);
  const chartPeriods = useMemo(() => periods.slice(0, 16), [periods]);
  const maxBarAbs = useMemo(() => {
    if (chartPeriods.length === 0) return 1e6;
    return Math.max(
      1e5,
      ...chartPeriods.map((p) => Math.max(Math.abs(p.revenue || 0), Math.abs((p.opex || 0) + (p.capex || 0))))
    );
  }, [chartPeriods]);
  const cumScale = useMemo(() => {
    if (chartPeriods.length === 0) return { min: 0, max: 1e6 };
    const vals = chartPeriods.map((p) => Number(p.cumulative_cashflow || 0));
    const minV = Math.min(0, ...vals);
    const maxV = Math.max(1e5, ...vals);
    return { min: minV, max: maxV === minV ? minV + 1e5 : maxV };
  }, [chartPeriods]);
  const waterfallSteps = useMemo(() => {
    const raw = evalRes?.unit_cost_waterfall || [];
    let prev = 0;
    return raw.map((step) => {
      const cum = Number(step.cum_per_t ?? prev);
      const start = step.kind === 'revenue' || step.kind === 'net' ? 0 : prev;
      const end = cum;
      prev = cum;
      return { ...step, start, end };
    });
  }, [evalRes]);

  const setNum = (field, val) => setDraft((d) => ({ ...d, [field]: Number(val) }));

  return (
    <div className="flex h-full flex-col bg-[var(--surface-1)] text-[var(--text-primary)] text-xs">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <DollarSign className="h-3.5 w-3.5 text-emerald-400" />
          <span className="font-semibold">Mine Budgeting, Cashflow &amp; NPV Studio</span>
          <div className="ml-1 flex items-center gap-0.5 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-0)] p-0.5">
            {SUB_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setSubTab(t.id)}
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                  subTab === t.id
                    ? 'bg-[var(--accent-primary)] text-white'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <select
            aria-label="Budget scenario"
            value={selectedId}
            onChange={(e) => handleSelectScenario(e.target.value)}
            className="h-6 max-w-[180px] rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5"
          >
            {scenarios.map((s) => (
              <option key={s.scenario_id} value={s.scenario_id}>
                {s.name}
              </option>
            ))}
          </select>
          <select
            aria-label="Budget calendar"
            value={selectedCalendarId}
            onChange={(e) => handleSelectCalendar(e.target.value)}
            className="h-6 max-w-[150px] rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5"
          >
            <option value="">Calendar: Default</option>
            {calendars.map((c) => (
              <option key={c.calendar_id} value={c.calendar_id}>
                {c.name}{c.is_default ? ' ★' : ''}
              </option>
            ))}
          </select>
          <select
            aria-label="Budget schedule version"
            value={draft?.schedule_version_id || ''}
            onChange={(e) => {
              const nextVer = e.target.value || null;
              resetMonteCarlo();
              setDraft((d) => (d ? { ...d, schedule_version_id: nextVer } : d));
            }}
            className="h-6 max-w-[150px] rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5"
          >
            <option value="">Plan: Latest</option>
            {scheduleVersions.map((v) => (
              <option key={v.version_id} value={v.version_id}>
                {v.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={!contextReady}
            onClick={handleSaveAndEvaluate}
            className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
          >
            <Save className="h-3 w-3" /> Save &amp; Evaluate
          </button>
          <button
            type="button"
            disabled={!contextReady}
            onClick={handleForkScenario}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)] disabled:opacity-40"
          >
            <GitBranch className="h-3 w-3" /> Fork
          </button>
          <button
            type="button"
            disabled={!selectedId || busy}
            onClick={() => handleExport('csv')}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 disabled:opacity-40"
          >
            <Download className="h-3 w-3" /> CSV
          </button>
          <button
            type="button"
            disabled={!selectedId || busy}
            onClick={() => handleExport('html', true)}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 disabled:opacity-40"
          >
            <Printer className="h-3 w-3" /> Print / PDF
          </button>
          <button
            type="button"
            onClick={loadScenarios}
            title="Refresh"
            className="inline-flex h-6 w-6 items-center justify-center rounded border border-[var(--border-hairline)] bg-[var(--surface-2)]"
          >
            <RefreshCw className={`h-3 w-3 ${busy ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {/* Sub-Tab 1: LOM Cashflow & NPV */}
      {subTab === 'cashflow' && (
        <div className="flex-1 min-h-0 overflow-auto p-3 space-y-2.5">
          {!kpis ? (
            <div className="text-center text-[var(--text-muted)] p-6">Evaluating LOM cashflow model…</div>
          ) : (
            <>
              {/* Executive KPI Strip */}
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 tabular-nums">
                <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] uppercase text-[var(--text-muted)]">LOM Revenue</div>
                  <div className="text-sm font-semibold">${(kpis.lom_revenue / 1e6).toFixed(2)}M</div>
                </div>
                <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] uppercase text-[var(--text-muted)]">LOM OPEX + CAPEX</div>
                  <div className="text-sm font-semibold">${((kpis.lom_opex + kpis.lom_capex) / 1e6).toFixed(2)}M</div>
                </div>
                <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] uppercase text-[var(--text-muted)]">LOM EBITDA</div>
                  <div className="text-sm font-semibold text-sky-400">
                    ${(kpis.lom_ebitda / 1e6).toFixed(2)}M ({kpis.ebitda_margin_pct}%)
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] uppercase text-[var(--text-muted)]">NPV @ {evalRes.discount_rate_pct}%</div>
                  <div className={`text-sm font-semibold ${kpis.npv >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    ${(kpis.npv / 1e6).toFixed(2)}M
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] uppercase text-[var(--text-muted)]">IRR / Payback</div>
                  <div className="text-sm font-semibold text-amber-400">
                    {kpis.irr_pct != null ? `${kpis.irr_pct}%` : '—'} · {kpis.payback_period}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/60 p-2">
                  <div className="text-[9px] uppercase text-[var(--text-muted)]">AISC / BE Strip Ratio</div>
                  <div className="text-sm font-semibold">
                    ${kpis.aisc_per_saleable_t}/t · SR {kpis.breakeven_strip_ratio}
                  </div>
                </div>
              </div>

              {/* SVG Cashflow Profile + Cost Structure */}
              <div className="grid grid-cols-1 lg:grid-cols-12 gap-2.5">
                <div className="lg:col-span-8 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2.5">
                  <div className="flex items-center justify-between mb-1">
                    <span className="font-semibold text-[11px] flex items-center gap-1.5">
                      <TrendingUp className="h-3.5 w-3.5 text-emerald-400" />
                      Period Revenue vs Total Cost &amp; Free Cash Flow ({evalRes.schedule_version_name})
                    </span>
                    <span className="text-[10px] text-[var(--text-muted)]">
                      Yield {kpis.effective_yield_pct}% · Blended ${kpis.blended_coal_price_per_t}/t
                    </span>
                  </div>
                  <svg viewBox="0 0 640 165" className="w-full h-36" role="img" aria-label="Period Cashflow Chart">
                    <line x1="42" y1="125" x2="594" y2="125" stroke="currentColor" strokeOpacity="0.22" />
                    <line x1="42" y1="26" x2="594" y2="26" stroke="currentColor" strokeOpacity="0.08" strokeDasharray="3 3" />
                    {/* Left Y-axis labels ($M bar scale) */}
                    <text x="38" y="30" fontSize="8" textAnchor="end" fill="currentColor" opacity="0.6">
                      ${(maxBarAbs / 1e6).toFixed(0)}M
                    </text>
                    <text x="38" y="78" fontSize="8" textAnchor="end" fill="currentColor" opacity="0.6">
                      ${(maxBarAbs / 2e6).toFixed(0)}M
                    </text>
                    <text x="38" y="126" fontSize="8" textAnchor="end" fill="currentColor" opacity="0.6">
                      $0
                    </text>
                    {/* Right Y-axis labels (Cumulative FCF scale) */}
                    <text x="598" y="30" fontSize="8" textAnchor="start" fill="#38bdf8" opacity="0.85">
                      ${(cumScale.max / 1e6).toFixed(0)}M
                    </text>
                    <text x="598" y="126" fontSize="8" textAnchor="start" fill="#38bdf8" opacity="0.85">
                      ${(cumScale.min / 1e6).toFixed(0)}M
                    </text>
                    {chartPeriods.map((p, idx) => {
                      const slotW = 544 / Math.max(1, chartPeriods.length);
                      const x0 = 46 + idx * slotW;
                      const barW = Math.max(8, Math.min(20, slotW * 0.34));
                      const revH = (Math.max(0, p.revenue) / maxBarAbs) * 97;
                      const costH = (Math.max(0, (p.opex || 0) + (p.capex || 0)) / maxBarAbs) * 97;
                      return (
                        <g key={p.period_id}>
                          <rect x={x0} y={125 - revH} width={barW} height={revH} fill="#10b981" rx="2" />
                          <rect x={x0 + barW + 2} y={125 - costH} width={barW} height={costH} fill="#f59e0b" rx="2" />
                          <text x={x0 + barW} y="140" fontSize="8" textAnchor="middle" fill="currentColor" opacity="0.7">
                            {p.period_name.slice(0, 7)}
                          </text>
                        </g>
                      );
                    })}
                    {/* Cumulative FCF Line (Independent Right Axis) */}
                    {chartPeriods.length > 1 && (
                      <polyline
                        fill="none"
                        stroke="#38bdf8"
                        strokeWidth="2"
                        points={chartPeriods
                          .map((p, idx) => {
                            const slotW = 544 / Math.max(1, chartPeriods.length);
                            const x = 46 + idx * slotW + slotW * 0.35;
                            const norm = (Number(p.cumulative_cashflow || 0) - cumScale.min) / (cumScale.max - cumScale.min);
                            const y = 123 - Math.max(0, Math.min(1, norm)) * 96;
                            return `${x.toFixed(1)},${y.toFixed(1)}`;
                          })
                          .join(' ')}
                      />
                    )}
                    <rect x="46" y="6" width="8" height="8" fill="#10b981" rx="1" />
                    <text x="58" y="13" fontSize="9" fill="currentColor">Revenue (Left Axis)</text>
                    <rect x="148" y="6" width="8" height="8" fill="#f59e0b" rx="1" />
                    <text x="160" y="13" fontSize="9" fill="currentColor">OPEX+CAPEX</text>
                    <line x1="232" y1="10" x2="248" y2="10" stroke="#38bdf8" strokeWidth="2" />
                    <text x="252" y="13" fontSize="9" fill="currentColor">Cumul. FCF (Right Axis)</text>
                  </svg>
                </div>

                {/* OPEX Breakdown */}
                <div className="lg:col-span-4 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2.5 space-y-1.5">
                  <div className="font-semibold text-[11px]">LOM OPEX Cost Structure</div>
                  {Object.entries(evalRes.cost_breakdown || {}).map(([label, val]) => {
                    const pct = (val / Math.max(1, kpis.lom_opex)) * 100;
                    return (
                      <div key={label} className="space-y-0.5 tabular-nums">
                        <div className="flex justify-between text-[10px]">
                          <span className="truncate">{label}</span>
                          <span>${(val / 1e6).toFixed(2)}M ({pct.toFixed(0)}%)</span>
                        </div>
                        <div className="h-1.5 rounded bg-[var(--surface-2)] overflow-hidden">
                          <div className="h-full bg-[var(--accent-primary)]" style={{ width: `${Math.min(100, pct)}%` }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Unit-Cost Margin Waterfall ($/Saleable t) */}
              {waterfallSteps.length > 0 && (
                <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2.5">
                  <div className="flex items-center justify-between mb-1">
                    <span className="font-semibold text-[11px]">Unit-Cost Margin Waterfall ($/Saleable t)</span>
                    <span className="text-[10px] text-[var(--text-muted)]">
                      Realized Price → Site Cost Components → Net Margin ($/t)
                    </span>
                  </div>
                  {(() => {
                    const minVal = Math.min(0, ...waterfallSteps.map((s) => Math.min(s.start, s.end)));
                    const maxVal = Math.max(1, ...waterfallSteps.map((s) => Math.max(s.start, s.end)));
                    const span = Math.max(1, maxVal - minVal);
                    const yOf = (v) => 112 - ((v - minVal) / span) * 88;
                    const slotW = 580 / Math.max(1, waterfallSteps.length);
                    return (
                      <svg viewBox="0 0 640 138" className="w-full h-32" role="img" aria-label="Unit Cost Margin Waterfall Chart">
                        <line x1="36" y1={yOf(0)} x2="622" y2={yOf(0)} stroke="currentColor" strokeOpacity="0.25" />
                        {waterfallSteps.map((s, i) => {
                          const x = 42 + i * slotW;
                          const bw = Math.max(16, slotW * 0.56);
                          const yTop = yOf(Math.max(s.start, s.end));
                          const yBot = yOf(Math.min(s.start, s.end));
                          const h = Math.max(2, yBot - yTop);
                          const fill = s.kind === 'revenue' ? '#10b981' : s.kind === 'net' ? '#38bdf8' : '#f59e0b';
                          const valText = s.kind === 'cost' ? `${Number(s.delta_per_t).toFixed(1)}` : `$${Number(s.end).toFixed(1)}`;
                          return (
                            <g key={s.label}>
                              <rect x={x} y={yTop} width={bw} height={h} fill={fill} rx="2" opacity="0.9" />
                              <text x={x + bw / 2} y={Math.max(11, yTop - 3)} fontSize="8" textAnchor="middle" fill="currentColor">
                                {valText}
                              </text>
                              <text x={x + bw / 2} y="128" fontSize="7.5" textAnchor="middle" fill="currentColor" opacity="0.72">
                                {s.label.slice(0, 11)}
                              </text>
                            </g>
                          );
                        })}
                      </svg>
                    );
                  })()}
                </div>
              )}

              {/* Period Cashflow Ledger */}
              <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/45 overflow-auto max-h-48">
                <table className="w-full text-left text-[11px] tabular-nums">
                  <thead className="bg-[var(--surface-0)] border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                    <tr>
                      <th className="py-1 px-2">Period</th>
                      <th className="py-1 px-2 text-right">ROM Coal (kt)</th>
                      <th className="py-1 px-2 text-right">Saleable (kt)</th>
                      <th className="py-1 px-2 text-right">Waste (kbcm)</th>
                      <th className="py-1 px-2 text-right">SR</th>
                      <th className="py-1 px-2 text-right">Revenue</th>
                      <th className="py-1 px-2 text-right">OPEX</th>
                      <th className="py-1 px-2 text-right">CAPEX</th>
                      <th className="py-1 px-2 text-right">EBITDA</th>
                      <th className="py-1 px-2 text-right">Free Cash Flow</th>
                      <th className="py-1 px-2 text-right">$/t Saleable</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-hairline)]/50">
                    {periods.map((p) => (
                      <tr key={p.period_id} className="hover:bg-[var(--surface-2)]/60">
                        <td className="py-1 px-2 font-medium">{p.period_name}</td>
                        <td className="py-1 px-2 text-right">{(p.rom_coal_tonnes / 1000).toFixed(1)}</td>
                        <td className="py-1 px-2 text-right">{(p.saleable_tonnes / 1000).toFixed(1)}</td>
                        <td className="py-1 px-2 text-right">{(p.waste_bcm / 1000).toFixed(1)}</td>
                        <td className="py-1 px-2 text-right">{p.strip_ratio_bcm_t}</td>
                        <td className="py-1 px-2 text-right">${(p.revenue / 1e6).toFixed(2)}M</td>
                        <td className="py-1 px-2 text-right">${(p.opex / 1e6).toFixed(2)}M</td>
                        <td className="py-1 px-2 text-right text-amber-400">${(p.capex / 1e6).toFixed(2)}M</td>
                        <td className="py-1 px-2 text-right text-sky-400">${(p.ebitda / 1e6).toFixed(2)}M</td>
                        <td className={`py-1 px-2 text-right font-semibold ${p.free_cashflow >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          ${(p.free_cashflow / 1e6).toFixed(2)}M
                        </td>
                        <td className="py-1 px-2 text-right">${p.unit_cost_per_saleable_t}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      )}

      {/* Sub-Tab 2: Cost & Price Deck */}
      {subTab === 'assumptions' && draft && (
        <div className="flex-1 min-h-0 overflow-auto p-3 grid grid-cols-1 lg:grid-cols-12 gap-3 tabular-nums">
          <div className="lg:col-span-7 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-3 space-y-2.5">
            <div className="font-semibold text-[11px] flex items-center gap-1.5">
              <Calculator className="h-3.5 w-3.5 text-[var(--accent-primary)]" /> Unit Cost, Revenue &amp; Financial Deck
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
              {[
                ['Export Price ($/t)', 'export_price_per_t', '1'],
                ['Domestic Price ($/t)', 'domestic_price_per_t', '1'],
                ['Export Split (%)', 'export_split_pct', '5'],
                ['Royalty (%)', 'royalty_pct', '0.5'],
                ['Waste Mine ($/BCM)', 'waste_mining_cost_per_bcm', '0.1'],
                ['Coal Mine ($/t)', 'coal_mining_cost_per_t', '0.1'],
                ['Drill & Blast ($/BCM)', 'drill_blast_cost_per_bcm', '0.05'],
                ['Haulage ($/t·km)', 'haulage_cost_per_t_km', '0.02'],
                ['Avg Haul Dist (km)', 'avg_haul_distance_km', '0.2'],
                ['CHPP Cost ($/t)', 'chpp_processing_cost_per_t', '0.1'],
                ['CHPP Yield (%)', 'chpp_yield_pct', '0.5'],
                ['Rehab ($/BCM)', 'rehab_closure_cost_per_bcm', '0.05'],
                ['Labor ($/Shift Hr)', 'labor_cost_per_shift_hour', '5'],
                ['Fixed Overhead ($/Per)', 'fixed_overhead_per_period', '10000'],
                ['Discount Rate (%)', 'discount_rate_pct', '0.5'],
                ['Corp Tax (%)', 'corporate_tax_pct', '1'],
              ].map(([lbl, fld, stp]) => (
                <label key={fld} className="space-y-0.5">
                  <span className="text-[10px] text-[var(--text-muted)] block">{lbl}</span>
                  <input
                    type="number"
                    step={stp}
                    value={draft[fld] ?? 0}
                    onChange={(e) => setNum(fld, e.target.value)}
                    className="h-6 w-full rounded border border-[var(--border-strong)] bg-[var(--surface-1)] px-1.5"
                  />
                </label>
              ))}
            </div>
          </div>

          <div className="lg:col-span-5 rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-[11px]">Capital Expenditure (CAPEX) Milestones</span>
              <button
                type="button"
                onClick={() =>
                  setDraft((d) => ({
                    ...d,
                    capex_items: [...(d.capex_items || []), { item: 'New Sustaining CAPEX', period_index: 0, amount: 1000000 }],
                  }))
                }
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[10px]"
              >
                <Plus className="h-3 w-3" /> Add Item
              </button>
            </div>
            <div className="space-y-1.5 max-h-52 overflow-auto">
              {(draft.capex_items || []).map((row, idx) => (
                <div key={idx} className="grid grid-cols-12 gap-1.5 items-center">
                  <input
                    value={row.item}
                    onChange={(e) => {
                      const next = [...draft.capex_items];
                      next[idx] = { ...next[idx], item: e.target.value };
                      setDraft({ ...draft, capex_items: next });
                    }}
                    className="col-span-6 h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-[10px]"
                  />
                  <input
                    type="number"
                    value={row.period_index}
                    onChange={(e) => {
                      const next = [...draft.capex_items];
                      next[idx] = { ...next[idx], period_index: Number(e.target.value) };
                      setDraft({ ...draft, capex_items: next });
                    }}
                    title="Period index (0-based)"
                    className="col-span-2 h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1 text-[10px]"
                  />
                  <input
                    type="number"
                    value={row.amount}
                    onChange={(e) => {
                      const next = [...draft.capex_items];
                      next[idx] = { ...next[idx], amount: Number(e.target.value) };
                      setDraft({ ...draft, capex_items: next });
                    }}
                    className="col-span-4 h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-[10px]"
                  />
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Sub-Tab 3: Tornado Sensitivity, Monte Carlo & Scenario Comparison */}
      {subTab === 'sensitivity' && (
        <div className="flex-1 min-h-0 overflow-auto p-3 space-y-3 tabular-nums">
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-3">
            <div className="font-semibold text-[11px] flex items-center gap-1.5 mb-2">
              <BarChart3 className="h-3.5 w-3.5 text-amber-400" /> NPV Sensitivity Tornado (±15% Driver Shocks vs Base NPV ${(kpis?.npv / 1e6 || 0).toFixed(2)}M)
            </div>
            <div className="space-y-2.5">
              {(evalRes?.tornado_sensitivity || []).map((t) => {
                const maxSpread = Math.max(1, ...(evalRes?.tornado_sensitivity || []).map((r) => r.spread || 1));
                const wPct = Math.min(95, (t.spread / maxSpread) * 90);
                return (
                  <div key={t.driver} className="space-y-1">
                    <div className="flex justify-between text-[11px]">
                      <span className="font-medium">{t.driver}</span>
                      <span>
                        -15%: <strong>${(t.npv_minus_15_pct / 1e6).toFixed(2)}M</strong> · +15%: <strong>${(t.npv_plus_15_pct / 1e6).toFixed(2)}M</strong> · Spread: ${(t.spread / 1e6).toFixed(2)}M
                      </span>
                    </div>
                    <div className="h-2.5 rounded bg-[var(--surface-2)] overflow-hidden">
                      <div className="h-full bg-gradient-to-r from-rose-500 via-amber-400 to-emerald-400" style={{ width: `${wPct}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Monte Carlo Probabilistic NPV Simulation */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-3 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-semibold text-[11px] flex items-center gap-1.5">
                <Activity className="h-3.5 w-3.5 text-sky-400" />
                Monte Carlo Probabilistic NPV Risk Engine (±15% Price, ±12% OPEX, ±4% Yield, ±15% CAPEX)
              </span>
              <button
                type="button"
                disabled={mcBusy || !selectedId}
                onClick={handleRunMonteCarlo}
                className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
              >
                {mcBusy ? 'Simulating…' : 'Run Monte Carlo (1,000 Trials)'}
              </button>
            </div>
            {mcRes && mcRes._ctxKey === mcContextKey ? (
              <>
                <div className="text-[10px] text-[var(--text-muted)]">
                  Context: <strong>{mcRes._scenarioName}</strong> · {mcRes._calendarLabel}
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-6 gap-2">
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">P10 Downside</div>
                    <div className="font-semibold">${(mcRes.p10_npv / 1e6).toFixed(2)}M</div>
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">P50 Median</div>
                    <div className="font-semibold text-sky-400">${(mcRes.p50_npv / 1e6).toFixed(2)}M</div>
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">P90 Upside</div>
                    <div className="font-semibold text-emerald-400">${(mcRes.p90_npv / 1e6).toFixed(2)}M</div>
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">Mean ± Std</div>
                    <div className="font-semibold">${(mcRes.mean_npv / 1e6).toFixed(1)}M ± ${(mcRes.std_npv / 1e6).toFixed(1)}M</div>
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">VaR (5%)</div>
                    <div className="font-semibold text-amber-400">${(mcRes.var_5_pct / 1e6).toFixed(2)}M</div>
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-1.5">
                    <div className="text-[9px] text-[var(--text-muted)] uppercase">Prob(NPV &gt; 0)</div>
                    <div className="font-semibold text-emerald-400">{mcRes.prob_positive_npv_pct}%</div>
                  </div>
                </div>
                {Array.isArray(mcRes.histogram) && mcRes.histogram.length > 0 && (() => {
                  const bins = mcRes.histogram;
                  const maxCnt = Math.max(1, ...bins.map((b) => b.count || 0));
                  const slotW = 556 / bins.length;
                  return (
                    <svg viewBox="0 0 640 155" className="w-full h-36" role="img" aria-label="Monte Carlo NPV Distribution Chart">
                      <line x1="42" y1="126" x2="598" y2="126" stroke="currentColor" strokeOpacity="0.2" />
                      {bins.map((b, idx) => {
                        const x = 44 + idx * slotW;
                        const bh = ((b.count || 0) / maxCnt) * 92;
                        const fill = b.bin_mid >= 0 ? '#10b981' : '#f43f5e';
                        return (
                          <g key={idx}>
                            <rect x={x} y={126 - bh} width={Math.max(6, slotW - 3)} height={bh} fill={fill} opacity="0.78" rx="1.5" />
                            {(idx === 0 || idx === Math.floor(bins.length / 2) || idx === bins.length - 1) && (
                              <text x={x + slotW / 2} y="140" fontSize="8" textAnchor="middle" fill="currentColor" opacity="0.7">
                                ${(b.bin_mid / 1e6).toFixed(0)}M
                              </text>
                            )}
                          </g>
                        );
                      })}
                      <polyline
                        fill="none"
                        stroke="#38bdf8"
                        strokeWidth="2"
                        points={bins
                          .map((b, idx) => {
                            const x = 44 + idx * slotW + slotW * 0.45;
                            const y = 126 - (Math.max(0, Math.min(100, b.cumulative_pct || 0)) / 100) * 96;
                            return `${x.toFixed(1)},${y.toFixed(1)}`;
                          })
                          .join(' ')}
                      />
                      <text x="602" y="34" fontSize="8" fill="#38bdf8">100%</text>
                      <text x="602" y="80" fontSize="8" fill="#38bdf8">50%</text>
                      <text x="602" y="126" fontSize="8" fill="#38bdf8">0%</text>
                      <text x="44" y="14" fontSize="9" fill="currentColor">NPV Frequency Histogram ($M) &amp; Cumulative S-Curve (%)</text>
                    </svg>
                  );
                })()}
              </>
            ) : (
              <div className="text-[11px] text-[var(--text-muted)]">
                Run 1,000-trial Latin-style price, OPEX, yield &amp; CAPEX stress simulations to quantify P10/P50/P90 NPV risk.
              </div>
            )}
          </div>

          {/* Multi-Scenario Comparison Table */}
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-semibold text-[11px] flex items-center gap-1.5">
                <Layers className="h-3.5 w-3.5 text-emerald-400" />
                Multi-Scenario NPV &amp; Financial Ranking
              </span>
              <button
                type="button"
                disabled={compareBusy || !currentSiteId}
                onClick={handleCompareScenarios}
                className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2.5 text-[11px] hover:bg-[var(--surface-3)] disabled:opacity-40"
              >
                {compareBusy ? 'Comparing…' : 'Compare All Scenarios'}
              </button>
            </div>
            {compareRes?.scenarios?.length > 0 ? (
              <div className="overflow-auto max-h-48">
                <table className="w-full text-left text-[11px] tabular-nums">
                  <thead className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                    <tr>
                      <th className="py-1 px-2">Scenario</th>
                      <th className="py-1 px-2">Status</th>
                      <th className="py-1 px-2 text-right">NPV ($M)</th>
                      <th className="py-1 px-2 text-right">IRR</th>
                      <th className="py-1 px-2 text-right">LOM Revenue</th>
                      <th className="py-1 px-2 text-right">EBITDA %</th>
                      <th className="py-1 px-2 text-right">AISC ($/t)</th>
                      <th className="py-1 px-2 text-right">BE SR</th>
                      <th className="py-1 px-2 text-right">Payback</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-hairline)]/50">
                    {compareRes.scenarios.map((sc) => (
                      <tr key={sc.scenario_id} className="hover:bg-[var(--surface-2)]/60">
                        <td className="py-1 px-2 font-medium">{sc.name}</td>
                        <td className="py-1 px-2 text-[var(--text-muted)]">{sc.status}</td>
                        <td className={`py-1 px-2 text-right font-semibold ${sc.npv >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          ${(sc.npv / 1e6).toFixed(2)}M
                        </td>
                        <td className="py-1 px-2 text-right">{sc.irr_pct != null ? `${sc.irr_pct}%` : '—'}</td>
                        <td className="py-1 px-2 text-right">${(sc.lom_revenue / 1e6).toFixed(1)}M</td>
                        <td className="py-1 px-2 text-right">{sc.ebitda_margin_pct}%</td>
                        <td className="py-1 px-2 text-right">${sc.aisc_per_saleable_t}</td>
                        <td className="py-1 px-2 text-right">{sc.breakeven_strip_ratio}</td>
                        <td className="py-1 px-2 text-right">{sc.payback_period}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="text-[11px] text-[var(--text-muted)]">
                Click Compare All Scenarios to benchmark Base Case, Downside/Alt, and sensitivity forks side by side.
              </div>
            )}
          </div>
        </div>
      )}

      {/* Sub-Tab 4: Budget vs Actual */}
      {subTab === 'variance' && (
        <div className="flex-1 min-h-0 overflow-auto p-3">
          <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/55 p-2.5">
            <div className="font-semibold text-[11px] mb-2">Budgeted Plan vs Recorded Actuals Variance</div>
            <table className="w-full text-left text-[11px] tabular-nums">
              <thead className="border-b border-[var(--border-hairline)] text-[var(--text-muted)]">
                <tr>
                  <th className="py-1 px-2">Period</th>
                  <th className="py-1 px-2 text-right">Budgeted Total (kt)</th>
                  <th className="py-1 px-2 text-right">Actual Logged (kt)</th>
                  <th className="py-1 px-2 text-right">Variance %</th>
                  <th className="py-1 px-2 text-right">Budget Unit Cost ($/t)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-hairline)]/50">
                {periods.map((p) => (
                  <tr key={p.period_id}>
                    <td className="py-1 px-2 font-medium">{p.period_name}</td>
                    <td className="py-1 px-2 text-right">{(p.planned_total_tonnes / 1000).toFixed(1)}</td>
                    <td className="py-1 px-2 text-right">{(p.actual_tonnes / 1000).toFixed(1)}</td>
                    <td className={`py-1 px-2 text-right font-semibold ${p.tonnage_variance_pct == null ? 'text-[var(--text-muted)]' : p.tonnage_variance_pct >= 0 ? 'text-emerald-400' : 'text-amber-400'}`}>
                      {p.tonnage_variance_pct != null ? `${p.tonnage_variance_pct > 0 ? '+' : ''}${p.tonnage_variance_pct}%` : 'No Actuals'}
                    </td>
                    <td className="py-1 px-2 text-right">${p.unit_cost_per_saleable_t}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <ReportPrintModal
        open={printState.open}
        title="Mine Budget & LOM Financial Report"
        loading={printState.loading}
        error={printState.error}
        htmlContent={printState.htmlContent}
        onRetry={() => handleExport('html', true)}
        onDownloadHtml={() => triggerDownload(printState.htmlContent, 'html')}
        onClose={() => setPrintState({ open: false, loading: false, error: null, htmlContent: '' })}
      />
    </div>
  );
}
