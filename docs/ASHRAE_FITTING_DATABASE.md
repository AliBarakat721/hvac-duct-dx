# ASHRAE fitting database integration

`duct_design.fitting.database` provides read-only access to the supplied ASHRAE
Duct Fitting Database v4.0.0 and evaluates its ordered equations without Python
`eval()` or `exec()`. It is deliberately separate from `hvac_equipment.sqlite`:
equipment selection/catalog data and engineering reference data have different
lifecycles, provenance, and update rules.

## Install the source database locally

The supplied `ashrae_duct.sqlite` is not committed in this repository until
redistribution rights for its source material are confirmed. Place the file at
`data/ashrae_duct.sqlite`, or set:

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
The application opens the database read-only, runs SQLite `PRAGMA integrity_check`,
requires a non-empty `Version` record, calculates the SHA-256 digest, and verifies
the manifest when one is present. Manually copied databases without a manifest
are still checked for SQLite integrity and expose their calculated digest.
The database must contain the `Version`, `Menu`, `Input`, `Output`, `Equation`,
`Constants`, `TblFile`, `TblBlock`, and `TblDataPoint` tables.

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
`EngineeringOrchestrator` or `run_integrated_duct_network()`. The existing
fitting engine remains authoritative for dynamic pressure and pressure-loss
integration; legacy aggregate `fitting_k` is not silently added a second time.

## Engineering safeguards and current boundaries

- Database coefficients are tagged `CATALOG_REFERENCE` and `PROVISIONAL`.
  The adapter does not promote them to verified design values.
- The typed coefficient retains the source database version, exact evaluated input/output
  variables, unit system, and units. P4 calculation snapshots therefore preserve the
  equation inputs needed to audit the selected coefficient later.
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
