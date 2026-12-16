import React from 'react';

/**
 * Pure 2D flat geometric MineOpt Pro Brandmark ("Terraced M").
 * Constructed on a 64x64 integer Swiss grid: zero gradients, zero shadows, zero 3D.
 */
export function BrandMark({ size = 24, variant = 'color', className = '' }) {
  const coreFill = variant === 'mono' ? 'currentColor' : '#F59E0B';

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={`shrink-0 ${className}`.trim()}
      aria-hidden="true"
    >
      <polygon
        points="8,8 18,8 18,15 25,15 25,21 32,28 39,21 39,15 46,15 46,8 56,8 56,56 46,56 46,29 32,43 18,29 18,56 8,56"
        fill="currentColor"
      />
      <polygon points="24,56 32,48 40,56" fill={coreFill} />
    </svg>
  );
}

export default function BrandLogo({ size = 'sm', showSubtitle = false, variant = 'color', className = '' }) {
  const isLg = size === 'lg';
  const markSize = isLg ? 40 : 22;

  return (
    <div className={`flex items-center ${isLg ? 'gap-3.5' : 'gap-2'} text-[var(--text-primary)] ${className}`.trim()}>
      <BrandMark size={markSize} variant={variant} />
      <div className="leading-none">
        <div className="flex items-center gap-1.5">
          <span
            className={`${
              isLg ? 'text-base tracking-[0.12em]' : 'text-[11px] tracking-[0.14em]'
            } font-extrabold uppercase whitespace-nowrap`}
          >
            MINEOPT
          </span>
          <span
            className={`rounded-[3px] bg-amber-500 font-extrabold uppercase tracking-[0.14em] text-slate-950 ${
              isLg ? 'px-1.5 py-0.5 text-[10px]' : 'px-1 py-[1.5px] text-[8.5px]'
            }`}
          >
            PRO
          </span>
        </div>
        {showSubtitle && (
          <p className="mt-1.5 text-[11px] font-medium tracking-wide text-[var(--text-secondary)]">
            Open-Cast Mine Planning &amp; Optimization
          </p>
        )}
      </div>
    </div>
  );
}
