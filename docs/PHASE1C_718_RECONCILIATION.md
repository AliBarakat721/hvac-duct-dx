# Phase 1c — Carrier 718 Catalog Reconciliation

## Scope

Phase 1c re-validates the Carrier 30-718 reconciliation that was originally
proposed in PR #21. It does **not** blindly copy that PR's data. Every value was
re-derived from the source workbook and the PDF, compared against the live schema,
and only then applied.

## Root cause of the original failure

The failing test was:

```
tests/test_catalog_718.py::test_718_equipment_record_matches_catalog_page_10
assert record.pipe_liquid_inch == "3/8"
```

The database contained `3/8”` (ASCII `3/8` followed by U+201D RIGHT DOUBLE
QUOTATION MARK). The naive reading is "the database has a typo". The actual cause
was different, and it matters:

1. The `_metadata.qdmt_sha256` recorded in the database was
   `f82b45c…`, while the workbook on disk hashed to `44ecb64…`. The database was a
   **stale artifact** built from an older workbook revision, not a transcription
   bug in the reconciliation script.
2. The PDF itself is inconsistent. Extracting page 10 with
   `pdftotext -layout -f 10 -l 10 Ceiling_Concealed_Ducted_Split_Systems.pdf`
   yields, in a **single row**, `1/4"` (ASCII 0x22) and `1/4”` (U+201D), and the
   liquid-line cell prints `3/8”`.

So the source genuinely mixes glyphs. A global "strip all quote characters"
fix would have been wrong: it would corrupt `O'Brien`-style names, destroy the
original evidence, and hide the fact that the source is inconsistent.

## Canonicalization policy

The policy is three-layered, and it is applied everywhere, not just to this test:

| Layer | Rule |
| --- | --- |
| **Original** | Preserved byte-for-byte in `CanonicalEquipment.original`. `3/8”` stays `3/8”`. |
| **Canonical** | `catalog/normalization.py::canonical_inch()` collapses every inch glyph — `"`, `“`, `”`, `″`, `′`, `´` — to the ASCII form, but only for fields declared in `INCH_FIELDS`. `3/8”` becomes `3/8`. |
| **Numeric** | `inch_decimal()` uses `decimal.Decimal` on the fraction, so `3/8` is exactly `0.375` with no float drift. `decimal_inch_to_mm()` then gives `9.525 mm`. |

`strip_inch_glyphs()` is a separate, explicitly named function. It is never
applied globally to free text; `tests/test_catalog_normalization.py` asserts that
`O'Brien` survives untouched.

Because the canonical value for `pipe_liquid_inch` is now `3/8`, the test passes
against the real data without weakening the assertion. The test was not edited.

## What was actually changed

The reconciliation touched 129 values across the two database copies:

| Change | Count |
| --- | --- |
| `equipment_model` field updates (dimensions, weights, pipe sizes, airflow) | 47 |
| `heating_performance.source_page` backfills | 81 |
| `_metadata` key corrected (`qdmt_sha256`) | 1 |

No rows were deleted. No tables were dropped. `PRAGMA integrity_check` returns
`ok` after the migration, and `user_version` / `application_id` are unchanged.

## Nominal vs. performance data

The schema keeps nominal nameplate data (`equipment_model`) strictly separate from
performance tables (`cooling_performance`, `heating_performance`, `airflow_point`,
`sound_level`). The reconciliation writes only to the table that owns each field.
A nominal capacity is never overwritten by an interpolated performance point, and
a performance point is never promoted into the nominal record.

## Manual overrides

The reconciliation is idempotent and will not clobber a manual override. If a
field is marked manually overridden in provenance, the plan reports it as skipped
and records the reason. Re-running the reconciliation on an already-reconciled
database produces zero changes.

## Plan / apply / verify / rollback

The reconciliation runs through the same machinery as any other catalog import:

- **plan** — computes the diff, reports every intended change, and refuses to
  proceed if the source hash does not match the recorded hash.
- **apply** — transactional, backed up, restricted to the intended records and
  fields.
- **verify** — re-reads the database, re-checks the 718 record against page 10,
  and runs `PRAGMA integrity_check`.
- **rollback** — restores the pre-migration snapshot and reproduces the original
  database hash exactly.

## Synchronization of the two database copies

After reconciliation, `catalog/existing.py::sync_database_copies()` copies the
working database to `hap/resources/hvac_equipment.sqlite` atomically and verifies
that the two files are byte-identical. Both copies now hash to
`c5b519104b6d482a921592ade3c33f3b4fbdaa832d263cff01e7dc22a1194cb0`.

## Test coverage

`tests/test_catalog_718.py` contains 20 tests covering the 718 record against page
10, the performance rows, the heating source-page backfill, the metadata hash, and
the preservation of the nominal/performance split. All 20 pass.
