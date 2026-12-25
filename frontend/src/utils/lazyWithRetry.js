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

  function getTarget(nonce) {
    if (!instances.has(nonce)) {
      instances.set(nonce, lazy(loader));
    }
    return instances.get(nonce);
  }

  function ReloadableLazy({ reloadNonce = 0, ...props }) {
    const Target = getTarget(reloadNonce || epoch);
    return React.createElement(Target, props);
  }

  ReloadableLazy.reset = () => {
    epoch += 1;
    instances.delete(epoch);
    return epoch;
  };

  ReloadableLazy.getEpoch = () => epoch;

  return ReloadableLazy;
}

export default createReloadableLazy;
