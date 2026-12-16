<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../docs/brand/mineopt-logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="../docs/brand/mineopt-logo-light.svg" />
    <img alt="MineOpt Pro" src="../docs/brand/mineopt-logo-dark.svg" width="360" />
  </picture>
</p>

# MineOpt Pro — Frontend Workspace (React 19 + Vite + Three.js + Dockview)

CAD-first web client for **MineOpt Pro**, organized around a 7-stage engineering pipeline ribbon, keyboard-driven `Ctrl+K` / `⌘K` Command Palette, Three.js / R3F `3D Model Space`, synchronized `3D + Sec` split cross-section view, and 15 dockable planning studios.

## Key Modules

- **Brand & Print System**: `src/components/common/BrandLogo.jsx` (`BrandMark`, `BrandLogo`, `renderBrandedPrintDocument`) + flat vector favicons/icons in `public/` (`favicon.svg`, `logo-mark.svg`, `favicon.ico`, `icon-192.png`, `icon-512.png`, `apple-touch-icon.png`, `site.webmanifest`).
- **Workspace Shell**: `src/components/workspace/WorkspaceRibbon.jsx`, `WorkspaceDock.jsx`, `CommandPaletteModal.jsx`, `WorkflowGuideDrawer.jsx`, `CadStatusBar.jsx`.
- **State & Precision**: `src/store/workspaceStore.js` (Zustand) and `src/utils/floatingOrigin.js` + `src/utils/snapEngine.js` (Float64 UTM coordinate stability).
- **Engineering Panels (`src/components/workspace/panels/`)**:
  `Viewport3DPanel`, `SectionViewerPanel`, `LayerTreePanel`, `PropertiesInspectorPanel`, `GeologyToolsPanel`, `CadDraftingPanel`, `MineDesignPanel`, `ScheduleGanttPanel`, `MaterialFlowPanel`, `HaulagePanel`, `BudgetingPanel`, `ShiftRosterPanel`, `ReconciliationPanel`, `DiagnosticsPanel`, `AdminPanel`.

## Scripts

```bash
npm run dev                  # Start Vite dev server (default :5173, proxies /api -> :8000)
npm run lint                 # Run ESLint across src/
npm test -- --watchAll=false # Run Jest + React Testing Library suite
npm run build                # Build production bundle to dist/
```
