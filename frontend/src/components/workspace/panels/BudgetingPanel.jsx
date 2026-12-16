import React, { useEffect, useMemo, useState } from 'react';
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
} from 'lucide-react';
import { budgetAPI } from '../../../services/api';
import { useSite } from '../../../context/SiteContext';
import { useToast } from '../../../context/ToastContext';
import { useWorkspaceStore } from '../../../store/workspaceStore';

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
  const [selectedId, setSelectedId] = useState('');
  const [draft, setDraft] = useState(null);
  const [evalRes, setEvalRes] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (activeSubTabIntent?.mode === 'budget' && activeSubTabIntent?.subTab) {
      setSubTab(activeSubTabIntent.subTab);
    }
  }, [activeSubTabIntent]);

  const loadScenarios = async () => {
    if (!currentSiteId || !budgetAPI?.listScenarios) return;
    setBusy(true);
    try {
      const list = await budgetAPI.listScenarios(currentSiteId);
      const arr = Array.isArray(list) ? list : [];
      setScenarios(arr);
      if (arr.length > 0) {
        const target = arr.find((s) => s.scenario_id === selectedId) || arr[0];
        setSelectedId(target.scenario_id);
        setDraft({ ...target });
        const ev = await budgetAPI.evaluate(target.scenario_id);
        setEvalRes(ev);
      }
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to load budget scenarios', 'error');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    loadScenarios();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentSiteId]);

  const handleSelectScenario = async (id) => {
    setSelectedId(id);
    const sc = scenarios.find((s) => s.scenario_id === id);
    if (sc) setDraft({ ...sc });
    setBusy(true);
    try {
      const ev = await budgetAPI.evaluate(id);
      setEvalRes(ev);
    } catch {
      // ignore
    } finally {
      setBusy(false);
    }
  };

  const handleSaveAndEvaluate = async () => {
    if (!draft?.scenario_id) return;
    setBusy(true);
    try {
      const updated = await budgetAPI.updateScenario(draft.scenario_id, {
        ...draft,
        schedule_version_id: draft.schedule_version_id || activeScheduleVersionId || null,
      });
      setDraft({ ...updated });
      setScenarios((prev) => prev.map((s) => (s.scenario_id === updated.scenario_id ? updated : s)));
      const ev = await budgetAPI.evaluate(updated.scenario_id);
      setEvalRes(ev);
      showToast(`Budget "${updated.name}" saved · NPV $${(ev.kpis.npv / 1e6).toFixed(2)}M`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Failed to update budget', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleForkScenario = async () => {
    if (!currentSiteId || !draft) return;
    setBusy(true);
    try {
      const created = await budgetAPI.createScenario(currentSiteId, {
        ...draft,
        name: `${draft.name} (Downside/Alt)`,
        scenario_id: undefined,
        created_at: undefined,
        updated_at: undefined,
        last_eval_summary: undefined,
      });
      setScenarios((prev) => [...prev, created]);
      setSelectedId(created.scenario_id);
      setDraft({ ...created });
      const ev = await budgetAPI.evaluate(created.scenario_id);
      setEvalRes(ev);
      showToast(`Forked scenario "${created.name}"`, 'success');
    } catch (err) {
      showToast(err?.response?.data?.detail || 'Scenario fork failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async (fmt, print = false) => {
    if (!selectedId) return;
    try {
      const content = await budgetAPI.exportReport(selectedId, fmt);
      if (print && fmt === 'html') {
        const w = window.open('', '_blank');
        if (w) {
          w.document.write(content);
          w.document.close();
          setTimeout(() => w.print(), 250);
          return;
        }
      }
      const blob = new Blob([content], { type: fmt === 'html' ? 'text/html' : 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `mine_budget_${selectedId.slice(0, 8)}.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
      showToast(`Exported Budget (.${fmt.toUpperCase()})`, 'success');
    } catch {
      showToast(`Failed to export .${fmt}`, 'error');
    }
  };

  const kpis = evalRes?.kpis;
  const periods = useMemo(() => evalRes?.periods || [], [evalRes]);
  const maxCashAbs = useMemo(() => {
    if (periods.length === 0) return 1e6;
    return Math.max(
      1e5,
      ...periods.map((p) => Math.max(Math.abs(p.revenue || 0), Math.abs(p.opex + p.capex), Math.abs(p.cumulative_cashflow || 0)))
    );
  }, [periods]);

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
          <button
            type="button"
            disabled={busy || !draft}
            onClick={handleSaveAndEvaluate}
            className="inline-flex h-6 items-center gap-1 rounded bg-[var(--accent-primary)] px-2.5 font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
          >
            <Save className="h-3 w-3" /> Save &amp; Evaluate
          </button>
          <button
            type="button"
            disabled={busy || !draft}
            onClick={handleForkScenario}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 hover:bg-[var(--surface-3)]"
          >
            <GitBranch className="h-3 w-3" /> Fork
          </button>
          <button
            type="button"
            disabled={!selectedId}
            onClick={() => handleExport('csv')}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2"
          >
            <Download className="h-3 w-3" /> CSV
          </button>
          <button
            type="button"
            disabled={!selectedId}
            onClick={() => handleExport('html', true)}
            className="inline-flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2"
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
                    <line x1="36" y1="125" x2="624" y2="125" stroke="currentColor" strokeOpacity="0.2" />
                    {periods.slice(0, 16).map((p, idx) => {
                      const slotW = 580 / Math.max(1, Math.min(16, periods.length));
                      const x0 = 40 + idx * slotW;
                      const barW = Math.max(8, slotW * 0.34);
                      const revH = (Math.max(0, p.revenue) / maxCashAbs) * 95;
                      const costH = (Math.max(0, p.opex + p.capex) / maxCashAbs) * 95;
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
                    {/* Cumulative FCF Line */}
                    {periods.length > 1 && (
                      <polyline
                        fill="none"
                        stroke="#38bdf8"
                        strokeWidth="2"
                        points={periods
                          .slice(0, 16)
                          .map((p, idx) => {
                            const slotW = 580 / Math.max(1, Math.min(16, periods.length));
                            const x = 40 + idx * slotW + slotW * 0.35;
                            const y = 125 - Math.max(-25, Math.min(105, (p.cumulative_cashflow / maxCashAbs) * 75));
                            return `${x.toFixed(1)},${y.toFixed(1)}`;
                          })
                          .join(' ')}
                      />
                    )}
                    <rect x="40" y="6" width="8" height="8" fill="#10b981" rx="1" />
                    <text x="52" y="13" fontSize="9" fill="currentColor">Revenue</text>
                    <rect x="108" y="6" width="8" height="8" fill="#f59e0b" rx="1" />
                    <text x="120" y="13" fontSize="9" fill="currentColor">OPEX+CAPEX</text>
                    <line x1="196" y1="10" x2="212" y2="10" stroke="#38bdf8" strokeWidth="2" />
                    <text x="216" y="13" fontSize="9" fill="currentColor">Cumul. FCF</text>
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

      {/* Sub-Tab 3: Tornado Sensitivity */}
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
    </div>
  );
}
