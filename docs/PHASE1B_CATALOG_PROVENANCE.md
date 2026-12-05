# Phase 1b — Catalog Provenance, Integrity and Versioning

## Purpose

Phase 1b answers a question that engineering review always asks: *where did this
number come from, and has it changed since?* Every catalog record must be
traceable to a source file, a source document, a page, an import run and a hash of
the bytes that produced it.

## Provenance record

`catalog/schema.py::CatalogProvenance` is a frozen dataclass with fourteen fields:

| Field | Meaning |
| --- | --- |
| `catalog_id` | Stable registry identifier, e.g. `carrier_qdmt`. |
| `catalog_version` | Monotonic version string, e.g. `1`, `2`. |
| `manufacturer` | Manufacturer name as printed by the source. |
| `catalog_name` | Human-readable catalog name. |
| `source_file` | Path or filename of the imported source. |
| `source_document` | Document reference (workbook sheet, PDF title). |
| `source_page` | Page or sheet locator for the individual record. |
| `import_timestamp_utc` | ISO-8601 UTC timestamp of the import run. |
| `import_run_id` | Identifier of the `catalog_import_run` row. |
| `source_sha256` | SHA-256 of the whole source file. |
| `importer_version` | Version of the import engine that produced the record. |
| `import_status` | `imported`, `failed`, `pending`, `disabled`. |
| `validation_status` | `valid`, `warnings`, `invalid`, `unverified`. |
| `record_sha256` | SHA-256 of the canonical record payload. |

Provenance is **append-only**. `CanonicalEquipment.with_provenance()` refuses to
replace provenance that is already present and returns `self` unchanged. That
single rule is what makes it impossible for a later normalization or
reconciliation pass to erase the origin of a value.

## Value layers

The schema keeps four distinct layers instead of one mutated value:

1. **Original** — the exact string as printed in the source, including typographic
   glyphs such as `3/8”`. Stored in `CanonicalEquipment.original`.
2. **Normalized** — whitespace-collapsed, unicode-normalized text.
3. **Reconciled** — the value after cross-checking against a second source or
   against a computed relationship (for example, sensible capacity ≤ total
   capacity).
4. **Manually overridden** — a value a human deliberately changed, recorded with
   the override reason and never overwritten by a re-import.

Engineering code reads the **canonical** value; auditors read the **original**.

## SHA-256 verification

`catalog/readers.py::sha256_file()` streams the source in 1 MiB blocks, so hashing a
large workbook does not load it into memory. The hash is stored three times:

- on every record (`source_sha256`)
- on the registry entry for the catalog version
- in the `_metadata` table for the legacy database copies

A mismatch between the recorded hash and the file on disk is a hard failure of the
import plan, not a warning.

## Duplicate detection

Duplicate detection has two levels:

- **Catalog level** — registering a `(catalog_id, version)` that already exists is
  rejected unless `replace_existing=True` is passed explicitly.
- **Record level** — during `plan()`, every candidate record's `equipment_id` (or,
  for legacy tables, `system_model`) is compared against rows already stored in
  other catalogs. Collisions produce a `DuplicateFinding` that blocks `apply()`.

The detector deliberately **skips the catalog being imported**. Without that
exclusion a re-import would collide with its own previous rows and could never be
idempotent.

## Version tracking and change detection

A re-import of unchanged bytes produces `STATUS_UNCHANGED` and writes nothing: the
plan is compared field-by-field against the stored rows and the run is recorded as
a no-op. A re-import of changed bytes produces a diff in the plan preview.

Version bumps are **additive**. `_default_prefix()` maps version `1` to
`"{catalog_id}_"` and version `N>1` to `"{catalog_id}_v{N}_"`. A new version
therefore lands in its own table family and the old rows remain, which is what
allows a project saved against version 1 to keep resolving after version 2 is
imported.

## Import history and audit records

Three tables carry the audit trail:

- `catalog_import_run` — one row per `apply()` or dry run, with status, row count,
  source hash, importer version and timestamps.
- `catalog_import_issue` — one row per validation issue, linked to the run.
- `catalog_import_snapshot` — the pre-import row images needed for rollback.
- `catalog_registry_history` — registry events (`registered`, `metadata_updated`,
  `disabled`, `enabled`) with the acting version.

`ImportEngine.history()` and `ImportEngine.issues_for()` expose these without
requiring callers to write SQL.

## Consistency checks

`catalog/existing.py::verify_registry_consistency()` compares every registry entry
against the database: the table must exist and the stored row count must equal the
registry's declared count. Findings are reported as `table_missing` or
`record_count_mismatch`. `bootstrap_registry()` registers the three legacy
families (`""`/Carrier QDMT, `miraco_`, `rooftop_`) and the Al-Andalosia diffuser
catalog without modifying any data.

## The two database copies

The repository ships two SQLite files:

- `hvac_equipment.sqlite` — the working copy written by build and reconciliation
  scripts.
- `hap/resources/hvac_equipment.sqlite` — the packaged runtime snapshot, declared
  in `pyproject.toml` under `package-data` and asserted by
  `tests/test_release_contracts.py` and `.github/workflows/ci.yml`.

They are intended to be **byte-identical**. Phase 1b formalizes that contract with
two functions:

- `compare_database_copies(root, packaged)` — reports existence, size, SHA-256,
  byte identity and per-table row-count differences. It catches
  `sqlite3.DatabaseError` and reports `{"error": ...}` rather than crashing on a
  corrupt file.
- `sync_database_copies(root, packaged, dry_run=False)` — refuses to run unless
  `PRAGMA integrity_check` returns `ok` on the source, writes to a temporary file
  and `os.replace()`s it into position, then re-verifies identity.

At the time of writing both copies are byte-identical
(`sha256 c5b519104b6d482a921592ade3c33f3b4fbdaa832d263cff01e7dc22a1194cb0`,
614,400 bytes), both report `PRAGMA integrity_check = ok`, `user_version = 1` and
`application_id = 0x48564143`.

## Safe migrations and rollback

`apply()` runs inside a single `BEGIN IMMEDIATE` transaction. Before writing it
snapshots the affected rows into `catalog_import_snapshot`. If any statement
fails, the transaction rolls back and no partial data is left behind — the failure
path is covered by `tests/test_catalog_import_engine.py`.

`rollback(run_id)` restores the snapshot. Rolling back the very first import of a
catalog removes the catalog entirely; rolling back a later import restores the
previous row set. Both paths are tested.

## Test coverage

| Test module | Tests | Focus |
| --- | --- | --- |
| `tests/test_catalog_provenance.py` | 8 | provenance fields, immutability, hashing |
| `tests/test_catalog_import_history.py` | 7 | run/issue/snapshot records |
| `tests/test_catalog_verification.py` | 11 | registry/database consistency |
| `tests/test_catalog_import_engine.py` | 16 | idempotence, duplicates, rollback, versioning |
| `tests/test_phase1_integration.py` | 9 | provenance survival across re-import and version bump |
