import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  BarChart3,
  Box,
  Calculator,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  Compass,
  DollarSign,
  Download,
  Factory,
  FileSpreadsheet,
  FolderPlus,
  GitBranch,
  Grid,
  Layers,
  ListChecks,
  LogOut,
  Magnet,
  Moon,
  MousePointer,
  Mountain,
  Orbit,
  Pencil,
  Pickaxe,
  RotateCcw,
  Ruler,
  Scissors,
  Search,
  SlidersHorizontal,
  Sun,
  Truck,
  Upload,
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { useSite } from '../../context/SiteContext';
import { useToast } from '../../context/ToastContext';
import { useWorkspaceStore } from '../../store/workspaceStore';
import { cadStringAPI } from '../../services/api';
import ProjectSetupModal from './modals/ProjectSetupModal';
import ImportExportModal from './modals/ImportExportModal';
import WorkflowGuideDrawer from './WorkflowGuideDrawer';
import CommandPaletteModal from './CommandPaletteModal';
import { BrandMark } from '../common/BrandLogo';

const WORKFLOW_STAGES = [
  { id: 'data', label: '1. Data & CAD', icon: Compass },
  { id: 'geomodel', label: '2. Geology', icon: Layers },
  { id: 'design', label: '3. Mine Design', icon: Pickaxe },
  { id: 'schedule', label: '4. Schedule', icon: CalendarClock },
  { id: 'plant', label: '5. Plant & Blend', icon: Factory },
  { id: 'budget', label: '6. Budget', icon: DollarSign },
  { id: 'ops', label: '7. Ops & Reports', icon: FileSpreadsheet },
];

export default function WorkspaceRibbon({ onResetLayout }) {
  const { user, logout } = useAuth();
  const { sites, currentSiteId, selectSite } = useSite();
  const { showToast } = useToast();

  const workflowStage = useWorkspaceStore((s) => s.workflowStage);
  const setWorkflowStage = useWorkspaceStore((s) => s.setWorkflowStage);
  const openPanelSubTab = useWorkspaceStore((s) => s.openPanelSubTab);
  const layoutPreset = useWorkspaceStore((s) => s.layoutPreset);
  const setLayoutPreset = useWorkspaceStore((s) => s.setLayoutPreset);
  const verticalExaggeration = useWorkspaceStore((s) => s.verticalExaggeration);
  const setVerticalExaggeration = useWorkspaceStore((s) => s.setVerticalExaggeration);
  const cadTool = useWorkspaceStore((s) => s.cadTool);
  const setCadTool = useWorkspaceStore((s) => s.setCadTool);
  const displayMode = useWorkspaceStore((s) => s.displayMode);
  const setDisplayMode = useWorkspaceStore((s) => s.setDisplayMode);
  const snapMode = useWorkspaceStore((s) => s.snapMode);
  const setSnapMode = useWorkspaceStore((s) => s.setSnapMode);
  const colorBy = useWorkspaceStore((s) => s.colorBy);
  const setColorBy = useWorkspaceStore((s) => s.setColorBy);
  const setCameraPreset = useWorkspaceStore((s) => s.setCameraPreset);
  const toggleCoordinateGrid = useWorkspaceStore((s) => s.toggleCoordinateGrid);
  const toggleBoreholeLabels = useWorkspaceStore((s) => s.toggleBoreholeLabels);
  const toggleContours = useWorkspaceStore((s) => s.toggleContours);
  const clippingBox = useWorkspaceStore((s) => s.clippingBox);
  const setClippingBox = useWorkspaceStore((s) => s.setClippingBox);
  const theme = useWorkspaceStore((s) => s.theme);
  const toggleTheme = useWorkspaceStore((s) => s.toggleTheme);
  const workflowGuideOpen = useWorkspaceStore((s) => s.workflowGuideOpen);
  const toggleWorkflowGuide = useWorkspaceStore((s) => s.toggleWorkflowGuide);
  const setWorkflowGuideOpen = useWorkspaceStore((s) => s.setWorkflowGuideOpen);
  const setCommandPaletteOpen = useWorkspaceStore((s) => s.setCommandPaletteOpen);

  const [setupOpen, setSetupOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [openMenu, setOpenMenu] = useState(null);
  const menuBarRef = useRef(null);

  useEffect(() => {
    const onDocClick = (e) => {
      if (menuBarRef.current && !menuBarRef.current.contains(e.target)) {
        setOpenMenu(null);
      }
    };
    const onKey = (e) => {
      if (e.key === 'Escape') setOpenMenu(null);
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKey);
    };
  }, []);

  function toolBtnClass(active) {
    return `flex h-6 items-center gap-1 rounded px-2 text-[11px] font-medium transition-colors whitespace-nowrap ${
      active
        ? 'bg-[var(--accent-primary)]/15 text-[var(--accent-primary)] border border-[var(--accent-primary)]/35'
        : 'text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]'
    }`;
  }

  const stageContextualTools = () => {
    switch (workflowStage) {
      case 'data':
        return (
          <>
            <button type="button" onClick={() => setImportOpen(true)} className={toolBtnClass(false)}>
              <Upload className="h-3.5 w-3.5 text-[var(--accent-primary)]" /> Import Data
            </button>
            <button
              type="button"
              onClick={() => {
                setCadTool('draw-string');
                openPanelSubTab('cad', 'strings');
              }}
              className={toolBtnClass(cadTool === 'draw-string')}
            >
              <Pencil className="h-3.5 w-3.5" /> Draw String
            </button>
            <button type="button" onClick={() => openPanelSubTab('cad', 'strings')} className={toolBtnClass(false)}>
              <SlidersHorizontal className="h-3.5 w-3.5" /> CAD Geometry
            </button>
            <button type="button" onClick={() => openPanelSubTab('geology', 'boreholes')} className={toolBtnClass(false)}>
              <Compass className="h-3.5 w-3.5" /> Boreholes
            </button>
            <button type="button" onClick={() => setCadTool('measure')} className={toolBtnClass(cadTool === 'measure')}>
              <Ruler className="h-3.5 w-3.5" /> Measure
            </button>
          </>
        );
      case 'geomodel':
        return (
          <>
            <button type="button" onClick={() => openPanelSubTab('geology', 'seams')} className={toolBtnClass(false)}>
              <Layers className="h-3.5 w-3.5 text-[var(--accent-primary)]" /> Stratigraphy
            </button>
            <button type="button" onClick={() => openPanelSubTab('geology', 'grid-math')} className={toolBtnClass(false)}>
              <Grid className="h-3.5 w-3.5 text-emerald-400" /> Grid Math
            </button>
            <button type="button" onClick={() => openPanelSubTab('geology', 'correlation')} className={toolBtnClass(false)}>
              <ListChecks className="h-3.5 w-3.5" /> Seam Matrix
            </button>
            <button type="button" onClick={() => openPanelSubTab('geology', 'fence')} className={toolBtnClass(false)}>
              <BarChart3 className="h-3.5 w-3.5" /> Fence Section
            </button>
            <button type="button" onClick={() => openPanelSubTab('geology', 'modeling')} className={toolBtnClass(false)}>
              <Box className="h-3.5 w-3.5" /> Block Kriging
            </button>
          </>
        );
      case 'design':
        return (
          <>
            <button type="button" onClick={() => openPanelSubTab('design', 'pit-opt')} className={toolBtnClass(false)}>
              <Mountain className="h-3.5 w-3.5 text-emerald-400" /> Pit Optimizer
            </button>
            <button type="button" onClick={() => openPanelSubTab('design', 'pit')} className={toolBtnClass(false)}>
              <Pickaxe className="h-3.5 w-3.5 text-[var(--accent-primary)]" /> Pit &amp; Slopes
            </button>
            <button type="button" onClick={() => openPanelSubTab('design', 'pushbacks')} className={toolBtnClass(false)}>
              <Layers className="h-3.5 w-3.5 text-sky-400" /> Pushbacks
            </button>
            <button type="button" onClick={() => openPanelSubTab('design', 'blast')} className={toolBtnClass(false)}>
              <Calculator className="h-3.5 w-3.5 text-amber-400" /> Drill &amp; Blast
            </button>
            <button type="button" onClick={() => setCadTool('section')} className={toolBtnClass(cadTool === 'section')}>
              <SlidersHorizontal className="h-3.5 w-3.5" /> Section Cut
            </button>
          </>
        );
      case 'schedule':
        return (
          <>
            <button type="button" onClick={() => openPanelSubTab('schedule', 'gantt')} className={toolBtnClass(false)}>
              <CalendarClock className="h-3.5 w-3.5 text-[var(--accent-primary)]" /> Production Gantt
            </button>
            <button type="button" onClick={() => openPanelSubTab('haulage', 'cycle')} className={toolBtnClass(false)}>
              <Truck className="h-3.5 w-3.5 text-amber-400" /> 3D Haulage &amp; Fleet
            </button>
            <button type="button" onClick={() => openPanelSubTab('diagnostics', 'main')} className={toolBtnClass(false)}>
              <Activity className="h-3.5 w-3.5 text-emerald-400" /> Diagnostics
            </button>
          </>
        );
      case 'plant':
        return (
          <>
            <button type="button" onClick={() => openPanelSubTab('flow', 'canvas')} className={toolBtnClass(false)}>
              <GitBranch className="h-3.5 w-3.5 text-[var(--accent-primary)]" /> Flow Network
            </button>
            <button type="button" onClick={() => openPanelSubTab('flow', 'washplant')} className={toolBtnClass(false)}>
              <Factory className="h-3.5 w-3.5 text-sky-400" /> Wash Plant &amp; RD
            </button>
            <button type="button" onClick={() => openPanelSubTab('flow', 'stockpiles')} className={toolBtnClass(false)}>
              <Layers className="h-3.5 w-3.5 text-amber-400" /> Stockpiles &amp; Blend
            </button>
          </>
        );
      case 'budget':
        return (
          <>
            <button type="button" onClick={() => openPanelSubTab('budget', 'cashflow')} className={toolBtnClass(false)}>
              <DollarSign className="h-3.5 w-3.5 text-emerald-400" /> Cashflow &amp; NPV
            </button>
            <button type="button" onClick={() => openPanelSubTab('budget', 'assumptions')} className={toolBtnClass(false)}>
              <Calculator className="h-3.5 w-3.5 text-sky-400" /> Cost &amp; Price Deck
            </button>
            <button type="button" onClick={() => openPanelSubTab('budget', 'sensitivity')} className={toolBtnClass(false)}>
              <BarChart3 className="h-3.5 w-3.5 text-amber-400" /> Sensitivity
            </button>
            <button type="button" onClick={() => openPanelSubTab('budget', 'variance')} className={toolBtnClass(false)}>
              <CheckCircle2 className="h-3.5 w-3.5" /> Budget vs Actual
            </button>
          </>
        );
      case 'ops':
      default:
        return (
          <>
            <button type="button" onClick={() => openPanelSubTab('reconciliation', 'kpis')} className={toolBtnClass(false)}>
              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" /> F1/F2/F3 Recon
            </button>
            <button type="button" onClick={() => openPanelSubTab('shifts', 'roster')} className={toolBtnClass(false)}>
              <CalendarClock className="h-3.5 w-3.5 text-sky-400" /> Shift Roster
            </button>
            <button type="button" onClick={() => openPanelSubTab('admin', 'compliance')} className={toolBtnClass(false)}>
              <FileSpreadsheet className="h-3.5 w-3.5 text-amber-400" /> SAMREC / JORC
            </button>
          </>
        );
    }
  };

  return (
    <header className="relative z-30 flex flex-col border-b border-[var(--border-hairline)] bg-[var(--surface-1)] select-none">
      {/* Row 1: Brand + Site + Clean Desktop Menus + Guided Pipeline + Global View */}
      <div className="flex h-9 items-center justify-between gap-2 px-3">
        <div ref={menuBarRef} className="flex items-center gap-2 min-w-0">
          <div className="flex items-center gap-2 shrink-0 text-[var(--text-primary)]">
            <BrandMark size={22} />
            <span className="sr-only">MineOpt Pro</span>
            <span className="text-[11px] font-extrabold uppercase tracking-[0.14em] whitespace-nowrap" aria-hidden="true">
              MINEOPT
            </span>
            <span
              aria-hidden="true"
              className="rounded-[3px] bg-amber-500 px-1 py-[1.5px] text-[8.5px] font-extrabold uppercase tracking-[0.14em] text-slate-950"
            >
              PRO
            </span>
          </div>

          <select
            aria-label="Active mine site"
            value={currentSiteId || ''}
            onChange={(e) => selectSite(e.target.value)}
            className="h-6 max-w-[175px] rounded border border-[var(--border-strong)] bg-[var(--surface-0)] px-1.5 text-[11px] text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none truncate"
          >
            {sites.length === 0 ? (
              <option value="">No mine sites</option>
            ) : (
              sites.map((s) => (
                <option key={s.site_id} value={s.site_id}>
                  {s.name}
                </option>
              ))
            )}
          </select>

          <div className="h-4 w-px bg-[var(--border-hairline)] shrink-0" />

          {/* Clean Desktop Application Menus */}
          <nav aria-label="Application menu bar" className="hidden md:flex items-center gap-0.5 text-[11px]">
            {[
              {
                id: 'file',
                label: 'File',
                items: [
                  { label: 'New Mine Project Setup…', icon: FolderPlus, onClick: () => setSetupOpen(true) },
                  { label: 'Import Boreholes / DXF / DTM / Ortho…', icon: Upload, onClick: () => setImportOpen(true) },
                  {
                    label: 'Export CAD Strings (.DXF)',
                    icon: Download,
                    onClick: async () => {
                      if (!currentSiteId) return;
                      try {
                        await cadStringAPI.downloadSiteExport(currentSiteId, 'dxf');
                        showToast('Exported CAD Strings (.DXF)', 'success');
                      } catch (err) {
                        showToast(
                          err?.response?.data?.detail || err?.message || 'Failed to export CAD strings (.DXF)',
                          'error'
                        );
                      }
                    },
                  },
                  { label: 'Open SAMREC / JORC Compliance Report', icon: FileSpreadsheet, onClick: () => openPanelSubTab('admin', 'compliance') },
                  { label: 'Open LOM Budgeting & NPV Studio', icon: DollarSign, onClick: () => openPanelSubTab('budget', 'cashflow') },
                ],
              },
              {
                id: 'edit',
                label: 'Edit',
                items: [
                  { label: 'Draw New 3D CAD String', icon: Pencil, onClick: () => setCadTool('draw-string') },
                  { label: 'Open CAD String Geometry Manager', icon: SlidersHorizontal, onClick: () => openPanelSubTab('cad', 'strings') },
                  { label: 'Measure 3D Distance & Slope', icon: Ruler, onClick: () => setCadTool('measure') },
                  { label: 'Cut 2D Cross-Section', icon: Scissors, onClick: () => setCadTool('section') },
                ],
              },
              {
                id: 'view',
                label: 'View',
                items: [
                  { label: 'Camera: Isometric (3D)', icon: Orbit, onClick: () => setCameraPreset('iso') },
                  { label: 'Camera: Plan (Top-Down)', icon: Compass, onClick: () => setCameraPreset('plan') },
                  { label: 'Toggle 3D Coordinate Cage', icon: Grid, onClick: () => toggleCoordinateGrid() },
                  { label: 'Toggle Borehole Labels', icon: Layers, onClick: () => toggleBoreholeLabels() },
                  { label: 'Toggle Elevation / Quality Contours', icon: Activity, onClick: () => toggleContours() },
                  {
                    label: clippingBox.enabled ? 'Disable 3D Section Clip Box' : 'Enable 3D Section Clip Box',
                    icon: Scissors,
                    onClick: () => setClippingBox({ enabled: !clippingBox.enabled }),
                  },
                  ...(onResetLayout ? [{ label: 'Reset Workspace Dock Layout', icon: RotateCcw, onClick: onResetLayout }] : []),
                ],
              },
              {
                id: 'workflow',
                label: 'Workflow',
                items: [
                  { label: 'Open Guided 7-Stage Pipeline Checklist', icon: ListChecks, onClick: () => toggleWorkflowGuide() },
                  ...WORKFLOW_STAGES.map((st) => ({
                    label: st.label,
                    icon: st.icon,
                    onClick: () => setWorkflowStage(st.id),
                  })),
                ],
              },
            ].map((menu) => (
              <div key={menu.id} className="relative">
                <button
                  type="button"
                  onClick={() => setOpenMenu(openMenu === menu.id ? null : menu.id)}
                  className={`flex h-6 items-center gap-0.5 rounded px-2 font-medium transition-colors ${
                    openMenu === menu.id
                      ? 'bg-[var(--surface-2)] text-[var(--text-primary)]'
                      : 'text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  {menu.label}
                  <ChevronDown className="h-2.5 w-2.5 opacity-70" />
                </button>
                {openMenu === menu.id && (
                  <div className="absolute left-0 top-7 z-50 w-64 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-1)] p-1 shadow-2xl">
                    {menu.items.map((it, idx) => {
                      const MIcon = it.icon;
                      return (
                        <button
                          key={idx}
                          type="button"
                          onClick={() => {
                            it.onClick();
                            setOpenMenu(null);
                          }}
                          className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-[11px] text-[var(--text-primary)] hover:bg-[var(--accent-primary)]/15 hover:text-[var(--accent-primary)]"
                        >
                          <MIcon className="h-3.5 w-3.5 shrink-0 opacity-80" />
                          <span>{it.label}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            ))}
          </nav>

          <button
            type="button"
            onClick={toggleWorkflowGuide}
            className={`inline-flex h-6 items-center gap-1 rounded-full border px-2.5 text-[11px] font-medium transition-colors ${
              workflowGuideOpen
                ? 'border-[var(--accent-primary)] bg-[var(--accent-primary)] text-white'
                : 'border-[var(--border-hairline)] bg-[var(--surface-0)] text-[var(--accent-primary)] hover:border-[var(--accent-primary)]/60'
            }`}
          >
            <ListChecks className="h-3 w-3" />
            <span>Pipeline Guide</span>
          </button>

          <button
            type="button"
            onClick={() => setCommandPaletteOpen(true)}
            title="Search all engineering tools (Ctrl+K)"
            className="hidden sm:inline-flex h-6 items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-0)] px-2 text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent-primary)]/50 hover:text-[var(--text-primary)]"
          >
            <Search className="h-3 w-3" />
            <span>Tools</span>
            <kbd className="rounded bg-[var(--surface-2)] px-1 text-[9px] font-mono">⌘K</kbd>
          </button>
        </div>

        {/* Right Controls */}
        <div className="flex items-center gap-1.5 shrink-0">
          <div className="hidden sm:flex items-center rounded border border-[var(--border-hairline)] bg-[var(--surface-0)] p-0.5 text-[10px]">
            {[
              { id: 'split', label: 'Split' },
              { id: 'split-section', label: '3D + Sec' },
              { id: 'cad-focus', label: '3D Max' },
              { id: 'workbench-focus', label: 'Studio' },
            ].map((lp) => (
              <button
                key={lp.id}
                type="button"
                onClick={() => setLayoutPreset(lp.id)}
                className={`rounded px-1.5 py-0.5 font-medium ${
                  layoutPreset === lp.id
                    ? 'bg-[var(--accent-primary)] text-white'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                {lp.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setImportOpen(true)}
            title="Import boreholes, DXF/STR strings, DTMs & aerial orthophotos"
            className="flex h-6 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-[11px] text-[var(--text-primary)] hover:bg-[var(--surface-3)]"
          >
            <Upload className="h-3 w-3 text-[var(--accent-primary)]" />
            <span className="hidden xl:inline">Import</span>
          </button>

          <button
            type="button"
            onClick={toggleTheme}
            title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
            aria-label="Toggle color theme"
            className="flex h-6 w-6 items-center justify-center rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          >
            {theme === 'dark' ? <Sun className="h-3 w-3" /> : <Moon className="h-3 w-3" />}
          </button>

          <span className="hidden md:inline text-[11px] text-[var(--text-secondary)] px-1">
            {user?.username || 'Engineer'}
          </span>

          <button
            type="button"
            onClick={logout}
            title="Sign out"
            aria-label="Sign out"
            className="flex h-6 w-6 items-center justify-center rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] text-[var(--text-secondary)] hover:text-[var(--status-err)]"
          >
            <LogOut className="h-3 w-3" />
          </button>
        </div>
      </div>

      {/* Row 2: Clean 7-Stage Pipeline Ribbon + Contextual Active-Stage Tools */}
      <div className="flex h-9 items-center justify-between gap-2 border-t border-[var(--border-hairline)] bg-[var(--surface-0)]/75 px-3 overflow-hidden">
        <div className="flex items-center gap-2 min-w-0 flex-1 overflow-hidden">
          <nav aria-label="Planning disciplines" className="flex items-center gap-0.5 rounded-md bg-[var(--surface-1)] p-0.5 border border-[var(--border-hairline)] shrink-0">
            {WORKFLOW_STAGES.map((m) => {
              const Icon = m.icon;
              const active = workflowStage === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setWorkflowStage(m.id)}
                  className={`flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors whitespace-nowrap ${
                    active
                      ? 'bg-[var(--accent-primary)] text-white shadow-sm'
                      : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  <Icon className="h-3 w-3" />
                  <span>{m.label}</span>
                </button>
              );
            })}
          </nav>

          <div className="h-4 w-px bg-[var(--border-hairline)] shrink-0" />

          {/* Active Stage Contextual Strip */}
          <div className="flex items-center gap-1 min-w-0 flex-1 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            {stageContextualTools()}
          </div>
        </div>

        {/* Compact Global 3D Helpers */}
        <div className="hidden lg:flex items-center gap-1.5 shrink-0 text-[11px]">
          <button type="button" onClick={() => setCadTool('orbit')} title="Orbit 3D" className={toolBtnClass(cadTool === 'orbit')}>
            <Orbit className="h-3 w-3" /> Orbit
          </button>
          <button type="button" onClick={() => setCadTool('select')} title="Select Entity" className={toolBtnClass(cadTool === 'select')}>
            <MousePointer className="h-3 w-3" /> Select
          </button>

          <label className="flex items-center gap-1 text-[var(--text-secondary)]">
            <span>Z</span>
            <select
              aria-label="Vertical exaggeration"
              value={verticalExaggeration}
              onChange={(e) => setVerticalExaggeration(Number(e.target.value))}
              className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1 text-[11px] text-[var(--text-primary)]"
            >
              {[1, 2, 3, 5, 8, 10].map((v) => (
                <option key={v} value={v}>
                  {v}×
                </option>
              ))}
            </select>
          </label>

          <label className="flex items-center gap-1 text-[var(--text-secondary)]">
            <Magnet className="h-3 w-3" />
            <select
              aria-label="CAD snap mode"
              value={snapMode}
              onChange={(e) => setSnapMode(e.target.value)}
              className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1 text-[11px] text-[var(--text-primary)]"
            >
              <option value="vertex">Vertex</option>
              <option value="edge">Edge</option>
              <option value="grid">Grid</option>
              <option value="off">Off</option>
            </select>
          </label>

          <select
            aria-label="Viewport shading mode"
            value={displayMode}
            onChange={(e) => setDisplayMode(e.target.value)}
            className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1 text-[11px] text-[var(--text-primary)]"
          >
            <option value="solid">Solid</option>
            <option value="shaded-edges">Shaded+Edges</option>
            <option value="wireframe">Wireframe</option>
          </select>

          <select
            aria-label="3D attribute color ramp"
            value={colorBy}
            onChange={(e) => setColorBy(e.target.value)}
            className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1 text-[11px] text-[var(--text-primary)]"
          >
            <option value="material">Material / Seam</option>
            <option value="period">Period</option>
            <option value="ash">Ash %</option>
            <option value="cv">CV MJ/kg</option>
          </select>
        </div>
      </div>

      <WorkflowGuideDrawer
        isOpen={workflowGuideOpen}
        onClose={() => setWorkflowGuideOpen(false)}
        onOpenImport={() => setImportOpen(true)}
      />
      <CommandPaletteModal
        onOpenImport={() => setImportOpen(true)}
        onOpenSetup={() => setSetupOpen(true)}
        onResetLayout={onResetLayout}
      />
      <ProjectSetupModal isOpen={setupOpen} onClose={() => setSetupOpen(false)} />
      <ImportExportModal isOpen={importOpen} onClose={() => setImportOpen(false)} />
    </header>
  );
}
