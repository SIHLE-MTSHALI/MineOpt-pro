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
  Pickaxe,
  RotateCcw,
  Ruler,
  Scissors,
  SlidersHorizontal,
  Sun,
  Upload,
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { useSite } from '../../context/SiteContext';
import { useWorkspaceStore } from '../../store/workspaceStore';
import ProjectSetupModal from './modals/ProjectSetupModal';
import ImportExportModal from './modals/ImportExportModal';

const WORKFLOW_STAGES = [
  { id: 'data', label: '1. Boreholes', icon: Compass },
  { id: 'geomodel', label: '2. Geo-Model', icon: Layers },
  { id: 'design', label: '3. Mine Design', icon: Pickaxe },
  { id: 'schedule', label: '4. Schedule', icon: CalendarClock },
  { id: 'ops', label: '5. Plant & Ops', icon: GitBranch },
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

  const workflowStage = useWorkspaceStore((s) => s.workflowStage);
  const setWorkflowStage = useWorkspaceStore((s) => s.setWorkflowStage);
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
  const theme = useWorkspaceStore((s) => s.theme);
  const toggleTheme = useWorkspaceStore((s) => s.toggleTheme);

  const [setupOpen, setSetupOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);

  return (
    <header className="flex flex-col border-b border-[var(--border-hairline)] bg-[var(--surface-1)] select-none">
      {/* Primary Top Bar */}
      <div className="flex h-11 items-center justify-between gap-2 px-3 overflow-hidden">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--surface-2)] border border-[var(--border-hairline)]">
              <Layers className="h-4 w-4 text-[var(--accent-primary)]" />
            </div>
            <span className="text-xs font-semibold tracking-tight whitespace-nowrap">MineOpt Pro</span>
          </div>

          <div className="h-4 w-px bg-[var(--border-hairline)] shrink-0" />

          {/* Active Mine Site Selector */}
          <select
            aria-label="Active mine site"
            value={currentSiteId || ''}
            onChange={(e) => selectSite(e.target.value)}
            className="h-7 max-w-[185px] rounded-md border border-[var(--border-strong)] bg-[var(--surface-0)] px-2 text-xs text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none truncate"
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

          <div className="h-4 w-px bg-[var(--border-hairline)] hidden md:block shrink-0" />

          {/* 5-Stage Engineering Workflow Pipeline */}
          <nav aria-label="Planning disciplines" className="hidden md:flex items-center gap-0.5 rounded-lg bg-[var(--surface-0)] p-0.5 border border-[var(--border-hairline)] shrink-0">
            {WORKFLOW_STAGES.map((m) => {
              const Icon = m.icon;
              const active = workflowStage === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setWorkflowStage(m.id)}
                  className={`flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors whitespace-nowrap ${
                    active
                      ? 'bg-[var(--accent-primary)] text-white shadow-sm'
                      : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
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
          {/* Layout Focus Switcher */}
          <div className="hidden sm:flex items-center rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] p-0.5 text-[10px]">
            {[
              { id: 'split', label: 'Split' },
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

          <label className="flex items-center gap-1 text-[var(--text-secondary)]">
            <span>Z</span>
            <select
              aria-label="Vertical exaggeration"
              value={verticalExaggeration}
              onChange={(e) => setVerticalExaggeration(Number(e.target.value))}
              className="h-6 rounded border border-[var(--border-hairline)] bg-[var(--surface-1)] px-1 text-xs text-[var(--text-primary)]"
            >
              {[1, 2, 3, 5, 8, 10].map((v) => (
                <option key={v} value={v}>
                  {v}×
                </option>
              ))}
            </select>
          </label>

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
