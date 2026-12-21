# Al-Andalosia 2026 source dataset

This directory is the versioned source-of-truth boundary for the user-supplied Al-Andalosia PDF bundle dated 2026-12-21.

## Files

- `manifest.json`: inventory of all 34 PDFs, byte sizes, page counts and SHA-256 fingerprints.
- `operating_points.json`: 630 source-faithful records: 252 SCD1/SCD2 supply, 168 SCD1/SCD2 return, 120 SCD3 and 90 Round CCD supply points.
- `../../../al_andalosia_2026.py`: dataset validation and strict selection gate.

## Application registration

The application registry registers this dataset as a separate catalog version (`al_andalosia_air_outlets_2026`) with pending / unverified status and disabled selection. It is not written into the legacy SQLite selection tables. The Review UI and diffuser-selection service read this versioned source dataset; the legacy Al-Andalosia catalog remains enabled and unchanged.

## Round CCD source reconciliation

The 90-point Round Ceiling Diffuser supply table is from `02  ROUND CEILLING DIFFUSER.pdf`, PDF page 8 / printed page 6. The PDF was extracted from the user-provided 2026 archive and its SHA-256 was verified as:

`fba78a08567c50472b0061d389567e2bc50b069d681f46f65663f31bb2e5aaf4`

The current database transcription had four incorrect cells relative to that source page; these are corrected in the current data. The old values are retained in `docs/AL_ANDALOSIA_SQUARE_ROUND_AUDIT.md` as an audit trail. The user-reported alias `round_diffuser.pdf` / SHA-256 `3cb402a1b9c7cf8405ef7d78809117865c3bb83b0f5de79ebefc425da7311749` is retained as alternate metadata but was not independently matched to the archive bytes.

Source-level engineering discrepancies remain: 12-inch at 300 FPM prints 225 CFM while An×Vn gives 235.5 CFM; and the Throw basis conflicts between the page-5 definitions (200/100-FPM terminal velocities) and the page-8 note (50 FPM). The page-5 sound-level velocity ranges are printed in descending order. Preserve all source text and flag for manufacturer clarification.

## Incremental data policy

This is a partial catalog transcription, not a claim that the manufacturer's full catalog has been digitized. Each operating point preserves PDF filename, SHA-256, PDF page, printed page, table ID, row ID, source units and raw source text.

1. Preserve each source value and its printed unit. Store canonical conversions separately; never overwrite source values.
2. Keep An, AK and Aeff independent.
3. Keep total pressure, static pressure, velocity pressure and pressure loss independent. A return static-pressure row must never enter a supply total-pressure curve.
4. Keep NC, LwA, sound-power dB(A), sound-pressure dB(A), and octave-band data as different metrics.
5. Treat throw as unusable for automatic selection unless its terminal velocity, direction and source condition are explicit.
6. Treat source transcription as distinct from supplier verification. Automatic selection remains disabled until source revision, test basis and family-specific engineering approval are recorded.
7. Keep legacy `catalog_data.py` and `diffuser_catalog_records.py` unchanged as the regression baseline unless a separately reviewed migration explicitly changes them.

## Current review status

The archive contains 34 PDFs. Most are scanned/image-only and have no embedded text layer. The current 630 rows are a partial source transcription, not a complete or supplier-approved catalog. Do not infer missing values from OCR or from a different Al-Andalosia document revision.
