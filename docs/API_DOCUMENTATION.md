# MineOpt Pro — API Reference (Generated from OpenAPI)

> **Auto-generated from live FastAPI `app.openapi()` for version `2.062.000`.**
> Total mounted operations: **458** across **37** router tags.
> Regenerate with `python backend/scripts/generate_api_docs.py` (verified in CI with `--check`).

## Authentication

- Obtain tokens via `POST /auth/token` (OAuth2 password form) and pass `Authorization: Bearer <access_token>`.
- All domain routes require a valid JWT, active DB-backed session, and site-membership enforcement.
- All `/admin/*` routes additionally require the `admin` role.
- Public registration (`/auth/register`) is disabled by default when `ENVIRONMENT=production` (`ALLOW_PUBLIC_REGISTRATION=false`).

## Endpoint Summary by Tag

### Admin & Governance

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/admin/audit-logs` | JWT + Admin | Get Audit Logs |
| `GET` | `/admin/system-health` | JWT + Admin | Get System Health |
| `GET` | `/admin/users` | JWT + Admin | List Users |
| `POST` | `/admin/users` | JWT + Admin | Create Admin User |
| `PUT` | `/admin/users/{user_id}/role` | JWT + Admin | Update User Role |
| `POST` | `/admin/users/{user_id}/sites` | JWT + Admin | Grant User Site Access |

### Annotations

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/annotations/` | JWT + Site Scope | Create Annotation |
| `POST` | `/annotations/area` | JWT + Site Scope | Create Area Label |
| `POST` | `/annotations/batch/boreholes` | JWT + Site Scope | Create Borehole Labels |
| `POST` | `/annotations/batch/contours` | JWT + Site Scope | Create Contour Labels |
| `POST` | `/annotations/coordinate` | JWT + Site Scope | Create Coordinate Label |
| `POST` | `/annotations/distance` | JWT + Site Scope | Create Distance Label |
| `POST` | `/annotations/elevation` | JWT + Site Scope | Create Elevation Label |
| `GET` | `/annotations/entity/{entity_type}/{entity_id}` | JWT + Site Scope | Get Entity Annotations |
| `DELETE` | `/annotations/entity/{entity_type}/{entity_id}` | JWT + Site Scope | Delete Entity Annotations |
| `POST` | `/annotations/gradient` | JWT + Site Scope | Create Gradient Label |
| `GET` | `/annotations/site/{site_id}` | JWT + Site Scope | List Annotations |
| `GET` | `/annotations/style/{annotation_type}` | JWT + Site Scope | Get Default Style |
| `GET` | `/annotations/types` | JWT + Site Scope | Get Annotation Types |
| `POST` | `/annotations/volume` | JWT + Site Scope | Create Volume Label |
| `GET` | `/annotations/{annotation_id}` | JWT + Site Scope | Get Annotation |
| `PUT` | `/annotations/{annotation_id}` | JWT + Site Scope | Update Annotation |
| `DELETE` | `/annotations/{annotation_id}` | JWT + Site Scope | Delete Annotation |
| `POST` | `/annotations/{annotation_id}/link` | JWT + Site Scope | Link To Entity |
| `DELETE` | `/annotations/{annotation_id}/link` | JWT + Site Scope | Unlink From Entity |

### Authentication

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/auth/audit` | JWT + Admin | Get Audit Log |
| `POST` | `/auth/logout` | Public / Optional JWT | Logout |
| `POST` | `/auth/logout/all` | JWT (User Scope) | Logout All Sessions |
| `POST` | `/auth/register` | Public | Register User |
| `GET` | `/auth/sessions` | JWT (User Scope) | Get User Sessions |
| `DELETE` | `/auth/sessions/{session_id}` | JWT (User Scope) | Invalidate Session |
| `POST` | `/auth/token` | Public | Login For Access Token |
| `POST` | `/auth/token/refresh` | Public | Refresh Token |
| `GET` | `/auth/users/me` | JWT (User Scope) | Read Users Me |

### Block Models

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/blockmodels` | JWT + Site Scope | Create Block Model |
| `GET` | `/blockmodels/site/{site_id}` | JWT + Site Scope | List Block Models |
| `POST` | `/blockmodels/variogram` | JWT + Site Scope | Compute Variogram |
| `GET` | `/blockmodels/{model_id}` | JWT + Site Scope | Get Block Model |
| `DELETE` | `/blockmodels/{model_id}` | JWT + Site Scope | Delete Block Model |
| `POST` | `/blockmodels/{model_id}/activity-areas` | JWT + Site Scope | Create Activity Areas |
| `GET` | `/blockmodels/{model_id}/blocks` | JWT + Site Scope | Get Blocks For Visualization |
| `POST` | `/blockmodels/{model_id}/estimate` | JWT + Site Scope | Estimate Grades |
| `POST` | `/blockmodels/{model_id}/reserves` | JWT + Site Scope | Interrogate Reserves |
| `POST` | `/blockmodels/{model_id}/subblock-seams` | JWT + Site Scope | Subblock Model To Seams |
| `GET` | `/blockmodels/{model_id}/swath-validation` | JWT + Site Scope | Get Swath Validation |

### Boreholes

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/boreholes/fence-correlation` | JWT + Site Scope | Compute Fence Correlation |
| `POST` | `/boreholes/import` | JWT + Site Scope | Import Boreholes |
| `GET` | `/boreholes/site/{site_id}` | JWT + Site Scope | List Boreholes |
| `GET` | `/boreholes/site/{site_id}/quality-summary` | JWT + Site Scope | Get Quality Summary |
| `GET` | `/boreholes/{collar_id}` | JWT + Site Scope | Get Borehole Details |
| `DELETE` | `/boreholes/{collar_id}` | JWT + Site Scope | Delete Borehole |
| `GET` | `/boreholes/{collar_id}/assays/{quality_field}` | JWT + Site Scope | Get Borehole Assays |
| `GET` | `/boreholes/{collar_id}/trace` | JWT + Site Scope | Get Borehole Trace |
| `GET` | `/boreholes/{site_id}/pack-3d` | JWT + Site Scope | Get Borehole Scene Pack |
| `GET` | `/boreholes/{site_id}/paged` | JWT + Site Scope | List Boreholes Paged |
| `GET` | `/boreholes/{site_id}/qaqc` | JWT + Site Scope | Get Borehole Qaqc |
| `GET` | `/boreholes/{site_id}/scene-pack` | JWT + Site Scope | Get Borehole Scene Pack |

### CAD Strings

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/strings/` | JWT + Site Scope | Create String |
| `POST` | `/strings/boolean` | JWT + Site Scope | Boolean Strings |
| `POST` | `/strings/import/file` | JWT + Site Scope | Import Strings File |
| `GET` | `/strings/intersections` | JWT + Site Scope | Find Intersections |
| `POST` | `/strings/merge` | JWT + Site Scope | Merge Strings |
| `GET` | `/strings/site/{site_id}` | JWT + Site Scope | List Strings |
| `GET` | `/strings/site/{site_id}/export` | JWT + Site Scope | Export Site Strings |
| `GET` | `/strings/types` | JWT + Site Scope | Get String Types |
| `GET` | `/strings/{string_id}` | JWT + Site Scope | Get String |
| `PUT` | `/strings/{string_id}` | JWT + Site Scope | Update String |
| `DELETE` | `/strings/{string_id}` | JWT + Site Scope | Delete String |
| `GET` | `/strings/{string_id}/area` | JWT + Site Scope | Get String Area |
| `POST` | `/strings/{string_id}/buffer` | JWT + Site Scope | Buffer String |
| `POST` | `/strings/{string_id}/close` | JWT + Site Scope | Close String |
| `POST` | `/strings/{string_id}/densify` | JWT + Site Scope | Densify String |
| `POST` | `/strings/{string_id}/drape` | JWT + Site Scope | Drape String To Surface |
| `GET` | `/strings/{string_id}/export/dxf` | JWT + Site Scope | Export String Dxf |
| `POST` | `/strings/{string_id}/fillet` | JWT + Site Scope | Fillet String |
| `GET` | `/strings/{string_id}/gradient` | JWT + Site Scope | Get String Gradient |
| `GET` | `/strings/{string_id}/length` | JWT + Site Scope | Get String Length |
| `GET` | `/strings/{string_id}/metrics` | JWT + Site Scope | Get String Metrics |
| `POST` | `/strings/{string_id}/offset` | JWT + Site Scope | Offset String |
| `POST` | `/strings/{string_id}/open` | JWT + Site Scope | Open String |
| `POST` | `/strings/{string_id}/project-to-elevation` | JWT + Site Scope | Project To Elevation |
| `POST` | `/strings/{string_id}/reverse` | JWT + Site Scope | Reverse String |
| `POST` | `/strings/{string_id}/simplify` | JWT + Site Scope | Simplify String |
| `POST` | `/strings/{string_id}/smooth` | JWT + Site Scope | Smooth String |
| `POST` | `/strings/{string_id}/snap-to-grid` | JWT + Site Scope | Snap To Grid |
| `POST` | `/strings/{string_id}/split` | JWT + Site Scope | Split String |
| `GET` | `/strings/{string_id}/vertices` | JWT + Site Scope | Get Vertices |
| `PUT` | `/strings/{string_id}/vertices` | JWT + Site Scope | Set Vertices |
| `POST` | `/strings/{string_id}/vertices/insert` | JWT + Site Scope | Insert Vertex |
| `PUT` | `/strings/{string_id}/vertices/{index}` | JWT + Site Scope | Move Vertex |
| `DELETE` | `/strings/{string_id}/vertices/{index}` | JWT + Site Scope | Delete Vertex |

### CSV Export

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/csv/export/batch` | JWT + Site Scope | Batch Export |
| `GET` | `/csv/export/decisions/{version_id}` | JWT + Site Scope | Export Decisions |
| `GET` | `/csv/export/flows/{version_id}` | JWT + Site Scope | Export Flows |
| `GET` | `/csv/export/inventory/{version_id}` | JWT + Site Scope | Export Inventory |
| `GET` | `/csv/export/string/{string_id}` | JWT + Site Scope | Export String Points |
| `GET` | `/csv/export/surface/{surface_id}` | JWT + Site Scope | Export Surface Points |
| `GET` | `/csv/export/tasks/{version_id}` | JWT + Site Scope | Export Tasks |
| `GET` | `/csv/templates` | JWT + Site Scope | List Templates |
| `GET` | `/csv/templates/{template_key}` | JWT + Site Scope | Download Template |

### Calendar

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/calendar/calendars` | JWT + Site Scope | List Calendars |
| `POST` | `/calendar/calendars` | JWT + Site Scope | Create Calendar |
| `POST` | `/calendar/generate` | JWT + Site Scope | Generate Calendar |
| `PUT` | `/calendar/periods/{period_id}` | JWT + Site Scope | Update Period |
| `DELETE` | `/calendar/periods/{period_id}` | JWT + Site Scope | Delete Period |
| `GET` | `/calendar/site/{site_id}` | JWT + Site Scope | Get Site Calendars |
| `GET` | `/calendar/site/{site_id}/default` | JWT + Site Scope | Get Site Default Calendar |
| `PUT` | `/calendar/{calendar_id}` | JWT + Site Scope | Update Calendar |
| `DELETE` | `/calendar/{calendar_id}` | JWT + Site Scope | Delete Calendar |
| `GET` | `/calendar/{calendar_id}/current-period` | JWT + Site Scope | Get Current Period |
| `GET` | `/calendar/{calendar_id}/periods` | JWT + Site Scope | Get Periods |
| `POST` | `/calendar/{calendar_id}/periods` | JWT + Site Scope | Add Period |
| `POST` | `/calendar/{calendar_id}/periods/merge` | JWT + Site Scope | Merge Calendar Periods |
| `POST` | `/calendar/{calendar_id}/periods/{period_id}/split` | JWT + Site Scope | Split Calendar Period |

### Configuration

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/config/activity-areas` | JWT + Site Scope | Get Activity Areas |
| `GET` | `/config/commodity-profiles` | JWT + Site Scope | Get Commodity Profiles |
| `GET` | `/config/geology/site/{site_id}/blocks` | JWT + Site Scope | Get Geology Blocks |
| `GET` | `/config/material-types` | JWT + Site Scope | Get Material Types |
| `POST` | `/config/material-types` | JWT + Site Scope | Create Material Type |
| `PUT` | `/config/material-types/{material_type_id}` | JWT + Site Scope | Update Material Type |
| `DELETE` | `/config/material-types/{material_type_id}` | JWT + Site Scope | Delete Material Type |
| `GET` | `/config/network-nodes` | JWT + Site Scope | Get Network Nodes |
| `GET` | `/config/quality-fields` | JWT + Site Scope | Get Quality Fields |
| `POST` | `/config/quality-fields` | JWT + Site Scope | Create Quality Field |
| `PUT` | `/config/quality-fields/{quality_field_id}` | JWT + Site Scope | Update Quality Field |
| `DELETE` | `/config/quality-fields/{quality_field_id}` | JWT + Site Scope | Delete Quality Field |
| `GET` | `/config/resources` | JWT + Site Scope | Get Resources |
| `GET` | `/config/resources/maintenance` | JWT + Site Scope | Get Resources Maintenance |
| `POST` | `/config/seed-demo-data` | JWT + Site Scope | Seed Data |
| `GET` | `/config/settings/site/{site_id}` | JWT + Site Scope | Get Site Settings |
| `PUT` | `/config/settings/site/{site_id}` | JWT + Site Scope | Update Site Settings |
| `GET` | `/config/sites` | JWT + Site Scope | Get Sites |
| `POST` | `/config/sites` | JWT + Site Scope | Create Site |
| `GET` | `/config/sites/commodity-profiles` | JWT + Site Scope | Get Commodity Profiles |
| `PUT` | `/config/sites/{site_id}` | JWT + Site Scope | Update Site |
| `DELETE` | `/config/sites/{site_id}` | JWT + Site Scope | Delete Site |
| `GET` | `/config/sites/{site_id}/terminology` | JWT + Site Scope | Get Site Terminology |
| `GET` | `/config/washplant/site/{site_id}` | JWT + Site Scope | Get Washplant Config |

### Coordinate Reference Systems

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/crs/australia` | JWT + Site Scope | List Australia Crs |
| `GET` | `/crs/detect` | JWT + Site Scope | Detect Crs |
| `GET` | `/crs/indonesia` | JWT + Site Scope | List Indonesia Crs |
| `GET` | `/crs/regions` | JWT + Site Scope | List Regions |
| `GET` | `/crs/south-africa` | JWT + Site Scope | List South Africa Crs |
| `GET` | `/crs/systems` | JWT + Site Scope | List Coordinate Systems |
| `POST` | `/crs/transform` | JWT + Site Scope | Transform Coordinates |
| `POST` | `/crs/transform-file` | JWT + Site Scope | Transform File |
| `POST` | `/crs/transform-point` | JWT + Site Scope | Transform Single Point |
| `GET` | `/crs/usa` | JWT + Site Scope | List Usa Crs |
| `POST` | `/crs/validate` | JWT + Site Scope | Validate Crs |
| `GET` | `/crs/{epsg}/info` | JWT + Site Scope | Get Crs Info |
| `GET` | `/crs/{epsg}/wkt` | JWT + Site Scope | Get Crs Wkt |

### Demand Chain

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/demand/fulfillment/{schedule_version_id}` | JWT + Site Scope | Get Fulfillment |
| `GET` | `/demand/fulfillment/{schedule_version_id}/summary` | JWT + Site Scope | Get Fulfillment Summary |
| `POST` | `/demand/orders` | JWT + Site Scope | Create Order |
| `GET` | `/demand/orders/site/{site_id}` | JWT + Site Scope | List Orders |
| `PUT` | `/demand/orders/{order_id}` | JWT + Site Scope | Update Order |
| `DELETE` | `/demand/orders/{order_id}` | JWT + Site Scope | Delete Order |
| `POST` | `/demand/schedule` | JWT + Site Scope | Create Demand Schedule |
| `GET` | `/demand/schedule/site/{site_id}` | JWT + Site Scope | List Demand Schedules |
| `PUT` | `/demand/schedule/{demand_id}` | JWT + Site Scope | Update Demand Schedule |
| `DELETE` | `/demand/schedule/{demand_id}` | JWT + Site Scope | Delete Demand Schedule |

### File Formats

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/files/export/csv` | JWT + Site Scope | Export Csv |
| `POST` | `/files/export/dxf` | JWT + Site Scope | Export Dxf |
| `POST` | `/files/export/dxf/contours` | JWT + Site Scope | Export Dxf Contours |
| `POST` | `/files/export/dxf/contours-body` | JWT + Site Scope | Export Dxf Contours Body |
| `POST` | `/files/export/surpac` | JWT + Site Scope | Export Surpac |
| `GET` | `/files/formats` | JWT + Site Scope | List Formats |
| `POST` | `/files/parse/dxf` | JWT + Site Scope | Parse Dxf |
| `POST` | `/files/parse/dxf/preview` | JWT + Site Scope | Parse Dxf Preview |
| `POST` | `/files/parse/surpac` | JWT + Site Scope | Parse Surpac |
| `POST` | `/files/parse/tabular` | JWT + Site Scope | Parse Tabular |
| `GET` | `/files/templates` | JWT + Site Scope | List Templates |
| `GET` | `/files/templates/{template_key}` | JWT + Site Scope | Get Template |

### Flow Network

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `PUT` | `/flow/arcs/{arc_id}` | JWT + Site Scope | Update Arc |
| `DELETE` | `/flow/arcs/{arc_id}` | JWT + Site Scope | Delete Arc |
| `GET` | `/flow/arcs/{arc_id}/objectives` | JWT + Site Scope | Get Arc Objectives |
| `POST` | `/flow/arcs/{arc_id}/objectives` | JWT + Site Scope | Add Arc Objective |
| `POST` | `/flow/networks` | JWT + Site Scope | Create Network |
| `DELETE` | `/flow/networks/{network_id}` | JWT + Site Scope | Delete Network |
| `POST` | `/flow/networks/{network_id}/arcs` | JWT + Site Scope | Add Arc |
| `GET` | `/flow/networks/{network_id}/full` | JWT + Site Scope | Get Network Full |
| `POST` | `/flow/networks/{network_id}/layout` | JWT + Site Scope | Save Network Layout |
| `PUT` | `/flow/networks/{network_id}/layout` | JWT + Site Scope | Save Network Layout |
| `POST` | `/flow/networks/{network_id}/nodes` | JWT + Site Scope | Add Node |
| `GET` | `/flow/networks/{network_id}/validate` | JWT + Site Scope | Validate Network |
| `GET` | `/flow/networks/{site_id}` | JWT + Site Scope | Get Networks For Site |
| `PUT` | `/flow/nodes/{node_id}` | JWT + Site Scope | Update Node |
| `DELETE` | `/flow/nodes/{node_id}` | JWT + Site Scope | Delete Node |
| `PUT` | `/flow/nodes/{node_id}/position` | JWT + Site Scope | Update Node Position |
| `DELETE` | `/flow/objectives/{objective_id}` | JWT + Site Scope | Delete Objective |
| `POST` | `/flow/optimize` | JWT + Site Scope | Optimize Material Flow |
| `POST` | `/flow/processing-circuits` | JWT + Site Scope | Create Processing Circuit |
| `POST` | `/flow/processing-circuits/simulate` | JWT + Site Scope | Simulate Generalized Processing Circuit |
| `GET` | `/flow/processing-circuits/site/{site_id}` | JWT + Site Scope | List Processing Circuits |
| `DELETE` | `/flow/processing-circuits/{circuit_id}` | JWT + Site Scope | Delete Processing Circuit |
| `GET` | `/flow/results/{schedule_version_id}` | JWT + Site Scope | Get Flow Optimization Results |
| `POST` | `/flow/wash-plants/simulate-circuit` | JWT + Site Scope | Simulate Generic Chpp Circuit |
| `POST` | `/flow/wash-plants/{node_id}/simulate-circuit` | JWT + Site Scope | Simulate Node Chpp Circuit |

### General

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/` | Public | Root Check |

### Geology

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/geology/composite` | JWT + Site Scope | Composite Boreholes |
| `POST` | `/geology/contours` | JWT + Site Scope | Generate Geology Contours |
| `POST` | `/geology/grid-math` | JWT + Site Scope | Evaluate Grid Math |
| `POST` | `/geology/reserves/evaluate-polygon` | JWT + Site Scope | Evaluate Polygon Reserves |
| `POST` | `/geology/seams/build` | JWT + Site Scope | Build Seam Surfaces |
| `GET` | `/geology/site/{site_id}/blocks` | JWT + Site Scope | Get Geology Blocks |
| `GET` | `/geology/site/{site_id}/quality-analytics` | JWT + Site Scope | Get Quality Analytics |
| `GET` | `/geology/site/{site_id}/seam-correlation` | JWT + Site Scope | Get Seam Correlation Matrix |
| `GET` | `/geology/site/{site_id}/seams` | JWT + Site Scope | List Site Seams |
| `GET` | `/geology/site/{site_id}/stratigraphy/summary` | JWT + Site Scope | Get Stratigraphy Summary |
| `GET` | `/geology/site/{site_id}/surface-heatmap` | JWT + Site Scope | Get Surface Heatmap |
| `POST` | `/geology/stratigraphy/build` | JWT + Site Scope | Build Stratigraphic Model |

### Haulage & Fleet Sizing

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/haulage/evaluate-route` | JWT + Site Scope | Evaluate Route |
| `POST` | `/haulage/fleet-sizing` | JWT + Site Scope | Fleet Sizing |
| `GET` | `/haulage/trucks` | JWT + Site Scope | List Truck Models |

### Health

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Health Check |
| `GET` | `/health/` | Public | Health Check |
| `GET` | `/health/detailed` | JWT + Admin | Detailed Health |
| `GET` | `/health/metrics` | Metrics Token / JWT + Admin | Prometheus Metrics |
| `GET` | `/health/ready` | Public | Readiness Check |

### Mine Budgeting & Economics

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `PUT` | `/budget/scenarios/{scenario_id}` | JWT + Site Scope | Update Budget Scenario |
| `DELETE` | `/budget/scenarios/{scenario_id}` | JWT + Site Scope | Delete Budget Scenario |
| `POST` | `/budget/scenarios/{scenario_id}/evaluate` | JWT + Site Scope | Evaluate Budget Scenario |
| `GET` | `/budget/scenarios/{scenario_id}/export` | JWT + Site Scope | Export Budget Scenario |
| `POST` | `/budget/scenarios/{scenario_id}/monte-carlo` | JWT + Site Scope | Run Monte Carlo |
| `POST` | `/budget/site/{site_id}/compare` | JWT + Site Scope | Compare Site Scenarios |
| `GET` | `/budget/site/{site_id}/scenarios` | JWT + Site Scope | List Budget Scenarios |
| `POST` | `/budget/site/{site_id}/scenarios` | JWT + Site Scope | Create Budget Scenario |

### Optimization

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/optimization/diagnostics/{schedule_version_id}` | JWT + Site Scope | Get Schedule Diagnostics |
| `GET` | `/optimization/explain/{schedule_version_id}` | JWT + Site Scope | Get Explanations |
| `GET` | `/optimization/explanations/{schedule_version_id}` | JWT + Site Scope | Get Explanations |
| `POST` | `/optimization/jobs` | JWT + Site Scope | Submit Optimization Job |
| `GET` | `/optimization/jobs/{job_id}` | JWT + Site Scope | Get Optimization Job |
| `POST` | `/optimization/jobs/{job_id}/cancel` | JWT + Site Scope | Cancel Optimization Job |
| `POST` | `/optimization/jobs/{job_id}/force-fail` | JWT + Site Scope | Force Fail Optimization Job |
| `POST` | `/optimization/run` | JWT + Site Scope | Run Optimization Legacy |
| `POST` | `/optimization/run-fast` | JWT + Site Scope | Run Fast Pass |
| `POST` | `/optimization/run-full` | JWT + Site Scope | Run Full Pass |
| `GET` | `/optimization/status/{run_id}` | JWT + Site Scope | Get Run Status |

### Pit & Strip Design

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/design/audit-ramp` | JWT + Site Scope | Audit Haul Ramp |
| `POST` | `/design/blast-pattern` | JWT + Site Scope | Design Blast Pattern |
| `POST` | `/design/carve-pit` | JWT + Site Scope | Carve Pit Surface |
| `POST` | `/design/cut-fill-volume` | JWT + Site Scope | Compute Cut Fill Volume |
| `POST` | `/design/dump-lifts` | JWT + Site Scope | Design Dump |
| `POST` | `/design/generate-mining-model` | JWT + Site Scope | Generate Mining Model |
| `POST` | `/design/generate-pushbacks` | JWT + Site Scope | Generate Pushbacks |
| `POST` | `/design/pit-optimizer/materialize` | JWT + Site Scope | Materialize Pit Shell |
| `POST` | `/design/pit-optimizer/run` | JWT + Site Scope | Run Pit Optimizer |
| `POST` | `/design/project-pit` | JWT + Site Scope | Project Pit |
| `POST` | `/design/section-slice` | JWT + Site Scope | Section Slice |
| `POST` | `/design/slice-blocks` | JWT + Site Scope | Slice Blocks |

### Planning Horizons

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/planning-horizons/` | JWT + Site Scope | Create Horizon |
| `GET` | `/planning-horizons/site/{site_id}` | JWT + Site Scope | List Horizons |
| `PUT` | `/planning-horizons/targets/{target_id}` | JWT + Site Scope | Update Target |
| `PUT` | `/planning-horizons/targets/{target_id}/actuals` | JWT + Site Scope | Update Target Actuals |
| `GET` | `/planning-horizons/{horizon_id}` | JWT + Site Scope | Get Horizon |
| `DELETE` | `/planning-horizons/{horizon_id}` | JWT + Site Scope | Delete Horizon |
| `POST` | `/planning-horizons/{horizon_id}/propagate` | JWT + Site Scope | Propagate Targets |
| `GET` | `/planning-horizons/{horizon_id}/targets` | JWT + Site Scope | Get Targets |
| `GET` | `/planning-horizons/{horizon_id}/variance` | JWT + Site Scope | Variance Report |

### Precedence

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/precedence/auto-generate` | JWT + Site Scope | Auto Generate Precedence |
| `POST` | `/precedence/rules` | JWT + Site Scope | Create Rule |
| `GET` | `/precedence/rules/site/{site_id}` | JWT + Site Scope | List Rules |
| `DELETE` | `/precedence/rules/{rule_id}` | JWT + Site Scope | Delete Rule |
| `GET` | `/precedence/templates` | JWT + Site Scope | List Templates |
| `POST` | `/precedence/templates/apply` | JWT + Site Scope | Apply Template |
| `GET` | `/precedence/validate/site/{site_id}` | JWT + Site Scope | Validate Precedence |

### Quality Management

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/quality/aggregation-rules` | JWT + Site Scope | Get Aggregation Rules |
| `GET` | `/quality/basis-types` | JWT + Site Scope | Get Basis Types |
| `POST` | `/quality/blend` | JWT + Site Scope | Calculate Blend |
| `POST` | `/quality/calculate-blend` | JWT + Site Scope | Calculate Blend Alias |
| `POST` | `/quality/check-constraints` | JWT + Site Scope | Check Constraints |
| `POST` | `/quality/convert-basis` | JWT + Site Scope | Convert Basis |
| `GET` | `/quality/defaults/thermal-coal` | JWT + Site Scope | Get Thermal Coal Defaults |
| `GET` | `/quality/fields` | JWT + Site Scope | List Quality Fields |
| `POST` | `/quality/fields` | JWT + Site Scope | Create Quality Field |
| `POST` | `/quality/fields/seed-profile/{site_id}` | JWT + Site Scope | Seed Profile Fields |
| `POST` | `/quality/fields/seed-thermal-coal/{site_id}` | JWT + Site Scope | Seed Thermal Coal Fields |
| `GET` | `/quality/fields/site/{site_id}` | JWT + Site Scope | Get Quality Fields |
| `GET` | `/quality/fields/{field_id}` | JWT + Site Scope | Get Quality Field |
| `PUT` | `/quality/fields/{field_id}` | JWT + Site Scope | Update Quality Field |
| `DELETE` | `/quality/fields/{field_id}` | JWT + Site Scope | Delete Quality Field |
| `GET` | `/quality/penalty-types` | JWT + Site Scope | Get Penalty Types |
| `POST` | `/quality/simulate` | JWT + Site Scope | Run Quality Simulation |
| `POST` | `/quality/simulate/quick` | JWT + Site Scope | Run Quick Simulation |
| `GET` | `/quality/site/{site_id}/specs` | JWT + Site Scope | Get Quality Specs |
| `POST` | `/quality/validate-formula` | JWT + Site Scope | Validate Quality Formula |

### Raster/DEM

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/raster/capabilities` | JWT + Site Scope | Raster Capabilities |
| `GET` | `/raster/check` | JWT + Site Scope | Check Readable |
| `POST` | `/raster/convert/ecw-to-geotiff` | JWT + Site Scope | Convert Ecw To Geotiff |
| `GET` | `/raster/ecw/status` | JWT + Site Scope | Ecw Driver Status |
| `GET` | `/raster/formats` | JWT + Site Scope | Get Supported Formats |
| `POST` | `/raster/hillshade` | JWT + Site Scope | Generate Hillshade |
| `GET` | `/raster/hillshade/preview` | JWT + Site Scope | Get Hillshade Preview |
| `GET` | `/raster/metadata` | JWT + Site Scope | Get Metadata |
| `GET` | `/raster/overview` | JWT + Site Scope | Get Overview |
| `GET` | `/raster/sample` | JWT + Site Scope | Sample Elevation |
| `POST` | `/raster/sample-line` | JWT + Site Scope | Sample Along Line |
| `POST` | `/raster/sample-points` | JWT + Site Scope | Sample At Points |
| `GET` | `/raster/site/{site_id}` | JWT + Site Scope | List Site Rasters |
| `GET` | `/raster/tile/{zoom}/{tile_x}/{tile_y}.png` | JWT + Site Scope | Get Tile |
| `POST` | `/raster/tin` | JWT + Site Scope | Generate Tin |
| `POST` | `/raster/tin/full` | JWT + Site Scope | Generate Tin Full |
| `POST` | `/raster/upload` | JWT + Site Scope | Upload Raster Overlay |
| `DELETE` | `/raster/{raster_id}` | JWT + Site Scope | Delete Raster Overlay |
| `GET` | `/raster/{raster_id}/image` | JWT + Site Scope | Get Raster Preview Image |

### Reconciliation

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/reconciliation/actuals-import` | JWT + Site Scope | Import Actuals Csv |
| `GET` | `/reconciliation/site/{site_id}/kpis` | JWT + Site Scope | Get Reconciliation Kpis |
| `POST` | `/reconciliation/site/{site_id}/snapshots` | JWT + Site Scope | Create Reconciliation Snapshot |
| `POST` | `/reconciliation/stockpile-adjust` | JWT + Site Scope | Adjust Stockpile Survey |
| `POST` | `/reconciliation/survey-deplete` | JWT + Site Scope | Survey Deplete |

### Reporting

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/reporting/dashboard/{schedule_version_id}` | JWT + Site Scope | Get Dashboard Stats |
| `POST` | `/reporting/export/csv/{report_type}` | JWT + Site Scope | Export Report Csv |
| `POST` | `/reporting/export/html/{report_type}` | JWT + Site Scope | Export Report Html |
| `POST` | `/reporting/export/json/{report_type}` | JWT + Site Scope | Export Report Json |
| `POST` | `/reporting/export/pdf/{report_type}` | JWT + Site Scope | Export Report Pdf |
| `POST` | `/reporting/generate/{report_type}` | JWT + Site Scope | Generate Report |
| `POST` | `/reporting/pack` | JWT + Site Scope | Generate Report Pack |
| `POST` | `/reporting/query` | JWT + Site Scope | Execute Query |
| `POST` | `/reporting/site/{site_id}/compliance-report` | JWT + Site Scope | Generate Compliance Report |
| `GET` | `/reporting/site/{site_id}/executive-pack` | JWT + Site Scope | Get Executive Pack |
| `GET` | `/reporting/summary/equipment/{schedule_version_id}` | JWT + Site Scope | Get Equipment Summary |
| `GET` | `/reporting/summary/plant/{schedule_version_id}` | JWT + Site Scope | Get Plant Summary |
| `GET` | `/reporting/summary/production/{schedule_version_id}` | JWT + Site Scope | Get Production Summary |
| `GET` | `/reporting/tables` | JWT + Site Scope | Get Available Tables |
| `GET` | `/reporting/types` | JWT + Site Scope | Get Report Types |

### Resources

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/resources` | JWT + Site Scope | List Resources |
| `POST` | `/resources` | JWT + Site Scope | Create Resource |
| `GET` | `/resources/` | JWT + Site Scope | List Resources |
| `POST` | `/resources/` | JWT + Site Scope | Create Resource |
| `GET` | `/resources/maintenance` | JWT + Site Scope | Get Resources Maintenance |
| `PUT` | `/resources/{resource_id}` | JWT + Site Scope | Update Resource |
| `DELETE` | `/resources/{resource_id}` | JWT + Site Scope | Delete Resource |

### Schedule Export Suite

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/schedule/versions/{version_id}/export` | JWT + Site Scope | Export Schedule Pack |
| `GET` | `/schedule/versions/{version_id}/export/formats` | JWT + Site Scope | List Schedule Export Formats |

### Scheduling

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/schedule/optimize` | JWT + Site Scope | Optimize Schedule |
| `POST` | `/schedule/run/fast-pass` | JWT + Site Scope | Run Fast Pass |
| `POST` | `/schedule/run/full-pass` | JWT + Site Scope | Run Full Pass |
| `GET` | `/schedule/run/{run_id}/status` | JWT + Site Scope | Get Run Status |
| `GET` | `/schedule/site/{site_id}/versions` | JWT + Site Scope | Get Versions By Site |
| `PUT` | `/schedule/tasks/{task_id}` | JWT + Site Scope | Update Task |
| `DELETE` | `/schedule/tasks/{task_id}` | JWT + Site Scope | Delete Task |
| `GET` | `/schedule/versions` | JWT + Site Scope | List Versions |
| `POST` | `/schedule/versions` | JWT + Site Scope | Create Version |
| `GET` | `/schedule/versions/compare` | JWT + Site Scope | Compare Versions |
| `GET` | `/schedule/versions/{version_id}` | JWT + Site Scope | Get Version By Id |
| `GET` | `/schedule/versions/{version_id}/diagnostics` | JWT + Site Scope | Get Diagnostics |
| `GET` | `/schedule/versions/{version_id}/eop-surface/{period_id}` | JWT + Site Scope | Get Eop Surface |
| `POST` | `/schedule/versions/{version_id}/fork` | JWT + Site Scope | Fork Version |
| `GET` | `/schedule/versions/{version_id}/playback-4d` | JWT + Site Scope | Get Playback 4D |
| `POST` | `/schedule/versions/{version_id}/publish` | JWT + Site Scope | Publish Version |
| `GET` | `/schedule/versions/{version_id}/runs` | JWT + Site Scope | Get Version Runs |
| `GET` | `/schedule/versions/{version_id}/tasks` | JWT + Site Scope | Get Tasks |
| `POST` | `/schedule/versions/{version_id}/tasks` | JWT + Site Scope | Create Task |

### Settings

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/settings/preferences` | JWT + Site Scope | Get User Preferences |
| `PUT` | `/settings/preferences` | JWT + Site Scope | Update User Preferences |
| `GET` | `/settings/site/{site_id}` | JWT + Site Scope | Get Site Settings |
| `PUT` | `/settings/site/{site_id}` | JWT + Site Scope | Update Site Settings |

### Shift Scheduling

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `PUT` | `/shift-scheduling/assignments/{assignment_id}/reassign` | JWT + Site Scope | Reassign Shift Assignment |
| `GET` | `/shift-scheduling/crews` | JWT + Site Scope | List Crews |
| `POST` | `/shift-scheduling/crews` | JWT + Site Scope | Create Crew |
| `GET` | `/shift-scheduling/equipment-units` | JWT + Site Scope | List Equipment Units |
| `POST` | `/shift-scheduling/equipment-units` | JWT + Site Scope | Create Equipment Unit |
| `GET` | `/shift-scheduling/fatigue-rules` | JWT + Site Scope | List Fatigue Rules |
| `POST` | `/shift-scheduling/fatigue-rules` | JWT + Site Scope | Create Fatigue Rule Set |
| `GET` | `/shift-scheduling/personnel` | JWT + Site Scope | List Personnel |
| `POST` | `/shift-scheduling/personnel` | JWT + Site Scope | Create Personnel |
| `POST` | `/shift-scheduling/personnel/{personnel_id}/qualifications` | JWT + Site Scope | Assign Qualification |
| `GET` | `/shift-scheduling/qualifications` | JWT + Site Scope | List Qualifications |
| `POST` | `/shift-scheduling/qualifications` | JWT + Site Scope | Create Qualification |
| `GET` | `/shift-scheduling/roster-templates` | JWT + Site Scope | List Roster Templates |
| `POST` | `/shift-scheduling/roster-templates` | JWT + Site Scope | Create Roster Template |
| `GET` | `/shift-scheduling/roster/{site_id}` | JWT + Site Scope | Get Site Roster Overview |
| `POST` | `/shift-scheduling/solve` | JWT + Site Scope | Solve Shift Roster |
| `GET` | `/shift-scheduling/windows` | JWT + Site Scope | List Windows |
| `POST` | `/shift-scheduling/windows` | JWT + Site Scope | Create Window |
| `DELETE` | `/shift-scheduling/windows/{window_id}` | JWT + Site Scope | Delete Window |

### Staged Stockpiles

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/staged-stockpiles/{node_id}` | JWT + Site Scope | Get Staged Stockpile Status |
| `POST` | `/staged-stockpiles/{node_id}/accept` | JWT + Site Scope | Accept Material |
| `GET` | `/staged-stockpiles/{node_id}/build-specs` | JWT + Site Scope | Get Build Specs |
| `POST` | `/staged-stockpiles/{node_id}/build-specs` | JWT + Site Scope | Create Build Spec |
| `DELETE` | `/staged-stockpiles/{node_id}/build-specs/{spec_id}` | JWT + Site Scope | Delete Build Spec |
| `POST` | `/staged-stockpiles/{node_id}/initialize` | JWT + Site Scope | Initialize Staged Stockpile |
| `GET` | `/staged-stockpiles/{node_id}/piles` | JWT + Site Scope | Get Pile States |
| `POST` | `/staged-stockpiles/{node_id}/reclaim` | JWT + Site Scope | Reclaim Material |
| `POST` | `/staged-stockpiles/{node_id}/start-reclaim/{pile_index}` | JWT + Site Scope | Start Pile Reclaim |

### Stockpiles

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/stockpiles` | JWT + Site Scope | Get Stockpiles |
| `GET` | `/stockpiles/methods/reclaim` | JWT + Site Scope | Get Reclaim Methods |
| `GET` | `/stockpiles/site/{site_id}` | JWT + Site Scope | Get Stockpiles By Site |
| `GET` | `/stockpiles/{node_id}` | JWT + Site Scope | Get Stockpile |
| `GET` | `/stockpiles/{node_id}/balance/{schedule_version_id}` | JWT + Site Scope | Get Balance History |
| `GET` | `/stockpiles/{node_id}/balance/{schedule_version_id}/{period_id}` | JWT + Site Scope | Get Period Balance |
| `GET` | `/stockpiles/{node_id}/capacity` | JWT + Site Scope | Check Capacity |
| `POST` | `/stockpiles/{node_id}/dump` | JWT + Site Scope | Dump Material |
| `POST` | `/stockpiles/{node_id}/reclaim` | JWT + Site Scope | Reclaim Material |

### Surface History

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/surfaces/compare` | JWT + Site Scope | Compare Surfaces |
| `GET` | `/surfaces/comparisons/{comparison_id}` | JWT + Site Scope | Get Comparison |
| `POST` | `/surfaces/progress` | JWT + Site Scope | Record Progress |
| `GET` | `/surfaces/sites/{site_id}/progress` | JWT + Site Scope | Get Progress History |
| `GET` | `/surfaces/sites/{site_id}/progress/summary` | JWT + Site Scope | Get Progress Summary |
| `POST` | `/surfaces/versions` | JWT + Site Scope | Create Version |
| `GET` | `/surfaces/versions/{version_id}` | JWT + Site Scope | Get Version |
| `POST` | `/surfaces/versions/{version_id}/approve` | JWT + Site Scope | Approve Version |
| `POST` | `/surfaces/versions/{version_id}/set-current` | JWT + Site Scope | Set Current Version |
| `PATCH` | `/surfaces/versions/{version_id}/stats` | JWT + Site Scope | Update Version Stats |
| `GET` | `/surfaces/{surface_id}/comparisons` | JWT + Site Scope | List Comparisons |
| `GET` | `/surfaces/{surface_id}/history` | JWT + Site Scope | List Surface Versions |

### Surface Tools

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/surface-tools/clip` | JWT + Site Scope | Clip Surface |
| `POST` | `/surface-tools/densify` | JWT + Site Scope | Densify Surface |
| `POST` | `/surface-tools/drape` | JWT + Site Scope | Drape Points |
| `POST` | `/surface-tools/isopach` | JWT + Site Scope | Calculate Isopach |
| `POST` | `/surface-tools/merge` | JWT + Site Scope | Merge Surfaces |
| `POST` | `/surface-tools/mirror` | JWT + Site Scope | Mirror Surface |
| `POST` | `/surface-tools/profile` | JWT + Site Scope | Generate Profile |
| `POST` | `/surface-tools/resample` | JWT + Site Scope | Resample Surface |
| `POST` | `/surface-tools/rotate` | JWT + Site Scope | Rotate Surface |
| `POST` | `/surface-tools/sample-line` | JWT + Site Scope | Sample Along Line |
| `POST` | `/surface-tools/sample-points` | JWT + Site Scope | Sample At Points |
| `POST` | `/surface-tools/scale` | JWT + Site Scope | Scale Surface |
| `POST` | `/surface-tools/simplify` | JWT + Site Scope | Simplify Surface |
| `GET` | `/surface-tools/slope` | JWT + Site Scope | Get Slope At Point |
| `GET` | `/surface-tools/slope-map` | JWT + Site Scope | Get Slope Map |
| `POST` | `/surface-tools/smooth` | JWT + Site Scope | Smooth Surface |
| `POST` | `/surface-tools/translate` | JWT + Site Scope | Translate Surface |

### Surfaces

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `POST` | `/surfaces/create-from-contours` | JWT + Site Scope | Create Surface From Contours |
| `POST` | `/surfaces/create-from-file` | JWT + Site Scope | Create Surface From File |
| `POST` | `/surfaces/create-from-grid` | JWT + Site Scope | Create Surface From Grid |
| `POST` | `/surfaces/create-from-points` | JWT + Site Scope | Create Surface From Points |
| `POST` | `/surfaces/create-with-breaklines` | JWT + Site Scope | Create Surface With Breaklines |
| `POST` | `/surfaces/import/file` | JWT + Site Scope | Import Surface File |
| `POST` | `/surfaces/seam-tonnage` | JWT + Site Scope | Calculate Seam Tonnage |
| `GET` | `/surfaces/site/{site_id}` | JWT + Site Scope | List Surfaces For Site |
| `POST` | `/surfaces/volume-between` | JWT + Site Scope | Calculate Volume Between |
| `GET` | `/surfaces/{surface_id}` | JWT + Site Scope | Get Surface |
| `DELETE` | `/surfaces/{surface_id}` | JWT + Site Scope | Delete Surface |
| `GET` | `/surfaces/{surface_id}/contours` | JWT + Site Scope | Generate Contours |
| `GET` | `/surfaces/{surface_id}/export` | JWT + Site Scope | Export Surface |
| `GET` | `/surfaces/{surface_id}/query` | JWT + Site Scope | Query Elevation |
| `GET` | `/surfaces/{surface_id}/validate` | JWT + Site Scope | Validate Surface |

### Wash Plants

| Method | Path | Auth | Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/wash-plants/nodes` | JWT + Site Scope | Get Wash Plant Nodes |
| `GET` | `/wash-plants/selection-modes` | JWT + Site Scope | Get Selection Modes |
| `GET` | `/wash-plants/site/{site_id}` | JWT + Site Scope | Get Wash Plants By Site |
| `POST` | `/wash-plants/tables` | JWT + Site Scope | Create Wash Table |
| `GET` | `/wash-plants/tables/site/{site_id}` | JWT + Site Scope | Get Wash Tables |
| `GET` | `/wash-plants/tables/{table_id}` | JWT + Site Scope | Get Wash Table |
| `DELETE` | `/wash-plants/tables/{table_id}` | JWT + Site Scope | Delete Wash Table |
| `POST` | `/wash-plants/tables/{table_id}/find-cutpoint-target` | JWT + Site Scope | Find Cutpoint For Target |
| `POST` | `/wash-plants/tables/{table_id}/import-csv` | JWT + Site Scope | Import Wash Table Csv |
| `POST` | `/wash-plants/tables/{table_id}/interpolate` | JWT + Site Scope | Interpolate At Rd |
| `POST` | `/wash-plants/tables/{table_id}/optimize-cutpoint` | JWT + Site Scope | Optimize Cutpoint |
| `POST` | `/wash-plants/tables/{table_id}/rows` | JWT + Site Scope | Add Table Row |
| `PUT` | `/wash-plants/tables/{table_id}/rows` | JWT + Site Scope | Replace Table Rows |
| `POST` | `/wash-plants/{node_id}/calibrate-yield` | JWT + Site Scope | Calibrate Yield Model |
| `GET` | `/wash-plants/{node_id}/config` | JWT + Site Scope | Get Wash Plant Config |
| `PUT` | `/wash-plants/{node_id}/config` | JWT + Site Scope | Update Wash Plant Config |
| `GET` | `/wash-plants/{node_id}/operating-points/{schedule_version_id}` | JWT + Site Scope | Get Operating Points |
| `POST` | `/wash-plants/{node_id}/optimize-schedule-cutpoints` | JWT + Site Scope | Optimize Schedule Cutpoints |
| `POST` | `/wash-plants/{node_id}/process` | JWT + Site Scope | Process Feed |
| `POST` | `/wash-plants/{node_id}/process-multi-stage` | JWT + Site Scope | Process Multi Stage |
