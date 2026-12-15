/**
 * Runtime environment bridge compatible with Vite browser builds and Jest.
 */

export function getApiBaseUrl() {
  if (typeof window !== 'undefined' && window.__MINEOPT_ENV__?.VITE_API_BASE_URL) {
    return window.__MINEOPT_ENV__.VITE_API_BASE_URL;
  }
  if (typeof globalThis !== 'undefined' && globalThis.process?.env?.VITE_API_BASE_URL) {
    return globalThis.process.env.VITE_API_BASE_URL;
  }
  return '/api';
}

export function isDevMode() {
  if (typeof window !== 'undefined' && typeof window.__MINEOPT_ENV__?.DEV === 'boolean') {
    return window.__MINEOPT_ENV__.DEV;
  }
  if (typeof globalThis !== 'undefined' && globalThis.process?.env?.NODE_ENV) {
    return globalThis.process.env.NODE_ENV !== 'production';
  }
  return false;
}
