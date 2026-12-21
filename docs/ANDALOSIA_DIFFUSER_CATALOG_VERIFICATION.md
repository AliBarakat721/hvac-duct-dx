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

The latest Library copy `diffuser(1).pdf` (modified 2026-11-15) was SHA-256 checked against the earlier `diffuser.pdf` copy. Both are byte-identical:
`c480f40b21f2ee589adf47dd92a50c1212ec4214b8de3e284df6e978d9f41d09`.
The hash pins the reviewed bytes; it does not establish a controlled manufacturer revision.

## Corrections implemented

### Return CCD airflow provenance

The p.7 return table has no printed CFM column or verified effective-area/AK field. The previous normalized records incorrectly borrowed supply CCD CFM values by array index. This mixed two different performance curves and was removed.

The return record now leaves `airflow_cfm` and `calculator_airflow_cfm` unset and tags the basis `not_published_no_verified_ak`. The catalogue's gross neck/face area field is not assumed to be the effective area (AK); using it with velocity would invent an airflow value. Automatic return sizing is blocked until a controlled source supplies a verified CFM curve or effective area.

### Finite-value validation

The catalog validator flags NaN and infinity in airflow, velocity, pressure, throw, NC and AK values. Missing airflow is accepted only when the record explicitly declares the unsupported basis.

### NC "<20" sentinel

Legacy arrays retain 19 as a compatibility sentinel for the printed "<20" label. It is not an exact measured NC 19. The normalized representation preserves the printed label and must not promote the sentinel to a measured numeric NC.

## Unresolved discrepancies retained, not guessed

| Item | Evidence | Treatment |
|---|---|---|
| 18×18 AK | Printed copy appears 0.13 ft²; legacy metadata is 1.13 ft² | Preserve both; flag. 1.13 is geometrically plausible but requires supplier confirmation. |
| Square CFM | Some printed totals differ from legacy area×velocity values | Preserve both; no silent rewrite. |
| 4SCD side flow | Printed p.11, 15×15 at 500 FPM: total 780 CFM; per-side 159 CFM; 4 × 159 = 636 CFM, a 144 CFM discrepancy. Equal-split arithmetic gives 195 CFM/side, but this is not a vendor correction. | Preserve raw 159 and separately record calculated 195; flag the operating point and block Phase 4 automatic selection until supplier confirmation. The 5 CFM tolerance applies only to ordinary rounding. |
| Throw definitions | Printed pp.3 and 10 conflict on terminal-velocity definitions; performance tables do not label the throw terminal velocity | Retain as unresolved. Do not certify the current T50 mapping. |

A conversion of 0.25 m/s to approximately 49.2 fpm is only a unit conversion. It does not prove that a supplier's printed throw values were measured at 50 fpm; no T50 equivalence is inferred.
| 3SCD direction | Side-a flow is transcribed; side-b flow and unambiguous second throw direction are absent | Do not approve full three-way directional distribution. |
| Square acoustic basis | Colour-coded NC bands are shown, but no reproducible numeric room-attenuation correction is stated for these bands | Keep as qualitative/unverified; do not convert to sound power or numeric room NC. |
| Return airflow | p.7 has no printed CFM or verified AK | Keep airflow unset; automatic return sizing is disabled. |

## Required supplier confirmation

Request a controlled current PDF and written confirmation of model-specific CFM, AK/effective area definition, static/total pressure basis, directional flow, throw terminal velocity, acoustic assumptions, and the 18×18 AK discrepancy.


## Application and database integration

- `diffuser_catalog_records.py` retains the printed manufacturer values and stores derived comparison values separately.
- `catalog/adapters/al_andalosia.py` maps standard fields into the canonical catalog schema and stores manufacturer-specific audit fields under namespaced `al_andalosia:*` extensions.
- `catalog/storage.py` persists those extensions in SQLite `extensions_json`; the column is added through the existing additive migration path and survives read/write round trips.
- Phase 4 rejects an operating point when the 4SCD printed per-side airflow does not reconcile with the printed total. The raw value remains available for audit; the arithmetic comparison is not substituted into the manufacturer data.
