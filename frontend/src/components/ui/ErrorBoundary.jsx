import React from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';
import { isDevMode } from '../../services/env';

class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  handleReset = () => {
    this.setState({ hasError: false, error: null });
    if (typeof this.props.onReset === 'function') {
      this.props.onReset();
    }
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex h-full w-full items-center justify-center bg-[var(--surface-0)] p-6 text-[var(--text-primary)]">
          <div className="w-full max-w-md rounded-2xl border border-[var(--border-strong)] bg-[var(--surface-1)] p-6 shadow-xl">
            <div className="flex items-center gap-3 text-[var(--status-err)]">
              <AlertTriangle className="h-5 w-5 shrink-0" />
              <h2 className="text-sm font-semibold">
                {this.props.fallbackTitle || 'Workspace View Error'}
              </h2>
            </div>
            <p className="mt-2 text-xs text-[var(--text-secondary)] leading-relaxed">
              An unexpected rendering error occurred in this panel. Your saved backend plan data is unaffected.
            </p>
            {isDevMode() && this.state.error && (
              <pre className="mt-3 max-h-32 overflow-auto rounded-lg bg-[var(--surface-0)] p-2.5 text-[11px] text-[var(--text-secondary)] border border-[var(--border-hairline)]">
                {String(this.state.error?.message || this.state.error)}
              </pre>
            )}
            <button
              type="button"
              onClick={this.handleReset}
              className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent-primary)] px-3.5 py-1.5 text-xs font-medium text-white hover:bg-[var(--accent-hover)] transition-colors"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Recover View
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

export default ErrorBoundary;
