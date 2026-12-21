# Al-Andalosia Square and Round Diffuser Data Audit

**Scope:** current 2026 versioned data in `catalog/manufacturers/al_andalosia/2026/operating_points.json`, plus the new user-supplied Round Ceiling Diffuser (RCD) transcription.

## Dataset boundaries

| Family | Records | Review state | Automatic selection |
|---|---:|---|---|
| SCD1/SCD2 supply | 252 | Owner source-value reviewed; supplier confirmation pending | Disabled |
| SCD1/SCD2 return | 168 | Owner source-value reviewed; supplier confirmation pending | Disabled |
| SCD3 (one/two/three-way) | 120 | Owner source-value reviewed; supplier confirmation pending | Disabled |
| Prior Round CCD supply | 90 | Prior transcription; retained as historical comparison | Disabled |
| New Round Ceiling Diffuser RCD supply | 90 | `transcribed_pending_review` | Disabled |
| **Total** | **720** | | **Disabled** |

The 540 square rows remain the user's reviewed square source data. The checks below are non-destructive integrity and engineering-basis checks; they do not silently rewrite the source transcription or assert that the user's reviewed values are wrong.

## Square diffuser audit findings

1. **Raw text must remain raw.** Preserve AK `b` where printed, including the affected SCD1/SCD2 row; do not coerce it to a number. Preserve multi-part throw labels such as `14-12-35` and malformed-looking labels such as `41-51--72` exactly as transcribed.
2. **AK exceptions remain withheld.** The anomalous 18×18 square AK source values are not used as numeric calculator AK; keep the normalized numeric field null and retain the printed source text separately. Do not substitute the 4CCD round-neck AK values.
3. **SCD3 is not a numeric NC curve.** Its dB(A) values are sound-power data, not NC. Keep the separate throw values tied to their own terminal velocities, and do not synthesize a missing side-B airflow value.
4. **Return pressure is signed static pressure.** Negative values are expected under the recorded sign convention. Monotonicity checks must compare pressure magnitude or the declared static-pressure basis, not treat negative values as supply total-pressure inversions.
5. **Square supply / return / SCD3 are separate curves.** Never compare mixed units, variants, pressure bases or acoustic metrics as if they were one series.
6. **Square supply pressure inversions:** on printed page 12, SCD1/SCD2 21×21 Pt falls from 0.095 in.w.g. at 500 FPM to 0.036 at 600 FPM; 24×24 falls from 0.095 to 0.038. The airflow and neck velocity rise in both cases. Preserve both printed values and flag them for source-page / supplier review; do not smooth the curve.
7. **Return static-pressure anomaly:** on printed page 13, 9×9 at 300 FPM prints Ps=1.06 in.w.g. (normalized signed value −1.06), then 0.1 in.w.g. at 400 FPM (normalized −0.1). This is a large discontinuity. Preserve the printed magnitude and signed-basis convention; do not change it to 0.06 or infer a missing decimal.
8. **SCD3 three-way acoustic inversion:** for 200×200 mm, sound power drops from 37 dB(A) at 260 m³/h to 28 dB(A) at 310 m³/h while pressure loss rises. This is not NC; preserve as a source anomaly for confirmation.
9. Existing audit notes also preserve the 18×18 AK withholding, the 15×15 / 500-FPM 4SCD directional-flow transcription conflict, and the missing 3SCD side-B airflow. These are not silently normalized.

No Square source values were changed in this update. The square records remain unavailable to automatic selection until the existing per-point and family-specific approval gates are satisfied.

## New RCD source and provenance

The new table is stored as a separate family, `round_ceiling_diffuser_supply`, model `RCD`, with 90 rows (9 neck sizes × 10 velocities). It does not overwrite the prior `round_ccd_supply` family. Each point records PDF page 8, printed page 6, table `PAGE_8_T1`, a stable row ID, source units, and the full raw strings.

The user supplied source filename `round_diffuser.pdf` and SHA-256 `3cb402a1b9c7cf8405ef7d78809117865c3bb83b0f5de79ebefc425da7311749`. The PDF bytes were not available in this repository session, so this declared hash is retained as user-provided provenance and explicitly marked as not independently re-hashed. It is kept separate from the bundled archive's older Round PDF fingerprint.

## RCD checks and findings

- Neck velocity set: 300, 400, 500, 600, 700, 800, 1000, 1200, 1400 and 1600 FPM.
- Velocity pressure is stored independently from total pressure.
- An and AK are separate numeric fields, each with ft² units.
- Total pressure is monotonic by neck size in the supplied table.
- Numeric NC labels increase with velocity; `<20` remains a literal inequality and is never converted to 20 or 19.
- **Airflow continuity exception:** 12-inch at 300 FPM: printed airflow = 225 CFM; An × Vn = 0.785 × 300 = 235.5 CFM. Preserve 225 CFM and flag this row for source confirmation; do not replace it with the calculated value.
- **Throw anomaly:** 18-inch at 700 FPM prints `14-12`. Preserve it verbatim; do not infer `14-21`.
- **Pressure typography:** 14-inch at 300 FPM prints `.034`; retain that raw string and store 0.034 as the parsed numeric value.
- The source's page-5 sound-level definitions also contain inverted range labels `700 -600` and `900 -700`; they are documented as source-definition anomalies, not used to modify operating-point data.

## Differences from prior Round CCD table

The new RCD transcription differs from the previous 90-point Round CCD table in four cells:

| Size | Vn | Field | Prior | New transcription |
|---|---:|---|---:|---:|
| 8 in | 1400 FPM | NC | 48 | 47 |
| 14 in | 1200 FPM | Throw | 19-26 | 19-27 |
| 18 in | 1200 FPM | NC | 52 | 51 |
| 24 in | 1000 FPM | Airflow | 3150 | 3130 CFM |

These are revision differences, not automatically errors. Both source versions remain traceable until the source PDF revision is byte-verified and the differences are reconciled.

## Selection and UI integration

- Review UI displays the new RCD rows with raw An, AK, Vn, airflow, Pv, Pt, throw, NC and source provenance.
- The selection service receives RCD neck velocity, An, AK, velocity pressure, total pressure, airflow and source identifiers without collapsing their meanings.
- The 2026 registry includes all 720 points but remains disabled.
- Explicit catalog ID requests cannot bypass the disabled registry state, `verification_status`, or family approval gates.
- No RCD point is supplier-verified or automatically selectable in this change.
