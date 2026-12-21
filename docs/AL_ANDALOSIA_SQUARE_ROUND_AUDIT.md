# Al-Andalosia Square and Round Diffuser Data Audit

**Sources:** exact PDFs extracted from the user-provided 2026 archive. The archive SHA-256 is `858c8a4f281d0862ec2045d876f8a7d3578d9b0ff2143851ba70c336a8a1e6a7`.

## Dataset boundaries

| Family | Records | Review state | Automatic selection |
|---|---:|---|---|
| SCD1/SCD2 supply | 252 | Owner source-value reviewed; supplier confirmation pending | Disabled |
| SCD1/SCD2 return | 168 | Owner source-value reviewed; supplier confirmation pending | Disabled |
| SCD3 (one/two/three-way) | 120 | Owner source-value reviewed; supplier confirmation pending | Disabled |
| Round CCD supply | 90 | Source page 8 / printed page 6 visually reconciled; pending review | Disabled |
| **Total** | **630** | | **Disabled** |

The 540 Square rows remain the user's reviewed source data. The checks below are non-destructive integrity and source-page checks; they do not silently rewrite the source transcription.

## Square diffuser source anomalies confirmed against the 2026 PDF

1. **SCD1/SCD2 supply pressure inversions — source PDF page 14 / printed page 12.** The 21×21 table prints Pt=0.095 in.w.g. at 500 FPM and 0.036 at 600 FPM. The 24×24 table prints 0.095 at 500 FPM and 0.038 at 600 FPM. Airflow and velocity increase while printed total pressure drops. The repository values match the page image; this is a printed-source anomaly, not a transcription error. Do not smooth or auto-correct.
2. **SCD1/SCD2 return static-pressure discontinuity — source PDF page 15 / printed page 13.** The 9×9 row is confirmed by the user's detailed source review as Ps=0.060 in.w.g. at 300 FPM and 0.103 in.w.g. at 400 FPM. Store signed gauge values −0.060 and −0.103 while preserving the positive printed magnitudes in raw_values. This supersedes the prior repository transcription (1.06 and 0.1).
3. **SCD3 three-way acoustic inversion — source PDF page 19 / printed page 17.** For 200×200 mm, the source prints sound power 37 dB(A) at 260 m³/h and 28 dB(A) at 310 m³/h while pressure loss rises. This is a non-monotonic sound-power point, not NC. The transcription matches the page image; keep it flagged.
4. **AK and throw typography — source PDF page 13 / printed page 11.** The 21×18 row prints AK as literal `b`; the 21×18 / 300-FPM throw prints `14-12-35`; and the 18×18 / 700-FPM throw preserves the unusual multi-part source string. These must not be coerced into numeric AK or reordered throw endpoints.
5. **SCD3 directionality.** Keep each published throw tied to its terminal velocity. Do not invent missing directional airflow or map dB(A) sound power to NC.

No Square operating-point values were changed in this update. These are confirmed source anomalies, not values to be silently corrected. Square three-part Throw labels map to terminal velocities 150/100/50 FPM; pattern factors relative to 4-Way are 3-Way +10–20%, 2-Way +20–30%, and 1-Way +40–50%. These are source-specific rules and remain subject to the exact model/table scope. All affected records remain pending review and blocked from automatic selection.

## Round CCD source reconciliation

The 90-point supply table is from `02  ROUND CEILLING DIFFUSER.pdf`, SHA-256 `fba78a08567c50472b0061d389567e2bc50b069d681f46f65663f31bb2e5aaf4`, PDF page 8 / printed page 6. The PDF was extracted from the user's 2026 archive and the page image was visually inspected.

Four numeric/source-label cells and one raw-format field in the previous repository transcription did not match the printed page and are corrected now:

| Size | Vn | Field | Previous repository value | Printed source / corrected value |
|---|---:|---|---:|---:|
| 8 in | 1400 FPM | NC | 48 | 47 |
| 14 in | 1200 FPM | Throw | 19-26 | 19-27 |
| 18 in | 1200 FPM | NC | 52 | 51 |
| 24 in | 1000 FPM | Airflow | 3150 | 3130 CFM |
| 14 in | 300 FPM | Raw Pt typography | 0.034 | .034 (numeric value remains 0.034) |

These are corrected transcription errors against the same source PDF, not a second RCD revision. The Pt numeric value is unchanged; only the source-faithful raw string is restored. No duplicate 90-point family is added.

### Remaining Round source anomalies

- **Airflow continuity:** 12-inch at 300 FPM prints 225 CFM; An×Vn = 0.785×300 = 235.5 CFM. The source page itself prints 225. Preserve 225 and flag it for manufacturer clarification; do not replace it with the calculated value.
- **Throw:** 18-inch at 700 FPM prints `14-12`. Preserve it verbatim; do not infer `14-21`.
- **Pressure typography:** 14-inch at 300 FPM prints `.034`; preserve raw typography and numeric 0.034.
- **NC:** all `<20` labels remain strings, not numeric values.
- **Sound-level range definitions — source PDF page 5 / printed page 3.** The table prints descending neck-velocity ranges `700 -600`, `900 -700`, `1100 -900` and `1600-1100`. Preserve the labels verbatim; do not reverse them silently.
- **Throw terminal-velocity basis conflict.** Page 5 defines minimum Throw at 200 FPM (70-FPM residual) and maximum Throw at 100 FPM (35-FPM residual), but the note below the performance table on page 8 says `Terminal Velocity = 50 FPM`. Preserve both statements and do not use a Throw value as a verified max-throw constraint until the manufacturer clarifies the intended basis.

The user-reported alias `round_diffuser.pdf` / SHA-256 `3cb402a1b9c7cf8405ef7d78809117865c3bb83b0f5de79ebefc425da7311749` is retained in manifest metadata as an alternate fingerprint, but it was not independently matched to archive bytes. Every operating point now references the exact archive PDF and verified SHA-256 above.

## Application and selection integration

- The Review UI displays all 630 source records, including raw An, AK, Vn, CFM, Pv, Pt, Throw, NC and PDF/table/row provenance.
- The selection service receives neck velocity, An, AK, velocity pressure, airflow basis, total pressure, raw acoustic/throw labels and source identifiers.
- The 2026 catalog remains disabled; all 90 Round CCD points are pending review and all Square points remain unapproved for automatic selection.
- Explicit catalog ID requests cannot bypass the disabled registry state, per-point verification, or family approval gates.
