# Al-Andalosia 2026 source dataset

This directory is the versioned source-of-truth boundary for the user-supplied
Al-Andalosia PDF bundle dated 2026-12-21.

## Files

- `manifest.json`: inventory of all 34 PDFs, byte sizes, page counts and SHA-256.
- `operating_points.json`: normalized, source-faithful operating-point dataset. It contains 630 prior records (252 SCD1/SCD2 supply, 168 SCD1/SCD2 return, 120 SCD3 and 90 legacy Round CCD) plus 90 new RCD supply points, for 720 records total. The new RCD transcription is kept as a distinct source revision; the prior Round CCD rows are not overwritten.
- `../../../al_andalosia_2026.py`: dataset validation and strict selection gate.

## Application registration

The application registry registers this dataset as a separate catalog version
(`al_andalosia_air_outlets_2026`) with `pending` / `unverified` status and
disabled selection. It is not written into the legacy SQLite tables. The legacy
Al-Andalosia catalog remains enabled and unchanged. Additional verified data can
be added to this version incrementally without replacing or silently mutating
legacy records.

## Compare new Round CCD data with the legacy baseline

The comparison helper reports differences without modifying either dataset:

```python
from catalog.al_andalosia_2026 import (
    compare_round_ccd_with_legacy,
    load_packaged_catalog,
)

dataset, _manifest = load_packaged_catalog()
differences = compare_round_ccd_with_legacy(dataset)
```

It checks airflow, total-pressure-drop values (with a rounding tolerance), NC labels and throw ranges. The old `catalog_data.py` arrays remain unchanged as the regression baseline.

## Verify the source archive

Run the committed verifier before re-importing or refreshing the PDFs:

```bash
python scripts/verify_al_andalosia_2026_archive.py "/path/to/ANDALOSIA DATA SHEET -20261221T015209Z-1-001.zip"
```

It checks the archive checksum, exact PDF filename set, each PDF SHA-256, byte size and page count against the committed manifest.

## Incremental data policy

This PR is the first **data-foundation phase**, not a claim that the manufacturer's
full catalog has been transcribed. The current 720 source rows are retained as a
partial, versioned dataset. Missing product families and tables will be added in
later data updates as their source pages are transcribed and reviewed.

Each future update must:
1. Preserve each source value and its printed unit. Store canonical conversions
   separately; never overwrite source values.
2. Reference the exact PDF SHA-256, PDF page, printed page (when present), table
   ID and unique row ID for every operating point.
3. Keep `An`, `AK` and `Aeff` independent.
4. Keep total pressure, static pressure, velocity pressure and pressure loss
   independent. A return static-pressure row must never enter a supply
   total-pressure curve.
5. Keep `NC`, `LwA`, sound-power dB(A), sound-pressure dB(A), and octave-band
   data as different metrics.
6. Treat throw as unusable for automatic selection unless its terminal velocity,
   direction and source condition are explicit.
7. Treat source transcription as distinct from supplier verification. Automatic
   selection remains disabled until source revision, test basis and
   family-specific engineering approval are recorded.
8. Keep the existing `catalog_data.py` and `diffuser_catalog_records.py`
   unchanged as the legacy regression baseline unless a separately reviewed
   migration explicitly changes them.

## Current review status

The bundle contains 34 PDFs. Most are scanned/image-only and have no embedded
text layer. The page inventory is complete, but row-level transcription and
visual verification remain incomplete. The current 720 rows are a partial
source transcription, not a complete or supplier-approved catalog. Do not infer
missing values from OCR or from a different Al-Andalosia document revision.


## New RCD transcription (2026-12-21)

The user-supplied `round_diffuser.pdf` transcription adds 90 points (9 sizes × 10 neck velocities) under family `round_ceiling_diffuser_supply`, model `RCD`. Its declared SHA-256 is preserved in `manifest.json` under `transcription_sources`; the PDF bytes were not available in this repository session for independent re-hashing. It is intentionally separate from the older 90-point `round_ccd_supply` table and does not replace those records.

The table is source-faithful and remains `transcribed_pending_review`, with `automatic_selection_approved=false`. The 18-inch / 700-FPM throw `14-12`, the 14-inch / 300-FPM pressure typography `.034`, and the `<20` NC labels are preserved. The 12-inch / 300-FPM point has a documented airflow check discrepancy: printed 225 CFM versus An × Vn = 235.5 CFM. See `docs/AL_ANDALOSIA_SQUARE_ROUND_AUDIT.md`.
