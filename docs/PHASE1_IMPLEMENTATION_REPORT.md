# Phase 1 Implementation Report — Catalog Management (1a + 1b + 1c + 1d)

## 1. Starting point

| Item | Value |
| --- | --- |
| Starting `main` SHA | `a49b1b24397f9af0e35b6fe58f2f4adc62600378` |
| Integration branch | `integration/phase-1-complete` |
| Branch base | `origin/main` @ `a49b1b2` |
| Python versions validated | 3.11.14 and 3.12.16 |

`main` at the starting SHA contained **no** Phase 1a/1b/1c code and no Phase 1d at
all. Everything described here was verified against the actual repository, not
against prior status reports.

## 2. What was integrated

| Commit | Content |
| --- | --- |
| `3a335b3` | Merge of Phase 1a (Qt-free equipment selection) and Phase 1b (catalog provenance). Zero conflicts. 362 tests passing at that point. |
| `bbf35ca` | Merge of Phase 1c (Carrier 718 reconciliation). Zero conflicts. 38/38 718-related tests passing. |
| *(this branch)* | Phase 1d: `catalog/` package, registry-driven selection, adapters, import engine, acceptance tests, documentation. |

## 3. Phase 1a — Qt-free equipment selection

`equipment_selection/` contains `models.py`, `repository.py`, `engine.py` and
`registry_repository.py`. No `PySide6` import exists anywhere in the package; a
test asserts this by inspecting `engine.py` source. Selection behavior is pinned by
a characterization suite against the pre-refactor UI behavior. Cart state uses
stable IDs and carries catalog id/version/provenance, handles duplicates by
quantity, replaces non-destructively with history, and distinguishes manual
overrides from computed matches.

Details: `docs/PHASE1A_EQUIPMENT_SELECTION.md`.

## 4. Phase 1b — provenance, integrity, versioning

Fourteen-field provenance on every record; append-only (`with_provenance()` refuses
to overwrite). Four value layers (original / normalized / reconciled / manually
overridden). Streaming SHA-256. Two-level duplicate detection. Additive version
bumps. Audit tables for runs, issues and snapshots. Registry/database consistency
verification. Formal comparison and atomic synchronization of the two database
copies.

Details: `docs/PHASE1B_CATALOG_PROVENANCE.md`.

## 5. Phase 1c — Carrier 718 reconciliation

The `3/8”` failure was traced to a **stale database artifact** (recorded
`qdmt_sha256 = f82b45c…` vs. workbook `44ecb64…`), not a transcription bug. The PDF
itself mixes ASCII `"` and U+201D in the same row on page 10, which justified a
canonicalization *policy* rather than a test edit or a global character strip:
preserve the original byte-for-byte, expose a canonical ASCII inch value for
engineering code, expose an exact `Decimal` for arithmetic.

129 values changed across both database copies (47 `equipment_model` fields, 81
`heating_performance.source_page` backfills, 1 metadata key). No deletions.
`PRAGMA integrity_check = ok` afterwards; rollback reproduced the original hash
exactly. The test was not modified.

Details: `docs/PHASE1C_718_RECONCILIATION.md`.

## 6. Phase 1d — dynamic catalog registry

New `catalog/` package (~4,800 lines including adapters):

| File | Lines | Role |
| --- | --- | --- |
| `catalog/__init__.py` | 135 | public API |
| `catalog/errors.py` | 43 | typed exception hierarchy |
| `catalog/units.py` | 125 | explicit unit conversions |
| `catalog/normalization.py` | 204 | glyph/number/dimension canonicalization |
| `catalog/schema.py` | 488 | 47-field canonical schema, validation, provenance |
| `catalog/registry.py` | 484 | catalog registry + 3 stores |
| `catalog/readers.py` | 318 | CSV/XLSX/SQLite/JSON readers |
| `catalog/storage.py` | 481 | table families, transactional writes, snapshots |
| `catalog/import_engine.py` | 831 | plan/apply/rollback/history |
| `catalog/existing.py` | 332 | legacy bootstrap, consistency, DB-copy sync |
| `catalog/adapters/base.py` | 203 | adapter contract + discovery |
| `catalog/adapters/carrier.py` | 169 | Carrier |
| `catalog/adapters/miraco.py` | 114 | Miraco |
| `catalog/adapters/al_andalosia.py` | 158 | Al-Andalosia diffusers |
| `catalog/adapters/generic.py` | 178 | generic fallback |

Plus `equipment_selection/registry_repository.py` (140 lines), the only bridge
between the catalog layer and the selection engine.

The registry is data-driven: no Carrier/Miraco branching. The schema declares
required vs. optional vs. unsupported fields, explicit units, and never invents
values or silent zeros. The import engine is transactional, idempotent, dry-runnable
and rollback-capable. Adapters are discoverable by confidence score, with
manufacturer treated as a hint rather than a filter.

**Acceptance test**: a fourth catalog ("Aurora", two-row CSV, no bespoke adapter)
is registered, imported, validated, stored, retrieved, selected, provenance-checked
and consistency-checked — with the selection engine untouched.

Details: `docs/PHASE1D_DYNAMIC_CATALOG_REGISTRY.md`.

## 7. Database migration and integrity

| Check | Root `hvac_equipment.sqlite` | `hap/resources/hvac_equipment.sqlite` |
| --- | --- | --- |
| `PRAGMA integrity_check` | `ok` | `ok` |
| `PRAGMA user_version` | `1` | `1` |
| `PRAGMA application_id` | `0x48564143` | `0x48564143` |
| Size | 614,400 bytes | 614,400 bytes |
| SHA-256 | `c5b519104b6d482a921592ade3c33f3b4fbdaa832d263cff01e7dc22a1194cb0` | same |
| `equipment_model` rows | 9 | 9 |
| `miraco_equipment_model` rows | 14 | 14 |
| `rooftop_equipment_model` rows | 14 | 14 |
| Diffuser points | 348 | 348 |

The two copies are byte-identical. `compare_database_copies()` and
`sync_database_copies()` formalize the contract; `sync_database_copies()` refuses
to run on a database that fails `integrity_check` and verifies identity after the
atomic `os.replace()`.

## 8. Test results

### Python 3.11.14

```
$ python -m pytest -q
494 passed, 3 warnings in 15.08s
```

### Python 3.12.16

```
$ /tmp/venv312/bin/python -m pytest -q
494 passed, 3 warnings in 22.64s
```

The three warnings are pre-existing `QDragEnterEvent` deprecation warnings from
`tests/test_app_smoke.py`, unrelated to Phase 1.

### Static checks

| Check | 3.11 | 3.12 |
| --- | --- | --- |
| `ruff check .` | All checks passed | All checks passed |
| `compileall` | OK | OK |

No tests were skipped, weakened or marked `xfail`.

### Phase-specific test counts

| Module | Tests |
| --- | --- |
| `test_catalog_718.py` | 20 |
| `test_catalog_provenance.py` | 8 |
| `test_catalog_verification.py` | 11 |
| `test_catalog_import_history.py` | 7 |
| `test_catalog_normalization.py` | 11 |
| `test_catalog_schema.py` | 13 |
| `test_catalog_registry.py` | 12 |
| `test_catalog_readers.py` | 11 |
| `test_catalog_adapters.py` | 13 |
| `test_catalog_import_engine.py` | 16 |
| `test_phase1d_fourth_catalog_acceptance.py` | 4 |
| `test_phase1_integration.py` | 9 |

## 9. Files

### Created

```
catalog/__init__.py
catalog/errors.py
catalog/units.py
catalog/normalization.py
catalog/schema.py
catalog/registry.py
catalog/readers.py
catalog/storage.py
catalog/import_engine.py
catalog/existing.py
catalog/adapters/__init__.py
catalog/adapters/base.py
catalog/adapters/carrier.py
catalog/adapters/miraco.py
catalog/adapters/al_andalosia.py
catalog/adapters/generic.py
equipment_selection/registry_repository.py
tests/test_catalog_normalization.py
tests/test_catalog_schema.py
tests/test_catalog_registry.py
tests/test_catalog_readers.py
tests/test_catalog_adapters.py
tests/test_catalog_import_engine.py
tests/test_phase1d_fourth_catalog_acceptance.py
tests/test_phase1_integration.py
docs/PHASE1A_EQUIPMENT_SELECTION.md
docs/PHASE1B_CATALOG_PROVENANCE.md
docs/PHASE1C_718_RECONCILIATION.md
docs/PHASE1D_DYNAMIC_CATALOG_REGISTRY.md
docs/PHASE1_IMPLEMENTATION_REPORT.md
```

### Modified

```
equipment_selection/__init__.py   export registry bridge
pyproject.toml                    add "catalog*" to packages.find
```

### Removed

None.

## 10. CI

The `poppler-utils` fix in `.github/workflows/ci.yml` is preserved. The workflow
matrix (3.11 / 3.12) installs PDF tooling, runs the full pytest suite including the
catalog tests, and asserts that `hap/resources/hvac_equipment.sqlite` is packaged.
YAML validates; no workflow syntax errors.

## 11. Remaining limitations

- The `GenericAdapter` recognizes vendor-common headings only. A catalog with
  entirely non-standard column names still needs an explicit manual mapping or a
  small adapter — by design, since guessing column meaning would be unsafe.
- Diffuser selection remains on its existing code path; only the diffuser *catalog*
  is registered. Unifying diffuser selection with `equipment_selection` is out of
  Phase 1 scope.
- `rooftop_` and `miraco_` catalogs are registered read-only; re-importing them
  through the new engine is supported but not yet exercised by a production
  workbook in this repository.
- The 718 reconciliation is validated against the workbook and PDF present in the
  repository; a future workbook revision will require a new reconciliation run
  (the hash check will force it).
