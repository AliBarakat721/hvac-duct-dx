# Al-Andalosia diffuser catalog verification report

**Status:** engineering audit update, not manufacturer approval.  
**Controlled catalogue revision:** not established.  
**Manufacturer confirmation:** outstanding.

## Sources reviewed

- Official supplier website: [Al-Andalosia](https://al-andalosia.com/). Its interactive catalogue did not expose a directly retrievable controlled diffuser-performance PDF during this review.
- Square diffuser tables: [Square Ceiling Diffuser catalogue copy](https://www.scribd.com/document/1039144801/01-square), a user-uploaded copy carrying Al-Andalosia branding; relevant 4SCD and 3SCD tables are printed pp.11 and 14.
- Circular diffuser tables: [Circular Ceiling Diffuser catalogue copy](https://id.scribd.com/document/407008815/Diffuser), a user-uploaded copy carrying Al-Andalosia branding; relevant supply, return and SI selection guide tables are printed pp.6, 7 and 8.
- The Square copy reproduces Intertek test/certificate references for specific samples. These do not establish certification of every size, every operating point or the latest catalogue revision. Original reports and sample/model mapping were not available.

The third-party copies are transcription references only. No record is marked `manufacturer_confirmed`.

## Corrections implemented

### Return CCD airflow provenance

The p.7 return table has no printed CFM column or verified effective-area/AK field. The previous normalized records incorrectly borrowed supply CCD CFM values by array index. This mixed two different performance curves and was removed.

The return record now leaves `airflow_cfm` and `calculator_airflow_cfm` unset and tags the basis `not_published_no_verified_ak`. The catalogue's gross neck/face area field is not assumed to be the effective area (AK); using it with velocity would invent an airflow value. Legacy calculator arrays and outputs are unchanged.

### Finite-value validation

The catalog validator now flags NaN and infinity in airflow, velocity, pressure, throw, NC and AK values. The flow-balance helper also rejects non-finite inputs and negative/non-finite tolerances.

### NC "<20" sentinel

Legacy arrays retain 19 as a compatibility sentinel for the printed "<20" label. It is not an exact measured NC 19. The normalized representation remains `nc_label="<20"` and `nc_numeric=None`; the legacy behavior is not silently changed.

## Unresolved discrepancies retained, not guessed

| Item | Evidence | Treatment |
|---|---|---|
| 18×18 AK | Printed copy appears 0.13 ft²; legacy metadata is 1.13 ft² | Preserve both; flag. 1.13 is geometrically plausible but requires supplier confirmation. |
| Square CFM | Some printed totals differ from legacy area×velocity values | Preserve both; no silent rewrite. |
| 4SCD side flow | Rounded per-side values may differ from printed total | Preserve both; 5 CFM is an audit tolerance only. |
| Throw definitions | Printed pp.3 and 10 conflict on terminal velocity descriptions | Do not assert T100/T50 mapping. |
| Acoustics | Numeric circular NC, square colour bands, and p.8 LwA/LwNC are different representations | Keep separate; do not infer room NC. |
| 3SCD directional flow | Directional flow basis is incomplete | Keep status incomplete; do not invent side CFM. |

## Required supplier evidence

Request the latest controlled Square and Circular PDFs, original Intertek reports and sample/model mapping, written confirmation of 18×18 AK, throw endpoint velocity definitions by family, acoustic attenuation basis by family, and the return CCD airflow/area-factor definition.

## Tests added

- Return CCD no longer borrows supply CFM.
- Missing CFM is explicit because the required effective-area/AK basis is not verified.
- NaN and infinity are rejected by catalog validation.
- Flow-balance checks reject non-finite values and invalid tolerances.

## Engineering boundary

This change corrects a data-integrity defect and strengthens audit validation. It does not certify product performance, establish the current manufacturer revision, validate field throw/NC, or replace engineering review. The normalized records remain an audit layer; Legacy calculation behavior is preserved.
