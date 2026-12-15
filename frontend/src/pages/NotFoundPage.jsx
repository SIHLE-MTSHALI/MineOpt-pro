import React from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, Compass } from 'lucide-react';

export default function NotFoundPage() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-[var(--surface-0)] px-4 text-center text-[var(--text-primary)]">
      <Compass className="h-10 w-10 text-[var(--accent-primary)] mb-3" />
      <h1 className="text-lg font-semibold">Route Not Found</h1>
      <p className="mt-1 text-xs text-[var(--text-secondary)]">
        The requested workspace path does not exist in MineOpt Pro.
      </p>
      <Link
        to="/workspace"
        className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-primary)] px-3.5 py-2 text-xs font-medium text-white hover:bg-[var(--accent-hover)]"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Return to CAD Workspace
      </Link>
    </div>
  );
}
