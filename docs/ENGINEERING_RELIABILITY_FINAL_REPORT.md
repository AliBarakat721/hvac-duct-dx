# Engineering Reliability Audit — Final Report

**Repository:** `/home/ali/Documents/hvac-duct-dx-work`  
**Branch / HEAD:** `chore/release-readiness` / `0cbf2e43030c525e769b8c7b54f48ad5c53e91dd`  
**Audit scope:** source review and automated verification only. No manual GUI, real-project, field, or engineering approval was performed.

## Outcome

The initial baseline was recorded in
[`ENGINEERING_RELIABILITY_BASELINE.md`](./ENGINEERING_RELIABILITY_BASELINE.md)
before code changes. It passed **1367 tests, 6 skipped, 3 warnings**. No core
duct-sizing equation was changed.

The remediation makes missing ESP explicit, prevents unsupported pressure
operating points from being treated as suitable in production selection, and
prevents generated rooftop performance rows from being selected as manufacturer
data. Reports no longer silently query a default `0.20 in.w.g.` point.

## Changes and evidence

| Area | Change | Evidence |
|---|---|---|
| ESP input | HAP/system imports leave ESP blank when absent or non-positive. Legacy search and Phase 3 requirement building block selection without a positive documented ESP. A preliminary calculator value is blocked until manually replaced, and is omitted from persisted selection inputs. | `tests/test_missing_esp_is_unavailable.py`; app smoke and Phase 3 app integration tests |
| Pressure operating point | Production selection requires airflow and cooling operating points at or above the requested ESP; a published maximum alone is insufficient. Missing points are unavailable and lower points make the candidate unsuitable. | `tests/test_equipment_selection_engine.py`, `tests/test_phase3_compatibility.py` |
| Rooftop catalog | Generated rooftop airflow/cooling rows are marked `generated_unverified` and excluded from production selection. The data workbooks contain performance-related sheets, but the loader does not translate them into these generated rows. | `tests/test_equipment_selection_engine.py`; read-only workbook and packaged-database inspection |
| Reports and schedule | Missing/non-positive ESP no longer defaults to `0.20 in.w.g.` for performance, sound, heating, or the CAD schedule. Performance lookups are omitted and reports say “Not provided” / “Not available for these conditions.” | `tests/test_report_missing_esp.py` |
| Independent benchmarks | Added fixed-value benchmarks for rectangular-duct Darcy-Weisbach loss, fitting dynamic pressure, and fan total-pressure velocity correction. Expected values are independently derived from stated equations and conversions. | `tests/engineering_benchmarks/test_independent_pressure_benchmarks.py` (**3 passed**) |

The legacy `_search_family` compatibility adapter explicitly retains its
pre-existing non-strict operating-point behavior. Repository search found no
production call site; the asynchronous production search uses the strict
default, and Phase 3 evaluates operating-point ESP explicitly.

## Verification

- Baseline: **1367 passed, 6 skipped, 3 warnings**.
- Final: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q -rs` —
  **1384 passed, 6 skipped, 3 warnings**.
- `.venv/bin/ruff check .` — passed.
- `.venv/bin/python -m compileall -q -x '(^|/)(\.venv|build|dist|\.git)(/|$)' .` — passed.
- Focused final ESP, report, Phase 3, and benchmark checks passed.
- Skips remain: one diffuser catalog/geometry candidate-count case and five
  symbol cases without original reference scripts. The three warnings remain
  existing PySide6 drag-event deprecations.

## Remaining limitations and owner decisions

1. **Rooftop source mapping:** selection is blocked until the source fan and
   cooling tables are parsed and verified. Do not treat generated rows as
   manufacturer data. The correct mapping, units, conditions, and source
   redistribution rights need owner review.
2. **Pressure completeness:** return-network critical-path pressure and
   fixed-flow balancing remain unsupported. The orchestrator does not produce
   a complete supply-plus-return pressure result.
3. **Fitting applicability:** coefficient Reynolds-number/aspect-ratio ranges
   are not checked against operating conditions or retained in loss results.
   The current fitting input lacks enough explicit air-property inputs to
   validate Reynolds applicability without a separate contract change.
4. **Standards and source rights:** cited standards/pages were not independently
   checked against licensed full editions. Redistribution rights for retained
   manufacturer workbooks and standards extracts remain undecided.
5. **Validation boundary:** tests and source inspection are not engineering
   approval. A qualified HVAC engineer must verify project criteria, source
   data, system boundaries, local requirements, and final selections. Manual
   GUI and real-project validation remain outstanding.

No files were staged or committed; nothing was pushed or merged.
