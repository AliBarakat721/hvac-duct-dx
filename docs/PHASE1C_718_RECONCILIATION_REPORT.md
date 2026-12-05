# Phase 1c — Carrier 718 Catalog Reconciliation

## 1. Scope and branch

This phase reconciles the Carrier 718 ceiling-concealed ducted split catalog
(`53QDMT12/18/24/30/36/42-718`) stored in the shipped SQLite artifact against the
original Carrier source document. It is deliberately isolated from Phase 1b.

| Item | Value |
|---|---|
| Branch | `fix/phase-1c-718-catalog-reconciliation` |
| Base branch | `integration/phase-1a-1b-catalog-selection` |
| Base commit | `a773b066bd0e727880abfc5569479a5062ec746d` |
| Base verified as ancestor | yes (`git merge-base --is-ancestor`) |
| Worktree at start | clean |

The branch was created only after confirming the repository state and that no
existing `fix/phase-1c-*` branch or work was present to overwrite.

## 2. Sources and page references

| Source | Identity | Notes |
|---|---|---|
| Carrier PDF | `Ceiling_Concealed_Ducted_Split_Systems.pdf` | 45 pages, Adobe InDesign, Rev. (0) 2012, sha256 `47dfb04420ff4e62efaf6a31068d3515df19d63c749bcaf7ba2d25cd54d67aff` |
| Workbook (DB source of truth) | `data/Ceiling Concealed Ducted Split Systems.xlsx` | sha256 `44ecb643ffef46d856b6e47793e405b298121db02820128c8a8dcceca5d9246f` |

Page mapping (PDF page numbers, verified by rendering each page):

| PDF page | Content |
|---|---|
| 10 | Technical specifications: 53QDMT12/18/24/30-718 |
| 11 | Technical specifications: 53QDMT36/42-718 |
| 20 | 53QDMT30-718 cooling performance data (ESP 0–0.16 in.wg) |
| 21 | 53QDMT30-718 cooling performance data (ESP 0.20–0.32 in.wg) |
| 36–37 | 53QDMT30-718 heating performance data |
| 38–39 | 53QDMT36-718 heating performance data |
| 40–41 | 53QDMT42-718 heating performance data |

Every catalog value in this report is cited to one of these pages. The workbook
was verified cell-by-cell against pages 10 and 11 before any database write was
allowed (`assert_workbook_matches_pdf` in the migration tool).

## 3. Current (pre-migration) catalog values

The pre-migration database (`hvac_equipment.sqlite`, sha256
`0151e8b9cef8d7348b4d127f9672dbab2ab90d5ae25651b4b93e1689bc2c7b76`) was built
from an **older** workbook: `_metadata.qdmt_sha256` recorded `f82b45c…`, while
the workbook in the tree is `44ecb64…`. As a result:

* `53QDMT12-718`, `53QDMT18-718`, `53QDMT24-718` had 14 NULL catalog fields each.
* `53QDMT30-718` had 5 malformed fields, including a wrong indoor sound level
  (`48.2 / 42.4 / 40.8 @ 0.16 in.wg …` instead of `46.8 / 42.4 / 40.8`).
* `heating_performance.source_page` was NULL for the second heating page of
  30/36/42-718 (81 rows).

## 4. Verified source values

Values were read from PDF page 10 and confirmed visually at 200 dpi. The
workbook matches the PDF exactly for all six 718 models, including the
typographic pipe glyphs (`3/8”`, `3/4”`) and the high/medium/low airflow series.

## 5. Reconciliation table

Fields that already matched the PDF are shown as `match`; the corrections are
the rows marked `correct`. Values are quoted exactly as stored (typographic
right double quote `”` = U+201D).

### 53QDMT12-718 (PDF page 10)

| Field | Current DB value | Original PDF value | PDF page | Difference | Recommended action |
|---|---|---|---|---|---|
| rated_cooling_btuh | 13000.0 | 13000 | 10 | match | none |
| rated_heating_btuh | 12700.0 | 12700 | 10 | match | none |
| max_esp_inwg | 0.16 | 0.16 | 10 | match | none |
| indoor_dimensions_mm | '700 x 210 x 635 mm' | '700 x 210 x 635 mm' | 10 | match | none |
| outdoor_dimensions_mm | '780 x 540 x 250 mm' | '780 x 540 x 250 mm' | 10 | match | none |
| power_supply | '220-240/1/50' | '220-240/1/50' | 10 | match | none |
| compressor_type | None | 'Rotary' | 10 | NULL -> value | correct |
| refrigerant_type | None | 'R22 / Flare' | 10 | NULL -> value | correct |
| outdoor_sound_dba | None | 56 | 10 | NULL -> value | correct |
| outdoor_weight_kg | None | 34 | 10 | NULL -> value | correct |
| pipe_liquid_inch | None | '1/4”' | 10 | NULL -> value | correct |
| pipe_gas_inch | None | '1/2”' | 10 | NULL -> value | correct |
| max_pipe_length_m | None | 10 | 10 | NULL -> value | correct |
| max_height_diff_m | None | 4 | 10 | NULL -> value | correct |
| drain_hose_mm | None | 25 | 10 | NULL -> value | correct |
| nominal_airflow_cfm | None | '440 / 290 / 250' | 10 | NULL -> value | correct |
| nominal_airflow_m3h | None | '678 / 492 / 424' | 10 | NULL -> value | correct |
| indoor_sound_dba | None | '38.1 / 29.4 / 25.6' | 10 | NULL -> value | correct |
| heating_input_w | None | 1045 | 10 | NULL -> value | correct |
| heating_current_a | None | 5.1 | 10 | NULL -> value | correct |

### 53QDMT18-718 (PDF page 10)

| Field | Current DB value | Original PDF value | PDF page | Difference | Recommended action |
|---|---|---|---|---|---|
| rated_cooling_btuh | 20500.0 | 20500 | 10 | match | none |
| rated_heating_btuh | 19000.0 | 19000 | 10 | match | none |
| max_esp_inwg | 0.24 | 0.24 | 10 | match | none |
| indoor_dimensions_mm | '920 x 210 x 635 mm' | '920 x 210 x 635 mm' | 10 | match | none |
| outdoor_dimensions_mm | '760 x 590 x 285 mm' | '760 x 590 x 285 mm' | 10 | match | none |
| power_supply | '220-240/1/50' | '220-240/1/50' | 10 | match | none |
| compressor_type | None | 'Rotary' | 10 | NULL -> value | correct |
| refrigerant_type | None | 'R22 / Flare' | 10 | NULL -> value | correct |
| outdoor_sound_dba | None | 57 | 10 | NULL -> value | correct |
| outdoor_weight_kg | None | 42 | 10 | NULL -> value | correct |
| pipe_liquid_inch | None | '1/4”' | 10 | NULL -> value | correct |
| pipe_gas_inch | None | '1/2”' | 10 | NULL -> value | correct |
| max_pipe_length_m | None | 20 | 10 | NULL -> value | correct |
| max_height_diff_m | None | 10 | 10 | NULL -> value | correct |
| drain_hose_mm | None | 25 | 10 | NULL -> value | correct |
| nominal_airflow_cfm | None | '530 / 350 / 295' | 10 | NULL -> value | correct |
| nominal_airflow_m3h | None | '898 / 593 / 500' | 10 | NULL -> value | correct |
| indoor_sound_dba | None | '42.4 / 33.0 / 29.2' | 10 | NULL -> value | correct |
| heating_input_w | None | 1695 | 10 | NULL -> value | correct |
| heating_current_a | None | 7.8 | 10 | NULL -> value | correct |

### 53QDMT24-718 (PDF page 10)

| Field | Current DB value | Original PDF value | PDF page | Difference | Recommended action |
|---|---|---|---|---|---|
| rated_cooling_btuh | 25700.0 | 25700 | 10 | match | none |
| rated_heating_btuh | 23500.0 | 23500 | 10 | match | none |
| max_esp_inwg | 0.24 | 0.24 | 10 | match | none |
| indoor_dimensions_mm | '920 x 270 x 635 mm' | '920 x 270 x 635 mm' | 10 | match | none |
| outdoor_dimensions_mm | '860 x 570 x 350 mm' | '860 x 570 x 350 mm' | 10 | match | none |
| power_supply | '220-240/1/50' | '220-240/1/50' | 10 | match | none |
| compressor_type | None | 'Rotary' | 10 | NULL -> value | correct |
| refrigerant_type | None | 'R22 / Flare' | 10 | NULL -> value | correct |
| outdoor_sound_dba | None | 62 | 10 | NULL -> value | correct |
| outdoor_weight_kg | None | 57.8 | 10 | NULL -> value | correct |
| pipe_liquid_inch | None | '3/8”' | 10 | NULL -> value | correct |
| pipe_gas_inch | None | '5/8”' | 10 | NULL -> value | correct |
| max_pipe_length_m | None | 20 | 10 | NULL -> value | correct |
| max_height_diff_m | None | 10 | 10 | NULL -> value | correct |
| drain_hose_mm | None | 25 | 10 | NULL -> value | correct |
| nominal_airflow_cfm | None | '755 / 495 / 430' | 10 | NULL -> value | correct |
| nominal_airflow_m3h | None | '1298 / 839 / 729' | 10 | NULL -> value | correct |
| indoor_sound_dba | None | '44.9 / 39.0 / 38.0' | 10 | NULL -> value | correct |
| heating_input_w | None | 2125 | 10 | NULL -> value | correct |
| heating_current_a | None | 10.2 | 10 | NULL -> value | correct |

### 53QDMT30-718 (PDF page 10)

| Field | Current DB value | Original PDF value | PDF page | Difference | Recommended action |
|---|---|---|---|---|---|
| rated_cooling_btuh | 30000.0 | 30000 | 10 | match | none |
| rated_heating_btuh | 31000.0 | 31000 | 10 | match | none |
| max_esp_inwg | 0.32 | 0.32 | 10 | match | none |
| indoor_dimensions_mm | '1140 x 270 x 775 mm' | '1140 x 270 x 775 mm' | 10 | match | none |
| outdoor_dimensions_mm | '860 x 570 x 350 mm' | '860 x 570 x 350 mm' | 10 | match | none |
| power_supply | '220-240/1/50' | '220-240/1/50' | 10 | match | none |
| compressor_type | 'Rotary' | 'Rotary' | 10 | match | none |
| refrigerant_type | 'R22 / Flare' | 'R22 / Flare' | 10 | match | none |
| outdoor_sound_dba | 62.0 | 62 | 10 | match | none |
| outdoor_weight_kg | 62.4 | 62.4 | 10 | match | none |
| pipe_liquid_inch | '3/8' | '3/8”' | 10 | glyph mismatch | correct |
| pipe_gas_inch | '3/4' | '3/4”' | 10 | glyph mismatch | correct |
| max_pipe_length_m | 25.0 | 25 | 10 | match | none |
| max_height_diff_m | 10.0 | 10 | 10 | match | none |
| drain_hose_mm | 25.0 | 25 | 10 | match | none |
| nominal_airflow_cfm | '910' | '910 / 730 / 645' | 10 | value mismatch | correct |
| nominal_airflow_m3h | '1542' | '1542 / 1237 / 1093' | 10 | value mismatch | correct |
| indoor_sound_dba | '48.2 / 42.4 / 40.8 @ 0.16 in.wg (High/Medium/Low)' | '46.8 / 42.4 / 40.8' | 10 | value mismatch | correct |
| heating_input_w | 2755.0 | 2755 | 10 | match | none |
| heating_current_a | 12.3 | 12.3 | 10 | match | none |

`53QDMT36-718` and `53QDMT42-718` (PDF page 11) already matched the source in
every stored field and were not modified.

## 6. Confirmed discrepancies

1. **42 NULL catalog fields (12/18/24-718).** The stale artifact predates the
   completed workbook. Every missing value is printed on PDF page 10.
2. **Wrong indoor sound level on 30-718.** `48.2 / 42.4 / 40.8` is the 42-718
   high-speed value; page 10 specifies `46.8 / 42.4 / 40.8`.
3. **Single-value nominal airflow on 30-718.** Page 10 gives the full
   high/medium/low series `910 / 730 / 645` cfm and `1542 / 1237 / 1093` m³/h.
   Storing only `910` discards the medium and low ratings.
4. **Inconsistent pipe glyphs on 30-718.** The row stored ASCII `3/8` / `3/4`
   while the source, the workbook, and 36/42-718 use `3/8”` / `3/4”`.
5. **Incomplete heating provenance.** `heating_performance.source_page` was NULL
   for the second heating page of 30/36/42-718 (81 rows).

## 7. Migration decision and rationale

A data-changing migration was justified because every correction is conclusively
supported by the original Carrier document (pages 10/11), not by inference:

* The tool refuses to run unless the workbook still equals the PDF
  (`assert_workbook_matches_pdf`).
* It touches only the four 718 `equipment_model` rows, the 81 in-scope 718
  `heating_performance.source_page` rows, and the `_metadata` QDMT hash.
* It does **not** touch `53QDMT30-708` (a user-provided manual override),
  `53QDMT48-518`/`53QDMT60-518`, Miraco, Rooftop, `airflow_point`,
  `cooling_performance`, or `sound_level`.
* The pipe-glyph change is an explicit, documented normalisation to the source
  glyph, not a silent one.

The migration is idempotent (re-running plans zero changes) and reversible
(`--rollback` restores a byte-identical backup).

## 8. Test coverage and results

`tests/test_catalog_718.py` was rewritten to be source-faithful (the previous
version asserted the wrong single-value airflow and ASCII pipes, and read only
the workbook). It now covers, without weakening any assertion:

* nominal specifications for all four models, in both workbook and database;
* non-NULL guarantee for every source field;
* airflow CFM ↔ m³/h unit consistency (with the one documented source anomaly);
* maximum ESP, indoor sound levels, and pipe sizes per model;
* nominal-vs-performance separation (30000 ≠ 26540 Btu/h; `910 / 730 / 645` ≠ 790 cfm);
* the 0.16 in.wg / High / 790 cfm / 27-19 °C / 43 °C point = 26540 / 21765 / 3650, page 20;
* the 35 °C nominal performance point = 30000 / 23400 / 3515;
* `53QDMT30-708` distinctness (manual override, no curves, unprovided fields NULL);
* unchanged unrelated records and row counts;
* migration idempotence and apply/rollback round-trip.

Results (executed, exit status checked):

| Command | Result |
|---|---|
| `python -m pytest -q` | **373 passed**, 0 failed, 3 warnings |
| `python -m pytest tests/test_catalog_718.py -q` | **38 passed** |
| `ruff check .` | All checks passed (exit 0) |
| `python -m compileall -q .` | exit 0 |
| `python build_db.py --validate-only --db hvac_equipment.sqlite` | exit 0 |

No tests were skipped or xfailed.

## 9. Database before/after evidence

| Property | Before | After |
|---|---|---|
| sha256 | `0151e8b9cef8d7348b4d127f9672dbab2ab90d5ae25651b4b93e1689bc2c7b76` | `c5b519104b6d482a921592ade3c33f3b4fbdaa832d263cff01e7dc22a1194cb0` |
| `PRAGMA user_version` | 1 | 1 |
| `PRAGMA application_id` | `0x48564143` | `0x48564143` |
| `PRAGMA integrity_check` | ok | ok |
| equipment_model | 9 | 9 |
| airflow_point | 211 | 211 |
| cooling_performance | 2976 | 2976 |
| heating_performance | 1674 | 1674 |
| sound_level | 210 | 210 |

Change set: **129 rows** = 47 `equipment_model` field updates (4 rows) + 81
`heating_performance.source_page` backfills + 1 `_metadata.qdmt_sha256`.

Independent verification against the pre-migration backup showed every other
table byte-identical (`airflow_point`, `cooling_performance`, `sound_level`, all
`miraco_*`, all `rooftop_*`). After migration, `equipment_model` is byte-identical
to a fresh `build_db.py` rebuild; `heating_performance` differs from a rebuild
only for the out-of-scope 48/60-518 rows.

Rollback was demonstrated on a scratch copy: restoring the backup reproduced the
original sha256 `0151e8b9…` exactly.

The packaged copy `hap/resources/hvac_equipment.sqlite` was updated to the same
sha256 `c5b51910…` and passes `integrity_check`.

## 10. Unresolved issues and limitations

These are **not** corrected because the original document itself is the source
of the inconsistency; "fixing" them would require an unsourced assumption.

1. **12-718 high-speed m³/h.** PDF page 10 prints `678` m³/h for `440` cfm
   (ratio 1.541 vs the 1.699 used everywhere else). Preserved verbatim.
2. **24-718 high-speed m³/h.** `1298` for `755` cfm (ratio 1.719) — a minor
   rounding deviation, preserved.
3. **Cooling-performance total-capacity typos.** Page 20 prints `2360` (0.12
   in.wg, Low, 525 cfm, 21/15 °C, 43 °C) and `12710` (0.16 in.wg, Low, 495 cfm,
   21/15 °C, 43 °C), and page 20 prints `18640` (0.08 in.wg, Low, 562 cfm,
   21/15 °C, 43 °C). These are visibly dropped-digit typos in the source. They
   are stored faithfully with `is_anomaly = 0`; they are documented here rather
   than silently rewritten. A future data-quality pass should flag them.
4. **`53QDMT30-708`** is a user-provided manual override, not a Carrier catalog
   model. Its rated capacity (26540 Btu/h) and nominal airflow (790 cfm)
   numerically coincide with the 30-718 performance point but are a separate
   record and must not be treated as interchangeable. Left untouched.
5. **48/60-518 heating `source_page`** remains NULL (out of 718 scope).
6. The Phase 1b provenance tables (`catalog_import_history`, etc.) are absent
   from this artifact; that is pre-existing and outside Phase 1c.

## 11. Commit hashes

| Commit | Description |
|---|---|
| `2c31e5c` | fix(phase1c): reconcile Carrier 718 catalog with source PDF (migration, DB, tests) |
| (this report's commit) | docs(phase1c): add reconciliation report |
