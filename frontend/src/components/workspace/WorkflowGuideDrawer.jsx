import React, { useEffect, useState } from 'react';
import {
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  Circle,
  Compass,
  DollarSign,
  Factory,
  Layers,
  Pickaxe,
  ShieldCheck,
  X,
} from 'lucide-react';
import { budgetAPI, flowAPI, scheduleAPI } from '../../services/api';
import { useSite } from '../../context/SiteContext';
import { useWorkspaceStore } from '../../store/workspaceStore';

export default function WorkflowGuideDrawer({ isOpen, onClose, onOpenImport }) {
  const { currentSiteId, currentSite } = useSite();
  const sceneCatalog = useWorkspaceStore((s) => s.sceneCatalog);
  const setWorkflowStage = useWorkspaceStore((s) => s.setWorkflowStage);
  const openPanelSubTab = useWorkspaceStore((s) => s.openPanelSubTab);

  const [schedCount, setSchedCount] = useState(0);
  const [flowCount, setFlowCount] = useState(0);
  const [budgetInfo, setBudgetInfo] = useState(null);

  useEffect(() => {
    if (!isOpen || !currentSiteId) return;
    let alive = true;
    Promise.allSettled([
      scheduleAPI.listVersions(currentSiteId),
      flowAPI.listNetworks(currentSiteId),
      budgetAPI.listScenarios(currentSiteId),
    ]).then(([scRes, flRes, bRes]) => {
      if (!alive) return;
      if (scRes.status === 'fulfilled' && Array.isArray(scRes.value)) {
        setSchedCount(scRes.value.length);
      }
      if (flRes.status === 'fulfilled' && Array.isArray(flRes.value)) {
        setFlowCount(flRes.value.length);
      }
      if (bRes.status === 'fulfilled' && Array.isArray(bRes.value) && bRes.value.length > 0) {
        setBudgetInfo(bRes.value[0]);
      }
    });
    return () => {
      alive = false;
    };
  }, [isOpen, currentSiteId]);

  if (!isOpen) return null;

  const counts = sceneCatalog?.counts || { boreholes: 0, areas: 0, blocks: 0, surfaces: 0 };
  const steps = [
    {
      num: 1,
      id: 'data',
      title: '1. Data & CAD Foundation',
      desc: 'Import multi-table boreholes, topography DTM, orthophoto & DXF/STR strings.',
      icon: Compass,
      ready: counts.boreholes > 0 && counts.surfaces > 0,
      metric: `${counts.boreholes} holes · ${counts.surfaces} surfaces`,
      action: () => {
        setWorkflowStage('data');
        openPanelSubTab('cad', 'strings');
      },
      extraActionLabel: 'Import CSV / DXF',
      extraAction: () => onOpenImport?.(),
    },
    {
      num: 2,
      id: 'geomodel',
      title: '2. Geology & Spatial Modeling',
      desc: 'Composite seams, build non-crossing stratigraphy, run Grid Math cut-off & kriging.',
      icon: Layers,
      ready: counts.surfaces >= 2 || counts.blocks > 0,
      metric: `${counts.surfaces} seam/topo TINs · ${counts.blocks} blocks`,
      action: () => {
        setWorkflowStage('geomodel');
        openPanelSubTab('geology', 'grid-math');
      },
    },
    {
      num: 3,
      id: 'design',
      title: '3. Open-Cast Mine Design',
      desc: 'Project sloped benches & ramps, slice pushbacks, generate mining blocks & blast patterns.',
      icon: Pickaxe,
      ready: counts.areas > 0,
      metric: `${counts.areas} mining blocks & strips`,
      action: () => {
        setWorkflowStage('design');
        openPanelSubTab('design', 'pit');
      },
    },
    {
      num: 4,
      id: 'schedule',
      title: '4. Production Schedule & Haulage',
      desc: 'Sequence benches with OR-Tools, enforce precedence & size truck/excavator fleets.',
      icon: CalendarClock,
      ready: schedCount > 0,
      metric: `${schedCount} schedule version(s)`,
      action: () => {
        setWorkflowStage('schedule');
        openPanelSubTab('schedule', 'gantt');
      },
    },
    {
      num: 5,
      id: 'plant',
      title: '5. Plant, Cutpoints & Blending',
      desc: 'Configure wash plant density cutpoints, stockpiles & optimize mass balance.',
      icon: Factory,
      ready: flowCount > 0,
      metric: `${flowCount} flow network(s)`,
      action: () => {
        setWorkflowStage('plant');
        openPanelSubTab('flow', 'canvas');
      },
    },
    {
      num: 6,
      id: 'budget',
      title: '6. LOM Budgeting, NPV & IRR',
      desc: 'Model OPEX/CAPEX cashflow, evaluate NPV/IRR & test Tornado sensitivities.',
      icon: DollarSign,
      ready: Boolean(budgetInfo),
      metric: budgetInfo?.last_eval_summary?.npv
        ? `NPV $${(budgetInfo.last_eval_summary.npv / 1e6).toFixed(1)}M`
        : budgetInfo
          ? budgetInfo.name
          : 'Not configured',
      action: () => {
        setWorkflowStage('budget');
        openPanelSubTab('budget', 'cashflow');
      },
    },
    {
      num: 7,
      id: 'ops',
      title: '7. Shift Ops, Recon & SAMREC/JORC',
      desc: 'Dispatch crews, track F1/F2/F3 survey reconciliation & publish Table 1 compliance reports.',
      icon: ShieldCheck,
      ready: counts.areas > 0 && counts.boreholes > 0,
      metric: 'Shift Roster · Recon · Table 1 PDF',
      action: () => {
        setWorkflowStage('ops');
        openPanelSubTab('admin', 'compliance');
      },
    },
  ];

  const completed = steps.filter((s) => s.ready).length;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Mine-to-Market Workflow Guide"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose?.();
      }}
      className="fixed inset-x-0 top-[72px] z-40 mx-auto max-w-6xl px-3"
    >
      <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)]/98 backdrop-blur-lg shadow-2xl p-3">
        <div className="flex items-center justify-between gap-2 pb-2 mb-2 border-b border-[var(--border-hairline)]">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold text-[var(--text-primary)]">
              Mine-to-Market Engineering Workflow — {currentSite?.name || 'Active Site'}
            </span>
            <span className="rounded-full bg-[var(--accent-primary)]/15 px-2 py-0.5 text-[10px] font-medium text-[var(--accent-primary)] tabular-nums">
              {completed} / {steps.length} stages populated
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close workflow guide"
            className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
          {steps.map((st) => {
            const Icon = st.icon;
            return (
              <div
                key={st.id}
                className="flex flex-col justify-between rounded-lg border border-[var(--border-hairline)] bg-[var(--surface-0)]/65 p-2.5 hover:border-[var(--accent-primary)]/50 transition-colors"
              >
                <div>
                  <div className="flex items-center justify-between gap-1.5 mb-1">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-[var(--text-primary)]">
                      <Icon className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
                      {st.title}
                    </span>
                    {st.ready ? (
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                    ) : (
                      <Circle className="h-3.5 w-3.5 text-[var(--text-muted)] shrink-0" />
                    )}
                  </div>
                  <p className="text-[10px] leading-snug text-[var(--text-secondary)] mb-1.5">{st.desc}</p>
                </div>

                <div className="space-y-1.5">
                  <div className="text-[10px] font-mono text-[var(--text-muted)] truncate">{st.metric}</div>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => {
                        st.action();
                        onClose();
                      }}
                      className="inline-flex flex-1 h-6 items-center justify-center gap-1 rounded bg-[var(--accent-primary)]/15 border border-[var(--accent-primary)]/30 px-2 text-[10px] font-medium text-[var(--accent-primary)] hover:bg-[var(--accent-primary)] hover:text-white transition-colors"
                    >
                      Open Stage <ArrowRight className="h-2.5 w-2.5" />
                    </button>
                    {st.extraActionLabel && (
                      <button
                        type="button"
                        onClick={() => {
                          st.extraAction();
                          onClose();
                        }}
                        className="inline-flex h-6 items-center rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[10px] text-[var(--text-primary)] hover:bg-[var(--surface-3)]"
                      >
                        {st.extraActionLabel}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
