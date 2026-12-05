# Phase 1a — Equipment Selection Engine

## Architecture

Equipment selection is now implemented in the Qt-free `equipment_selection/`
package:

- `models.py` defines `CatalogSpec`, `EquipmentSelectionRequest`, and
  `EquipmentSelectionResult`.
- `repository.py` owns SQLite access, fan-speed caching, and optional
  `is_anomaly` schema detection.
- `engine.py` contains the extracted catalog queries, capacity and airflow
  matching, phase/sound/ESP/heating filters, fan-speed fallback, anomaly
  handling, ceiling checks, and ranking logic.
- `__init__.py` exposes the public API and the three existing catalog
  specifications.

The engine imports without `PySide6`. It reads the existing SQLite tables and
does not modify schemas, workbooks, or catalog records. `report_builder` is
used only for its existing non-Qt dimension and ceiling-check helpers.

## Old-to-new API mapping

| Legacy UI API | Phase 1a implementation |
| --- | --- |
| `App.CATALOGS` | `equipment_selection.CATALOGS`, projected back to the legacy tuple shape |
| `App._search_family(...)` | `EquipmentSelectionEngine.select(EquipmentSelectionRequest(...))` |
| `App._available_speeds(...)` | `EquipmentRepository.available_speeds(...)` |
| `App._resolve_fan_speed(...)` | `EquipmentSelectionEngine._resolve_fan_speed(...)` |
| `App._anomaly_filter(...)` | `EquipmentRepository.anomaly_filter(...)` |
| UI result tuple | `EquipmentSelectionResult.to_legacy_row()` |

`App._search_family` remains as a compatibility adapter. Existing `search()`,
rendering, cart, export, and report code continues to receive the same tuple
shape and airflow metadata. Qt-specific presentation stays in `main.py`.

## Characterization and comparison evidence

The characterization tests were created before production extraction at
baseline `0188ed1` and committed as `ca66fca`. They cover QDMT, Miraco,
Rooftop, phase and catalog-family filtering, fan fallback, ranking, capacity,
airflow, heating, empty suitable results, optional inputs, and returned model
information.

After extraction:

- The characterization suite passed: **5 passed**.
- Direct old/new comparisons produced identical complete result rows for the
  representative QDMT, Miraco, and Rooftop inputs: **identical=True** for all
  three families.
- The Qt-free engine tests passed: **2 passed**.
- UI smoke plus characterization and engine tests passed: **13 passed**.

## Full verification

Executed from the Phase 1a worktree with `QT_QPA_PLATFORM=offscreen`:

```text
pytest: 282 passed, 1 failed, 3 warnings
ruff check .: All checks passed!
```

The single failure is pre-existing and unrelated to this refactor:
`tests/test_catalog_718.py::test_718_equipment_record_matches_catalog_page_10`
expects the source workbook value `3/8`, while the committed workbook contains
`3/8”`. No 718 data was modified. The three Qt smoke-test deprecation warnings
are from the existing `QDragEnterEvent` test construction.

The first full-suite attempt also exposed missing sandbox dependencies (`ezdxf`
and `build`); installing the already-declared dependencies allowed the complete
suite to run. The final run did not have collection errors.

## Commits

1. `ca66fca` — characterization tests for legacy selection.
2. `2ee900a` — Qt-free engine, repository, models, package registration, and
   independent engine tests.
3. `b00ce83` — UI compatibility adapter and catalog delegation.
4. Final documentation/regression-test adjustment commit — see `git log` on
   `feature/phase-1a-selection-engine`.

## Scope and limitations

This phase does not implement a Dynamic Catalog Registry, alter SQLite schemas,
change catalog data, redesign selection criteria, or touch diffuser, duct,
CAD, or persistence workflows. Manufacturer-specific filtering was not added
because it did not exist in the legacy selection API; catalog-family and
phase filters remain compatible with the existing UI. The result model exposes
`manufacturer` as an extension point and currently preserves the source data
without inventing a manufacturer value.
