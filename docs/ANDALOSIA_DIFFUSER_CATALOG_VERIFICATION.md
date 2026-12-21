# Al-Andalosia diffuser catalog verification report

**Status:** source-reconciliation audit; not manufacturer approval.  
**Controlled catalogue revision:** not established.  
**Manufacturer confirmation:** outstanding.  
**Evidence grades:** official controlled PDF not retrievable in this review; user-uploaded catalogue reproductions are Evidence B (transcription evidence), not Evidence A.

## Sources reviewed

- Official supplier site: [Al-Andalosia](https://al-andalosia.com/). The official Square PDF URL currently resolves to an interactive-site response rather than the PDF bytes in the research browser. The supplied [Square Ceiling Diffuser PDF URL](https://al-andalosia.com/wp-content/uploads/catalog/1-Square-Ceiling-Diffuser.pdf) and [CCD PDF URL](https://al-andalosia.com/Catalogue/ccd.pdf) remain the preferred controlled sources.
- [Square and rectangular flush ceiling diffusers, Al-Andalosia catalogue reproduction](https://id.scribd.com/document/407008815/Diffuser): includes the 4SCD table, 3SCD table, performance notes and 4CCD round-neck table. User-uploaded reproduction; Evidence B.
- [01 Square, 22-page catalogue reproduction](https://www.scribd.com/document/1039144801/01-square): separate copy with product descriptions and Intertek verification pages. User-uploaded reproduction; Evidence B.
- [HVAC Book reproduction showing the 4SCD table](https://kh.aquaenergyexpo.com/wp-content/uploads/2023/09/HVAC-Book.pdf#page=64): secondary reproduction of the catalogue page; Evidence B/C, not a manufacturer-controlled source.
- The reproduced Intertek verification text identifies representative samples and reports. A verification page is not the full test report and does not certify every size or every operating point.

No record is marked `manufacturer_confirmed`. The reproductions do not establish the current manufacturer revision.

## Critical model-identity correction: 4SCD versus 4CCD

The previous repository metadata placed `AK=1.13 ft²` on `4SCD-18`. That value is not supported for this model and has been removed from the operational source.

The `0.977 ft²` and `1.13 ft²` values appear in the same 4CCD round-neck table on printed pp.24–25. Both rows describe a 16-inch round-neck diffuser; the adjacent **fits on square neck** values are 18×18 and 21×21 respectively. Those dimensions describe the square mounting/neck fit, not square 4SCD diffuser models. Neither AK value can be transferred to `4SCD-18` or `4SCD-21`.

The 4SCD table itself prints `AK=0.13 ft²` for 18×18. The independent 3SCD table on printed p.14 repeats the same AK sequence for the square sizes. Both 18×18 entries are anomalous against the surrounding size progression and the printed airflow/velocity columns. The printed value is retained in this report as an observed transcription, but the numeric operational field is `null` until the controlled manufacturer source or test report resolves it. The 21×21 4SCD table prints `AK=1.54 ft²`; the `1.13` value in the 4CCD round-neck table is not a 4SCD alternative.

| 4SCD neck size | Printed AK in available reproduction | Runtime normalized AK | Treatment |
|---|---:|---:|---|
| 6×6 | 0.13 ft² | 0.13 | Evidence B transcription; not manufacturer-confirmed |
| 9×9 | 0.28 ft² | 0.28 | Evidence B transcription; not manufacturer-confirmed |
| 12×12 | 0.50 ft² | 0.50 | Evidence B transcription; not manufacturer-confirmed |
| 15×15 | 0.79 ft² | 0.79 | Evidence B transcription; not manufacturer-confirmed |
| 18×18 | 0.13 ft² (anomalous) | `null` | Withheld pending controlled-source confirmation |
| 21×21 | 1.54 ft² | 1.54 | Evidence B transcription; not manufacturer-confirmed |
| 24×24 | 2.00 ft² | 2.00 | Evidence B transcription; not manufacturer-confirmed |

These AK values are retained only as catalog evidence. They are not automatically treated as ASHRAE `Ao`, and they are not sufficient to enable automatic selection because the catalog records remain unverified. The old `calculator_ak_ft2` value is no longer populated.

## Corrections and safeguards retained

### Return CCD airflow provenance

The return CCD table has no printed CFM column or verified effective-area/AK field. Return records leave `airflow_cfm` and `calculator_airflow_cfm` unset and use `not_published_no_verified_ak`. Gross neck/face area is not substituted for effective area.

### Pressure basis

Return CCD pressure remains a signed negative static-pressure value plus a separately stored positive magnitude. It is not relabeled as supply total pressure. The sign convention and test basis still require manufacturer confirmation.

### Acoustic data

- A `dB(A)` field is not an NC value. The separate SCD3/AND-GI-SCD3 reproduction's dB(A) column is not mapped to the 3SCD CFM/FPM table.
- Legacy `<20` sentinels are labels, not measured numeric NC=19.
- Colour-band interpretations are not numeric NC test results.
- LwA, octave-band values and room attenuation must not be invented or interchanged.

### Directional airflow transcription

The 4SCD 15×15 row at 500 FPM has an additional transcription uncertainty: the available text extraction reads 159 CFM per side, while the printed total of 780 CFM divided by four sides implies 195 CFM. The normalized value 195 is retained only as a reconciliation candidate and is explicitly marked as not visually confirmed. It must not be described as a confirmed manufacturer side-flow value.

### Throw definitions

Available catalogue copies conflict on terminal-velocity descriptions (including 75/35 fpm and 50/100 fpm wording). Preserve published throw ranges only; do not label them T50/T100/T150 or use them as validated terminal-velocity coverage inputs until the exact controlled table and definition are reconciled.

### 3SCD and unsupported families

The 3SCD table (printed p.14) independently reports total CFM, neck velocity in FPM, AK, side-A per-side CFM and separate throw ranges for sides A/B. Side-B per-side CFM is not published, so full directional airflow remains incomplete and automatic selection stays blocked. 3SCD uses its own AK evidence; it does not borrow 4SCD AK or geometric area. Its 18×18 AK=0.13 ft² is anomalous and withheld. A separate SCD3/AND-GI-SCD3 source has a dB(A) column, but its product-code/revision crosswalk to this 3SCD table is not established; it is not mapped to this table or NC. 4CCD round-neck performance remains outside the current normalized operational families; do not map its fit dimensions to square 4SCD/3SCD models.

### Catalog values and automatic selection

All current Al-Andalosia records remain `transcribed_needs_vendor_confirmation` or otherwise incomplete. Phase 4 automatic selection must fail closed unless each operating point has verified airflow, pressure, acoustic/throw basis when requested, and any required directional-flow evidence.

## Required supplier evidence

Request the latest controlled Square and Circular PDFs; the original Intertek reports and sample/model mapping; written confirmation of the 18×18 4SCD AK; the effective-area definition and test basis; throw terminal-velocity definitions by family; acoustic attenuation basis; and return CCD airflow/area-factor definitions.

## Engineering boundary

This audit resolves a model-identity mix-up in the repository and prevents an unsupported legacy AK value from appearing as normalized catalog data. It does not certify manufacturer performance, establish the current controlled revision, validate field throw/NC, or replace final engineering review.
