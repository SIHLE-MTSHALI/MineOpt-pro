const PRINT_TERRACED_M_SVG =
  '<svg width="32" height="32" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">' +
  '<polygon points="8,8 18,8 18,15 25,15 25,21 32,28 39,21 39,15 46,15 46,8 56,8 56,56 46,56 46,29 32,43 18,29 18,56 8,56" fill="#0F172A"/>' +
  '<polygon points="24,56 32,48 40,56" fill="#D97706"/>' +
  '</svg>';

function escapeHtml(val) {
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

export function renderBrandedPrintDocument({
  title,
  category = 'Operational Report',
  subtitle = '',
  bodyHtml = '',
  docRef = '',
}) {
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>MineOpt Pro — ${escapeHtml(title)}</title>
<style>
  @page { size: A4; margin: 14mm; }
  * { box-sizing: border-box; }
  body { font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif; color: #0F172A; margin: 0 auto; max-width: 1020px; padding: 24px; font-size: 11.5px; line-height: 1.45; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .mo-lh { display: flex; align-items: center; justify-content: space-between; border-bottom: 3px solid #0F172A; padding-bottom: 11px; margin-bottom: 14px; position: relative; }
  .mo-lh::after { content: ""; position: absolute; left: 0; bottom: -6px; width: 108px; height: 3px; background: #F59E0B; }
  .mo-brand { display: flex; align-items: center; gap: 10px; }
  .mo-wm { font-size: 16px; font-weight: 800; letter-spacing: 0.14em; color: #0F172A; }
  .mo-pro { display: inline-block; background: #0F172A; color: #F8FAFC; font-size: 9px; font-weight: 800; letter-spacing: 0.14em; padding: 2px 6px; border-radius: 3px; margin-left: 5px; }
  .mo-tag { font-size: 8.5px; font-weight: 600; letter-spacing: 0.16em; text-transform: uppercase; color: #475569; margin-top: 2px; }
  .mo-meta { text-align: right; }
  .mo-cat { font-size: 9.5px; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase; color: #D97706; }
  .mo-ref { font-size: 9.5px; color: #475569; margin-top: 2px; }
  .mo-hero { background: #F8FAFC; border: 1px solid #CBD5E1; border-left: 5px solid #0F172A; padding: 11px 15px; border-radius: 4px; margin-bottom: 14px; }
  .mo-hero h1 { margin: 0 0 3px 0; font-size: 17px; font-weight: 800; color: #0F172A; }
  .mo-hero p { margin: 0; font-size: 11px; color: #475569; }
  table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 11px; }
  th, td { border: 1px solid #CBD5E1; padding: 6px 8px; text-align: left; }
  th { background: #F1F5F9; font-weight: 700; color: #0F172A; }
  .mo-ft { margin-top: 22px; padding-top: 8px; border-top: 1px solid #CBD5E1; display: flex; justify-content: space-between; font-size: 9px; color: #64748B; }
</style>
</head>
<body>
  <header class="mo-lh">
    <div class="mo-brand">
      ${PRINT_TERRACED_M_SVG}
      <div>
        <div><span class="mo-wm">MINEOPT</span><span class="mo-pro">PRO</span></div>
        <div class="mo-tag">Open-Cast Mine Planning &amp; Optimization</div>
      </div>
    </div>
    <div class="mo-meta">
      <div class="mo-cat">${escapeHtml(category)}</div>
      ${docRef ? `<div class="mo-ref">${escapeHtml(docRef)}</div>` : ''}
    </div>
  </header>
  <section class="mo-hero">
    <h1>${escapeHtml(title)}</h1>
    ${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ''}
  </section>
  ${bodyHtml}
  <footer class="mo-ft">
    <span>MINEOPT PRO &middot; CARBON / GEODETIC AMBER IDENTITY SYSTEM</span>
    <span>${escapeHtml(new Date().toISOString().slice(0, 16).replace('T', ' '))} UTC</span>
  </footer>
</body>
</html>`;
}
