# Al-Andalosia 2026 PDF review matrix

Source: user-uploaded archive `ANDALOSIA DATA SHEET -20261221T015209Z-1-001.zip`.
The exact archive and each PDF are fingerprinted in `manifest.json`.

**Status vocabulary**
- `visually_sampled`: selected pages were rendered and visually inspected; this is not a complete row transcription.
- `OCR_pass_completed`: all pages were OCR-processed; OCR text is a review aid, not a verified transcription.
- `OCR_partial`: only selected pages were OCR-processed.
- `text_layer_available`: a native PDF text layer exists on some/all pages; extracted text has not been fully audited.
- `inventory_only`: filename, page count and text-layer coverage recorded; content extraction is still pending.
- No row-level operating point is approved by this matrix.

## Diffuser and air-terminal PDFs

| PDF | Pages | Identified content / usable app data | Review status | Next engineering action |
|---|---:|---|---|---|
| 01 Square Ceiling Diffuser | 22 | AND-GI-SCD1/SCD2 supply tables; SCD3 variants; An, AK, neck velocity, CFM, total pressure, throw, NC; Intertek test-certificate pages | partially_transcribed + visually_sampled (PDF pp. 9–14 / printed pp. 7–12: 252 SCD1/SCD2 supply points; PDF pp. 15–16 / printed pp. 13–14: 168 return points; PDF pp. 17–19 / printed pp. 15–17: 120 SCD3 points) | SCD1/SCD2 supply pages 9–14 now contain 252 points, including 207 new points from pages 10–14. The 207 additions are pending human/supplier review; no row is approved for automatic selection. Return pages 15–16 remain transcribed (168 points across 28 sizes and six velocities). Ps is stored as signed negative static pressure, NC retains the stated 10 dB room-attenuation basis, and the printed 9×9 / 300 FPM Ps value 1.060 is preserved as a source anomaly. Verify that anomaly and the non-monotonic three-way sound-power row with the supplier. Keep SCD1/SCD2 and SCD3 variants distinct; verify certificate scope and exact sample/model coverage. |
| 02 Round Ceiling Diffuser | 11 | CCD supply performance: neck size/area, AK, velocity pressure, CFM, total pressure drop, throw, NC | partially_transcribed + visually_sampled (PDF p. 8 / printed p. 6: 90 operating points) | Compare every row with legacy CCD arrays; source NC/pressure differences and one inverted throw label are preserved as regression findings. |
| 03 Swirl Diffuser | 27 | AND-GI-SW variants, square/round swirl, effective area, dimensions, plenum/spigot geometry, pressure-drop and sound-power curves | visually_sampled (selected geometry/performance pages) | Digitize graphs with traceable curve points; do not reuse CCD/4-way equations or assume plotted curves are table values. |
| 04 Linear Slot Diffuser | 17 | AND-GI-SL80 tables; parallel/perpendicular discharge; 1/2, 3/4 and 1 inch slot widths; slot count, CFM, total pressure, throw, colour-coded sound bands | visually_sampled (PDF pp. 13–15) | Transcribe each table separately. Preserve pressure values exactly; flag non-monotonic printed pressure cells on PDF pp. 14–15 for supplier confirmation. |
| 05 Linear Ceiling Diffuser | 10 | AND-GI-LCD1/LCD2; construction, blade/profile, plenum and installation geometry | OCR_pass_completed | Check whether any complete performance tables exist before creating selection curves. |
| 06 Linear Bar Grille | 13 | AND-GI-LBG variants, blade/neck geometry, damper/accessory details, possible performance/certificate pages | OCR_pass_completed | Transcribe free area and any published airflow/pressure/acoustic tables; keep bar-grille family separate from linear slot. |
| 07 Register (single/double deflection) | 16 | Blade deflection angles, face/core velocity, CFM, total pressure, throw; throw definitions include terminal-velocity criteria | OCR_pass_completed | Separate single and double deflection tables and each blade-angle condition; do not infer NC from non-NC acoustic values. |
| 08 Floor and Perforated Floor Grill | 10 | Floor outlet dimensions, perforation/open area, construction and any published performance data | inventory_only | Review every page; extract load rating and installation constraints as well as air data. |
| 08 Steel Floor Grill | 20 | Steel floor-grille construction and dimensions | text_layer_available (16/20 pages) | Verify material, load/finish and open-area data; performance extraction pending. |
| 12 Jet Nozzle | 11 | Nozzle sizes and performance tables with CFM, throw, pressure and NC; source notes specify throw condition | OCR_partial (performance pages 7–9 inspected) | Transcribe each size/operating point and preserve its throw terminal-velocity condition and damper setting. |
| 13 Ball Jet Nozzle | 9 | Ball-jet outlet family | inventory_only | Extract aiming/deflection range and all performance curves before selection support. |
| 14 Eye Ball Jet Nozzle | 8 | Eye-ball/adjustable jet outlet family | inventory_only | Extract orientation limits, dimensions and performance curves. |
| 15 Drum Jet Nozzle | 7 | Drum-jet outlet family | inventory_only | Extract drum geometry, adjustment limits and performance curves. |
| 16 Disc Valve | 8 | Disc-valve outlet family | inventory_only | Determine supply/return use and extract diameter, airflow, pressure and acoustic data if published. |
| 24 Displacement Diffuser | 7 | Displacement-ventilation terminal | inventory_only | Requires a dedicated low-velocity displacement design method; do not use ceiling-diffuser throw rules. |

## Other HVAC product PDFs

| PDF | Pages | Potential app use | Review status |
|---|---:|---|---|
| 09 Access Panel | 8 | Access-panel dimensions, materials and CAD/BOM metadata | inventory_only |
| 10 Louver | 16 | Louver dimensions, free area, face velocity and pressure drop | inventory_only |
| 11 Sand Trap Louver | 12 | Sand/dust separation geometry and pressure/weather performance | inventory_only |
| 17 Non-return Damper Shutter | 11 | Backdraft direction, opening pressure and leakage data | inventory_only |
| 18 Volume Damper | 23 | Damper dimensions, blade configuration, control and pressure data | inventory_only |
| 19 Fire Damper | 15 | Fire rating, installation, actuator/fusible link and certification | inventory_only; safety-critical |
| 20 Motorized Fire Smoke Damper | 16 | Actuator, electrical, fire/smoke and leakage data | text_layer_available (14/16 pages); safety-critical |
| 20 Smoke Damper | 7 | Smoke rating, actuator and leakage data | inventory_only; safety-critical |
| 21 Pressure Relief Damper | 10 | Start-open pressure, dimensions and relief performance | inventory_only |
| 22 Duct Access Door | 11 | Door size, frame, gasket and pressure rating | inventory_only |
| 23 Acoustic Louver | 6 | Octave-band insertion loss, pressure drop and face velocity | inventory_only |
| 25 Operating Theater Plenum | 11 | Plenum/filter geometry, airflow uniformity and pressure drop | inventory_only; specialist application |
| 26 Duct Heater | 10 | Heating capacity, electrical supply, airflow and safety interlocks | inventory_only; separate equipment selector |
| 27 VAV Box | 65 | VAV minimum/maximum airflow, pressure, sound, actuator/controller and reheat data | text_layer_available (59/65 pages) |
| 28 Protective Grill | 4 | Protective-grille geometry, material and open area | text_layer_available (3/4 pages) |
| 29 Plenum Box | 5 | Plenum dimensions, inlet/spigot, insulation and damper options | text_layer_available (3/5 pages) |
| Duct Work | 36 | Duct construction and installation reference | text_layer_available (36/36 pages; sparse extracted text) |
| Company Profile | 34 | Manufacturer identity and provenance only | text_layer_available (3/34 pages) |
| Product List | 14 | Manufacturer product-family index | text_layer_available (1/14 pages) |

## Cross-document engineering safeguards

1. Never merge supply and return tables unless the manufacturer explicitly defines the same pressure and airflow basis.
2. Keep `An`, `AK`, `Aeff` and free-area ratio as separate quantities.
3. Keep total pressure, static pressure, velocity pressure and pressure loss distinct.
4. Keep `NC`, `LwA`, sound power dB(A), sound pressure dB(A) and octave-band data distinct.
5. Every throw must carry its terminal velocity, direction and stated test/selection condition.
6. A certificate applies only to the sample, model, size and test scope explicitly named in that certificate.
7. OCR is a transcription aid only. Ambiguous cells must be checked against page images and/or confirmed by Al-Andalosia.
8. The new 2026 dataset remains disabled for automatic selection until row-level transcription, source verification and family-engine approval are complete.


## SCD1/SCD2 supply pages 10–14: transcription audit notes

The 207 additional points from PDF pages 10–14 (printed pages 8–12) were transcribed from the user-provided multi-pass audited tables. Their status is `transcribed_pending_review`; `family_engine_approved=false`; dataset-level automatic selection remains disabled.

| PDF page | Size | Cell / condition | Verbatim value | Required handling |
|---:|---|---|---|---|
| 11 | 15 x 15 | Vn 300 FPM, Th | `12.17-30` | Preserve punctuation exactly; review against page image/supplier. |
| 12 | 15 x 12 | Vn 250 FPM, Th | `19-13-23` | Preserve non-monotonic string; do not reorder or correct. |
| 13 | 21 x 15 | Vn 300 FPM, Th | `13-12-31` | Preserve non-monotonic string. |
| 13 | 18 x 18 | Vn 700 FPM, Th | `31-38--54` | Preserve double hyphen. |
| 13 | 24 x 15 | Vn 300 FPM, Th | `14-12-36` | Preserve non-monotonic string. |
| 13 | 21 x 18 | AK (all velocities) | `b` | Raw value retained; normalized numeric AK omitted rather than guessed. |
| 13 | 21 x 18 | Vn 300 FPM, Th | `14-12-35` | Preserve non-monotonic string. |
| 13 | 24 x 18 | Vn 400 FPM, Th | `33-32-47` | Preserve non-monotonic string. |
| 14 | 21 x 21 | Vn 600 FPM, Pt | `0.036` | Preserve printed pressure; supplier confirmation required. |
| 14 | 24 x 24 | Vn 600 FPM, Pt | `0.038` | Preserve printed pressure; supplier confirmation required. |
| 14 | 24 x 24 | Vn 700 FPM, Th | `41-51--72` | Preserve double hyphen. |
| 10–14 | All sizes | NC at low neck velocities | `<15` where printed | Retain as literal NC upper-bound string; never coerce to 0 or 15. |

No interpolation, extrapolation, throw parsing, endpoint reordering, pressure smoothing, or inferred AK correction is applied. The supplied transcription was not independently re-rendered from PDF bytes in this PR; the manifest SHA-256 identifies the source PDF already present in the uploaded bundle, not a newly recalculated digest in this change.


## New user-supplied Round Ceiling Diffuser transcription — RCD

| PDF | Pages | Extracted data | Review status | Engineering action |
|---|---:|---|---|---|
| `round_diffuser.pdf` (separately supplied transcription source) | 11 | Fixed horizontal-pattern RCD; page 8 / printed page 6; 9 sizes × 10 neck velocities = 90 supply points | `transcribed_pending_review`; automatic selection disabled | Kept as a separate revision from the bundled legacy Round CCD table. The declared SHA-256 is recorded in `manifest.json` but the PDF bytes were not available for independent re-hashing. Preserve Throw `14-12`, Pt `.034`, and NC `<20`; review the 12-inch / 300-FPM airflow discrepancy (225 printed vs 235.5 from An×Vn). Compare with the prior Round CCD table and resolve the four changed cells before any future approval. |

## Square-family audit boundary

The 540 square records remain source-owner-reviewed only; this does not imply supplier verification or automatic-selection approval. Preserve source strings such as AK `b`, Throw `14-12-35`, and Throw `41-51--72`; keep withheld AK values null in normalized numeric fields; do not infer throw endpoints or map dB(A) sound power to NC. Signed negative return static pressure is a different basis from supply total pressure and must not be treated as a pressure inversion. Known 3SCD directional-flow and 18×18 AK questions remain explicitly gated.
