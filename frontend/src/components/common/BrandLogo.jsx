import React, { useId } from 'react';

export function BrandMark({ size = 28, className = '' }) {
  const uid = useId().replace(/:/g, '');
  const bgId = `mo-bg-${uid}`;
  const rimId = `mo-rim-${uid}`;
  const cyId = `mo-cy-${uid}`;
  const amId = `mo-am-${uid}`;

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 128 128"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={`shrink-0 ${className}`.trim()}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={bgId} x1="16" y1="8" x2="112" y2="120" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#1b2942" />
          <stop offset="55%" stopColor="#111a2c" />
          <stop offset="100%" stopColor="#080d18" />
        </linearGradient>
        <linearGradient id={rimId} x1="64" y1="4" x2="64" y2="124" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#ffffff" stopOpacity="0.24" />
          <stop offset="100%" stopColor="#0ea5e9" stopOpacity="0.2" />
        </linearGradient>
        <linearGradient id={cyId} x1="20" y1="20" x2="108" y2="108" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#7dd3fc" />
          <stop offset="50%" stopColor="#0ea5e9" />
          <stop offset="100%" stopColor="#0369a1" />
        </linearGradient>
        <linearGradient id={amId} x1="46" y1="42" x2="82" y2="86" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#fde68a" />
          <stop offset="55%" stopColor="#f59e0b" />
          <stop offset="100%" stopColor="#b45309" />
        </linearGradient>
      </defs>

      <rect x="4" y="4" width="120" height="120" rx="28" fill={`url(#${bgId})`} stroke={`url(#${rimId})`} strokeWidth="2.5" />
      <polygon
        points="64,19 103,41.5 103,86.5 64,109 25,86.5 25,41.5"
        fill="#0b1322"
        stroke={`url(#${cyId})`}
        strokeWidth="3.5"
        strokeLinejoin="round"
      />
      <polyline
        points="35.5,48.5 64,32 92.5,48.5 92.5,79.5 64,96 35.5,79.5 35.5,56"
        fill="#0d1729"
        stroke="#38bdf8"
        strokeWidth="2.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <polyline
        points="46,53.6 64,43.2 82,53.6 82,74.4 64,84.8 46,74.4 46,60"
        fill="#09111f"
        stroke="#0ea5e9"
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
        strokeOpacity="0.88"
      />
      <polygon points="64,47.5 78.3,55.8 78.3,72.2 64,80.5 49.7,72.2 49.7,55.8" fill={`url(#${amId})`} />
      <polygon points="64,47.5 78.3,55.8 64,64 49.7,55.8" fill="#fef08a" fillOpacity="0.78" />
      <polygon points="64,64 78.3,55.8 78.3,72.2 64,80.5" fill="#92400e" fillOpacity="0.45" />
    </svg>
  );
}

export default function BrandLogo({ size = 'sm', showSubtitle = false, className = '' }) {
  const isLg = size === 'lg';
  const markSize = isLg ? 42 : 24;

  return (
    <div className={`flex items-center ${isLg ? 'gap-3' : 'gap-2'} ${className}`.trim()}>
      <BrandMark size={markSize} />
      <div className="leading-none">
        <div className="flex items-center gap-1.5">
          <span className={`${isLg ? 'text-base' : 'text-xs'} font-semibold tracking-tight whitespace-nowrap`}>
            MineOpt
          </span>
          <span
            className={`rounded border border-sky-400/40 bg-sky-500/15 font-bold uppercase tracking-wider text-sky-400 ${
              isLg ? 'px-1.5 py-0.5 text-[10px]' : 'px-1 py-[1px] text-[9px]'
            }`}
          >
            Pro
          </span>
        </div>
        {showSubtitle && (
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            Open-Cast Mine Planning &amp; Optimization
          </p>
        )}
      </div>
    </div>
  );
}
