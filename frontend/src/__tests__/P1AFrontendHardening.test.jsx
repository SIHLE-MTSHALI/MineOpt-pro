import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { useWorkspaceStore } from '../store/workspaceStore';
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

  test('workspaceStore.resetSiteScopedState clears stale cross-site IDs', () => {
    useWorkspaceStore.setState({
      activeScheduleVersionId: 'ver-site-a',
      selectedStringId: 'str-site-a',
      activePeriodIndex: 5,
      isPlaying: true,
    });
    useWorkspaceStore.getState().resetSiteScopedState();
    const st = useWorkspaceStore.getState();
    expect(st.activeScheduleVersionId).toBeNull();
    expect(st.selectedStringId).toBeNull();
    expect(st.activePeriodIndex).toBe(0);
    expect(st.isPlaying).toBe(false);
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
