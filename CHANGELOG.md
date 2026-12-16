# Changelog

All notable releases of **MineOpt Pro** are documented here.

## [2.0.0] — Commercial Open-Cast Engineering Platform

### Added
- **Unified CAD-First Dockable Workspace**: 7-stage pipeline ribbon, `15` dockable React/Dockview panels, Three.js / R3F `3D Model Space` with Float64 floating-origin precision, synchronized `3D + Sec` split cross-section view (`E–W`, `N–S`, `NW–SE`), and `Ctrl+K` / `⌘K` Command Palette.
- **Geology & Spatial Modeling**: Multi-seam stratigraphic surface gridding, `PyKrige` 2D & 3D Ordinary Kriging, borehole fence correlation diagrams, Grid Math & strip-ratio cut-off corridors, variography, and Coal Quality Analytics (`Ash % vs CV MJ/kg` OLS regression & directional swaths).
- **Ultimate Pit Optimization & Blasting**: Exact 3D Max-Flow / Min-Cut nested Revenue Factor optimizer (`0.40`–`1.20`) with Best/Specified/Worst NPV curves and 3D pit projection, nested pushback phasing, CAD polygon Boolean operations (`Union`/`Intersect`/`Subtract`), and Cunningham Kuz-Ram fragmentation + detonation timing / USBM PPV vibration analysis.
- **Scheduling, CHPP Wash Plant & Haulage**: Google OR-Tools MILP production scheduling with slice mass conservation, quality blending compliance, multi-period ROM stockpile & Tromp-partition (`Ep`) wash plant optimization, and 3D rimpull truck fleet sizing.
- **Financial Risk, Workforce & Technical Reporting**: LOM cashflow & NPV studio (dual-axis cashflow chart, unit-cost margin waterfall, 1,000-trial Monte Carlo NPV simulation, tornado sensitivity, multi-scenario comparison), OR-Tools CP-SAT shift rostering, `F1`/`F2`/`F3` survey reconciliation, and print-ready SAMREC (2016) / SANS 10320 & JORC (2012) Table 1, Executive Pack, Budget, and Schedule reports.
- **Hardened Auth & Schema**: `bcrypt` + `PyJWT` authentication, database-backed session revocation, RBAC permissions, audit logs, and a unified `69`-table Alembic PostgreSQL/SQLite schema.
