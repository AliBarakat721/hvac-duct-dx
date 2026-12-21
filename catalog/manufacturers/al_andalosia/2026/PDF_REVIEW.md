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
| 01 Square Ceiling Diffuser | 22 | AND-GI-SCD1/SCD2 supply and return tables; SCD3 variants; An, AK, neck velocity, CFM, pressure, throw, NC / sound-power fields | partially_transcribed + visually_sampled (PDF pp. 9–19 / printed pp. 7–17: 540 operating points) | Preserve the source values. Page 13 / printed 11 confirms AK `b` for 21×18 and the multi-part throw labels; page 14 / printed 12 confirms the 21×21 and 24×24 supply Pt inversions; page 15 / printed 13 confirms 9×9 return Ps=0.060 at 300 FPM and 0.103 at 400 FPM (stored as negative gauge values); page 19 / printed 17 confirms the SCD3 three-way 200×200 mm sound-power drop 37→28 dB(A). These are printed-source anomalies, not transcription fixes. |
| 02 Round Ceiling Diffuser | 11 | Supply round ceiling diffuser performance table; 9 sizes × 10 neck velocities = 90 operating points | visually inspected PDF p. 8 / printed p. 6; 4 prior database cells corrected to source | The source page confirms NC 47 for 8-inch/1400 FPM, Throw 19-27 for 14-inch/1200 FPM, NC 51 for 18-inch/1200 FPM, and 3130 CFM for 24-inch/1000 FPM. Keep 12-inch/300-FPM airflow at printed 225 CFM and flag An×Vn discrepancy. Preserve Throw 14-12 and Pt .034 verbatim. |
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
| 15 Drum Jet Nozzle | 7 | Drum-jet outlet family | inventory_only | Extract performance tables and mounting geometry. |
| 16 Disc Valve | 8 | Disc valve family | inventory_only | Extract pressure/flow and adjustment data. |
| 24 Displacement Diffuser | 16 | Displacement diffuser family | specialist_engine_required | Requires a separate low-velocity displacement selection model. |

## Square transcription status

The 540 Square rows are owner source-value reviewed, but not supplier-certified and not approved for automatic selection. The page-level anomalies above remain verbatim and are blocked from being treated as clean monotonic curves until reviewed.

## Automatic selection

All 630 2026 operating points remain disabled for automatic selection. The legacy tables remain available as regression baselines; the new source rows remain separate and review-only.
