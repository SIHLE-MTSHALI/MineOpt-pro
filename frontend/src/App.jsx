import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import ErrorBoundary from './components/ui/ErrorBoundary';
import { AuthProvider, useAuth } from './context/AuthContext';
import { SiteProvider } from './context/SiteContext';
import { ToastProvider } from './context/ToastContext';

const LoginPage = lazy(() => import('./pages/LoginPage'));
const WorkspacePage = lazy(() => import('./pages/WorkspacePage'));
const NotFoundPage = lazy(() => import('./pages/NotFoundPage'));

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

export default function App() {
  return (
    <ErrorBoundary fallbackTitle="Application Error">
      <BrowserRouter>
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
                        <LoginPage defaultMode="login" />
                      </AuthRoute>
                    }
                  />
                  <Route
                    path="/register"
                    element={
                      <AuthRoute>
                        <LoginPage defaultMode="register" />
                      </AuthRoute>
                    }
                  />
                  <Route
                    path="/workspace"
                    element={
                      <ProtectedRoute>
                        <WorkspacePage />
                      </ProtectedRoute>
                    }
                  />
                  <Route path="*" element={<NotFoundPage />} />
                </Routes>
              </Suspense>
            </ToastProvider>
          </SiteProvider>
        </AuthProvider>
      </BrowserRouter>
    </ErrorBoundary>
  );
}
