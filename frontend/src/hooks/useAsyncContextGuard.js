import { useCallback, useEffect, useMemo, useRef } from 'react';

/**
 * Shared async context guard preventing stale cross-site / cross-version / cross-calendar
 * responses from mutating active UI state after a context switch or unmount (EXP-9-04).
 * Pure during render: abort/invalidation runs inside useEffect, and the returned API object
 * is memoized so it is safe to include in useCallback dependency arrays.
 */
export function useAsyncContextGuard(contextKey) {
  const mountedRef = useRef(true);
  const contextKeyRef = useRef(contextKey);
  const controllersRef = useRef(new Map());
  const seqRef = useRef(new Map());

  const bumpAndAbortAll = useCallback(() => {
    for (const ctrl of controllersRef.current.values()) {
      try {
        ctrl.abort();
      } catch {
        // Ignore already-aborted controllers
      }
    }
    controllersRef.current.clear();
    for (const [ch, seq] of seqRef.current.entries()) {
      seqRef.current.set(ch, seq + 1);
    }
  }, []);

  useEffect(() => {
    if (contextKeyRef.current !== contextKey) {
      contextKeyRef.current = contextKey;
      bumpAndAbortAll();
    }
  }, [contextKey, bumpAndAbortAll]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      bumpAndAbortAll();
    };
  }, [bumpAndAbortAll]);

  const begin = useCallback((channel = 'default') => {
    const prevCtrl = controllersRef.current.get(channel);
    if (prevCtrl) {
      try {
        prevCtrl.abort();
      } catch {
        // Ignore abort errors
      }
    }
    const ctrl = new AbortController();
    controllersRef.current.set(channel, ctrl);
    const nextSeq = (seqRef.current.get(channel) || 0) + 1;
    seqRef.current.set(channel, nextSeq);
    return {
      channel,
      seq: nextSeq,
      contextKey: contextKeyRef.current,
      signal: ctrl.signal,
    };
  }, []);

  const isCurrent = useCallback((token) => {
    if (!token || !mountedRef.current) return false;
    return (
      token.contextKey === contextKeyRef.current &&
      token.seq === (seqRef.current.get(token.channel) || 0)
    );
  }, []);

  const abort = useCallback((channel = 'default') => {
    const prevCtrl = controllersRef.current.get(channel);
    if (prevCtrl) {
      try {
        prevCtrl.abort();
      } catch {
        // Ignore abort errors
      }
      controllersRef.current.delete(channel);
    }
    seqRef.current.set(channel, (seqRef.current.get(channel) || 0) + 1);
  }, []);

  const getContextKey = useCallback(() => contextKeyRef.current, []);

  return useMemo(
    () => ({
      begin,
      isCurrent,
      abort,
      abortAll: bumpAndAbortAll,
      getContextKey,
    }),
    [begin, isCurrent, abort, bumpAndAbortAll, getContextKey]
  );
}

export function isAbortError(err) {
  return (
    err?.name === 'AbortError' ||
    err?.name === 'CanceledError' ||
    err?.code === 'ERR_CANCELED'
  );
}

export default useAsyncContextGuard;
