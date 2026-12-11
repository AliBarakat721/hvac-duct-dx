# Extended Duct Reference Catalog

## Scope

The extended reference catalog imports exactly two worksheets from
`Duct_Design_Database_Additions_Final.xlsx`:

- `Duct_Roughness`: 14 material/condition records.
- `Fitting_K_Coefficients`: 33 fitting records.

Other worksheets in the workbook are deliberately not imported by this change.

## Source identity

- Workbook: `Duct_Design_Database_Additions_Final.xlsx`
- SHA-256: `c5bc75c7646c97653059cf9b39bedcfa3fab70369dd2da9ab0fadaaa6bc92601`

The source worksheet and row, workbook name, and SHA-256 are retained with
each imported row. The workbook values are transcribed into
`duct_design/extended_catalog.py`; the importer does not depend on an
end-user Excel upload.

## Roughness

The unique selection key is `(material, condition)`. Both source units
(`roughness_ft` and `roughness_mm`) are retained. Build validation checks
that the two values agree within 0.051 mm to account for rounding in the
source workbook.

The existing `DuctDesignOptions.roughness_mm=0.09` default remains unchanged.
A caller may explicitly set both `roughness_material` and
`roughness_condition`; the engine then reads the exact matching database
record. A partial or unknown selection is rejected. No condition is inferred.

## Fitting coefficients

The importer preserves the original fitting label, subtype, K cell text,
reference-velocity text, notes, source worksheet/row, and source identity.
Numeric values (including numeric strings) are normalized to `k_value`.
Formula strings are retained in `k_expression` and are never evaluated.

Every imported coefficient remains `PROVISIONAL` or `UNSUPPORTED`.
The workbook's short source labels do not provide enough document/page and
coefficient-definition evidence to mark a row `VERIFIED`.

Rows whose reference velocity cannot be mapped without interpretation
(including branch/combined velocity wording) remain catalog-only. Tee rows
also remain catalog-only because the workbook does not provide the explicit
flow-direction and reference-velocity contract required by the fitting
engine. Formula rows remain catalog-only until geometry-dependent evaluation
is implemented and validated.

The `DuctCatalogRepository` exposes all imported rows for review and only
returns a typed engine coefficient for rows with a numeric K, a mapped
fitting type, and an unambiguous reference velocity. Such returned records
remain provisional.

## Database lifecycle

The two tables are seeded and validated inside the existing staged SQLite
build. The existing atomic replacement behavior remains in place: a failed
build must not replace the production database. Runtime access is read-only.

## Rebuilding the runtime database

The repository's checked-in SQLite files are generated outputs. After updating
the source checkout, run `python build_db.py` with the required equipment
workbooks available, then run `python build_db.py --validate-only`. The build
updates the source-tree database and synchronizes the packaged resource using
the existing atomic replacement path. If an older database is used without
rebuilding, the roughness selector safely remains on the custom numeric
roughness option because the new tables are not yet present.
