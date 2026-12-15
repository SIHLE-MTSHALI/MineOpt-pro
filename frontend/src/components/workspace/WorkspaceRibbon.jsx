import React, { useState } from 'react';
import {
  Box,
  CalendarClock,
  Compass,
  FolderPlus,
  GitBranch,
  Layers,
  LogOut,
  Magnet,
  Moon,
  MousePointer,
  Orbit,
  Pencil,
  RotateCcw,
  Ruler,
  Scale,
  Scissors,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
  Truck,
  Upload,
  Users,
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { useSite } from '../../context/SiteContext';
import { useWorkspaceStore } from '../../store/workspaceStore';
import ProjectSetupModal from './modals/ProjectSetupModal';
import ImportExportModal from './modals/ImportExportModal';

const PILLAR_MODES = [
  { id: 'geology', label: 'Geology & CAD', icon: Compass },
  { id: 'schedule', label: 'Production Schedule', icon: CalendarClock },
  { id: 'haulage', label: 'Haulage & Fleet', icon: Truck },
  { id: 'flow', label: 'Flow & Wash Plant', icon: GitBranch },
  { id: 'shifts', label: 'Shift Roster', icon: Users },
  { id: 'reconciliation', label: 'Reconciliation', icon: Scale },
  { id: 'admin', label: 'Admin & Packs', icon: ShieldCheck },
];

const CAD_TOOLS = [
  { id: 'orbit', label: 'Orbit', icon: Orbit },
  { id: 'select', label: 'Select', icon: MousePointer },
  { id: 'draw-string', label: 'Draw String', icon: Pencil },
  { id: 'slice-bench', label: 'Slice Bench', icon: Scissors },
  { id: 'measure', label: 'Measure', icon: Ruler },
  { id: 'section', label: 'Section Cut', icon: SlidersHorizontal },
];

export default function WorkspaceRibbon({ onResetLayout }) {
  const { user, logout } = useAuth();
  const { sites, currentSiteId, selectSite } = useSite();

  const activeMode = useWorkspaceStore((s) => s.activeMode);
  const setActiveMode = useWorkspaceStore((s) => s.setActiveMode);
  const cadTool = useWorkspaceStore((s) => s.cadTool);
  const setCadTool = useWorkspaceStore((s) => s.setCadTool);
  const displayMode = useWorkspaceStore((s) => s.displayMode);
  const setDisplayMode = useWorkspaceStore((s) => s.setDisplayMode);
  const snapMode = useWorkspaceStore((s) => s.snapMode);
  const setSnapMode = useWorkspaceStore((s) => s.setSnapMode);
  const colorBy = useWorkspaceStore((s) => s.colorBy);
  const setColorBy = useWorkspaceStore((s) => s.setColorBy);
  const theme = useWorkspaceStore((s) => s.theme);
  const toggleTheme = useWorkspaceStore((s) => s.toggleTheme);

  const [setupOpen, setSetupOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);

  return (
    <header className="flex flex-col border-b border-[var(--border-hairline)] bg-[var(--surface-1)] select-none">
      {/* Primary Top Bar */}
      <div className="flex h-11 items-center justify-between gap-3 px-3">
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--surface-2)] border border-[var(--border-hairline)]">
              <Layers className="h-4 w-4 text-[var(--accent-primary)]" />
            </div>
            <span className="text-xs font-semibold tracking-tight">MineOpt Pro</span>
          </div>

          <div className="h-4 w-px bg-[var(--border-hairline)]" />

          {/* Active Mine Site Selector */}
          <select
            aria-label="Active mine site"
            value={currentSiteId || ''}
            onChange={(e) => selectSite(e.target.value)}
            className="h-7 max-w-[200px] rounded-md border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 text-xs text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none"
          >
            {sites.length === 0 ? (
              <option value="">No mine sites loaded</option>
            ) : (
              sites.map((s) => (
                <option key={s.site_id} value={s.site_id}>
                  {s.name}
                </option>
              ))
            )}
          </select>

          <div className="h-4 w-px bg-[var(--border-hairline)] hidden md:block" />

          {/* 4-Pillar Mode Switcher */}
          <nav aria-label="Planning disciplines" className="hidden md:flex items-center gap-1 rounded-lg bg-[var(--surface-0)] p-0.5 border border-[var(--border-hairline)]">
            {PILLAR_MODES.map((m) => {
              const Icon = m.icon;
              const active = activeMode === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setActiveMode(m.id)}
                  className={`flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                    active
                      ? 'bg-[var(--surface-3)] text-[var(--text-primary)] shadow-sm'
                      : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  <Icon className={`h-3.5 w-3.5 ${active ? 'text-[var(--accent-primary)]' : ''}`} />
                  <span>{m.label}</span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* Right Controls */}
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => setSetupOpen(true)}
            title="Create mine site, materials, qualities, calendars & fleets"
            className="flex h-7 items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-primary)] hover:bg-[var(--surface-3)] transition-colors"
          >
            <FolderPlus className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
            <span className="hidden xl:inline">Project Setup</span>
          </button>

          <button
            type="button"
            onClick={() => setImportOpen(true)}
            title="Import boreholes, DXF/STR strings, DTMs & aerial orthophotos"
            className="flex h-7 items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-primary)] hover:bg-[var(--surface-3)] transition-colors"
          >
            <Upload className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
            <span className="hidden xl:inline">Import / Export</span>
          </button>

          {onResetLayout && (
            <button
              type="button"
              onClick={onResetLayout}
              title="Reset dock layout"
              className="flex h-7 items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors"
            >
              <RotateCcw className="h-3 w-3" />
              <span className="hidden lg:inline">Reset Layout</span>
            </button>
          )}

          <button
            type="button"
            onClick={toggleTheme}
            title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
            aria-label="Toggle color theme"
            className="flex h-7 w-7 items-center justify-center rounded-md border border-[var(--border-hairline)] bg-[var(--surface-2)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors"
          >
            {theme === 'dark' ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          </button>

          <div className="h-4 w-px bg-[var(--border-hairline)]" />

          <span className="hidden sm:inline text-xs text-[var(--text-secondary)]">
            {user?.username || 'Engineer'}
          </span>

          <button
            type="button"
            onClick={logout}
            title="Sign out"
            aria-label="Sign out"
            className="flex h-7 items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-secondary)] hover:text-[var(--status-err)] transition-colors"
          >
            <LogOut className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* CAD Context Toolbar */}
      <div className="flex h-9 items-center justify-between gap-3 border-t border-[var(--border-hairline)] bg-[var(--surface-0)]/70 px-3 overflow-x-auto">
        <div className="flex items-center gap-1">
          {CAD_TOOLS.map((tool) => {
            const Icon = tool.icon;
            const active = cadTool === tool.id;
            return (
              <button
                key={tool.id}
                type="button"
                onClick={() => setCadTool(tool.id)}
                title={tool.label}
                className={`flex h-6.5 items-center gap-1.5 rounded-md px-2 text-xs transition-colors whitespace-nowrap ${
                  active
                    ? 'bg-[var(--accent-primary)]/15 text-[var(--accent-primary)] border border-[var(--accent-primary)]/30'
                    : 'text-[var(--text-secondary)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tool.label}</span>
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-2 shrink-0 text-xs">
          <label className="flex items-center gap-1.5 text-[var(--text-secondary)]">
            <Box className="h-3.5 w-3.5" />
            <span>Shading</span>
            <select
              aria-label="Viewport shading mode"
              value={displayMode}
              onChange={(e) => setDisplayMode(e.target.value)}
              className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-xs text-[var(--text-primary)]"
            >
              <option value="solid">Solid</option>
              <option value="shaded-edges">Shaded + Edges</option>
              <option value="wireframe">Wireframe</option>
            </select>
          </label>

          <label className="flex items-center gap-1.5 text-[var(--text-secondary)]">
            <Magnet className="h-3.5 w-3.5" />
            <span>Snap</span>
            <select
              aria-label="CAD snap mode"
              value={snapMode}
              onChange={(e) => setSnapMode(e.target.value)}
              className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-xs text-[var(--text-primary)]"
            >
              <option value="vertex">Vertex</option>
              <option value="edge">Edge</option>
              <option value="grid">Grid</option>
              <option value="off">Off</option>
            </select>
          </label>

          <label className="flex items-center gap-1.5 text-[var(--text-secondary)]">
            <span>Color By</span>
            <select
              aria-label="3D attribute color ramp"
              value={colorBy}
              onChange={(e) => setColorBy(e.target.value)}
              className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1.5 text-xs text-[var(--text-primary)]"
            >
              <option value="material">Material / Seam</option>
              <option value="period">Schedule Period</option>
              <option value="ash">Ash % (ADB)</option>
              <option value="cv">CV (MJ/kg)</option>
              <option value="resource">Assigned Resource</option>
            </select>
          </label>
        </div>
      </div>

      <ProjectSetupModal isOpen={setupOpen} onClose={() => setSetupOpen(false)} />
      <ImportExportModal isOpen={importOpen} onClose={() => setImportOpen(false)} />
    </header>
  );
}
