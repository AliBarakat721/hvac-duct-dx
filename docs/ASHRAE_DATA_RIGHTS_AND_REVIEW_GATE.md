# ASHRAE Fitting Data: Rights and Review Gate

## Current repository state

The current main tree contains both:

- duct_design/fitting/ashrae_database/data/ashrae_duct.sqlite
- duct_design/fitting/ashrae_database/data/ashrae_duct.sqlite.sha256

The repository's DATA_SOURCES.md currently describes the user-supplied ASHRAE database as locally installed and not committed pending redistribution-rights confirmation. That statement does not match the current tracked tree and must be reconciled before a public release.

## External policy gate

The official ASHRAE Duct Fitting Database product page currently displays an ASHRAE AI policy notice. It states that ASHRAE publication or related intellectual-property content must not be entered into AI tools, and that AI-created derivative works require express written permission.

Reference: https://www.ashrae.org/technical-resources/bookstore/duct-fitting-database

Until the repository owner obtains and records express written permission that covers the intended AI-assisted workflow, do not upload, paste, parse, summarize, transform, extract, or derive ASHRAE database records, tables, equations, drawings, or other protected content through an AI service. Do not use AI to regenerate or populate the SQLite data from ASHRAE source material.

This gate does not prevent ordinary non-AI software validation performed locally by the repository owner, provided that the owner's licence permits that use. The application may retain generic validation code and synthetic test fixtures that contain no ASHRAE source values.

## Work that can proceed without processing ASHRAE source content

1. Review the repository's generic SQLite connection, schema-version handling, checksum verification, query parameterization, and error handling.
2. Add synthetic SQLite fixtures to test database integrity, missing tables, malformed schemas, missing input/output/equation records, interpolation boundary handling, and non-finite calculation rejection.
3. Test the fitting engine using synthetic USER_SUPPLIED fixtures only; do not label synthetic coefficients as ASHRAE values.
4. Keep source provenance, reference-section identity, units, and coefficient status explicit in application contracts.
5. Ask the licence holder or ASHRAE for written permission before any AI-assisted review or transformation of the actual ASHRAE database.

## Repository-owner actions

- Confirm whether the tracked SQLite file may be redistributed in this public repository under the applicable licence.
- If redistribution is not authorized, remove it from the public branch using the repository owner's normal release process and keep the licensed source in an authorized local installation path.
- Update DATA_SOURCES.md so its description matches the actual repository state.
- Record any written ASHRAE permission and its scope outside the source database; do not assume a paid database subscription automatically grants AI-processing or redistribution rights.

## Engineering status

No ASHRAE source records are declared verified by this document. No ASHRAE coefficient values are added, corrected, or reinterpreted here. The actual fitting database remains behind the rights gate until the required permission and source-owner review are complete.