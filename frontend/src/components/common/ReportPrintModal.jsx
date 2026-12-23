import React, { useRef } from 'react';
import { AlertTriangle, Download, Loader2, Printer, RotateCcw, X } from 'lucide-react';

export default function ReportPrintModal({
  open,
  title = 'Printable Report Preview',
  loading = false,
  error = null,
  htmlContent = '',
  onRetry,
  onDownloadHtml,
  onClose,
}) {
  const iframeRef = useRef(null);

  if (!open) return null;

  const handlePrint = () => {
    const win = iframeRef.current?.contentWindow;
    if (win && typeof win.print === 'function') {
      win.focus?.();
      win.print();
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div className="flex h-[88vh] w-full max-w-5xl flex-col overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--surface-1)] shadow-2xl text-[var(--text-primary)]">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-4 py-2.5 text-xs">
          <div className="flex items-center gap-2 font-semibold">
            <Printer className="h-4 w-4 text-[var(--accent-primary)]" />
            <span>{title}</span>
          </div>
          <div className="flex items-center gap-1.5">
            {onDownloadHtml && !loading && !error && htmlContent && (
              <button
                type="button"
                onClick={onDownloadHtml}
                className="inline-flex h-7 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--surface-2)] px-2.5 hover:bg-[var(--surface-3)]"
              >
                <Download className="h-3.5 w-3.5" /> Download HTML
              </button>
            )}
            <button
              type="button"
              disabled={loading || Boolean(error) || !htmlContent}
              onClick={handlePrint}
              className="inline-flex h-7 items-center gap-1 rounded bg-[var(--accent-primary)] px-3 font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-40"
            >
              <Printer className="h-3.5 w-3.5" /> Print / Save PDF
            </button>
            <button
              type="button"
              aria-label="Close print preview"
              onClick={onClose}
              className="inline-flex h-7 w-7 items-center justify-center rounded border border-[var(--border-hairline)] hover:bg-[var(--surface-2)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="relative flex-1 min-h-0 bg-[var(--surface-0)]">
          {loading && (
            <div className="flex h-full w-full flex-col items-center justify-center gap-2 text-xs text-[var(--text-secondary)]">
              <Loader2 className="h-5 w-5 animate-spin text-[var(--accent-primary)]" />
              <span>Compiling printable report...</span>
            </div>
          )}
          {!loading && error && (
            <div
              role="alert"
              className="flex h-full w-full flex-col items-center justify-center gap-3 p-6 text-center text-xs"
            >
              <AlertTriangle className="h-6 w-6 text-[var(--status-err)]" />
              <div className="font-medium text-[var(--status-err-text)]">{error}</div>
              {onRetry && (
                <button
                  type="button"
                  onClick={onRetry}
                  className="inline-flex h-7 items-center gap-1.5 rounded bg-[var(--accent-primary)] px-3 font-medium text-white hover:bg-[var(--accent-hover)]"
                >
                  <RotateCcw className="h-3.5 w-3.5" /> Retry
                </button>
              )}
            </div>
          )}
          {!loading && !error && htmlContent && (
            <iframe
              ref={iframeRef}
              title={title}
              srcDoc={htmlContent}
              sandbox="allow-same-origin allow-modals"
              className="h-full w-full border-0 bg-white"
            />
          )}
        </div>
      </div>
    </div>
  );
}
