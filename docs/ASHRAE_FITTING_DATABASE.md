# ASHRAE fitting database integration

`duct_design.fitting.database` provides read-only access to the supplied ASHRAE
Duct Fitting Database v4.0.0 and evaluates its ordered equations without Python
`eval()` or `exec()`. It is deliberately separate from `hvac_equipment.sqlite`:
equipment selection/catalog data and engineering reference data have different
lifecycles, provenance, and update rules.

## Install the source database locally

The supplied SQLite database and its SHA-256 manifest are committed
under `duct_design/fitting/ashrae_database/data/` and included in the wheel
through `pyproject.toml` package-data. The runtime checks an explicit
`HVAC_DX_ASHRAE_FITTING_DB` override first and uses it strictly; if that
configured file is missing, initialization fails instead of silently selecting
a different database. Without an override, the packaged resource is used, with
legacy source-tree and user-data locations retained as fallbacks. Set the
override only when intentionally selecting another database:

```bash
export HVAC_DX_ASHRAE_FITTING_DB="$HOME/.local/share/hvac-duct-dx/ashrae_duct.sqlite"
```

Install directly from the supplied ZIP without copying the source archive into
the repository:

```bash
python scripts/install_ashrae_fitting_db.py /path/to/hvac_database_.zip
```

The installer validates the database and atomically installs it under the
user data directory. It also writes a sibling `.sha256` checksum manifest.
The application opens the database read-only, records the database SHA-256 on
each evaluation and resulting fitting coefficient, and runs SQLite
`PRAGMA integrity_check`,
requires a non-empty `Version` record, calculates the SHA-256 digest, and verifies
the manifest when one is present. Manually copied databases without a manifest
are still checked for SQLite integrity and expose their calculated digest.
The database must contain the `Version`, `Menu`, `Input`, `Output`, `Equation`,
`Constants`, `TblFile`, `TblBlock`, and `TblDataPoint` tables.

The read-only audit reports three different relationship checks separately:
- `menu_key_orphans_by_table` counts rows in the ASHRAE child/source tables whose
  `Key` has no matching `Menu.Key`. This is a logical relationship audit
  grouped by source table. It is useful even when a reduced fixture omits
  declared constraints, but it is not a substitute for the SQLite check.
- `menu_parent_orphans` counts broken `Menu.Parent` links. Looking up a fitting
  with a broken ancestor now fails explicitly instead of returning a truncated
  hierarchy.
- `declared_foreign_key_violations` and
  `declared_foreign_key_violation_details` report actual SQLite
  `PRAGMA foreign_key_check` results for constraints that are declared. The
  packaged v4.0.0 snapshot declares these relationships and currently reports
  163 violations: Drawing 38, Equation 50, Input 22, Output 30, and TblFile 23.

These diagnostics do not rewrite or delete source records and do not make
unrelated source anomalies silently usable. The evaluator still fails closed
when a requested fitting lacks the equations, outputs, or complete table data
needed for that calculation.

## Python API

```python
from duct_design.fitting.database import (
    AshraeFittingDatabase,
    fitting_input_from_evaluation,
)
from duct_design.fitting.models import FittingGeometry, FittingType, ReferenceVelocity

with AshraeFittingDatabase() as database:
    fitting = database.get_fitting("CR3-1")
    input_specs = database.fitting_inputs(fitting.key)
    result = database.evaluate(
        fitting.key,
        {"W": 12, "H": 12, "RR": 1.5, "Theta": 90, "Q": 1500},
    )

    # The reference velocity and category are engineering decisions and must
    # be selected explicitly; the adapter does not infer them from a label.
    network_fitting = fitting_input_from_evaluation(
        result,
        fitting_id="ELBOW-01",
        segment_id="SUPPLY-SEG-01",
        airflow_cfm=1500,
        air_density_kg_m3=1.2,
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        reference_velocity=ReferenceVelocity.INLET,
        geometry=FittingGeometry(inlet_width_in=12, inlet_height_in=12),
    )
```

Pass `network_fitting` in the existing `fittings=` argument of
`EngineeringOrchestrator` or `run_integrated_duct_network()`. For routed CAD
packages, supply `ashrae_database`, reviewed `fitting_resolution_rules`, and
`air_density_kg_m3` to `build_routed_cad_package()`. The resulting
`package.fitting_inputs_for_network(network_id)` returns the complete fitting
set for one network only when every scheduled fitting in that network has a
resolved engine input; otherwise it raises with unresolved fitting IDs and
reasons. Pass the package as
`routed_cad_package=package` to `run_integrated_duct_network()`; the integration
extracts the complete fitting tuple and rejects simultaneous explicit `fittings=`
inputs to prevent duplication. The same package can be passed through
`recalculate_p4_network(..., routed_cad_package=package)` so the canonical P4
recalculation persists the resolved typed fitting inputs and provenance. The
existing fitting engine remains authoritative for dynamic pressure and
pressure-loss integration; legacy aggregate `fitting_k` is not silently added a
second time.

## Automatic resolver rule contract

Automatic routed-fitting rules are source-pinned: every reviewed `FittingResolutionRule`
must specify the exact 64-character `source_sha256` in addition to `source_version`.
A same-version database with a different digest is rejected. Numeric `geometry_bindings`
are reserved for numeric dimensions and angles; typed fields such as `turning_vane_count`
and `flow_direction` must be supplied through `geometry_literals` with their native
Python types. The resolver currently enables only fitting families with an explicit
minimum-geometry contract; other families remain unresolved until their geometry and
ASHRAE input semantics are reviewed and covered by tests.

For recognized ASHRAE inputs, the resolver reconciles flow rate with the selected
network segment and dimensions, radius ratio, and angle with the constructed fitting
geometry before evaluating the coefficient. A mismatch fails closed and does not emit
a `FittingInput`. These checks complement, rather than replace, the database's own
input range validation and the fitting engine's applicability checks.
## Engineering safeguards and current boundaries

- Database coefficients are tagged `CATALOG_REFERENCE` and `PROVISIONAL`.
  The adapter does not promote them to verified design values.
- The typed coefficient retains the source database version, exact evaluated input/output
  variables, unit system, and units. P4 calculation snapshots therefore preserve the
  equation inputs needed to audit the selected coefficient later.

- The ASHRAE IP `Po` pressure output uses the database's standard-air reference
  density of 1.2013 kg/m³ (0.075 lb/ft³). Before reconciliation with the dynamic
  loss engine, `Po` is density-normalized to the project's explicitly supplied
  air density using `Po_project = Po_source × rho_project / 1.2013`. The engine
  still calculates the final project pressure loss using the project's density;
  this normalization is only for an apples-to-apples source-output check.
  A mismatch after normalization remains a blocking resolver error.
- The user must explicitly select the coefficient output variable, fitting
  category, reference-velocity convention, and actual segment geometry. A named
  INLET/OUTLET/BRANCH/STRAIGHT_THROUGH basis is calculated from its matching
  geometry and network airflow; an explicit velocity override is accepted only
  for USER_DEFINED.
- Calculation is rejected when documented applicability limits cannot be
  checked from supplied inputs. A completed numerical calculation is not the
  same as a verified coefficient; catalog coefficients remain PROVISIONAL.
- Equation evaluation uses an AST allow-list. Arbitrary Python, attribute
  access, indexing, comprehensions, and unknown functions are rejected.
- `fcn()` supports 1-D, 2-D, and 3-D table blocks with linear interpolation.
  Duplicate cells, incomplete grids and out-of-range extrapolation are rejected.
  The supplied SQLite snapshot has 33 multi-axis blocks whose second row axis
  is truncated to one stored coordinate; these are explicitly rejected pending
  a corrected `.TBL` import.
- `IFIP`, `IFLE0`, `IFLT0`, `ABS`, `ATN`, `TAN`, `SQR`, `MAX`, `MIN`, and
  `FRICTION` (Colebrook-White iteration) are supported. Any other source
  function fails explicitly and must be implemented and benchmarked before
  the corresponding fitting can be evaluated.
- The supplied source snapshot has 237 fitting leaves; a local audit found
  33 incomplete multi-axis blocks. A default-IP evaluation smoke test succeeded
  for 204 leaves and correctly rejected 33 that needed missing/partial source
  data, non-default geometry, or source-record repair. This is not a claim that
  all 237 fittings are fully calculated or engineering-verified.
- Some source records contain missing/typo keys, malformed outputs, incomplete
  ranges, or table axes with only one available coordinate. Those cases remain
  queryable but may correctly return an insufficient-data/out-of-range error.
- Drawing rows are metadata only; this integration does not extract or insert
  DWG/WMF geometry into CAD.
- The ASHRAE database is a reference catalog, not a manufacturer fabrication
  catalog. It does not replace SMACNA construction requirements, project
  specifications, or independent engineering review.

## Verification

Run:

```bash
pytest -q tests/test_ashrae_fitting_database.py tests/test_fitting_dynamic_losses.py
```
