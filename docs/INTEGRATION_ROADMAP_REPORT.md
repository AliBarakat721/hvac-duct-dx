# HVAC DUCT DX — Integration Review & Engineering Roadmap Report

Date of record: current session. All SHAs, CI runs, and test counts below were
observed directly from `git` and `gh`, not inferred.

---

## PART 0 — Repository and PR audit

### Baseline at start

| Ref | SHA | Notes |
|---|---|---|
| `origin/main` | `c37dfc9956ef5412e38367c22744462b00dc8d54` | Phase 1 baseline, matched the reported value |
| `feature/phase-2-hap-room-engineering` | `64e1d83a92b04d57f2daaf57054789e286e9a169` | 2 commits on `c37dfc9`, matched |
| `feature/phase-3-equipment-selection-integration` | `dbf01daac038bd45ecb979df1e029c003f537f13` | 1 commit on `c37dfc9`, matched |
| `feature/phase-3.1-engineering-contracts-adapters` | `24a9b7bd9ea45d99d7ae2e6207cd224fbaa0fc48` | **undisclosed**: 1 commit on `64e1d83`, i.e. branched from Phase 2, not Phase 3 |

### Pull requests

| PR | Base | Head | State | Mergeability | CI |
|---|---|---|---|---|---|
| #24 Phase 2 | `main` | `64e1d83` | OPEN → **MERGED** | CLEAN | 3.11 pass, 3.12 pass (run 47522410925) |
| #25 Phase 3 | `main` | `dbf01da` | OPEN | CLEAN | 3.11 pass, 3.12 pass (run 47523176644) |
| #26 Phase 3.1 | `feature/phase-2-hap-room-engineering` | `24a9b7b` | OPEN | CLEAN | **none reported** |

### Findings

- Only Phase 2 and Phase 3 had unique work on `main`'s tip; Phase 3.1 was stacked
  on Phase 2, so its diff versus `main` also contained Phase 2.
- Pre-merge conflict probe (`git merge-tree --write-tree`): Phase 2→`main` clean,
  Phase 3→`main` clean, Phase 2+Phase 3 conflicted in `project_persistence.py`
  only (both added a restore helper and an `__all__` entry at the same location).
- No duplicated implementations were found between Phase 2 and Phase 3: Phase 3
  consumed Phase 2 through a narrow protocol, not a copy.
- PR #26 had no CI because its base branch was not a protected/CI-triggering
  branch and the workflow is `pull_request` against `main`.

---

## PART 1 — Integrate PR #24 into `main`

**Gate result: PASSED. Merged.**

Reviewed before merging:

- `room_engineering/models.py`: frozen `EngineeringValue` with raw value/unit,
  source report/section/line and state; `RoomEngineeringResult.to_dict()` emits
  `contract: "room-engineering/v1"` plus a units map and round-trips via
  `from_dict()`.
- Canonical SI throughout (m², m³, m, W, m³/s, °C); `hap/normalization.py`
  provides `parse_number` (extracted/missing/invalid) and `convert` for
  area/volume/airflow/load/temperature/pressure.
- `matching.py`: deterministic confirmed → stable ID → normalized exact name;
  no positional matching.
- `validation.py`: ERROR for missing IDs, non-positive geometry, negative values,
  unit mismatch, inconsistent cooling load; WARNING for missing total cooling and
  missing supply airflow; `DUPLICATE_ROOM_ID` at result level.
- `calculations.py`: latent load derived only from valid total + sensible.
- `project_persistence.py`: validates the contract id and array shapes; additive
  under `engineering_data.room_engineering`; legacy projects unaffected.
- `main.py`: rollback path verified safe (`engineering_data` is present in the
  saved `previous` snapshot, so no `KeyError`).

Verification performed in an isolated worktree (the Phase 3 branch was never
disturbed):

| Check | Result |
|---|---|
| Phase 2 focused tests | 6 passed |
| Full suite 3.11 | 512 passed (17.67 s) |
| Full suite 3.12 | 512 passed (23.82 s) |
| Ruff / compileall | clean / exit 0 |
| Wheel + sdist | built; all 6 `room_engineering/*.py`, `hap/normalization.py`, shipped DB present |
| Clean install (`--no-deps --target`) | `room_engineering`, `hap.normalization`, `equipment_selection`, `catalog` import; `convert(1000,'CFM','airflow') = 0.47194745`; `convert(10,'MBH','load') = 2930.7107`; Qt-free |
| SQLite integrity | `integrity_check` ok, `foreign_key_check` `[]`, registry consistency `[]` |

Merge: `gh pr merge 24 --merge`.
**`main` = `20fd3e4e9f3e11aff8596ff61712d6d9157a12e8`.** CI on `main`:
**success** (run 47524499147).

### Known Phase 2 limitation (documented, not blocking)

`room_engineering/integration.py::_value()` has a defensive fallback that labels a
value with the target SI unit if `convert` raises. Tracing
`StructuredHAPParser._normalize` shows every quantity returns a unit `convert`
accepts (`Btu/hr`, `CFM`, `in.wg`, `m²`, `ratio`), so the branch is unreachable
with real parser output. Left unchanged to avoid touching verified Phase 2 code.

---

## PART 2 — Align PR #25 with the official Phase 2 contract

**Branch:** `feature/phase-3-equipment-selection-integration`
**Base:** `main` · **Starting SHA:** `dbf01da` · **Final SHA:** `31b7ff0e267ae8982f9d0bf66dd37e633fe9ff69`
**Status:** OPEN, `CLEAN`, CI green, **not merged** (per instruction).

### Commits (logically separated)

1. `d6f4f30` — merge of `origin/main`; the only conflict was
   `project_persistence.py`, resolved by keeping **both** `restore_room_engineering`
   and `restore_selections`, both exported, both validation blocks intact.
2. `31b7ff0` — the Phase 2 adapter work.

### Files

| File | Change | Justification |
|---|---|---|
| `equipment_selection/room_adapter.py` | added (312 lines) | explicit Phase 2 → Phase 3 mapping; the only translation boundary |
| `equipment_selection/requirements.py` | modified | `EquipmentRequirement.provenance` (additive, default `{}`); `requirement_from_room(provenance=...)` keyword-only |
| `equipment_selection/__init__.py` | modified | export 9 adapter names |
| `main.py` | modified | prefer official Phase 2 rooms, legacy mapping only as documented fallback |
| `tests/test_phase3_phase2_integration.py` | added (14 tests) | real `RoomEngineeringResult` instances |
| `tests/test_phase3_app_integration.py` | modified (+2 tests) | application-level Phase 2 payload |

### Engineering behaviour

- SI → catalog conversion with named constants: `BTUH_PER_W = 3.412141633`,
  `CFM_PER_M3_S = 1/0.00047194745`.
- Missing value → `None`, never `0`; provenance records `{"present": False}`; the
  requirement becomes `INCOMPLETE` and yields no candidates.
- Per-value provenance: SI value/unit, raw value/unit, source report/section/line,
  parser state, conversion factor, resulting catalog value/unit.
- Legacy mapping objects raise `TypeError`; unsupported persisted contracts raise
  `ValueError`. No duck-typed acceptance.
- `EquipmentRequirement` stays equipment-specific; `RoomEngineeringResult` stays
  the only canonical room model.

### API changes (intentional, documented in the PR)

1. `EquipmentRequirement.provenance` added (optional, default empty).
2. `requirement_from_room(..., provenance=...)` added (keyword-only).
3. New module `equipment_selection.room_adapter` with 9 exports.
4. `main.py` room-source preference.

No Phase 3 selection logic, `SelectionPolicy`, ranking, or persistence semantics
changed; all 68 pre-existing Phase 3 tests pass unmodified.

### Verification

- **589 passed** on 3.11 and **589 passed** on 3.12 (was 567).
- Ruff clean, compileall clean.
- CI run **47525033287**: `test (3.11)` pass 1m47s, `test (3.12)` pass 1m9s.

---

## PART 3 — Phase 3.1 (re-scoped review and hardening)

**Branch:** `feature/phase-3.1-engineering-contracts-adapters`
**Base:** retargeted from `feature/phase-2-hap-room-engineering` to **`main`**
**Starting SHA:** `24a9b7b` · **Final SHA:** `6aec9d10152aa073ec6b1be0d40e3381384ca424`
**Status:** OPEN, `CLEAN`, CI green, **not merged**.

Phase 3.1 already existed as PR #26. It was reviewed against the brief rather
than rebuilt. All six required contracts are present
(`DuctDesignProject`, `DuctDesignRoomInput`, `DuctTerminalInput`,
`DuctDesignOptions`, `DuctDesignDiagnostic`, `DuctDesignResult`) plus
`DuctDesignValue`, and none duplicate `RoomEngineeringResult` or
`EquipmentRequirement`.

### Defects found and fixed

| # | Defect | Fix |
|---|---|---|
| 1 | `invalid_override` reported twice (`validate_project` starts from `project.diagnostics`, which the adapter then re-appended) | validate a diagnostic-free project copy and combine once |
| 2 | any Phase 2 source other than `hap_report`/`calculated` silently became `USER_INPUT` | explicit source table; unknown source → `unknown_value_source` ERROR and the value is dropped |
| 3 | a non-override `ValueError` re-ran `_room_input(room, {})` and could raise again | override errors handled per field; the room always builds with imported values |
| 4 | duck-typed on `.rooms`/`.source_report`, so a legacy wrapper would be accepted | requires a real `room_engineering.models.RoomEngineeringResult` |

Also: overrides must supply both `value` and `unit`; `DuctDesignOptions` gained
unit-bearing optional fields (`default_friction_rate_pa_per_m`,
`default_max_velocity_m_s`, `terminal_airflow_tolerance_ratio`, `None` = no
assumption); zero terminal airflow is `zero_terminal_airflow` and terminal
diagnostics now carry `terminal_id`.

### Files

`duct_design/contracts/adapter.py`, `models.py`, `validation.py` (modified),
`docs/DUCT_DESIGN_CONTRACTS.md` (updated), `tests/test_phase31_contracts.py`
(+7 tests, 16 total). No new contract surface.

### Verification

- **16 passed** focused; **528 passed** full suite on 3.11 and 3.12.
- Ruff clean, compileall clean.
- CI run **47525450334**: `test (3.11)` pass 1m44s, `test (3.12)` pass 1m38s.
- This was the first CI run the branch ever had (base retarget fixed that).

### Compliance summary

Explicit units, stable identities, source provenance, explicit
imported/override/effective values with reason and revision, no implicit
incompatible-unit conversion, no even airflow distribution, no airflow from
cooling load, no assumed terminal airflow, structured diagnostics with severity
and source object, `calculation_status = not_run` separate from validation, and
additive persistence under `engineering_data.duct_design`. Qt-independent.

---

## PART 4 — Phase 4: Duct Network Engineering (first verified increment)

**Branch:** `feature/phase-4-duct-network-integration` (stacked on Phase 3.1)
**Base:** `feature/phase-3.1-engineering-contracts-adapters`
**Starting SHA:** `6aec9d1` · **Final SHA:** `6619e63c1a89d43349dd7cec4771177a4269caad`
**Status:** pushed, **no PR opened** (mission forbids additional PRs without
authorization). Must not be merged before PR #25 and PR #26.

### Pre-gate

All conditions met; see `docs/PHASE4_ARCHITECTURE.md` §1 for the evidence table.
Critically, `main` already contains a complete imperial duct engine
(`duct_design/engine.py`, `network/`, `pressure_analysis.py`, `balancing.py`,
`fan/`, `fitting/`, `target_friction.py`). Phase 4 therefore **reuses** those
engines and adds only the missing SI↔imperial + topology bridge. No engine was
duplicated.

### New files

| File | Purpose |
|---|---|
| `duct_design/integration/units.py` | explicit, documented SI↔imperial factors; non-finite input raises |
| `duct_design/integration/topology_spec.py` | `NetworkSpec`, `NodeSpec`, `SegmentSpec`, `TerminalSpec`; topology is explicit input |
| `duct_design/integration/network_builder.py` | `build_duct_network`; validation, explicit airflow resolution, no fabrication |
| `duct_design/integration/pipeline.py` | `design_network` / `summarize`; orchestrates the existing engines |
| `duct_design/integration/__init__.py` | public surface |
| `tests/test_phase4_network_integration.py` | 12 tests |
| `docs/PHASE4_ARCHITECTURE.md` | pre-gate evidence, reuse map, limitations |

### Behaviour

- Single conversion boundary: `1 m³/s = 1/0.00047194745 CFM`,
  `1 ft = 0.3048 m`, `1 in.w.g. = 249.08891 Pa`, `Pa/m → in.w.g./100 ft`.
- Terminal airflow comes only from the specification or an explicit Phase 3.1
  `DuctTerminalInput`; never split from room airflow, never derived from load.
- Room/terminal mismatch is a WARNING and is not corrected.
- Missing required values → errors and **no network**, not a partial network.
- `calculate_duct_network` and `analyze_critical_path` are called unchanged;
  pressure analysis is limited to SUPPLY networks, matching the analyser's
  verified semantics.

### Verification

- **12 passed** focused; **540 passed** full suite on 3.11 and 3.12; Ruff clean.
- Wheel build: `duct_design/contracts/*`, `duct_design/integration/*`,
  `duct_design/network/*`, `room_engineering/*` all present (103 files).
- Clean install (`--no-deps --target`): `duct_design.integration`,
  `duct_design.contracts`, `room_engineering`, `hap.normalization` import;
  `m3s_to_cfm(1.0) = 2118.879973`; **no `PySide6` in `sys.modules`**.

---

## PART 5 — Testing, CI, and release quality

| Stage | 3.11 | 3.12 | Ruff | Compile | Packaging | Clean install | Qt-free |
|---|---|---|---|---|---|---|---|
| Phase 2 (merged) | 512 | 512 | pass | pass | pass | pass | pass |
| Phase 3 (PR #25) | 589 | 589 | pass | pass | pass | pass | pass |
| Phase 3.1 (PR #26) | 528 | 528 | pass | pass | pass | pass | pass |
| Phase 4 (branch) | 540 | 540 | pass | pass | pass | pass | pass |
| **All combined** | **617** | — | — | — | — | — | — |

No test was reduced, skipped, or removed to make CI pass. Every count above is
higher than the layer it builds on.

### Combined-tree verification

A throwaway worktree merged `main` + PR #25 + PR #26 + Phase 4 and ran the whole
suite: **617 passed**. The only conflict across all four layers was again
`project_persistence.py`, resolved by keeping both restore helpers — the same
resolution already committed on the Phase 3 branch. This proves the layers
compose without duplicated models or engines.

---

## PART 6 — Acceptance criteria

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | Phase 2 safely in `main` | **PASS** | `main` = `20fd3e4`, CI 47524499147 success |
| 2 | Phase 3 uses real `RoomEngineeringResult` | **PASS** | `room_adapter` + strict `TypeError`; 14 real-model tests |
| 3 | Phase 3 behaviour intact | **PASS** | 68 pre-existing tests unmodified; 589 total |
| 4 | No duplicated canonical room model | **PASS** | adapter reads Phase 2; `EquipmentRequirement` is equipment-specific; Phase 3.1 rejects non-Phase-2 objects |
| 5 | Phase 3.1 only genuinely required contracts | **PASS** | 6 required contracts + value type; no solver, no second room model |
| 6 | Persistence preserves all layers | **PASS** | `room_engineering`, `selections`, `duct_design` coexist; legacy projects load |
| 7 | Phase 4 consumes stable room/equipment/duct contracts | **PASS** | `build_duct_network` + `design_network` over `DuctDesignProject` |
| 8 | Engineering core Qt-independent | **PASS** | subprocess check: no `PySide6` in `sys.modules` |
| 9 | 3.11 and 3.12 suites pass | **PASS** | 512 / 589 / 528 / 540 per layer |
| 10 | Packaging + clean install pass | **PASS** | wheel contents + `--no-deps --target` imports |
| 11 | Remaining limitations documented | **PASS** | Phase 2 §limitation, `DUCT_DESIGN_CONTRACTS.md`, `PHASE4_ARCHITECTURE.md` §4 |

---

## Remaining work

1. **Review and merge PR #25** (authorization required). It is green and clean.
2. **Review and merge PR #26** (authorization required). It is green, clean, and
   now based on `main`.
3. **Open a PR for Phase 4** once #25 and #26 are in `main` (authorization
   required), rebasing the branch onto the merged baseline.
4. Wire `analyze_pressure_balancing` and the fan pressure budget into
   `design_network` with an explicit equipment/ESP boundary from Phase 3.
5. Add return-network pressure analysis once its semantics are verified.
6. Persist `NetworkDesignResult` additively under
   `engineering_data.duct_network`.
7. Decide whether the two `DuctDesignOptions` types (contract assumptions vs
   sizing criteria) should be renamed to remove the collision.

## Engineering assumptions and sources

- SI canonical units come from the Phase 2 contract (`room-engineering/v1`).
- Conversion factors: `1 CFM = 0.00047194745 m³/s` (exact), `1 ft = 0.3048 m`
  (exact), `1 in.w.g. = 249.08891 Pa` at 4 °C reference water density.
- No safety factor, diversity factor, or airflow-per-area rule was introduced at
  any layer. Missing data is reported, never estimated.
- Equipment catalog data remains Phase 1's verified SQLite registry; no new
  catalog was created.
