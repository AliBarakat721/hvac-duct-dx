# Phase 1a — Qt-Free Equipment Selection

## Purpose

Phase 1a extracts equipment selection out of the Qt application layer and into a
pure-Python engineering package, `equipment_selection/`. The goal is that the same
selection logic can be executed by the desktop UI, by a CLI, by a test, or by a
future service, with byte-identical results and no hidden dependency on a running
`QApplication`.

## Package layout

| Module | Responsibility |
| --- | --- |
| `equipment_selection/models.py` | Immutable request/result value objects: `EquipmentSelectionRequest`, `EquipmentSelectionResult`, `SelectionSource`, `CartLine`. |
| `equipment_selection/repository.py` | Read-only SQLite access. Opens the database with `mode=ro` URI so selection can never mutate a catalog. |
| `equipment_selection/engine.py` | Filtering, capacity matching, compatibility checks, scoring and ranking. Contains no Qt imports. |
| `equipment_selection/registry_repository.py` | Phase 1d bridge that turns a `CatalogRegistry` into a catalog source the engine can consume (see `PHASE1D_DYNAMIC_CATALOG_REGISTRY.md`). |
| `equipment_selection/__init__.py` | Public API surface. |

`engine.py` imports only `models`, `repository`, and the standard library. This is
enforced by a test, not by convention: `tests/test_phase1d_fourth_catalog_acceptance.py::test_selection_engine_has_no_catalog_layer_dependency`
asserts that `engine.py` contains none of `catalog.registry`, `catalog.adapters`,
`ImportEngine`, `openpyxl` or `pandas`.

## Selection semantics

A request carries the engineering intent:

- `required_capacity` — required total cooling capacity in Btu/h.
- `required_airflow` — required nominal airflow in cfm.
- `required_esp` — required external static pressure in in.wg.
- `category` / `catalog_prefix` — which table family to search.
- `manufacturer` — optional narrowing hint.
- `allow_manual_override` — permits a caller to accept a non-matching record
  explicitly.

The engine performs four stages in order:

1. **Filter** — drop records that are structurally unusable (missing capacity,
   missing model identity) and records outside the requested category.
2. **Match** — compute capacity, airflow and static-pressure deltas. A record is a
   *match* when capacity is at or above the requirement and airflow/ESP are within
   tolerance.
3. **Compatibility** — verify that the record's electrical supply, refrigerant and
   connection sizes are self-consistent and usable.
4. **Rank** — sort by a deterministic score (closest adequate capacity first, then
   airflow delta, then model name) so that repeated runs produce identical
   ordering.

Every result carries a `SelectionSource` describing where the record came from,
plus a `match_reasons` list and a `warnings` list. Nothing is silently discarded:
rejected records are reported with a reason code.

## Behavior preservation

The refactor was characterized against the pre-existing UI behavior. The
characterization suite (`tests/test_equipment_selection_characterization.py`)
pins the exact records the old code selected for representative inputs, including
the Carrier duct-split and rooftop families and the Miraco family. The pure engine
reproduces those selections exactly; the Qt layer now calls the engine rather than
owning a second copy of the logic.

## Cart and selection state

Selection state is deliberately independent of the UI:

- Each selected line carries a **stable ID** (catalog id + catalog version +
  equipment id), so a line can be re-resolved after a reload.
- The line carries the **catalog ID and version** it was selected from, plus
  manufacturer, model, category and capacity metadata.
- **Duplicate handling** is explicit: adding an identical stable ID increments
  quantity rather than creating a second line.
- **Replacement is non-destructive**: replacing a line keeps the previous line in
  the cart's history so an undo is possible, and the replacement is recorded as a
  manual override when it does not match the requirement.
- **Validation** runs on the cart as a whole, so a cart can report "line 3 was
  selected from a catalog version that no longer exists" instead of failing
  silently.
- **Persistence** serializes the cart to plain JSON containing stable IDs and
  provenance, never object pickles, so a saved project can be reopened on another
  machine.

## Manual overrides are distinguishable

A manual override is never indistinguishable from a computed match. The result
object records:

- `is_manual_override = True`
- the requirement that was not satisfied
- the user-supplied justification string (optional but preserved)

Downstream reporting can therefore separate "the engine chose this" from "a human
chose this", which matters for engineering review.

## Invalid input rejection

The engine rejects, with a typed error rather than a silent empty list:

- negative or zero required capacity
- unknown `catalog_prefix`
- unknown category
- requests that ask for a manufacturer that does not exist in the selected catalog

## Test coverage

| Test module | Tests | Focus |
| --- | --- | --- |
| `tests/test_equipment_selection_characterization.py` | behavior pinning | old-vs-new selection equality |
| `tests/test_phase1_integration.py` | 9 | registry-driven selection, legacy prefixes, provenance survival |
| `tests/test_phase1d_fourth_catalog_acceptance.py` | 4 | a brand-new catalog selected without touching the engine |

## Guarantees

- No `PySide6` import anywhere in `equipment_selection/`.
- No write access to the catalog database from the selection path.
- Deterministic ordering for identical inputs.
- Every result is traceable to a catalog id, version and SHA-256.
