import React, { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { DockviewReact } from 'dockview';
import ErrorBoundary from '../ui/ErrorBoundary';
import LayerTreePanel from './panels/LayerTreePanel';
import PropertiesInspectorPanel from './panels/PropertiesInspectorPanel';
import { useAuth } from '../../context/AuthContext';
import { useSite } from '../../context/SiteContext';
import { useWorkspaceStore } from '../../store/workspaceStore';
import { createReloadableLazy } from '../../utils/lazyWithRetry';

const Viewport3DPanel = createReloadableLazy(() => import('./panels/Viewport3DPanel'));
const CadDraftingPanel = createReloadableLazy(() => import('./panels/CadDraftingPanel'));
const ScheduleGanttPanel = createReloadableLazy(() => import('./panels/ScheduleGanttPanel'));
const MaterialFlowPanel = createReloadableLazy(() => import('./panels/MaterialFlowPanel'));
const ShiftRosterPanel = createReloadableLazy(() => import('./panels/ShiftRosterPanel'));
const DiagnosticsPanel = createReloadableLazy(() => import('./panels/DiagnosticsPanel'));
const GeologyToolsPanel = createReloadableLazy(() => import('./panels/GeologyToolsPanel'));
const MineDesignPanel = createReloadableLazy(() => import('./panels/MineDesignPanel'));
const SectionViewerPanel = createReloadableLazy(() => import('./panels/SectionViewerPanel'));
const HaulagePanel = createReloadableLazy(() => import('./panels/HaulagePanel'));
const BudgetingPanel = createReloadableLazy(() => import('./panels/BudgetingPanel'));
const ReconciliationPanel = createReloadableLazy(() => import('./panels/ReconciliationPanel'));
const AdminPanel = createReloadableLazy(() => import('./panels/AdminPanel'));

function PanelSlot({ fallbackTitle, resetKey, lazyComponent, children }) {
  const [reloadNonce, setReloadNonce] = useState(0);
  const handleReset = useCallback(() => {
    if (lazyComponent && typeof lazyComponent.reset === 'function') {
      lazyComponent.reset();
    }
    setReloadNonce((n) => n + 1);
  }, [lazyComponent]);
  const combinedKey = `${resetKey || 'static'}:${reloadNonce}`;
  return (
    <ErrorBoundary key={combinedKey} fallbackTitle={fallbackTitle} onReset={handleReset}>
      <Suspense
        fallback={
          <div className="flex h-full w-full items-center justify-center bg-[var(--surface-0)] text-xs text-[var(--text-secondary)]">
            Loading panel...
          </div>
        }
      >
        {React.isValidElement(children) && lazyComponent
          ? React.cloneElement(children, { reloadNonce })
          : children}
      </Suspense>
    </ErrorBoundary>
  );
}

function usePanelContextKey() {
  const { currentSiteId } = useSite();
  const { user } = useAuth();
  const roleKey = Array.isArray(user?.roles)
    ? [...user.roles].sort().join(',')
    : user?.role || '';
  return `${currentSiteId || 'none'}:${user?.user_id || user?.username || 'anon'}:${roleKey}`;
}

function Viewport3DSlot() {
  const contextKey = usePanelContextKey();
  return (
    <PanelSlot fallbackTitle="3D CAD Viewport Error" resetKey={contextKey} lazyComponent={Viewport3DPanel}>
      <Viewport3DPanel key={contextKey} />
    </PanelSlot>
  );
}

function makePanelComponent(fallbackTitle, Component, isLazy = true) {
  return function DockPanelEntry() {
    const contextKey = usePanelContextKey();
    return (
      <PanelSlot
        fallbackTitle={fallbackTitle}
        resetKey={contextKey}
        lazyComponent={isLazy ? Component : null}
      >
        <Component />
      </PanelSlot>
    );
  };
}

const PANEL_COMPONENTS = {
  viewport3d: Viewport3DSlot,
  layerTree: makePanelComponent('Layer Tree Error', LayerTreePanel, false),
  properties: makePanelComponent('Properties Inspector Error', PropertiesInspectorPanel, false),
  cadTools: makePanelComponent('CAD Drafting Studio Error', CadDraftingPanel),
  geology: makePanelComponent('Geology Tools Error', GeologyToolsPanel),
  mineDesign: makePanelComponent('Mine Design Studio Error', MineDesignPanel),
  gantt: makePanelComponent('Schedule Gantt Error', ScheduleGanttPanel),
  flow: makePanelComponent('Material Flow Error', MaterialFlowPanel),
  budget: makePanelComponent('Mine Budgeting & Cashflow Error', BudgetingPanel),
  roster: makePanelComponent('Shift Roster Error', ShiftRosterPanel),
  diagnostics: makePanelComponent('Diagnostics Error', DiagnosticsPanel),
  sectionViewer: makePanelComponent('2D Section Viewer Error', SectionViewerPanel),
  haulage: makePanelComponent('3D Haulage & Fleet Error', HaulagePanel),
  reconciliation: makePanelComponent('Reconciliation Error', ReconciliationPanel),
  admin: makePanelComponent('Admin & Governance Error', AdminPanel),
};

const MODE_TO_PANEL = {
  cad: 'panel-cad-tools',
  geology: 'panel-geology',
  design: 'panel-mine-design',
  schedule: 'panel-gantt',
  haulage: 'panel-haulage',
  flow: 'panel-flow',
  budget: 'panel-budget',
  shifts: 'panel-roster',
  reconciliation: 'panel-reconciliation',
  admin: 'panel-admin',
  diagnostics: 'panel-diagnostics',
};

const PANEL_TO_MODE = {
  'panel-cad-tools': 'cad',
  'panel-geology': 'geology',
  'panel-mine-design': 'design',
  'panel-gantt': 'schedule',
  'panel-haulage': 'haulage',
  'panel-flow': 'flow',
  'panel-budget': 'budget',
  'panel-roster': 'shifts',
  'panel-reconciliation': 'reconciliation',
  'panel-admin': 'admin',
  'panel-diagnostics': 'diagnostics',
};

function buildDefaultLayout(api) {
  api.clear();

  const viewport = api.addPanel({
    id: 'panel-viewport',
    component: 'viewport3d',
    title: '3D Model Space',
  });

  api.addPanel({
    id: 'panel-layers',
    component: 'layerTree',
    title: 'Layers',
    position: { referencePanel: viewport, direction: 'left' },
    initialWidth: 230,
    minimumWidth: 160,
    maximumWidth: 320,
  });

  api.addPanel({
    id: 'panel-properties',
    component: 'properties',
    title: 'Properties',
    position: { referencePanel: viewport, direction: 'right' },
    initialWidth: 260,
    minimumWidth: 180,
    maximumWidth: 340,
  });

  const geology = api.addPanel({
    id: 'panel-geology',
    component: 'geology',
    title: 'Geology & Stratigraphy Studio',
    position: { referencePanel: viewport, direction: 'below' },
    initialHeight: 330,
    minimumHeight: 160,
  });

  api.addPanel({
    id: 'panel-cad-tools',
    component: 'cadTools',
    title: 'CAD Strings & Drafting',
    position: { referencePanel: geology, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-mine-design',
    component: 'mineDesign',
    title: '3D Mine Design',
    position: { referencePanel: geology, direction: 'within' },
  });

  const gantt = api.addPanel({
    id: 'panel-gantt',
    component: 'gantt',
    title: 'Production Gantt',
    position: { referencePanel: geology, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-flow',
    component: 'flow',
    title: 'Material Flow & CHPP',
    position: { referencePanel: gantt, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-budget',
    component: 'budget',
    title: 'Mine Budget & NPV',
    position: { referencePanel: gantt, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-roster',
    component: 'roster',
    title: 'Shift & Crew Roster',
    position: { referencePanel: gantt, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-diagnostics',
    component: 'diagnostics',
    title: 'Diagnostics',
    position: { referencePanel: gantt, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-section',
    component: 'sectionViewer',
    title: '2D Cross-Section',
    position: { referencePanel: gantt, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-haulage',
    component: 'haulage',
    title: '3D Haulage & Fleet',
    position: { referencePanel: gantt, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-reconciliation',
    component: 'reconciliation',
    title: 'Reconciliation',
    position: { referencePanel: gantt, direction: 'within' },
  });

  api.addPanel({
    id: 'panel-admin',
    component: 'admin',
    title: 'Admin & Compliance',
    position: { referencePanel: gantt, direction: 'within' },
  });

  viewport.api.setActive();
  gantt.api.setActive();
}

export default function WorkspaceDock({ resetSignal }) {
  const dockApiRef = useRef(null);
  const activeMode = useWorkspaceStore((s) => s.activeMode);
  const setActiveMode = useWorkspaceStore((s) => s.setActiveMode);
  const workflowStage = useWorkspaceStore((s) => s.workflowStage);
  const layoutPreset = useWorkspaceStore((s) => s.layoutPreset);

  const onReady = useCallback(
    (event) => {
      dockApiRef.current = event.api;
      buildDefaultLayout(event.api);
      event.api.onDidActivePanelChange((panel) => {
        if (panel?.id && PANEL_TO_MODE[panel.id]) {
          setActiveMode(PANEL_TO_MODE[panel.id]);
        }
      });
    },
    [setActiveMode]
  );

  useEffect(() => {
    const api = dockApiRef.current;
    if (!api) return;
    const panelId = MODE_TO_PANEL[activeMode];
    if (panelId) {
      const panel = api.getPanel(panelId);
      panel?.api?.setActive();
    }
  }, [activeMode]);

  useEffect(() => {
    const api = dockApiRef.current;
    if (!api) return;
    const bottomGrp = api.getPanel('panel-geology')?.group;
    const vpPanel = api.getPanel('panel-viewport');
    const secPanel = api.getPanel('panel-section');
    const ganttPanel = api.getPanel('panel-gantt');
    const vpGrp = vpPanel?.group;

    // Dock or return 2D Cross-Section when toggling 3D + Sec split layout
    try {
      if (layoutPreset === 'split-section' && secPanel && vpPanel) {
        if (
          (secPanel.group?.id === ganttPanel?.group?.id || secPanel.group?.id === vpPanel.group?.id) &&
          typeof secPanel.api?.moveTo === 'function'
        ) {
          secPanel.api.moveTo({ group: vpPanel.group, position: 'right' });
        }
        secPanel.api?.setActive();
      } else if (layoutPreset !== 'split-section' && secPanel && ganttPanel) {
        if (secPanel.group?.id !== ganttPanel.group?.id && typeof secPanel.api?.moveTo === 'function') {
          secPanel.api.moveTo({ group: ganttPanel.group, position: 'center' });
        }
      }
    } catch {
      // ignore layout move race during teardown
    }

    if (layoutPreset === 'cad-focus' && bottomGrp?.api?.setSize) {
      bottomGrp.api.setSize({ height: 34 });
    } else if (layoutPreset === 'workbench-focus' && vpGrp?.api?.setSize) {
      vpGrp.api.setSize({ height: 150 });
    } else if (bottomGrp?.api?.setSize) {
      const tallStages = workflowStage === 'plant' || workflowStage === 'budget' || workflowStage === 'ops';
      bottomGrp.api.setSize({ height: tallStages ? 430 : 340 });
    }
  }, [layoutPreset, workflowStage]);

  useEffect(() => {
    if (resetSignal > 0) {
      useWorkspaceStore.getState().bumpSceneRevision();
    }
  }, [resetSignal]);

  return (
    <div className="flex-1 min-h-0 w-full mineopt-dockview">
      <DockviewReact
        key={resetSignal}
        className="h-full w-full"
        components={PANEL_COMPONENTS}
        onReady={onReady}
      />
    </div>
  );
}
