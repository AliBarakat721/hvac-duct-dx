# Duct reference database integration

## Purpose

The McQuay workbook is a development-time reference source. It is not an
end-user upload and no Excel import screen is added to the application.

The application database builder seeds the following internal SQLite tables:

- `duct_air_property`: five air states from `Duct_Air`, converted to SI.
- `duct_equation_reference`: four Duct and shared Pipe/Duct equation/reference rows from `Equations`.
- `duct_unit_conversion`: eight Duct-relevant conversion factors from `Conversions`.
- `duct_catalog_metadata`: workbook identity, SHA-256, and scope status.

Every imported record retains its worksheet and row provenance. The source
workbook SHA-256 is
`9c79142b569dc2c8ab47072115e3257f570777f23c9672f4691c6a64d2d4a770`.

Pipe-only sheets (`Calculator`, `Materials`, `Pipe_Dimensions`, and
`Pipe_Fluids`) are intentionally excluded from Duct Design.

## Runtime connection

`duct_design.catalog.DuctCatalogRepository` reads the reference tables from
the same SQLite database resolved by `app_meta.database_path()`. The Duct
engine uses:

- The current design defaults (20°C, no RH override) use the exact `68°F Air STP`
  row for density and viscosity. The repository also supports exact temperature/RH
  lookups for the other stored states when a future UI/workflow supplies RH.
- The workbook does not state the density pressure basis, so tabulated density
  is used only at 101.325 kPa; at other pressures density uses the existing
  ideal-gas calculation. Matching tabulated viscosity remains usable because
  dynamic viscosity is pressure-independent.
- The database `L/s per cfm` factor for airflow conversion.
- Existing ideal-gas/Sutherland calculations only when the requested air state
  is not represented in the reference table. Humidity is never inferred from a
  nearby row.

The workbook's equation rows are retained as traceable reference records; they
are not evaluated as executable SQL or Python. Existing calculation algorithms
remain in the tested engineering engine.

## Deliberately deferred

This phase does not add duct material/roughness catalogs, commercial duct
sizes, construction classes, fitting geometry or loss coefficients, duct
accessories, or insulation data. The existing 0.09 mm roughness default remains
a separate scoped engineering assumption; it is not claimed to come from the
McQuay workbook.

## Rebuild and verify

From the repository root:

```bash
python build_db.py
python build_db.py --validate-only
python -m pytest -q tests/test_duct_catalog_integration.py tests/test_duct_design_engine.py
```

The builder creates a staging SQLite database, validates the Duct reference
tables, and atomically replaces the operational database only after the full
build succeeds. The packaged database copy is synchronized by the existing
database-copy contract.
