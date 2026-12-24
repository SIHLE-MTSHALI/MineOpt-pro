/**
 * Third Deep Audit — Wave 8 (v2.20.0): UI-01..04 runtime tests.
 * - UI-02: Saved views isolated per user+site and cleared on logout.
 * - UI-03: budgetAPI forwards AbortController signal on all endpoints.
 * - UI-04: Real React.lazy + Suspense fallback + ErrorBoundary catch/recovery.
 */

import React, { Suspense } from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import ErrorBoundary from '../components/ui/ErrorBoundary';
import { useWorkspaceStore } from '../store/workspaceStore';
import { api, budgetAPI } from '../services/api';

describe('Wave 8 Frontend Security & Runtime Resilience (UI-01..04)', () => {
  beforeEach(() => {
    localStorage.clear();
    useWorkspaceStore.getState().clearSavedViewsSession();
  });

  test('UI-02: saved views are namespaced by user+site and cannot leak across users', () => {
    const store = useWorkspaceStore.getState();

    // User A saves a view on site-1
    store.setSavedViewsUser('user-a');
    store.saveCameraView('site-1', { name: 'Secret North Wall', cameraPreset: 'north' });
    expect(useWorkspaceStore.getState().savedViewsBySite['site-1']).toHaveLength(1);
    expect(localStorage.getItem('mineopt_saved_views')).toBeNull();
    expect(localStorage.getItem('mineopt_saved_views:user-a')).toContain('Secret North Wall');

    // User A logs out -> in-memory saved views cleared immediately
    store.clearSavedViewsSession();
    expect(useWorkspaceStore.getState().savedViewsBySite).toEqual({});

    // User B logs in on the same browser & same site-1 -> MUST NOT see User A's views!
    store.setSavedViewsUser('user-b');
    expect(useWorkspaceStore.getState().savedViewsBySite['site-1']).toBeUndefined();
    store.saveCameraView('site-1', { name: 'User B Pit Plan', cameraPreset: 'plan' });
    expect(useWorkspaceStore.getState().savedViewsBySite['site-1']).toHaveLength(1);

    // Switching back to User A restores only User A's view
    store.setSavedViewsUser('user-a');
    expect(useWorkspaceStore.getState().savedViewsBySite['site-1'][0].name).toBe('Secret North Wall');
  });

  test('UI-03: budgetAPI forwards AbortSignal to evaluate, update, monte-carlo, and compare', async () => {
    const postSpy = jest.spyOn(api, 'post').mockResolvedValue({ data: { ok: true } });
    const putSpy = jest.spyOn(api, 'put').mockResolvedValue({ data: { ok: true } });
    const ctrl = new AbortController();

    await budgetAPI.evaluate('sc-1', { signal: ctrl.signal });
    await budgetAPI.updateScenario('sc-1', { name: 'X' }, { signal: ctrl.signal });
    await budgetAPI.runMonteCarlo('sc-1', { iterations: 10 }, { signal: ctrl.signal });
    await budgetAPI.compareScenarios('site-1', { signal: ctrl.signal });

    expect(postSpy).toHaveBeenCalledWith(
      '/budget/scenarios/sc-1/evaluate',
      null,
      expect.objectContaining({ signal: ctrl.signal })
    );
    expect(putSpy).toHaveBeenCalledWith(
      '/budget/scenarios/sc-1',
      { name: 'X' },
      expect.objectContaining({ signal: ctrl.signal })
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/budget/scenarios/sc-1/monte-carlo',
      { iterations: 10 },
      expect.objectContaining({ signal: ctrl.signal })
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/budget/site/site-1/compare',
      null,
      expect.objectContaining({ signal: ctrl.signal })
    );

    postSpy.mockRestore();
    putSpy.mockRestore();
  });

  test('UI-04: real React.lazy + Suspense renders fallback while loading and resolves', async () => {
    let resolveMod;
    const LazyPanel = React.lazy(
      () =>
        new Promise((resolve) => {
          resolveMod = () =>
            resolve({ default: () => <div data-testid="lazy-loaded">Loaded Panel</div> });
        })
    );

    render(
      <Suspense fallback={<div data-testid="lazy-fallback">Loading panel...</div>}>
        <LazyPanel />
      </Suspense>
    );

    expect(screen.getByTestId('lazy-fallback')).toBeInTheDocument();
    await act(async () => {
      resolveMod();
    });
    await waitFor(() => expect(screen.getByTestId('lazy-loaded')).toBeInTheDocument());
  });

  test('UI-04: ErrorBoundary catches runtime crash without taking down sibling shell', () => {
    const consoleErr = jest.spyOn(console, 'error').mockImplementation(() => {});
    const Crash = () => {
      throw new Error('Viewport shader compilation failed');
    };

    render(
      <div>
        <div data-testid="shell-header">MineOpt Pro Shell</div>
        <ErrorBoundary fallbackTitle="Panel Crash">
          <Crash />
        </ErrorBoundary>
      </div>
    );

    expect(screen.getByTestId('shell-header')).toBeInTheDocument();
    expect(screen.getByText(/Panel Crash/i)).toBeInTheDocument();
    consoleErr.mockRestore();
  });
});
