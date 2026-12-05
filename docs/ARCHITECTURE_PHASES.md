# HVAC Duct DX Engineering Architecture

This document records the verified software and engineering boundaries of the eight development phases. A phase is marked implemented only for behavior directly covered by source inspection and executed tests; an implementation is not a claim of construction or commissioning compliance.

```mermaid
flowchart LR
  P1[1 Duct sizing] --> P2[2 Connected network]
  P2 --> P3[3 Critical path pressure]
  P3 --> P4[4 Balancing]
  P3 --> P5[5 Fitting/dynamic loss]
  P3 --> P6[6 Fan static pressure]
  CAD[8 DXF CAD import/mapping] --> P7[7 Supply/return network]
  P7 --> P3
  P7 --> OUT[Engineering results]
  P6 --> OUT
```

## Phase 1 — Duct sizing engine

`duct_design/engine.py` is a pure-Python segment sizing engine. Inputs are CFM, feet, inches, temperature in °C, absolute pressure in kPa, roughness in mm, and user-selected screening limits. It uses ideal-gas density, Sutherland viscosity, the Huebscher rectangular equivalent diameter, Reynolds number, Darcy friction factor (`64/Re` for laminar and Colebrook–White for turbulent flow), and Darcy–Weisbach pressure loss. Outputs retain inches water gauge, fpm, and CFM. `duct_design.target_friction` adds a separate target straight-friction search: it evaluates the configured rectangular grid through `evaluate_rectangular_duct()`, applies dimensions/aspect ratio/maximum velocity constraints, and ranks by absolute deviation from the requested target with deterministic area/aspect/width/height tie-breakers. The target is not treated as the existing maximum-friction constraint, and fitting losses do not affect target ranking. It is a preliminary section-sizing tool: it does not claim SMACNA construction compliance or a complete system pressure requirement.

## Phase 2 — Connected duct network

`duct_design/network/` models nodes, directed segments, terminal demands, and deterministic rooted-tree topology. Supply edges run source-to-terminal. Validation rejects duplicate IDs, unknown references, cycles, disconnected nodes, invalid roles, missing terminal demands, negative/non-finite values, and bad dimensions. Reverse topological aggregation enforces terminal-demand mass conservation and passes calculated flow to the existing sizing engine; it does not duplicate sizing equations.

## Phase 3 — Critical path pressure analysis

The integrated `duct_design.network.pressure_analysis` package analyzes validated SUPPLY terminal paths using existing segment sizing results. It sums each segment's `total_modeled_loss_inwg` once, reports straight/fitting components without double-counting, selects the maximum-loss path deterministically, and rejects missing/invalid values. RETURN critical-path semantics remain unsupported. This is modeled duct-path loss, not complete FESP.

## Phase 4 — Duct pressure balancing

`duct_design.network.analyze_pressure_balancing()` consumes the existing SUPPLY critical-path analysis and reports the additional modeled loss needed on each lower-loss path to match the critical path at the prescribed design flows. This is a fixed-flow balancing requirement calculation, not a damper sizing/setting method: it does not redistribute airflow, solve changed system resistance, or model iterative field balancing. RETURN balancing remains unsupported.

## Phase 5 — Fitting and dynamic loss engine

The integrated `duct_design.fitting` package provides typed fitting metadata and calculates `ΔP = K × ρ × Vref² / 2` with explicit reference-velocity conventions, validation, and an adapter that prevents double-counting against existing segment fitting loss. It does not bundle an authoritative coefficient database or infer geometry-specific K values; coefficients remain externally supplied and traceable.

## Phase 6 — Fan static pressure calculation

The integrated `duct_design.fan` package provides a traceable preliminary pressure budget, unit conversions, component provenance, and a critical-path adapter. It explicitly reports incomplete/missing inputs and distinguishes internal from external boundaries. It does not claim authoritative manufacturer FESP selection or replace complete equipment/system boundary verification.

## Phase 7 — Supply and return network engine

Supply behavior remains source-rooted and supports multi-level branching, terminal-demand aggregation, deterministic ordering, flow conservation, sizing integration, and explicit mismatch diagnostics. Return behavior is now explicit when `sink_node_id` is supplied (or the historical source field identifies an `END` sink): edges must point from return grilles through branches toward the equipment sink. The implementation normalizes this graph for the existing rooted-tree solver, then maps segment endpoints and terminal paths back to physical return direction. Return and supply values are independent network instances; no equality assumption is introduced. The result preserves segment losses but reports network pressure as not calculated.

A legacy source-rooted `RETURN` object remains accepted for compatibility with the Phase 2 API and existing regression fixtures. New engineering models should always use an explicit sink and physically directed edges; the compatibility form is not evidence of reverse-flow correctness.

## Phase 8 — CAD integration

`duct_design/cad/` implements a DXF-only pipeline: file extension/size validation, `ezdxf` parsing, unit normalization, stable source handles, layer/entity inspection, supported LINE/LWPOLYLINE/POLYLINE/ARC/CIRCLE/INSERT/TEXT/MTEXT extraction, unsupported-entity diagnostics, duplicate/zero-length checks, conservative layer suggestions, explicit manual layer mapping, CAD-to-network conversion, and DXF export to a separate file. Geometry is not silently converted into engineering objects: only user-confirmed duct layers and explicit terminal mappings are accepted. Segment direction is not inferred from proximity; it must be authored in the mapping (source-to-terminal for supply and grille-to-sink for return).

The `CadIntegrationPage` is registered as the `CAD Import` page in the existing `ui_shell.py` nine-page navigation. It provides import, layer listing, and validation summary using the pure-Python pipeline. The existing application legacy room-designer and schedule-export screens are preserved; no duplicate drawing editor was introduced. Native DWG parsing is not claimed. Use a reviewed DWG-to-DXF conversion workflow when needed.

## Units and validation boundaries

Network flows are CFM, segment lengths are feet, dimensions are inches, `fitting_k` is unitless, and existing pressure outputs are inches water gauge. CAD coordinates are normalized to the requested target unit; unitless drawings are left unscaled and require explicit user confirmation before engineering use. Endpoint tolerance is configurable. A visually touching entity is not treated as connected unless its endpoints fall within the configured tolerance and the mapping is validated.

## Verification

The Phase 2 network regression suite executes independently of input ordering. Phase 7 tests cover physical return direction, shared return flow, terminal roles, and conservation. Phase 8 tests create representative DXF fixtures and verify units, entity kinds, layers, geometry diagnostics, manual mapping, return-network conversion, and import/export round-trip. The full repository quality commands and their final counts are recorded in the engineering audit report generated for the implementation branch.

The Phase 3 engineering-validation audit preserves the shared rectangular
evaluator and adds deterministic tests for constraint-mode regression,
target-friction independence from the maximum-friction option, air-property
response to temperature and pressure, invalid dimension limits, and size-grid
boundaries. The calculation assumptions and external HVAC references are
documented in `docs/DUCT_DESIGN_ENGINE.md`; this audit does not claim SMACNA
construction or commissioning compliance.
