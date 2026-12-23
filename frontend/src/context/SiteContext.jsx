import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { configAPI } from '../services/api';
import { useAuth } from './AuthContext';
import { useWorkspaceStore } from '../store/workspaceStore';

const SiteContext = createContext(null);

function computeUserIdentityKey(isAuthenticated, user) {
  if (!isAuthenticated || !user) return null;
  const roles = Array.isArray(user.roles)
    ? [...user.roles].sort().join(',')
    : user.role || '';
  return `${user.user_id || user.username || 'user'}:${roles}`;
}

export function SiteProvider({ children }) {
  const { isAuthenticated, user } = useAuth();
  const userIdentityKey = computeUserIdentityKey(isAuthenticated, user);
  const prevIdentityRef = useRef(userIdentityKey);
  const [sites, setSites] = useState([]);
  const [currentSiteId, setCurrentSiteId] = useState(
    () => localStorage.getItem('mineopt_site_id') || null
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const loadSites = useCallback(async () => {
    if (!isAuthenticated) {
      setSites([]);
      setCurrentSiteId(null);
      setError(null);
      localStorage.removeItem('mineopt_site_id');
      useWorkspaceStore.getState().resetSiteScopedState?.();
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const list = await configAPI.getSites();
      const normalized = Array.isArray(list) ? list : [];
      setSites(normalized);
      if (normalized.length > 0) {
        const storedId = localStorage.getItem('mineopt_site_id');
        const exists = normalized.some((s) => s.site_id === storedId);
        const nextId = exists ? storedId : normalized[0].site_id;
        const prevId = localStorage.getItem('mineopt_site_id');
        setCurrentSiteId(nextId);
        localStorage.setItem('mineopt_site_id', nextId);
        if (prevId !== nextId) {
          useWorkspaceStore.getState().resetSiteScopedState?.();
        }
      } else {
        setCurrentSiteId(null);
        localStorage.removeItem('mineopt_site_id');
        useWorkspaceStore.getState().resetSiteScopedState?.();
      }
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || 'Failed to load mine sites');
      setSites([]);
    } finally {
      setLoading(false);
    }
  }, [isAuthenticated]);

  useEffect(() => {
    const identityChanged = prevIdentityRef.current !== userIdentityKey;
    if (identityChanged) {
      const hadPreviousUser = prevIdentityRef.current !== null;
      prevIdentityRef.current = userIdentityKey;
      useWorkspaceStore.getState().resetSiteScopedState?.();
      if (!isAuthenticated || hadPreviousUser) {
        localStorage.removeItem('mineopt_site_id');
        setCurrentSiteId(null);
      }
    }
    loadSites();
  }, [isAuthenticated, userIdentityKey, loadSites]);

  const selectSite = useCallback((siteId) => {
    setCurrentSiteId((prev) => {
      if (prev !== siteId) {
        useWorkspaceStore.getState().resetSiteScopedState?.();
      }
      return siteId;
    });
    if (siteId) {
      localStorage.setItem('mineopt_site_id', siteId);
    } else {
      localStorage.removeItem('mineopt_site_id');
    }
  }, []);

  const currentSite = sites.find((s) => s.site_id === currentSiteId) || null;

  return (
    <SiteContext.Provider
      value={{
        sites,
        currentSite,
        currentSiteId,
        loading,
        error,
        selectSite,
        reloadSites: loadSites,
      }}
    >
      {children}
    </SiteContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useSite() {
  const ctx = useContext(SiteContext);
  if (!ctx) {
    throw new Error('useSite must be used inside a SiteProvider');
  }
  return ctx;
}
