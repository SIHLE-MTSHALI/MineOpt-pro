import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, Info, X } from 'lucide-react';

const ToastContext = createContext(null);

const TONE_STYLES = {
  success: {
    icon: CheckCircle2,
    border: 'border-[var(--status-ok)]/40',
    accent: 'text-[var(--status-ok)]',
  },
  error: {
    icon: AlertCircle,
    border: 'border-[var(--status-err)]/40',
    accent: 'text-[var(--status-err)]',
  },
  warning: {
    icon: AlertCircle,
    border: 'border-[var(--status-warn)]/40',
    accent: 'text-[var(--status-warn)]',
  },
  info: {
    icon: Info,
    border: 'border-[var(--accent-primary)]/40',
    accent: 'text-[var(--accent-primary)]',
  },
};

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const timersRef = useRef(new Map());
  const idRef = useRef(0);

  const dismissToast = useCallback((id) => {
    const timer = timersRef.current.get(id);
    if (timer) {
      clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const showToast = useCallback(
    (arg1, arg2 = 'info', arg3 = 4500) => {
      let message = '';
      let type = arg2;
      let duration = arg3;

      if (arg1 && typeof arg1 === 'object' && !React.isValidElement(arg1)) {
        message = String(arg1.message ?? arg1.title ?? 'Notification');
        type = arg1.type || 'info';
        duration = typeof arg1.duration === 'number' ? arg1.duration : 4500;
      } else {
        message = String(arg1 ?? '');
      }

      const id = ++idRef.current;
      setToasts((prev) => [...prev.slice(-3), { id, message, type }]);

      if (duration > 0) {
        const timer = setTimeout(() => dismissToast(id), duration);
        timersRef.current.set(id, timer);
      }
      return id;
    },
    [dismissToast]
  );

  const showSuccess = useCallback(
    (msg, duration = 4500) => showToast(msg, 'success', duration),
    [showToast]
  );
  const showError = useCallback(
    (msg, duration = 4500) => showToast(msg, 'error', duration),
    [showToast]
  );
  const showWarning = useCallback(
    (msg, duration = 4500) => showToast(msg, 'warning', duration),
    [showToast]
  );
  const showInfo = useCallback(
    (msg, duration = 4500) => showToast(msg, 'info', duration),
    [showToast]
  );

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      for (const timer of timers.values()) {
        clearTimeout(timer);
      }
      timers.clear();
    };
  }, []);

  return (
    <ToastContext.Provider
      value={{
        showToast,
        dismissToast,
        showSuccess,
        showError,
        showWarning,
        showInfo,
      }}
    >
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed bottom-10 right-4 z-50 flex flex-col gap-2 max-w-sm"
      >
        {toasts.map((t) => {
          const style = TONE_STYLES[t.type] || TONE_STYLES.info;
          const Icon = style.icon;
          return (
            <div
              key={t.id}
              role="status"
              className={`pointer-events-auto flex items-center gap-2.5 rounded-xl border ${style.border} bg-[var(--surface-2)]/95 backdrop-blur-md px-3.5 py-2.5 text-xs text-[var(--text-primary)] shadow-lg`}
            >
              <Icon className={`h-4 w-4 shrink-0 ${style.accent}`} />
              <span className="flex-1 leading-snug">{t.message}</span>
              <button
                type="button"
                onClick={() => dismissToast(t.id)}
                className="text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors"
                aria-label="Dismiss notification"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error('useToast must be used inside a ToastProvider');
  }
  return ctx;
}
