import React, { useEffect, useState } from 'react';
import WorkspaceRibbon from '../components/workspace/WorkspaceRibbon';
import WorkspaceDock from '../components/workspace/WorkspaceDock';
import CadStatusBar from '../components/workspace/CadStatusBar';
import { useWorkspaceStore } from '../store/workspaceStore';

export default function WorkspacePage() {
  const theme = useWorkspaceStore((s) => s.theme);
  const [resetSignal, setResetSignal] = useState(0);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-[var(--surface-0)] text-[var(--text-primary)]">
      <WorkspaceRibbon onResetLayout={() => setResetSignal((n) => n + 1)} />
      <WorkspaceDock resetSignal={resetSignal} />
      <CadStatusBar />
    </div>
  );
}
