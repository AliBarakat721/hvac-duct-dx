# P6.2 — System-Level Fan Pressure Budget & Engineering Acceptance

## Scope boundary

P6.2 is a new increment based on `main` after merged P6.1. It does not reopen,
rewrite, or expand P6.1 spatial routing, CAD export, route iteration, or fitting
schedule behavior. P6.1 remains a bounded plan-view routing capability.

P6.2 addresses the remaining system-level pressure evidence and acceptance
contract. It must not turn a preliminary/modelled calculation into a verified
fan selection unless all required source evidence and boundaries are present.

## Initial repository findings

- `duct_design.fan` already has typed pressure contributions, unit conversion,
  velocity-pressure calculations, explicit internal/external classifications,
  and preliminary/incomplete statuses.
- `pressure_path_from_critical_path()` adapts a single critical path and
  currently depends on the critical-path analyzer.
- `duct_design.network.pressure_analysis` currently rejects RETURN paths
  unless explicit terminal-to-fan direction and a configured fan sink are
  supported by the network topology contract.
- The orchestrator currently needs a verified system-level assembly path for
  supply and return networks, terminal association, and fan boundary evidence.
- The existing fan engine already selects the highest-loss path on each
  SUPPLY/RETURN side instead of summing every parallel branch. However, its
  COMPLETE result combines the two side maxima without a canonical physical
  terminal/circuit pairing contract. P6.2 must verify when those side maxima
  form one valid series circuit and when system topology requires another
  pairing rule; unrelated terminal branches must never be combined.
- Existing component boundary labels alone do not prove that the inventory is
  complete. Manufacturer maximum ESP is not a verified airflow operating point.

## P6.2 work packages

### P6.2-A — Directed supply and return critical paths

1. Implement and validate directed terminal-to-fan return pressure paths using
   explicit return fan sink identity and topology; reject ambiguous or reversed
   topology rather than guessing.
2. Preserve per-terminal path identities, ordered segment IDs, actual segment
   airflow, terminal pressure loss, and source provenance.
3. Reconcile supply and return terminal/room identities through canonical
   project relationships. Never pair unrelated terminals by list order or
   nearest geometry.
4. Determine the governing system path from physically valid series-path
   combinations. Parallel branches are alternatives, not additive losses.
5. Keep missing terminal pressure loss, unsupported fittings, and stale sizing
   evidence as incomplete/blocked states.

### P6.2-B — Complete fan-boundary inventory

1. Define explicit fan inlet/outlet reference planes and the equipment boundary
   configuration (draw-through/blow-through or equivalent documented topology).
2. Model each pressure component exactly once: external duct, fittings,
   terminals, filters, coils, dampers, louvers, attenuators, accessories, and
   other declared components as applicable.
3. Classify each component as internal or external to the declared fan/equipment
   boundary, with source, catalog identity/version or measurement reference,
   airflow basis, units, and provenance.
4. Validate inventory coverage against required component classes for the
   selected equipment configuration. A boolean supplied by the caller alone
   must not establish completeness.
5. Prevent double counting between network sizing losses, typed fitting losses,
   equipment-internal losses, and externally mounted accessories.

### P6.2-B — Complete fan-boundary inventory

**P6.2-B implementation increment (typed contract):** `duct_design.fan.boundary`
now defines immutable `FanBoundaryInventory`, `FanBoundaryInventoryItem`,
`FanEquipmentArrangement`, and explicit `INSTALLED` / `NOT_INSTALLED` /
`UNKNOWN` dispositions. Every equipment-side component class must be reviewed
explicitly; an empty component list is valid only when all classes are explicitly
declared reviewed and absent.

Installed components must map to exactly one pressure contribution and match
its component type, internal/external classification, airflow, source reference,
and source revision. Missing, duplicated, unknown, undeclared, or mismatched
items fail closed. `PressureContribution` and `PressureBudgetLine` now preserve
source reference and revision in the calculation trace.

The follow-on integration now exposes a dedicated Qt Fan Boundary JSON
editor, persists/restores its content with project data, and passes its typed
inventory plus source-backed equipment contributions through the
`EngineeringWorkflowController` into the orchestrator and the fan-pressure
engine. The fan-pressure engine independently validates the inventory against
the selected fan ID, reference planes, and actual pressure-path contributions;
direct engine callers cannot bypass this gate. Missing or invalid inventory
produces an `INCOMPLETE` Fan Pressure status and suppresses total/external-static
pressure outputs.
The legacy caller-supplied `known_components_complete` Boolean is ignored
when parsing workflow JSON and cannot authorize Fan Pressure. A focused
integration test proves that setting the legacy Boolean to true without a
validated inventory remains blocked.

### P6.2-C — Fan pressure calculation semantics

1. Establish reviewed equations and reference planes for fan total pressure,
   fan static pressure, and fan external static pressure (FESP), with explicit
   inlet/outlet velocity-pressure treatment and consistent density/airflow.
2. Normalize all pressure contributions to in.w.g. while preserving original
   values and units in the trace.
3. Keep component pressure losses at their actual airflow; do not compare or
   sum values from incompatible operating points without an explicit validated
   conversion/model.
4. Separate calculated, manufacturer-rated, and measured values. Preserve
   uncertainty and operating-point validity.
5. Keep FESP non-authoritative unless the fan boundary, component inventory,
   pressure reference planes, and required operating-point evidence are complete.

### P6.2-D — Engineering acceptance and equipment handoff

1. Compare required system pressure against a manufacturer-verified fan
   operating point at the required design airflow—not a maximum ESP field or
   interpolated/synthesized placeholder.
2. Verify fan airflow, pressure, speed/configuration, density basis, and
   applicable catalog operating range.
3. Produce explicit PASS / FAIL / UNVERIFIED outcomes with reason codes and
   traceable evidence. Missing data must be UNVERIFIED, never zero or PASS.
4. Preserve separate statuses for duct-path screening, modeled system budget,
   manufacturer operating-point verification, and final engineering acceptance.
5. Export a reviewable pressure schedule showing every included/excluded
   component, boundary classification, pressure contribution, source, and
   unresolved item.

## Mandatory engineering invariants

- Do not sum pressure losses from parallel terminal paths as if they were
  series components.
- Do not add supply and return maxima from unrelated terminal branches unless
  the physical system topology proves that they form one complete air circuit.
- Do not double count segment aggregate fitting K and typed fitting records.
- Do not substitute missing filter/coil/damper/terminal/fitting losses with zero.
- Do not treat maximum ESP as a fan operating point at design airflow.
- Do not claim FESP from an incomplete or caller-asserted component inventory.
- Do not use P6.1 route geometry as evidence of elevations, 3D coordination,
  fabrication details, or construction approval.
- Stale fingerprints, ambiguous topology, invalid units, non-finite values,
  mismatched airflow/density, and missing provenance must fail closed.

## Verification and acceptance gates

P6.2 is not complete until all of the following are demonstrated:

1. Independent hand-calculated benchmark fixtures for supply-only, return-only,
   complete series circuit, parallel terminal branches, unequal terminal
   airflows, and mixed internal/external equipment components.
2. Tests proving that parallel branch losses are selected/combined correctly
   and never blindly summed.
3. Return-path direction, fan-sink, topology, and terminal identity tests.
4. Component inventory completeness tests for missing, duplicated,
   misclassified, and stale components.
5. Unit conversion, density, velocity pressure, and fan pressure equation tests
   against independently calculated references with justified tolerances.
6. Manufacturer operating-point tests for exact, interpolated-if-authorized,
   out-of-range, mismatched-airflow, and missing evidence cases.
7. End-to-end project workflow tests from canonical supply/return networks
   through pressure budget, report/export, and acceptance status.
8. Python 3.11 and 3.12 CI, Ruff, package build/import checks, and full test suite
   on the exact PR head.

No acceptance claim is permitted solely because CI passes. Engineering
acceptance requires the independent benchmarks, explicit source evidence, and
all completeness gates above.

## Recommended implementation order

1. Audit and correct pressure-path series/parallel semantics before expanding
   the fan calculation API.
2. Complete directed return critical-path analysis and canonical terminal
   pairing.
3. Introduce a typed fan-system boundary/inventory model and validation.
4. Integrate the complete path and component inventory into the existing fan
   engine without duplicating engineering formulas.
5. Implement manufacturer operating-point verification and acceptance states.
6. Add reports, UI diagnostics, independent benchmarks, and end-to-end tests.

## Explicitly deferred

P6.2 does not include P6.1 routing redesign, 3D/vertical routing, Revit or
Navisworks coordination, fabrication-ready fittings, automatic discovery of
all building obstacles, global route optimization, or construction approval.
