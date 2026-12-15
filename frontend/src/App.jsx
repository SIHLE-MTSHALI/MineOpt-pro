import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import ErrorBoundary from './components/ui/ErrorBoundary';
import { AuthProvider, useAuth } from './context/AuthContext';
import { SiteProvider } from './context/SiteContext';
import { ToastProvider } from './context/ToastContext';

const LoginPage = lazy(() => import('./pages/LoginPage'));
const WorkspacePage = lazy(() => import('./pages/WorkspacePage'));
const NotFoundPage = lazy(() => import('./pages/NotFoundPage'));

function ProtectedRoute({ children }) {
  const { isAuthenticated, loading } = useAuth();
  if (loading) {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-[var(--surface-0)] text-xs text-[var(--text-secondary)]">
        Verifying session...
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
