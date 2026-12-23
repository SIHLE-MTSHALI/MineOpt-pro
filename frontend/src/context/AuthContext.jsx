import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { authAPI, clearCache } from '../services/api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [token, setToken] = useState(() => localStorage.getItem('token'));
  const [loading, setLoading] = useState(() => Boolean(localStorage.getItem('token')));
  const [authError, setAuthError] = useState(null);

  const clearSession = useCallback(() => {
    localStorage.removeItem('token');
    localStorage.removeItem('refresh_token');
    clearCache();
    setToken(null);
    setUser(null);
  }, []);

  const refreshUser = useCallback(async () => {
    const stored = localStorage.getItem('token');
    if (!stored) {
      setUser(null);
      setAuthError(null);
      setLoading(false);
      return null;
    }
    setLoading(true);
    try {
      const me = await authAPI.getCurrentUser();
      setUser(me);
      setToken(stored);
      setAuthError(null);
      return me;
    } catch (err) {
      const status = err?.response?.status;
      if (status === 401 || status === 403) {
        setAuthError(null);
        clearSession();
      } else {
        // Preserve tokens during transient network or 5xx backend outages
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

  const login = useCallback(
    async (username, password) => {
      const data = await authAPI.login(username, password);
      localStorage.setItem('token', data.access_token);
      if (data.refresh_token) {
        localStorage.setItem('refresh_token', data.refresh_token);
      }
      setToken(data.access_token);
      setAuthError(null);
      const me = await authAPI.getCurrentUser();
      setUser(me);
      return me;
    },
    []
  );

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
