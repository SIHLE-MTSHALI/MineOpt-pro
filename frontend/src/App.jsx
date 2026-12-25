import React, { Suspense, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import ErrorBoundary from './components/ui/ErrorBoundary';
import { AuthProvider, useAuth } from './context/AuthContext';
import { SiteProvider } from './context/SiteContext';
import { ToastProvider } from './context/ToastContext';
import { createReloadableLazy } from './utils/lazyWithRetry';

const LoginPage = createReloadableLazy(() => import('./pages/LoginPage'));
const WorkspacePage = createReloadableLazy(() => import('./pages/WorkspacePage'));
const NotFoundPage = createReloadableLazy(() => import('./pages/NotFoundPage'));

export function ProtectedRoute({ children }) {
  const { isAuthenticated, loading, authError, token, refreshUser, logout } = useAuth();
  if (loading) {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-[var(--surface-0)] text-xs text-[var(--text-secondary)]">
        Verifying session...
      </div>
    );
  }
  if (!isAuthenticated && authError && token) {
    return (
      <div
        role="alert"
        className="flex h-screen w-screen items-center justify-center bg-[var(--surface-0)] p-6 text-[var(--text-primary)]"
      >
        <div className="w-full max-w-md rounded-2xl border border-[var(--border-strong)] bg-[var(--surface-1)] p-6 shadow-xl text-xs space-y-3">
          <h1 className="text-sm font-semibold text-[var(--status-warn-text)]">
            Authentication Service Unavailable
          </h1>
          <p className="text-[var(--text-secondary)] leading-relaxed">{authError}</p>
          <p className="text-[11px] text-[var(--text-muted)]">
            Your session has been preserved while we reconnect. Retry once the server is reachable, or sign out to switch accounts.
          </p>
          <div className="flex items-center gap-2 pt-1">
            <button
              type="button"
              onClick={() => refreshUser()}
              className="rounded-lg bg-[var(--accent-primary)] px-3.5 py-1.5 font-medium text-white hover:bg-[var(--accent-hover)]"
            >
              Retry Connection
            </button>
            <button
              type="button"
              onClick={() => logout()}
              className="rounded-lg border border-[var(--border-strong)] px-3.5 py-1.5 font-medium hover:bg-[var(--surface-2)]"
            >
              Sign Out
            </button>
          </div>
        </div>
      </div>
    );
  }
  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }
  return children;
}

function AuthRoute({ children }) {
  const { isAuthenticated, loading } = useAuth();
  if (loading) {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-[var(--surface-0)] text-xs text-[var(--text-secondary)]">
        Loading...
      </div>
    );
  }
  if (isAuthenticated) {
    return <Navigate to="/workspace" replace />;
  }
  return children;
}

function RouteBoundary({ fallbackTitle, LazyComponent, componentProps }) {
  const [reloadNonce, setReloadNonce] = useState(0);
  const handleReset = () => {
    if (typeof LazyComponent.reset === 'function') {
      LazyComponent.reset();
    }
    setReloadNonce((n) => n + 1);
  };
  return (
    <ErrorBoundary fallbackTitle={fallbackTitle} onReset={handleReset}>
      <LazyComponent reloadNonce={reloadNonce} {...componentProps} />
    </ErrorBoundary>
  );
}

export default function App() {
  const [appNonce, setAppNonce] = useState(0);
  return (
    <ErrorBoundary
      fallbackTitle="Application Error"
      onReset={() => {
        LoginPage.reset?.();
        WorkspacePage.reset?.();
        NotFoundPage.reset?.();
        setAppNonce((n) => n + 1);
      }}
    >
      <BrowserRouter key={appNonce}>
        <AuthProvider>
          <SiteProvider>
            <ToastProvider>
              <Suspense
                fallback={
                  <div className="flex h-screen w-screen items-center justify-center bg-[var(--surface-0)] text-xs text-[var(--text-secondary)]">
                    Loading MineOpt Pro...
                  </div>
                }
              >
                <Routes>
                  <Route path="/" element={<Navigate to="/workspace" replace />} />
                  <Route
                    path="/login"
                    element={
                      <AuthRoute>
                        <RouteBoundary
                          fallbackTitle="Login View Error"
                          LazyComponent={LoginPage}
                          componentProps={{ defaultMode: 'login' }}
                        />
                      </AuthRoute>
                    }
                  />
                  <Route
                    path="/register"
                    element={
                      <AuthRoute>
                        <RouteBoundary
                          fallbackTitle="Registration View Error"
                          LazyComponent={LoginPage}
                          componentProps={{ defaultMode: 'register' }}
                        />
                      </AuthRoute>
                    }
                  />
                  <Route
                    path="/workspace"
                    element={
                      <ProtectedRoute>
                        <RouteBoundary
                          fallbackTitle="Workspace Error"
                          LazyComponent={WorkspacePage}
                          componentProps={{}}
                        />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="*"
                    element={
                      <RouteBoundary
                        fallbackTitle="Page Error"
                        LazyComponent={NotFoundPage}
                        componentProps={{}}
                      />
                    }
                  />
                </Routes>
              </Suspense>
            </ToastProvider>
          </SiteProvider>
        </AuthProvider>
      </BrowserRouter>
    </ErrorBoundary>
  );
}
