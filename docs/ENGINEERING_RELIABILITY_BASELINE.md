# Engineering Reliability Baseline

**Inspection date:** 2026-12-09  
**Repository:** `/home/ali/Documents/hvac-duct-dx-work`  
**Branch / HEAD:** `chore/release-readiness` / `0cbf2e43030c525e769b8c7b54f48ad5c53e91dd`  
**Working tree at baseline:** clean  
**Purpose:** initial production-path audit before calculation changes. This is
not an engineering approval or a claim that the application is fit for
construction design.

## Baseline verification

Command:

```text
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q -rs
```

Result: **1367 passed, 6 skipped, 3 warnings** in 61.29 seconds.

Skipped tests:

- `tests/test_diffuser_explicit_candidate.py:127`: current catalog/geometry
  does not produce more than 24 candidates.
- `tests/test_symbols.py:55` (5 cases): original reference scripts are absent.

Warnings are three existing PySide6 drag-event deprecations in
`tests/test_app_smoke.py:377`. This test result is the baseline for this HEAD;
it does not establish engineering correctness.

## Production calculation paths

| Workflow | Production path | Inputs and outputs | Current boundary |
|---|---|---|---|
| HAP/manual equipment selection | `main.py` HAP import/system switching → ESP field → `equipment_selection` | Loads, CFM, ESP and catalog operating-point selection | Missing HAP ESP is currently filled by a CFM-based preset before selection. |
| Legacy ESP dialog | `ESPDialog` → `calculate_esp()` in `main.py` → editable ESP field | Duct lengths, fitting counts, accessory checkboxes and custom addition → numeric in.w.g. | Uses fixed loss constants independent of airflow, geometry and component operating point; no source references or completeness status. |
| Rooftop catalog build | `build_db.py` → `rooftop_loader.py` → packaged SQLite rooftop tables → `equipment_selection` / `report_builder.py` | Workbook/CSV fields and defaults → equipment and ESP performance rows | Loader synthesizes multi-ESP airflow/capacity/power rows; not all output rows are source performance data. |
| Standalone duct sizing | `DuctDesignTab` → `EngineeringWorkflowController` → `EngineeringOrchestrator` → `calculate_duct_network()` / `run_design()` | CFM, feet, inches, K, design limits and air state → segment dimensions and losses | Independent sections or validated rooted trees; a section total is not a complete fan requirement. |
| Integrated project network | `integration/duct_network_integration.py:run_integrated_duct_network()` → `EngineeringOrchestrator` | Project relationships, allocations, terminals, CAD and optional fittings → persisted result and ESP check | Supply allocation/critical path is integrated. Return airflow is validated, but return critical-pressure analysis is not produced by the orchestrator. |
| Diffuser selection | `diffuser_calculator.py`, `diffuser_selection/`, catalog records and reports | Selected equipment airflow plus transcribed product operating points → terminal pressure/velocity/throw screening | Catalog total pressure is not system static pressure. The ASHRAE-aligned T50/L screen is not ADPI or complete comfort verification. |

## Calculation contracts observed

### Duct sizing and air properties

`duct_design/engine.py` converts CFM, feet, inches, °C, kPa and roughness to SI;
uses dry-air ideal-gas density and Sutherland viscosity; evaluates the
Huebscher equal-friction rectangular-to-round diameter; calculates Reynolds
number and Darcy friction using laminar `64/Re` or a bracketed Colebrook–White
root; and calculates straight loss with Darcy–Weisbach. The configured
2300–4000 transition is a linear interpolation explicitly flagged for review.
Rectangular velocity pressure is used for the user-supplied aggregate `ΣK`
fitting loss. The output separates straight, fitting and total section losses.

The options include defaults such as 0.09 mm roughness, 20 °C, 101.325 kPa,
1500 fpm and 0.08 in.w.g./100 ft. These are screening defaults, not project
criteria; callers must retain or replace them with documented project inputs.
The code and existing tests verify arithmetic behavior but do not constitute a
licensed-table or construction-compliance check.

### Connected airflow, pressure paths and balancing

`duct_design/network/validation.py` accepts a single rooted directed tree,
rejects cycles and multiple upstream edges, and checks identifiers, endpoints,
dimensions, flow and fitting inputs. `flow_solver.py` aggregates terminal
demand in reverse topological order and checks conservation. Explicit return
airflow is physically represented from grilles toward an equipment sink, then
normalized by reversing edges for the tree solver; results restore physical
direction.

`pressure_analysis.py` currently supports supply only. It sums each segment's
modeled total loss once for each source-to-terminal path and rejects incomplete
or inconsistent segment results. `balancing.py` reports the additional loss
needed at fixed design flows; it does not calculate damper settings or solve
the changed-flow network. General loops, multi-inlet junctions and airflow
redistribution are unsupported.

### Fittings and fan pressure

`duct_design/fitting/engine.py` implements `ΔP = K ρ Vref²/2`. It requires an
explicit coefficient, source reference, fitting type, reference-velocity
convention and geometry or explicit velocity; there is no built-in verified K
database. The coefficient model carries Reynolds/aspect-ratio ranges and a
validity state, but the calculation currently validates the range metadata
without checking the actual operating point against those ranges. The result
does not retain the validity state. This requires regression coverage and a
status/provenance correction.

`duct_design/fan/engine.py` normalizes Pa, kPa and in.w.g.; sums explicit
component contributions; calculates total pressure with outlet-minus-inlet
velocity pressure; and reports external-static budget only with declared fan
planes and boundaries. It explicitly sets `fesp_is_authoritative=False`.
`pressure_path_from_critical_path()` adapts supply paths only. The orchestrator
does not currently assemble a return critical path or complete supply-plus-
return result from a project network.

### Diffuser and equipment pressure inputs

Supply and return diffuser pressure points are read/interpolated from catalog
records. The code labels the result as catalog total-pressure loss and does not
equate it to complete branch or fan pressure. VCD/RVCD losses are marked
estimated; their graph anchors and applicability must be verified before being
treated as manufacturer-rated pressure.

The equipment selection/report path must distinguish required system pressure,
catalog maximum, and a manufacturer airflow-at-pressure operating point. Missing
ESP must remain unknown; a numeric display fallback is not evidence that the
value was supplied by HAP or verified by the manufacturer.

## Initial findings and risk

| ID | Risk | Finding and evidence | Required safe disposition |
|---|---|---|---|
| ER-01 | **Critical** | `rooftop_loader.py` fills absent source fields with defaults (including capacity, airflow, efficiency, sound and electrical values), infers maximum ESP from model text, and synthesizes multi-ESP airflow/cooling/input-power rows with fixed percentage formulas. `build_db.py` invokes the loader. The packaged database currently contains 14 rooftop models, 192 airflow points and 768 cooling rows. Source workbooks contain performance-related sheets (including `Fan_Performance`, `Blower_Airflow_Rows` and `Cooling_Capacity`), but the loader does not translate those sheets into the generated operating-point rows. | Do not present synthesized/defaulted rows as manufacturer performance. Trace source fields and either require source values, label them as estimates and exclude from verified selection, or obtain approved manufacturer tables. Do not invent replacements. |
| ER-02 | **Critical** | `main.py` defines `FRICTION_PER_METER`, fixed fitting/accessory in.w.g. values and application ESP presets. `calculate_esp()` multiplies length/counts by constants independent of airflow, dimensions and operating point. Unknown accessories contribute zero. `ESPDialog` labels the result ESP and permits applying it to the equipment-selection field. | Remove this estimator from the verified equipment-selection path unless all losses have explicit, traceable inputs. Missing/unknown components must block a verified result, not be treated as zero. |
| ER-03 | **High** | When HAP ESP is absent, `main.py` calls `suggest_esp_from_cfm()` and writes the result into the ESP field during HAP import and system switching. The value is subsequently consumed by equipment selection. | Preserve ESP as unavailable until supplied or derived from a complete, validated pressure path. Keep any user-entered estimate separately labelled and never promote it to verified. |
| ER-04 | **High** | `report_builder.py` uses `design_conditions.get('esp', 0.20)` for performance, sound and heating lookups; report/display code also has `0.20` fallbacks. This can turn absent ESP into a numeric operating point. | Reject or clearly report unknown operating pressure; do not silently substitute 0.20 in a design result. |
| ER-05 | **High** | Return network airflow is supported, but critical-path pressure and fixed-flow balancing explicitly reject return networks. Orchestration only computes pressure analysis and fan result for `SUPPLY`. | Implement and independently verify terminal-to-fan return paths before claiming complete return pressure analysis. Until then report return pressure as unsupported/unavailable. |
| ER-06 | **High** | Fitting applicability metadata (`reynolds_min/max`, aspect-ratio bounds and validity) is not applied to actual conditions or surfaced in the loss result. | Reject out-of-range coefficients or mark the result preliminary/unsupported; preserve validity and provenance in reports. |
| ER-07 | **High** | No dedicated independent benchmark ledger exists under `tests/engineering_benchmarks/`. Existing tests cover many contracts and formula examples, but a full independently derived set for supply/return pressure, fan boundaries, balancing and invalid/incomplete cases is not yet demonstrated. | Add separately computed benchmark fixtures with explicit equations, units, source basis and justified tolerances before claiming P0 completion. |
| ER-08 | **Medium** | The network model supports trees only; loops and multi-inlet junctions are rejected. Fixed-flow pressure balancing does not redistribute flow. | Keep these limitations explicit; do not claim loop-solving or complete automatic balancing. |
| ER-09 | **Medium** | Existing standards/source citations are collected in `docs/DUCT_DESIGN_ENGINE.md` and `docs/ASHRAE_ENGINEERING_BASIS.md`. This baseline has not independently checked licensed editions or every cited page against the full source. | Verify each normative claim against the exact edition/section/table before using it as acceptance authority. |
| ER-10 | **Critical** | `equipment_selection/engine.py` prefers airflow points at or above requested ESP, but falls back to the highest point below it when none is available. The legacy suitability check compares only `max_esp_inwg`, not the selected airflow point's ESP. `equipment_selection/compatibility.py` likewise checks maximum ESP but does not reject a selected airflow point below the required ESP. | Require a documented operating point at or above required ESP; reject a known lower point and report missing operating-point data as unavailable. A published maximum alone is not proof of airflow at that pressure. |

## Existing validation assets

Relevant suites include `tests/test_duct_design_engine.py`,
`tests/test_duct_network.py`, `tests/test_supply_return_network.py`,
`tests/test_critical_path_pressure.py`, `tests/test_pressure_balancing.py`,
`tests/test_fitting_dynamic_losses.py`, `tests/test_fan_static_pressure.py`,
`tests/test_runtime_integration_workflow.py`, and `tests/test_phase5_network_integration.py`.
These provide regressions for portions of the implementation. Passing the full
baseline suite does not resolve ER-01 through ER-07.

## First P0 investigation

Start with ER-01 through ER-04 and ER-10: prevent synthetic or defaulted
manufacturer performance and assumed ESP from entering equipment selection as
verified inputs, and require an operating point at the required pressure. The
missing manufacturer data and system-boundary choices must be recorded as
unavailable rather than replaced with assumed numerical values. After that,
add independent benchmark cases before changing the core sizing equations. No
calculation correction is approved by this baseline.

## Engineering status

**Not independently verified for professional design.** Current test success
is software regression evidence only. Final design decisions require a
qualified HVAC engineer to confirm project criteria, system boundaries,
manufacturer operating data, applicable local codes and licensed standards.
