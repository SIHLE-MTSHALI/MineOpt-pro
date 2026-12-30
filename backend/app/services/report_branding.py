"""Shared Swiss flat-vector MineOpt Pro branding helpers for HTML and PDF reports."""

from __future__ import annotations

import html
from typing import Any, Iterable, Optional

TERRACED_M_SVG = (
    '<svg width="34" height="34" viewBox="0 0 64 64" fill="none" '
    'xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
    '<polygon points="8,8 18,8 18,15 25,15 25,21 32,28 39,21 39,15 46,15 46,8 56,8 '
    '56,56 46,56 46,29 32,43 18,29 18,56 8,56" fill="#0F172A"/>'
    '<polygon points="24,56 32,48 40,56" fill="#D97706"/>'
    '</svg>'
)

REPORT_BRAND_CSS = """
  * { box-sizing: border-box; }
  body {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif;
    color: #0F172A;
    background: #FFFFFF;
    margin: 0 auto;
    max-width: 1040px;
    padding: 26px 28px;
    line-height: 1.45;
    font-size: 11.5px;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  .mo-letterhead {
    display: flex;
    align-items: center;
    justify-content: space-between;
    border-bottom: 3px solid #0F172A;
    padding-bottom: 12px;
    margin-bottom: 14px;
    position: relative;
  }
  .mo-letterhead::after {
    content: "";
    position: absolute;
    left: 0;
    bottom: -6px;
    width: 112px;
    height: 3px;
    background: #F59E0B;
  }
  .mo-brand-lockup {
    display: flex;
    align-items: center;
    gap: 11px;
  }
  .mo-wordmark-row {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .mo-wordmark {
    font-size: 17px;
    font-weight: 800;
    letter-spacing: 0.14em;
    color: #0F172A;
  }
  .mo-pro-badge {
    display: inline-block;
    background: #0F172A;
    color: #F8FAFC;
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 0.15em;
    padding: 2px 6px;
    border-radius: 3px;
  }
  .mo-tagline {
    font-size: 8.5px;
    font-weight: 600;
    letter-spacing: 0.18em;
    color: #475569;
    text-transform: uppercase;
    margin-top: 2px;
  }
  .mo-doc-meta {
    text-align: right;
  }
  .mo-doc-cat {
    font-size: 9.5px;
    font-weight: 700;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: #D97706;
  }
  .mo-doc-ref {
    font-size: 9.5px;
    color: #475569;
    font-variant-numeric: tabular-nums;
    margin-top: 2px;
  }
  .mo-report-hero {
    background: #F8FAFC;
    border: 1px solid #CBD5E1;
    border-left: 5px solid #0F172A;
    padding: 12px 16px;
    border-radius: 4px;
    margin-bottom: 16px;
  }
  .mo-report-hero h1 {
    margin: 0 0 4px 0;
    font-size: 18px;
    font-weight: 800;
    letter-spacing: -0.01em;
    color: #0F172A;
  }
  .mo-report-sub {
    font-size: 11px;
    color: #475569;
  }
  h2 {
    font-size: 13.5px;
    font-weight: 700;
    color: #0F172A;
    border-bottom: 1.5px solid #CBD5E1;
    padding-bottom: 4px;
    margin: 18px 0 8px 0;
    page-break-after: avoid;
  }
  h3 {
    font-size: 12px;
    font-weight: 700;
    color: #1E293B;
    margin: 12px 0 5px 0;
    page-break-after: avoid;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    margin: 8px 0 14px 0;
    font-size: 10.5px;
  }
  th, td {
    border: 1px solid #CBD5E1;
    padding: 5px 7px;
    text-align: left;
    vertical-align: top;
  }
  th {
    background: #F1F5F9;
    color: #0F172A;
    font-weight: 700;
    font-size: 10px;
  }
  td.n, th.n, td.num, th.num {
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  tr.tot td {
    background: #FEF3C7;
    font-weight: 700;
    border-top: 1.5px solid #0F172A;
  }
  .mo-footer {
    margin-top: 24px;
    padding-top: 8px;
    border-top: 1px solid #CBD5E1;
    display: flex;
    justify-content: space-between;
    font-size: 9px;
    color: #64748B;
    letter-spacing: 0.04em;
  }
  @media print {
    body { padding: 0; }
    .page-break { page-break-before: always; }
  }
"""


def render_brand_header(
    title: str,
    category: str,
    meta_lines: Optional[Iterable[str]] = None,
    doc_ref: str = "",
    meta_pairs: Optional[Iterable[Iterable[tuple[str, Any]]]] = None,
) -> str:
    """Render the flat geometric MineOpt Pro horizontal Swiss report letterhead.

    - ``meta_lines`` are always HTML-escaped (plain text lines).
    - ``meta_pairs`` accepts rows of ``(label, value)`` tuples rendered as
      ``<strong>label:</strong> value`` separated by ``&middot;`` with every
      label and value HTML-escaped (no raw HTML injection, no double-escaping).
    """
    sub_divs = []
    for row in (meta_pairs or []):
        parts = [
            f"<strong>{html.escape(str(label))}:</strong> {html.escape(str(val))}"
            for label, val in row
        ]
        if parts:
            sub_divs.append(f'<div class="mo-report-sub">{" &middot; ".join(parts)}</div>')
    for line in (meta_lines or []):
        sub_divs.append(f'<div class="mo-report-sub">{html.escape(str(line))}</div>')
    meta_html = "".join(sub_divs)
    ref_html = f'<div class="mo-doc-ref">{html.escape(doc_ref)}</div>' if doc_ref else ""
    return (
        '<header class="mo-letterhead">'
        '<div class="mo-brand-lockup">'
        f"{TERRACED_M_SVG}"
        '<div>'
        '<div class="mo-wordmark-row">'
        '<span class="mo-wordmark">MINEOPT</span>'
        '<span class="mo-pro-badge">PRO</span>'
        '</div>'
        '<div class="mo-tagline">Open-Cast Mine Planning &amp; Optimization</div>'
        '</div>'
        '</div>'
        '<div class="mo-doc-meta">'
        f'<div class="mo-doc-cat">{html.escape(category)}</div>'
        f"{ref_html}"
        '</div>'
        '</header>'
        '<section class="mo-report-hero">'
        f'<h1>{html.escape(title)}</h1>'
        f'{meta_html}'
        '</section>'
    )


def render_brand_footer(extra_note: str = "") -> str:
    """Render a consistent MineOpt Pro report footer."""
    right = html.escape(extra_note) if extra_note else "Generated by MineOpt Pro Engineering Suite"
    return (
        '<footer class="mo-footer">'
        '<span>MINEOPT PRO &middot; CARBON / GEODETIC AMBER IDENTITY SYSTEM</span>'
        f'<span>{right}</span>'
        '</footer>'
    )
