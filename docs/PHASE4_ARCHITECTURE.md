# Phase 4 — Duct Network Engineering: Pre-Gate and Architecture

## 1. Pre-gate verification

Phase 4 may only start once the preceding layers are stable. Status at the time
of this branch:

| Pre-gate condition | Evidence | Status |
|---|---|---|
| Phase 2 room engineering is in `main` | `main` = `20fd3e4` (merge of PR #24), CI run 47524499147 success | PASS |
| Phase 3 consumes the official Phase 2 contract | PR #25 head `31b7ff0`, `room_adapter` over `room-engineering/v1`, CI 47525033287 both jobs pass | PASS (branch, not merged) |
| Selection and persistence work end to end | 589 tests on 3.11/3.12 in PR #25, including confirm + revalidate + reload | PASS |
| Phase 3.1 contracts are stable | PR #26 head `6aec9d1`, `duct-design/v1`, CI 47525450334 both jobs pass | PASS (branch, not merged) |
| Existing duct/network/pressure code inspected | see §2 | PASS |
| Reusable engines identified | see §2 | PASS |
| No duplicate engine required | see §3 | PASS |

Phase 4 is therefore stacked on `feature/phase-3.1-engineering-contracts-adapters`
because the contract it consumes is not yet merged. It must not be merged before
PR #25 and PR #26.

## 2. Existing implementations found in `main`

The repository already contains a complete imperial duct engine. Phase 4 reuses
it; it does not replace it.

| Module | Responsibility | Reused by Phase 4 |
|---|---|---|
| `duct_design/engine.py` | Rectangular sizing, Darcy/Colebrook friction, velocity, equivalent diameter | yes (`SizingOptions`, `DuctSizingResult`) |
| `duct_design/target_friction.py` | Target-friction dimension search | no (not needed by the first increment) |
| `duct_design/network/models.py` | `DuctNetwork`, `DuctNode`, `DuctNetworkSegment`, `DuctTerminal`, result models | yes (target model) |
| `duct_design/network/topology.py` | Rooted-tree validation and ordering | yes (indirectly) |
| `duct_design/network/flow_solver.py` | Downstream demand propagation | yes (indirectly) |
| `duct_design/network/network_engine.py` | `calculate_duct_network` orchestration | yes |
| `duct_design/network/pressure_analysis.py` | Critical-path pressure analysis | yes |
| `duct_design/network/balancing.py` | Fixed-flow balancing requirement | available, not wired yet |
| `duct_design/fan/engine.py` | Fan pressure budget | available, not wired yet |
| `duct_design/fitting/engine.py` | Fitting loss | available via segment `fitting_k` |

Unit systems differ: the Phase 2/3.1 contracts are SI (m, m³/s, Pa, m/s); the
engines are imperial (ft, CFM, in.w.g., fpm). That gap is the actual Phase 4
integration problem.

## 3. Architecture of the first increment

```
room_engineering.RoomEngineeringResult        (Phase 2, SI)
        │  duct_design.contracts.adapt_room_engineering_result
        ▼
duct_design.contracts.DuctDesignProject       (Phase 3.1, SI, calculation_status = not_run)
        │  + duct_design.integration.NetworkSpec   (explicit topology, SI)
        ▼
duct_design.integration.build_duct_network
        │  single SI → imperial conversion boundary
        ▼
duct_design.network.DuctNetwork               (existing imperial model)
        │  calculate_duct_network  (existing)
        │  analyze_critical_path   (existing, SUPPLY only)
        ▼
duct_design.integration.NetworkDesignResult
```

New modules, all Qt-independent:

- `duct_design/integration/units.py` — explicit, documented SI↔imperial factors
  (`1 m³/s = 1/0.00047194745 CFM`, `1 ft = 0.3048 m`, `1 in.w.g. = 249.08891 Pa`).
  Non-finite input raises; no rounding rule of thumb.
- `duct_design/integration/topology_spec.py` — `NetworkSpec`, `NodeSpec`,
  `SegmentSpec`, `TerminalSpec`. Topology is stated by the caller. Nothing is
  inferred from room count, room position, or cooling load.
- `duct_design/integration/network_builder.py` — `build_duct_network`. Validates
  identity and references, resolves terminal airflow only from an explicit
  specification value or an explicit Phase 3.1 `DuctTerminalInput`, reports
  room/terminal airflow mismatches without correcting them, and returns **no
  network** when a required value is missing.
- `duct_design/integration/pipeline.py` — `design_network` and `summarize`.
  Orchestrates the existing engines and maps their diagnostics into the Phase 3.1
  `DuctDesignDiagnostic` shape.

### Engineering rules honoured

- Terminal airflow is never split from room airflow and never derived from
  cooling load.
- A room/terminal mismatch is a WARNING; the contract does not rebalance.
- Missing terminal airflow is an ERROR and blocks calculation.
- `validation_status` and `calculation_status` are separate; a passing validation
  is not engineering approval.
- Pressure analysis runs only for SUPPLY networks, matching the verified
  semantics of `analyze_critical_path`.
- Every diagnostic carries a code, severity, and the room/terminal it refers to.

## 4. Known limitations

- Topology is an input, not a generator. No automatic routing or trunk
  optimisation.
- Return networks are built and sized but not pressure-analysed (the existing
  analyser is supply-only).
- Fan pressure and balancing engines are available but not yet wired into the
  pipeline; they need an explicit equipment boundary decision.
- Section dimensions entered in metres are converted to inches; the sizing engine
  may still choose different dimensions when none are supplied.
- The Phase 3.1 `DuctDesignOptions` (contract assumptions) and
  `duct_design.engine.DuctDesignOptions` (sizing criteria) are distinct types with
  the same name in different modules. The pipeline takes the sizing type
  explicitly; no implicit conversion exists.

## 5. Next increments

1. Wire `analyze_pressure_balancing` for multi-terminal balancing requirements.
2. Wire `duct_design.fan` with an explicit equipment/ESP boundary from Phase 3.
3. Add return-network pressure analysis once its semantics are verified.
4. Persist `NetworkDesignResult` additively under
   `engineering_data.duct_network`, alongside `room_engineering` and
   `duct_design`.
