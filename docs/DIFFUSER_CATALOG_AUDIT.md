# Diffuser catalog data audit

## Scope and source files

This audit is based on publicly accessible Al-Andalosia catalogue reproductions, not a PDF supplied by the user and not a controlled current manufacturer PDF. Printed page labels differ by one between available copies. The [Square catalogue reproduction](https://id.scribd.com/document/407008815/Diffuser) and [separate 01 Square reproduction](https://www.scribd.com/document/1039144801/01-square) are user-uploaded sources and are treated as Evidence B, not manufacturer approval. The official [Square PDF URL](https://al-andalosia.com/wp-content/uploads/catalog/1-Square-Ceiling-Diffuser.pdf) currently resolves to an interactive website response in the research browser rather than retrievable PDF bytes.

The normalized records are exposed by `diffuser_catalog_records.py`. They cover the tables currently used by the diffuser calculator: ceiling-height flow/ΔT limits, supply circular CCD, return circular CCD, square 4-way 4SCD and square 3-way 3SCD. The page-8 SI selection guide is kept separate from the circular page-6 performance table. Source-page numbering must be interpreted against the specific reproduction/revision.

The module is an audit/normalization layer; it does not claim that the current calculator has been fully migrated to these records. Legacy calculation arrays remain active for compatibility.

## Automatic-selection quality gate

Presence in the normalized catalog is not approval for engineering selection. Each operating point used by automatic selection must have `verification_status="verified"`, finite positive airflow, and finite non-negative total pressure. If a request applies an NC limit, every exact point or interpolation endpoint must also provide numeric NC and `nc_basis_verified=True`; if a throw requirement is applied, every point/endpoint must provide a numeric throw and `throw_basis_verified=True`. Numeric interpolation is restricted to the same-model curve and in-range adjacent endpoints; both endpoints are gated independently. Unverified AK conflicts and missing directional airflow for 3SCD/4SCD block use. A missing or unrecognized verification state fails closed.

No currently shipped operating point is supplier-verified, and the normalized records do not currently carry approved NC/throw basis flags. Therefore the production default catalog intentionally yields no eligible automatic selections until the source data is reviewed and explicitly approved. This behavior is not a catalog outage: callers receive rejection reasons and may use separately approved, traceable catalog data. Test-only approved fixtures are isolated under `tests/` and must never be used by application code.

## External-source verification boundary

The supplier's public site is [Al-Andalosia](https://al-andalosia.com/). Its interactive catalogue requires client-side rendering; a current, direct manufacturer-hosted diffuser-performance PDF was not retrievable during this review. The detailed Square and Circular tables reviewed for this implementation were available as user-uploaded copies on Scribd. These copies carry Al-Andalosia branding, but their upload location and revision status do not establish that they are the latest controlled manufacturer revisions. They are transcription references, not current manufacturer approval.

The reproduced Intertek verification pages identify representative samples and test standards/reports. They are not the original full test reports and do not certify every catalogue size or operating point. The original reports and sample/model mapping have not been obtained.

No row is marked `manufacturer_confirmed`. That status is reserved for written supplier confirmation or a controlled manufacturer document that explicitly resolves the exact model, size and field.

## Confirmed differences and unresolved source questions

1. **Printed total flow versus legacy flow.** Some square-family `cfm` arrays in `catalog_data.py` differ from the rounded total CFM printed by the vendor. For example, the 9×9 row at 300 FPM is recorded in one printed total-flow table as 168 CFM, while the legacy array holds 169 CFM. Normalized rows preserve both values and emit an audit warning; this work does not change the calculator's active airflow interpolation.
2. **Return CCD airflow basis.** The return CCD table does not publish CFM or a verified effective-area/AK value. The normalized records leave return airflow unavailable and tag it `not_published_no_verified_ak`. Gross neck/face area is not assumed to be AK, so no airflow is inferred from it. The previous implementation that borrowed supply CFM by array index has been removed.
3. **Directional flow rounding.** The 4SCD table lists CFM per side as rounded integers. Four times each per-side value can differ from the printed total by a few CFM. The audit checks this with an explicit 5 CFM tolerance and retains both source values; it does not force a rounded sum to equal the total.
4. **AK and model identity.** The 4SCD table prints AK values for 6×6 (0.13), 9×9 (0.28), 12×12 (0.50), 15×15 (0.79), 18×18 (0.13), 21×21 (1.54) and 24×24 (2.00) ft². The 18×18 value is anomalous and is withheld from the normalized numeric record. The old repository value 1.13 on 4SCD-18 was not source-traceable and has been removed. The 0.977 and 1.13 values seen in other copies belong to 4CCD round-neck models; their adjacent "fits on square neck" dimension is not a square 4SCD model size. They are not transferable. Other AK values are catalog transcriptions only, not manufacturer-confirmed and not automatically ASHRAE Ao.
5. **Throw endpoints.** Available copies conflict on the terminal-velocity definitions (including 75/35 fpm and 50/100 fpm wording). The normalized records retain published ranges but do not relabel them T100/T50. The Legacy calculator still maps range endpoints to T100/T50 fields for compatibility; those outputs are proxies and must not be treated as verified manufacturer throw or comfort compliance. The UI now labels the T50/L display as a legacy proxy.
6. **Acoustics.** Circular tables show numeric NC values while square tables use colour bands; another square-family copy has a dB(A) source column. These are not interchangeable. The UI labels the value as an acoustic result rather than Estimated NC when the source has no numeric NC. The p.8 selection guide separately lists LwA and LwNC. These quantities are not interchangeable. The records do not calculate room NC.
7. **Page-8 SI selection guide.** The guide separately lists LwA and LwNC labels, Aeff and dimensions. It is recorded separately and must be reconciled with the page-6 performance table before it drives automatic selection.
8. **Unsupported models.** The catalogue includes 1-way/2-way square and rectangular models, 3-way/4-way rectangular models and 4CCD round-neck tables. They are not normalized as active models yet. They require separate transcription and source checks before support can be claimed.

## Automated integrity checks

`validate_operating_points()` checks that numeric values are finite; velocities are positive, unique and strictly increasing per model/direction; available airflow values are positive and increasing (explicitly unavailable curves are not fabricated); total pressure does not decrease with velocity; throw ranges are non-negative and ordered; known four-side 4SCD flows reconcile to the published total within the documented rounding tolerance; and the 18×18 AK remains withheld while unambiguous AK transcriptions remain separate from legacy metadata. It emits warnings—not silent corrections—when legacy calculator flow differs from the printed total. Missing per-direction flow data for 3SCD are explicitly left unverified. The page-5 ceiling limits are exposed as source-traced rows and remain the common table used by the calculator.

`performance()` returns endpoint-clamped values for compatibility, but provides `in_range=False` and a warning that endpoint values were clamped and not extrapolated. Selection results carry that warning. Out-of-range endpoint values must not be interpreted as a validated operating point.

## Recommended next work

Before promoting catalog data, request supplier confirmation for the 18×18 AK and throw definitions, obtain the full original Intertek reports, then manually transcribe/check remaining 1/2/3/4-way rectangular and 4CCD tables. Add missing per-direction flow values only when the source provides them, and keep sound power, catalog NC and room NC as separate fields. Only after these checks should the normalized records become the sole calculation source and be used to rank or reject diffuser selections.
