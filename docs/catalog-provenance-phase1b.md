# Phase 1b — Catalog Provenance and Import History

## Architecture

The Phase 1b implementation keeps the existing catalog identifiers (`qdmt`, `miraco`, and `rooftop`) and table layouts. `catalog_provenance.py` provides a reusable SHA-256 service that streams files in 1 MiB blocks, normalizes paths, records byte sizes, and creates canonical JSON aggregate fingerprints. Rooftop manifests include the three workbook inputs independently. If the existing loader selects CSV fallbacks, the manifest also includes the selected CSV inputs; fallback selection is sorted and deterministic, and `build_rooftop_tables` reports the exact files it read.

`catalog_import_history.py` stores import events and per-source evidence. Catalog table fingerprints include table names, column lists, and canonically ordered typed row values. `catalog_verification.py` is a read-only service and CLI. It checks the most recent successful import first, comparing both the source manifest and the current catalog-table fingerprint. When only legacy `_metadata` exists, it uses the existing source hash without manufacturing missing evidence. The application adds a persistent status label to its existing status bar; the tooltip explains each catalog result. Application startup only hashes and reads—no import or database rebuild is started.

## SQLite schema and migration strategy

The change is additive; the existing `_metadata` schema is not altered by the history layer.

- `catalog_import_history`: one row per SUCCESS or FAILED attempt, including catalog/manufacturer, aggregate fingerprint, UTC timestamp, importer and database-build versions, imported/rejected counts, validation JSON, database-table fingerprint, failure text, and schema version.
- `catalog_import_sources`: one row per source in an event, including source key/path, SHA-256, size, required flag, status, and read error. The event/source relationship uses a foreign key with cascade deletion.
- `catalog_legacy_metadata`: immutable key/value snapshots captured when a staging build copies prior provenance. It retains legacy hashes that a later, explicitly invoked successful rebuild may replace in the current `_metadata` table.

There is no destructive migration or inferred SUCCESS event for legacy databases. Verification reads legacy hashes as limited evidence and reports unknown when no reliable hash exists. A successful explicit build copies all prior import events into its staging database, snapshots the previous `_metadata`, records SUCCESS only after validation and table fingerprinting, and atomically replaces the target. Repeated identical successful records are suppressed. A failed build appends FAILED records to the existing database in a separate transaction without replacing catalog tables; failed imports are never selected as the latest successful event. A failed optional Rooftop load has partial Rooftop tables removed from the staging database and receives a FAILED event.

The status codes are `MATCH`, `SOURCE_CHANGED`, `SOURCE_MISSING`, `DATABASE_PROVENANCE_MISSING`, `DATABASE_MISMATCH`, and `VERIFICATION_ERROR`. A legacy hash match is explicitly described as limited evidence because no import-history or table-content fingerprint was available at the time.

## Existing catalog hash audit

These are the source files present in the isolated clone at verification time. All source files remained unchanged during implementation and test runs.

| Catalog input | SHA-256 | Bytes |
|---|---|---:|
| QDMT `Ceiling Concealed Ducted Split Systems.xlsx` | `44ecb643ffef46d856b6e47793e405b298121db02820128c8a8dcceca5d9246f` | 215,663 |
| QDMT optional `manual_unit_overrides.json` | `3cfc44af73d6082e48d446d04e70b5cdb6437cea648ee2578a03eea7bc4b14d2` | 1,054 |
| Miraco `Carrier_Miraco_HVAC_Selection_Database_v3.xlsx` | `2569b0d9cdabf222a90999f3539bbb02bfcb2713fbd7cdcd3ff84bd97809cbcb` | 105,499 |
| Rooftop 50TFF `50TFFProductData_reviewed.xlsx` | `bf9bb0d01d08e9dcc20bd8dc540c08e5ede396e0d2dbdfe3fa3cbf943207b9c2` | 316,941 |
| Rooftop 50TJ `50TJProductData_extracted(1).xlsx` | `7119bdf5f1f5cbca34729a793891aa65f6a7840a4b064d38f1267ac2390d8734` | 231,679 |
| Rooftop 50TJS `50TJS_Product_Catalog_Complete_Database_corrected(1).xlsx` | `4227e4cb31b748437b6623c0fec9d71f278a4c082e8a004cbb501601971a468b` | 1,212,792 |

The deterministic Rooftop aggregate source fingerprint for the three workbooks above (no CSV fallback files were selected in the operational data directory) is:

`4b4a1c6399c99ba42f54a1dbfac145fb91f4a68c9311a0c02b84f54918270999`

### Read-only verification of the existing database

- **QDMT — `SOURCE_CHANGED`.** Current workbook SHA-256 is `44ecb643…d9246f`; legacy `_metadata.qdmt_sha256` remains `f82b45c49775d7fde245457df0683e9487837351f2f940589654df4aa968812e`. The checker reports that the historical database source is not verified against the current workbook. It does not overwrite the old hash or resolve the previously noted 718-value discrepancies.
- **Miraco — `MATCH` (legacy SHA evidence only).** Current source hash matches `_metadata.miraco_sha256`. No import-history event or catalog-table fingerprint exists in the pre-Phase-1b database, so the result is explicitly limited to this source-hash evidence.
- **Rooftop — `DATABASE_PROVENANCE_MISSING`.** The old database records only `rooftop_loaded=1`; no historical source hash or table fingerprint exists. That flag is not treated as verification.

## Executed verification and test results

- The complete Phase 1b focused suite, including import rollback, source-mutation detection, status formatting, missing/inaccessible/changed sources, Rooftop fallback tracking, and GUI indicator behavior: **34 passed**.
- Full repository test suite: **309 passed, 1 failed** after the final Phase 1b test addition. The sole failure is the existing `tests/test_catalog_718.py::test_718_equipment_record_matches_catalog_page_10`, which expects `pipe_liquid_inch == "3/8"` while the unchanged workbook contains `3/8”`. The workbook and test are unchanged from baseline commit `0188ed1`; this Phase 1b work intentionally does not alter the 718 values.
- Ruff across the full repository: **All checks passed**.
- An actual `build_db.py` full-source run targeted a temporary SQLite path, not the operational database. It successfully loaded QDMT, Miraco, and all three Rooftop workbooks; recorded SUCCESS events for all three catalogs with individual source hashes and 64-character source/database fingerprints; and reported 9 QDMT-family, 14 Miraco, and 14 Rooftop equipment rows. Running the read-only verifier against that temporary rebuilt database returned `MATCH` for all three catalogs. The temporary database was removed.
- A separate real-source `--dry-run` also completed successfully; no operational database rebuild was run.

## Boundaries and remaining limitations

The current operational database still has the inherited QDMT provenance mismatch and Rooftop historical provenance gap. Phase 1b reports them; it does not automatically repair them. A new successful import history exists only after an explicitly invoked, validated build. CSV fallback files are tracked if the Rooftop loader selects them, in addition to retaining individual workbook hashes. The existing 718 discrepancy investigation, catalog registry, equipment-selection behavior, and unrelated diffuser/network/CAD/project features remain out of scope.
