import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { SITE_SCOPED_RESET_KEYS, createSiteScopedDefaults, useWorkspaceStore } from '../store/workspaceStore';
import CommandPaletteModal from '../components/workspace/CommandPaletteModal';
import { AuthProvider, useAuth } from '../context/AuthContext';
import { authAPI } from '../services/api';

jest.mock('../services/api', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn() },
  authAPI: {
    getCurrentUser: jest.fn(),
    login: jest.fn(),
    register: jest.fn(),
    logout: jest.fn(),
  },
  clearCache: jest.fn(),
  configAPI: { getSites: jest.fn(() => Promise.resolve([])) },
}));

function AuthProbe() {
  const { authError, isAuthenticated, token } = useAuth();
  return (
    <div>
      <span data-testid="auth-err">{authError || 'none'}</span>
      <span data-testid="auth-state">{isAuthenticated ? 'yes' : 'no'}</span>
      <span data-testid="auth-tok">{token || 'empty'}</span>
    </div>
  );
}

describe('P1A Frontend Hardening (v2.2.0)', () => {
  beforeEach(() => {
    localStorage.clear();
    jest.clearAllMocks();
  });

  test('workspaceStore.resetSiteScopedState clears every real site-scoped store key', () => {
    const defaults = createSiteScopedDefaults();
    useWorkspaceStore.setState({
      activeScheduleVersionId: 'ver-site-a',
      customHeatmapData: { grid: [1, 2, 3] },
      activeContours: { attribute: 'ash_pct', contours: [{}] },
      clippingBox: { enabled: true, mode: 'ns', positionPct: 80, thicknessM: 120 },
      inspectedBoreholeId: 'bh-site-a',
      cursorCoords: { x: 355000, y: 4989000, z: 1050 },
      sectionLine: { start: [0, 0], end: [100, 100], swathWidth: 50 },
      snapIndicator: { x: 1, y: 2, z: 3 },
      measurePoints: [[0, 0, 0]],
      activePeriodIndex: 5,
      isPlaying: true,
    });
    useWorkspaceStore.getState().resetSiteScopedState();
    const st = useWorkspaceStore.getState();
    for (const key of SITE_SCOPED_RESET_KEYS) {
      expect(st[key]).toEqual(defaults[key]);
    }
    expect(st).not.toHaveProperty('selectedStringId');
    expect(st).not.toHaveProperty('activeSceneData');
  });

  test('AuthContext preserves tokens on 503 outage and clears tokens on 401', async () => {
    localStorage.setItem('token', 'valid-jwt');
    localStorage.setItem('refresh_token', 'valid-refresh');
    authAPI.getCurrentUser.mockRejectedValueOnce({ response: { status: 503, data: { detail: 'Outage' } } });

    const { unmount } = render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );
    await waitFor(() => {
      expect(screen.getByTestId('auth-err').textContent).toBe('Outage');
    });
    expect(localStorage.getItem('token')).toBe('valid-jwt');
    expect(localStorage.getItem('refresh_token')).toBe('valid-refresh');
    unmount();

    authAPI.getCurrentUser.mockRejectedValueOnce({ response: { status: 401 } });
    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );
    await waitFor(() => {
      expect(localStorage.getItem('token')).toBeNull();
    });
    expect(localStorage.getItem('refresh_token')).toBeNull();
  });

  test('CommandPaletteModal exposes aria-modal, listbox/option roles, and closes on Escape', () => {
    useWorkspaceStore.setState({ commandPaletteOpen: true });
    render(<CommandPaletteModal />);
    const dlg = screen.getByRole('dialog');
    expect(dlg).toHaveAttribute('aria-modal', 'true');
    const combo = screen.getByRole('combobox');
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    expect(screen.getAllByRole('option').length).toBeGreaterThan(0);
    fireEvent.keyDown(combo, { key: 'Escape' });
    expect(useWorkspaceStore.getState().commandPaletteOpen).toBe(false);
  });
});
