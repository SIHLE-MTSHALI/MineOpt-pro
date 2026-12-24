import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import {
  authAPI,
  clearAccessToken,
  clearCache,
  getAccessToken,
  setAccessToken,
} from '../services/api';
import { useWorkspaceStore } from '../store/workspaceStore';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [token, setToken] = useState(() => getAccessToken());
  const [loading, setLoading] = useState(true);
  const [authError, setAuthError] = useState(null);

  const clearSession = useCallback(() => {
    clearAccessToken();
    clearCache();
    useWorkspaceStore.getState().clearSavedViewsSession?.();
    setToken(null);
    setUser(null);
  }, []);

  const refreshUser = useCallback(async () => {
    setLoading(true);
    let activeToken = getAccessToken();
    if (!activeToken) {
      // Attempt silent session restore using the httpOnly refresh cookie
      if (typeof authAPI.refresh !== 'function') {
        setUser(null);
        setToken(null);
        setAuthError(null);
        setLoading(false);
        return null;
      }
      try {
        const refreshed = await authAPI.refresh();
        if (refreshed?.access_token) {
          setAccessToken(refreshed.access_token);
          activeToken = refreshed.access_token;
        } else {
          setUser(null);
          setToken(null);
          setAuthError(null);
          setLoading(false);
          return null;
        }
      } catch (err) {
        const st = err?.response?.status;
        if (st === 401 || st === 403 || !st) {
          setUser(null);
          setToken(null);
          setAuthError(null);
        } else {
          setAuthError(
            err?.response?.data?.detail ||
              err?.message ||
              'Unable to reach authentication server. Please retry.'
          );
        }
        setLoading(false);
        return null;
      }
    }

    try {
      const me = await authAPI.getCurrentUser();
      useWorkspaceStore.getState().setSavedViewsUser?.(me?.user_id || me?.username || 'anon');
      setUser(me);
      setToken(activeToken);
      setAuthError(null);
      return me;
    } catch (err) {
      const status = err?.response?.status;
      if (status === 401 || status === 403) {
        setAuthError(null);
        clearSession();
      } else {
        // Preserve in-memory token during transient network or 5xx backend outages
        setToken(activeToken);
        setAuthError(
          err?.response?.data?.detail ||
            err?.message ||
            'Unable to reach authentication server. Please retry.'
        );
      }
      return null;
    } finally {
      setLoading(false);
    }
  }, [clearSession]);

  useEffect(() => {
    refreshUser();
  }, [refreshUser]);

  useEffect(() => {
    const onExpired = () => clearSession();
    window.addEventListener('auth:expired', onExpired);
    return () => window.removeEventListener('auth:expired', onExpired);
  }, [clearSession]);

  const login = useCallback(async (username, password) => {
    const data = await authAPI.login(username, password);
    setAccessToken(data.access_token);
    setToken(data.access_token);
    setAuthError(null);
    const me = await authAPI.getCurrentUser();
    useWorkspaceStore.getState().setSavedViewsUser?.(me?.user_id || me?.username || 'anon');
    setUser(me);
    return me;
  }, []);

  const register = useCallback(
    async (username, password, email = null) => {
      await authAPI.register(username, password, email);
      return login(username, password);
    },
    [login]
  );

  const logout = useCallback(async () => {
    try {
      await authAPI.logout();
    } catch {
      clearSession();
    } finally {
      clearAccessToken();
      useWorkspaceStore.getState().clearSavedViewsSession?.();
      setAuthError(null);
      setToken(null);
      setUser(null);
    }
  }, [clearSession]);

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        loading,
        authError,
        isAuthenticated: Boolean(user && token),
        login,
        register,
        logout,
        refreshUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside an AuthProvider');
  }
  return ctx;
}
