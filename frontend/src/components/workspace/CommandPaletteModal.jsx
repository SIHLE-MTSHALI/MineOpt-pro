import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  BarChart3,
  Box,
  Calculator,
  CalendarClock,
  Command,
  Compass,
  DollarSign,
  Factory,
  FileSpreadsheet,
  Flame,
  FolderPlus,
  GitBranch,
  Grid,
  Layers,
  ListChecks,
  Mountain,
  Pencil,
  Pickaxe,
  Ruler,
  Scissors,
  Search,
  SlidersHorizontal,
  Truck,
  Upload,
} from 'lucide-react';
import { useWorkspaceStore } from '../../store/workspaceStore';

export default function CommandPaletteModal({ onOpenImport, onOpenSetup, onResetLayout }) {
  const isOpen = useWorkspaceStore((s) => s.commandPaletteOpen);
  const setOpen = useWorkspaceStore((s) => s.setCommandPaletteOpen);
  const setWorkflowStage = useWorkspaceStore((s) => s.setWorkflowStage);
  const openPanelSubTab = useWorkspaceStore((s) => s.openPanelSubTab);
  const setCadTool = useWorkspaceStore((s) => s.setCadTool);
  const setLayoutPreset = useWorkspaceStore((s) => s.setLayoutPreset);
  const setCameraPreset = useWorkspaceStore((s) => s.setCameraPreset);
  const toggleWorkflowGuide = useWorkspaceStore((s) => s.toggleWorkflowGuide);

  const [query, setQuery] = useState('');
  const [selectedIdx, setSelectedIdx] = useState(0);
  const inputRef = useRef(null);

  useEffect(() => {
    const onKeyDown = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen(!isOpen);
      } else if (e.key === 'Escape' && isOpen) {
        setOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isOpen, setOpen]);

  useEffect(() => {
    if (isOpen) {
      setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [isOpen]);

  const commands = useMemo(
    () => [
      { id: 'pit-opt', group: 'Mine Design', label: 'Ultimate Pit Optimizer (Nested Revenue Factors)', keywords: 'lerchs grossmann max flow shell rf npv', icon: Mountain, run: () => { setWorkflowStage('design'); openPanelSubTab('design', 'pit-opt'); } },
      { id: 'pushbacks', group: 'Mine Design', label: 'Generate Nested Pushback Phases', keywords: 'phase starter box cut strip ratio', icon: Layers, run: () => { setWorkflowStage('design'); openPanelSubTab('design', 'pushbacks'); } },
      { id: 'blast', group: 'Mine Design', label: 'Drill & Blast Pattern + Kuz-Ram Fragmentation', keywords: 'x50 x80 timing ppv vibration powder factor', icon: Flame, run: () => { setWorkflowStage('design'); openPanelSubTab('design', 'blast'); } },
      { id: 'slope-pit', group: 'Mine Design', label: 'Multi-Sector Slope Domains & Ramp Designer', keywords: 'bench batter berm ramp haul road', icon: Pickaxe, run: () => { setWorkflowStage('design'); openPanelSubTab('design', 'pit'); } },
      { id: 'mining-model', group: 'Mine Design', label: 'Geo-Model -> Mining Model Block Slicer', keywords: 'slice strips coal waste dilution loss', icon: Scissors, run: () => { setWorkflowStage('design'); openPanelSubTab('design', 'mining-model'); } },
      { id: 'cad-strings', group: 'CAD Drafting', label: 'CAD String Geometry, Offset, Fillet & Boolean Ops', keywords: 'union intersect subtract drape ramp audit vertex', icon: SlidersHorizontal, run: () => { setWorkflowStage('data'); openPanelSubTab('cad', 'strings'); } },
      { id: 'cad-draw', group: 'CAD Drafting', label: 'Draw New 3D CAD String (Precision Polar/Coord)', keywords: 'digitize polygon bearing azimuth ortho', icon: Pencil, run: () => setCadTool('draw-string') },
      { id: 'cad-measure', group: 'CAD Drafting', label: 'Measure 3D Distance, Azimuth & Grade %', keywords: 'ruler tape slope distance', icon: Ruler, run: () => setCadTool('measure') },
      { id: 'stratigraphy', group: 'Geology', label: 'Multi-Seam Conformable Stratigraphic Model', keywords: 'bow lox roof floor coal seam isopach', icon: Layers, run: () => { setWorkflowStage('geomodel'); openPanelSubTab('geology', 'seams'); } },
      { id: 'grid-math', group: 'Geology', label: 'Stratigraphic Grid Math & Cut-Off Strip Ratio', keywords: 'interburden cumulative coal economic mask', icon: Grid, run: () => { setWorkflowStage('geomodel'); openPanelSubTab('geology', 'grid-math'); } },
      { id: 'qual-analytics', group: 'Geology', label: 'Quality Analytics (Ash vs CV Regression & Swath)', keywords: 'scatter r2 ols statistics swath plot', icon: BarChart3, run: () => { setWorkflowStage('geomodel'); openPanelSubTab('geology', 'quality-analytics'); } },
      { id: 'boreholes', group: 'Geology', label: 'Boreholes, QA/QC & Graphic Strip Log', keywords: 'collar assay survey lithology depth', icon: Compass, run: () => { setWorkflowStage('data'); openPanelSubTab('geology', 'boreholes'); } },
      { id: 'gantt', group: 'Schedule', label: 'Production Gantt & OR-Tools Optimizer', keywords: 'tasks periods sequence precedence', icon: CalendarClock, run: () => { setWorkflowStage('schedule'); openPanelSubTab('schedule', 'gantt'); } },
      { id: 'sched-qual', group: 'Schedule', label: 'Schedule Quality & Blending Compliance Trends', keywords: 'ash spec cv target strip ratio trend', icon: BarChart3, run: () => { setWorkflowStage('schedule'); openPanelSubTab('schedule', 'quality'); } },
      { id: 'haulage', group: 'Schedule', label: '3D Haulage Cycle Time & Truck Fleet Sizing', keywords: 'rimpull truck excavator cycle', icon: Truck, run: () => { setWorkflowStage('schedule'); openPanelSubTab('haulage', 'cycle'); } },
      { id: 'chpp-flow', group: 'Plant & Blend', label: 'Material Flow Network & OR-Tools Blending', keywords: 'network arc crusherrom loadout', icon: GitBranch, run: () => { setWorkflowStage('plant'); openPanelSubTab('flow', 'canvas'); } },
      { id: 'wash-rd', group: 'Plant & Blend', label: 'Wash Plant Float-Sink & RD Cutpoints', keywords: 'tromp density yield dmc spiral flotation', icon: Factory, run: () => { setWorkflowStage('plant'); openPanelSubTab('flow', 'washplant'); } },
      { id: 'budget-cf', group: 'Budget & Risk', label: 'LOM Cashflow, NPV, IRR & Unit Margin Waterfall', keywords: 'ebitda aisc capex opex revenue payback', icon: DollarSign, run: () => { setWorkflowStage('budget'); openPanelSubTab('budget', 'cashflow'); } },
      { id: 'monte-carlo', group: 'Budget & Risk', label: 'Monte Carlo Probabilistic NPV Risk (1,000 Trials)', keywords: 'p10 p50 p90 var histogram sensitivity tornado', icon: Calculator, run: () => { setWorkflowStage('budget'); openPanelSubTab('budget', 'sensitivity'); } },
      { id: 'samrec-jorc', group: 'Ops & Reports', label: 'SAMREC (2016) & JORC (2012) Table 1 Compliance Report', keywords: 'gtis ttis mtis proved probable reserves pdf csv', icon: FileSpreadsheet, run: () => { setWorkflowStage('ops'); openPanelSubTab('admin', 'compliance'); } },
      { id: 'recon', group: 'Ops & Reports', label: 'F1/F2/F3 Survey Reconciliation & Actuals', keywords: 'survey deplete stockpile adjust variance', icon: Activity, run: () => { setWorkflowStage('ops'); openPanelSubTab('reconciliation', 'kpis'); } },
      { id: 'layout-3dsec', group: 'Workspace', label: 'Layout: Synchronized 3D + Cross-Section Split', keywords: 'section view side by side split', icon: Box, run: () => setLayoutPreset('split-section') },
      { id: 'layout-split', group: 'Workspace', label: 'Layout: Standard Split Engineering View', keywords: 'reset default split view', icon: Box, run: () => setLayoutPreset('split') },
      { id: 'layout-max', group: 'Workspace', label: 'Layout: 3D Viewport Max', keywords: 'fullscreen cad viewport', icon: Box, run: () => setLayoutPreset('cad-focus') },
      { id: 'guide', group: 'Workspace', label: 'Open Guided 7-Stage Pipeline Checklist', keywords: 'workflow onboarding checklist', icon: ListChecks, run: () => toggleWorkflowGuide() },
      { id: 'import', group: 'File', label: 'Import Boreholes, DXF/STR Strings, DTM & Ortho', keywords: 'csv raster tif ecw', icon: Upload, run: () => onOpenImport?.() },
      { id: 'setup', group: 'File', label: 'New Mine Project Setup Wizard', keywords: 'create blank site materials qualities', icon: FolderPlus, run: () => onOpenSetup?.() },
      { id: 'cam-plan', group: 'Camera', label: 'Camera View: Top-Down Plan', keywords: '2d north up', icon: Compass, run: () => setCameraPreset('plan') },
      { id: 'reset-dock', group: 'Workspace', label: 'Reset Workspace Dock Layout', keywords: 'restore panels', icon: Box, run: () => onResetLayout?.() },
    ],
    [setWorkflowStage, openPanelSubTab, setCadTool, setLayoutPreset, toggleWorkflowGuide, onOpenImport, onOpenSetup, setCameraPreset, onResetLayout]
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      (c) =>
        c.label.toLowerCase().includes(q) ||
        c.group.toLowerCase().includes(q) ||
        c.keywords.toLowerCase().includes(q)
    );
  }, [commands, query]);

  if (!isOpen) return null;

  const activeIndex = Math.min(selectedIdx, Math.max(0, filtered.length - 1));

  const execute = (item) => {
    if (!item) return;
    item.run();
    setQuery('');
    setSelectedIdx(0);
    setOpen(false);
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Engineering Command Palette"
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 pt-20 px-4 backdrop-blur-xs"
      onClick={() => setOpen(false)}
    >
      <div
        className="w-full max-w-xl rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)] shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-[var(--border-hairline)] px-3 py-2.5">
          <Search className="h-4 w-4 text-[var(--accent-primary)] shrink-0" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setSelectedIdx(0);
            }}
            role="combobox"
            aria-expanded="true"
            aria-controls="command-palette-listbox"
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault();
                setOpen(false);
              } else if (e.key === 'ArrowDown') {
                e.preventDefault();
                setSelectedIdx((i) => Math.min(filtered.length - 1, i + 1));
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setSelectedIdx((i) => Math.max(0, i - 1));
              } else if (e.key === 'Enter' && filtered[activeIndex]) {
                e.preventDefault();
                execute(filtered[activeIndex]);
              }
            }}
            placeholder="Search tools: Pit Optimizer, Kuz-Ram, Monte Carlo, Grid Math, SAMREC…"
            className="flex-1 bg-transparent text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-primary)] rounded"
          />
          <span className="inline-flex items-center gap-0.5 rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]">
            <Command className="h-2.5 w-2.5" />K
          </span>
        </div>

        <div id="command-palette-listbox" role="listbox" className="max-h-80 overflow-auto p-1.5 space-y-0.5">
          {filtered.length === 0 ? (
            <div className="py-6 text-center text-xs text-[var(--text-muted)]">
              No matching engineering commands found.
            </div>
          ) : (
            filtered.map((item, idx) => {
              const Icon = item.icon;
              const isSel = idx === activeIndex;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={isSel}
                  onMouseEnter={() => setSelectedIdx(idx)}
                  onClick={() => execute(item)}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                    isSel
                      ? 'bg-[var(--accent-primary)] text-white'
                      : 'text-[var(--text-primary)] hover:bg-[var(--surface-2)]'
                  }`}
                >
                  <span className="inline-flex items-center gap-2 min-w-0">
                    <Icon className={`h-3.5 w-3.5 shrink-0 ${isSel ? 'text-white' : 'text-[var(--accent-primary)]'}`} />
                    <span className="truncate font-medium">{item.label}</span>
                  </span>
                  <span className={`shrink-0 text-[10px] ${isSel ? 'text-white/80' : 'text-[var(--text-muted)]'}`}>
                    {item.group}
                  </span>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
