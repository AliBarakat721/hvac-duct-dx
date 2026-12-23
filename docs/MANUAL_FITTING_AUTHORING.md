# Manual / Manufacturer Fitting Coefficient Authoring

The network fitting editor supports a separate **Add Manufacturer / Manual** workflow.

## Required evidence

- Manufacturer / publisher and model or part number
- Dimensionless coefficient K
- Source document and page, table, or figure
- Source unit system (IP or SI)
- Fitting type and reference-velocity basis
- Actual fitting geometry and assigned network segment

Optional applicability limits can be recorded for airflow, velocity, aspect ratio, angle, radius, and transition length. Limits are normalized to the engine's canonical units while the original source unit system is retained.

## Engineering safeguards

- Every manually entered coefficient is stored as `MANUFACTURER / PROVISIONAL`.
- A manufacturer name, catalog citation, or successful calculation does not promote a coefficient to `VERIFIED`.
- Applicability limits are checked against available operating and geometry data. Missing evidence needed to evaluate a stated limit is rejected.
- A non-zero legacy aggregate segment `fitting_k` blocks adding a typed fitting on that segment to prevent double counting.
- Manual coefficients retain their source document, page/table, model, restrictions, and source unit system in the project calculation snapshot.
- Existing ASHRAE database resolution is unchanged by this manual-authoring addition.

## Acceptance

Focused tests cover source provenance, provisional status, SI-to-canonical range conversion, missing citations, applicability rejection, legacy aggregate-K conflict, typed reconstruction, and project save/reopen/recalculation.
