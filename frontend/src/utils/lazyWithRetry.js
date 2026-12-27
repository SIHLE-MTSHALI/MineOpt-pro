import React, { lazy } from 'react';

/**
 * Reloadable React.lazy wrapper (Fifth Deep Audit DEL-F05).
 *
 * Standard React.lazy caches a rejected dynamic import promise forever, so
 * clicking "Recover View" inside an ErrorBoundary immediately rethrows the
 * cached rejection. Each recovery nonce gets its own fresh React.lazy(loader)
 * entry stored in an external Map so React Compiler purity rules stay satisfied
 * and clicking "Recover View" genuinely re-attempts the dynamic import.
 */
export function createReloadableLazy(loader) {
  let epoch = 0;
  const instances = new Map();

  function getTarget(key) {
    if (!instances.has(key)) {
      instances.set(key, lazy(loader));
    }
    return instances.get(key);
  }

  function ReloadableLazy({ reloadNonce = 0, ...props }) {
    const Target = getTarget(`${epoch}:${reloadNonce}`);
    return React.createElement(Target, props);
  }

  ReloadableLazy.reset = () => {
    const prev = epoch;
    epoch += 1;
    for (const k of Array.from(instances.keys())) {
      if (k === prev || String(k).startsWith(`${prev}:`)) {
        instances.delete(k);
      }
    }
    return epoch;
  };

  ReloadableLazy.getEpoch = () => epoch;

  return ReloadableLazy;
}

export default createReloadableLazy;
