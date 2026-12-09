# Phase 4 (P4) — Equipment, Airflow, Diffuser, Return & Duct Integration Report

**Repository:** `hvac-duct-dx-work`  
**Branch:** `feature/unified-hvac-project`  
**Base Commit:** `2f9902f` (`feat(p3): persist and validate unified dependency state`)  
**Status:** **Completed & Verified (P4.1–P4.4 + RT-01 Resolution + Two-Process E2E + Quality Gates)**

---

## 1. Architectural Compliance

P4 connects the upstream HAP / room engineering workflow through equipment selection, multi-room airflow allocation, diffuser selection, independent return air terminals, duct network calculation, reporting, and persistence while reusing all existing authoritative subsystems:

- **Canonical Room Registry:** Reused `integration.project_room_service.ProjectRoomService` without introducing a parallel room store.
- **Entity & Component Identity:** Reused `entity_identity` (`ensure_indoor_unit_ids`, `new_entity_id`) and `project_components` (`OutdoorUnitPlacement`, `normalize_project_components`).
- **Relationship Registry:** Reused `integration.project_relationships.ProjectRelationshipRegistry` (`ROOM_INDOOR_UNIT`, `INDOOR_OUTDOOR_UNIT`, `ROOM_TERMINAL`, `TERMINAL_NETWORK`, `ROOM_NETWORK`, `TERMINAL_EQUIPMENT`).
- **Dependency Graph & Fingerprinting:** Reused `integration.dependency_invalidation` (`fingerprint`, `invalidate_downstream`, `mark_current`).
- **Airflow Contract:** Extended `airflow_utils.py` instead of creating a parallel airflow resolver.
- **Equipment Selection:** Reused `equipment_selection.service.EquipmentSelectionService` and existing catalog SQLite DB (`hvac_equipment.sqlite`).
- **Diffuser Selection:** Reused `diffuser_selection.DiffuserSelectionService` and `request_from_equipment`.
- **Duct Network Solver & Reporting:** Reused `duct_design.network`, `duct_design.orchestrator.EngineeringOrchestrator`, `duct_design.integration.verify_equipment_esp`, `project_persistence.py` (without breaking schema compatibility; kept `PROJECT_SCHEMA_VERSION = 8` with optional `p4_state` extension), `duct_design.reporting`, and `project_reporting.py`.

---

## 2. Implemented Packages (P4.1 – P4.4)

### P4.1 — Equipment Selection & Selection Cart Integration
- **`integration/equipment_cart_integration.py`**
  - `ProjectEquipmentContext`, `EquipmentCartError`
  - `stage_cart_equipment`: stages catalog picks with `selection_confirmed=False`, explicit `airflow_unit`, and separate `catalog_airflow_cfm` vs `selected_operating_airflow_cfm`.
  - `validate_equipment_confirmation`: enforces canonical approved room membership, valid positive airflow & unit, and non-duplicate Indoor/Outdoor identities before mutation.
  - `confirm_equipment_selection`: atomically confirms cart records, mints/validates `indoor_unit_id`, registers `OutdoorUnitPlacement` (`outdoor_component_id`), records `ROOM_INDOOR_UNIT` and `INDOOR_OUTDOOR_UNIT` relationships, binds dependencies, and rolls back cart + components + relationships + dependencies on any failure.
  - `replace_equipment_selection`, `replace_outdoor_unit`, `remove_equipment_selection`, `require_confirmed_cart_item`.
- **`airflow_utils.py` / `equipment_selection/service.py` / `duct_design/qt_page.py` / `main.py`**
  - Added `AIRFLOW_TO_CFM`, `normalize_airflow_unit`, `convert_airflow`; updated `resolve_diffuser_airflow` and `normalize_airflow_fields` to reject unconfirmed cart equipment (`selection_confirmed is False`) and convert explicit non-CFM airflow units without silently overwriting catalog points.
  - Added `fan_speed: str = "Any"` support to `EquipmentSelectionService._request_kwargs` and `candidates_for`.
  - Wired `App._equipment_context`, `_add_to_selection`, `_add_combo_to_selection`, `_p3_confirm`, `_remove_from_cart`, `_clear_cart`, and `DuctDesignPage._cart_network_inputs` through the P4.1 confirmation/guard contract.

### P4.2 — Multi-Room Airflow Allocation
- **`integration/airflow_allocation.py`**
  - `AirflowAllocationRecord`, `AllocationDiagnostic`, `EquipmentAllocationSummary`, `RoomAllocationSummary`, `AllocationValidationReport`, `AirflowAllocationError`.
  - `validate_multi_room_allocations`: enforces 1..N (single unit serving multiple canonical approved rooms), N..1 (multiple units serving one room), N..M combinations, unit conversion to CFM, positive finite allocations, missing/unmapped/unapproved room rejection, sum conservation (`<= equipment_airflow_cfm + tolerance`), zero silent splitting or mutation, and `ProjectRelationshipRegistry` consistency.
  - `apply_room_airflow_allocations`: persists validated allocations onto cart items and triggers scoped downstream dependency invalidation only for affected rooms.

### P4.3 — Diffuser Selection, Return Terminals & Duct Network Integration
- **`diffuser_selection/service.py`**
  - Populated `input_fingerprint` and `result_fingerprint` on `DiffuserSelectionResult` via `integration.dependency_invalidation.fingerprint`.
- **`integration/duct_network_integration.py`**
  - `RoomDiffuserIntegrationResult`, `ReturnAirTerminalRecord`, `P4NetworkCalculationOutcome`, `DuctNetworkIntegrationError`.
  - `run_room_diffuser_selection`: enforces confirmed equipment, valid multi-room allocations, strict provenance (`allocated_room_airflow_cfm`), and unit conversion before invoking `DiffuserSelectionService`; checks `result.selected` / `selection_status` and stamps fingerprints.
  - `validate_return_air_terminals` & `map_terminal_to_network`: maintains independent `RETURN_GRILLE` / `RETURN_DIFFUSER` return air workflows alongside supply terminals (`SUPPLY_DIFFUSER`) in `ProjectRelationshipRegistry` (`ROOM_TERMINAL`, `TERMINAL_NETWORK`, `ROOM_NETWORK`).
  - `run_integrated_duct_network`: validates network + terminal mappings (`validate_network`), runs `EngineeringOrchestrator` with explicit `FanBoundaryInput` (reusing RT-02..RT-06 semantics), invokes `verify_equipment_esp`, stamps `input_fingerprint` / `result_fingerprint`, and marks network dependencies current.

### P4.4 — Dependency Invalidation, Provenance & Persistence
- **`integration/p4_dependency_coordinator.py`**
  - `empty_p4_state`, `record_p4_diffuser_result`, `record_p4_network_outcome`, `set_p4_allocations`, `set_p4_return_terminals`.
  - Scoped invalidation handlers covering all upstream mutations (`invalidate_for_equipment_change`, `invalidate_for_room_change`, `invalidate_for_diffuser_change`, `invalidate_for_return_change`, `invalidate_for_network_change`, `invalidate_for_cad_change`).
- **`project_persistence.py` / `project_reporting.py` / `duct_design/reporting.py` / `main.py`**
  - Validated `selection_confirmed`, `airflow_unit`, and `room_allocation_records` in project persistence, extended `project_components` Indoor Unit collection, added `_validate_p4_state` and `restore_p4_state`, and wired `App.save_project` / `App.open_project` with rollback safety.
  - Updated `export_engineering_report` (`duct_design/reporting.py`) to reject non-`CURRENT` results, and `project_report_table` / `export_project_report` (`project_reporting.py`) to quarantine stale/blocked P4 results under `"Blocked / Stale Results"` and block non-current report export unless `allow_stale=True`.

---

## 3. RT-01 Investigation & Reconciliation

- **Catalog Truth:** Direct inspection of `data/Ceiling Concealed Ducted Split Systems.xlsx` (sheet `Airflow`, row 191) and `hvac_equipment.sqlite` (`equipment_model_id = 8`) confirmed that **`992 CFM`** is the real catalog operating point for Carrier `53QDMT60-518` at `Medium` speed and `0.04 in.w.g.` ESP. No `995 CFM` airflow operating point exists in `equipment_model`, `miraco_equipment_model`, or `rooftop_equipment_model`.
- **HAP Origin:** `995.0 CFM` comes from the real HAP `.RTF` report fixture `tests/hap/fixtures/G01.RTF` (`space_loads`, `zone_sizing`, `cooling_sizing` sections).
- **Synthetic Test Origin:** `396 CFM` comes from unit-test room demand fixtures (`tests/test_airflow_resolution.py`, `tests/test_airflow_allocation_contract.py`, `tests/test_phase4_diffuser_selection.py`, `tests/test_diffuser_explicit_candidate.py`).
- **Resolution:** Neither catalog data nor HAP data was fabricated or modified to force a match. `tests/test_p4_rt01_and_e2e.py` verifies:
  1. Absence of any `995 CFM` catalog point in `hvac_equipment.sqlite`.
  2. Exact catalog `53QDMT60-518` selection at `992.0 CFM` (`Medium`, `0.04 in.w.g.`), split via explicit multi-room allocations `396.0 + 596.0 = 992.0 CFM` with full provenance into diffuser selection.
  3. Full `App` E2E workflow importing `tests/hap/fixtures/G01.RTF` (`995.0 CFM` HAP demand) -> canonical rooms -> catalog unit selection (`<= 995` disallowed cleanly unless oversizing / higher-capacity unit selected) -> multi-room allocation -> supply/return terminals -> diffuser selection -> supply/return networks -> `.ductdx` save -> reopen -> stale invalidation -> blocked report export.

---

## 4. Verification Results

### Focused P4 Test Suites
```text
QT_QPA_PLATFORM=offscreen pytest -q \
  tests/test_p41_equipment_cart_integration.py \
  tests/test_p42_multi_room_airflow_allocation.py \
  tests/test_p43_diffuser_return_duct_integration.py \
  tests/test_p44_invalidation_and_persistence.py \
  tests/test_p4_rt01_and_e2e.py
→ 20 passed in 3.75s
```

### Two-Process Persistence Verification
```text
QT_QPA_PLATFORM=offscreen python tests/runtime_p4_e2e_roundtrip.py create /tmp/hvac-p4-e2e-run
QT_QPA_PLATFORM=offscreen python tests/runtime_p4_e2e_roundtrip.py reopen /tmp/hvac-p4-e2e-run
```
- **Process A (`create`):** Exited `0`. Imported `G01.RTF` via `RTFNativeText`, created canonical rooms `280a1b59122c45e78cb32ff32fc35bb1` (`396.0 CFM`) and `e9a91cd7d2f341c7b94811899f9cfdfe` (`596.0 CFM`), confirmed real catalog `53QDMT60-518` (`992.0 CFM`, `IDU-RT01`, `ODU-RT01`), computed diffuser results + `SUP-P4` (`992.0 CFM`) + `RET-P4` (`830.0 CFM`), saved `.ductdx`, and exported PDF (`857351` bytes) and XLSX (`69415` bytes).
- **Process B (`reopen`):** Exited `0`. Reopened `.ductdx` in a fresh `App` process (`reopen_verified: true`), verified exact cart metadata (`992.0 CFM`, `IDU-RT01`, `ODU-RT01`), verified persisted `SUP-P4` and `RET-P4` `input_fingerprint` equality, triggered equipment change invalidation, re-saved, and confirmed `export_project_report` raised `ValueError` blocking stale export (`stale_export_blocked: true`).

### Full Suite & Quality Gates
- `QT_QPA_PLATFORM=offscreen python -m pytest -q`: **`1254 passed, 6 skipped, 1 failed` in 67.58s**.
  - The sole failure (`tests/test_release_contracts.py::test_built_distributions_include_all_packages_and_runtime_data`) is a pre-existing offline-sandbox environment issue where `python -m build --wheel --sdist` fails to resolve `pypi.org` to install `wheel>=0.43`.
  - Direct package discovery check via `setuptools.find_packages()` and direct imports of all new `integration.*` P4 modules passed with exit `0`.
- `ruff check .`: **Passed (`All checks passed!`)**.
- `python -m compileall -q .`: **Passed (exit `0`)**.
- `git diff --check`: **Passed (exit `0`)**.
