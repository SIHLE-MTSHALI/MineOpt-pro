import React, { useCallback, useEffect, useRef } from 'react';
import { DockviewReact } from 'dockview';
import ErrorBoundary from '../ui/ErrorBoundary';
import LayerTreePanel from './panels/LayerTreePanel';
import PropertiesInspectorPanel from './panels/PropertiesInspectorPanel';
import Viewport3DPanel from './panels/Viewport3DPanel';
import ScheduleGanttPanel from './panels/ScheduleGanttPanel';
import MaterialFlowPanel from './panels/MaterialFlowPanel';
import ShiftRosterPanel from './panels/ShiftRosterPanel';
import DiagnosticsPanel from './panels/DiagnosticsPanel';
import GeologyToolsPanel from './panels/GeologyToolsPanel';
import SectionViewerPanel from './panels/SectionViewerPanel';
import HaulagePanel from './panels/HaulagePanel';
import ReconciliationPanel from './panels/ReconciliationPanel';
import AdminPanel from './panels/AdminPanel';
import { useWorkspaceStore } from '../../store/workspaceStore';

const PANEL_COMPONENTS = {
  viewport3d: () => (
    <ErrorBoundary fallbackTitle="3D CAD Viewport Error">
      <Viewport3DPanel />
    </ErrorBoundary>
  ),
  layerTree: () => (
    <ErrorBoundary fallbackTitle="Layer Tree Error">
      <LayerTreePanel />
    </ErrorBoundary>
  ),
  properties: () => (
    <ErrorBoundary fallbackTitle="Properties Inspector Error">
      <PropertiesInspectorPanel />
    </ErrorBoundary>
  ),
  geology: () => (
    <ErrorBoundary fallbackTitle="Geology Tools Error">
      <GeologyToolsPanel />
    </ErrorBoundary>
  ),
  gantt: () => (
    <ErrorBoundary fallbackTitle="Schedule Gantt Error">
      <ScheduleGanttPanel />
    </ErrorBoundary>
  ),
  flow: () => (
    <ErrorBoundary fallbackTitle="Material Flow Error">
      <MaterialFlowPanel />
    </ErrorBoundary>
  ),
  roster: () => (
    <ErrorBoundary fallbackTitle="Shift Roster Error">
      <ShiftRosterPanel />
    </ErrorBoundary>
  ),
  diagnostics: () => (
    <ErrorBoundary fallbackTitle="Diagnostics Error">
      <DiagnosticsPanel />
    </ErrorBoundary>
  ),
  sectionViewer: () => (
    <ErrorBoundary fallbackTitle="2D Section Viewer Error">
      <SectionViewerPanel />
    </ErrorBoundary>
  ),
  haulage: () => (
    <ErrorBoundary fallbackTitle="3D Haulage & Fleet Error">
      <HaulagePanel />
    </ErrorBoundary>
  ),
  reconciliation: () => (
    <ErrorBoundary fallbackTitle="Reconciliation Error">
      <ReconciliationPanel />
    </ErrorBoundary>
  ),
  admin: () => (
    <ErrorBoundary fallbackTitle="Admin & Governance Error">
      <AdminPanel />
    </ErrorBoundary>
  ),
};

const MODE_TO_PANEL = {
  geology: 'panel-geology',
  schedule: 'panel-gantt',
  haulage: 'panel-haulage',
  flow: 'panel-flow',
  shifts: 'panel-roster',
  reconciliation: 'panel-reconciliation',
  admin: 'panel-admin',
};

const PANEL_TO_MODE = {
  'panel-geology': 'geology',
  'panel-gantt': 'schedule',
  'panel-haulage': 'haulage',
  'panel-flow': 'flow',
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
    title: 'Geology & Block Model',
    position: { referencePanel: viewport, direction: 'below' },
    initialHeight: 300,
    minimumHeight: 160,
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
    title: 'Admin & Reports',
    position: { referencePanel: gantt, direction: 'within' },
  });

  viewport.api.setActive();
  gantt.api.setActive();
}

export default function WorkspaceDock({ resetSignal }) {
  const dockApiRef = useRef(null);
  const activeMode = useWorkspaceStore((s) => s.activeMode);
  const setActiveMode = useWorkspaceStore((s) => s.setActiveMode);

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
