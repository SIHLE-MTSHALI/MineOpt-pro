# MineOpt Pro Brand Identity Guidelines

## 1. The Brandmark ("Terraced M")
Constructed on an integer **64×64 Swiss coordinate grid** (`8..56` working bounding box, `48×48` equal-width square silhouette):
- **Primary Monolith (`M`)**: Anchors the silhouette as an unmistakable architectural letterform for **MineOpt**.
- **Top Negative-Space Pit Profile**: Carves two symmetric open-cast mine benches (`7u` crest step, `7u` berm, `45°` batter slope to the pit floor), communicating earthworks geometry cleanly without literal clip-art.
- **Mineral Seam Datum Wedge**: A centered `45°` triangle beneath the `M` arch representing economic ore reserve extraction and survey precision, separated by a uniform `4.24u` diagonal negative-space channel.

Every positive bar (`10u`) and channel is sized to stay crisp from `16×16 px` browser favicons up to full signage.

---

## 2. Logo Variants
| Variant | Use Case | File |
| :--- | :--- | :--- |
| **1-Color Carbon Mono** | Stamped collateral, blueprints, single-ink print | `mineopt-mark-mono-dark.svg` |
| **1-Color Reversed White** | Dark photography, engineering overlays | `mineopt-mark-mono-light.svg` |
| **2-Color Signature (Light / Dark)** | Primary product UI, marketing headings | `mineopt-mark-color-light.svg` / `mineopt-mark-color-dark.svg` |
| **App Icon Tile** | OS dock, PWA launcher, browser favicon | `mineopt-app-icon.svg` / `favicon.svg` |
| **Horizontal & Stacked Lockups** | Documentation, reports, hero headers | `mineopt-logo-*.svg` |

---

## 3. Clear Space & Minimum Sizing
- **Clear Space**: Maintain an exclusion zone around all four edges of the brandmark equal to at least **`0.5 × H`** (where `H` is the mark height — `24u` on the `48u` mark).
- **Minimum Sizes**:
  - Standalone Brandmark: **`16×16 px`** digital (`favicon`) / `6 mm` print.
  - Horizontal Combination Lockup: **`120 px`** width minimum.

---

## 4. Color System (Flat Solids Only)
| Role | Token | Hex | Usage |
| :--- | :--- | :--- | :--- |
| **Carbon Ink** | `--brand-ink` | `#0F172A` | Light-mode monolith, dark tile background |
| **Blueprint White** | `--brand-white` | `#F8FAFC` | Dark-mode monolith, reversed type |
| **Geodetic Amber** | `--brand-amber` | `#F59E0B` | Mineral datum core & dark-mode badge accent |
| **Deep Ochre** | `--brand-amber-dark` | `#D97706` | High-contrast light-background amber core |
| **Survey Slate** | `--brand-slate` | `#475569` / `#94A3B8` | Supporting engineering taglines & grid rules |

---

## 5. Typography
- **Wordmark & UI Display**: `Inter`, `Helvetica Neue`, or system neo-grotesque sans (`800` weight, tracked `+2.2` uppercase for `MINEOPT PRO`).
- **Engineering Telemetry & Coordinates**: Tabular lining monospace (`JetBrains Mono`, `SFMono-Regular`).

---

## 6. Usage Rules (Do & Don't)
- **Do**: Keep vertices strictly sharp, flat 2D vector, and monochromatic when background contrast is complex.
- **Don't**: Never add 3D extrusions, gradients, bevels, glow effects, or drop shadows to the mark; never alter the `10u` bench step ratios or place unapproved colors inside the `45°` datum wedge.
