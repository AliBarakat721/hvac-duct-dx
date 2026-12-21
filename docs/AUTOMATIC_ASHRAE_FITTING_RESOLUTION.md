# Automatic ASHRAE fitting resolution

The spatial router produces a topology-derived fitting schedule. This is a
fitting family requirement, not proof of a specific construction geometry.
The automatic resolver in
`duct_design.fitting.ashrae_database.auto_resolver` adds a reviewed rule layer
that maps each supported topology family to an exact ASHRAE key, coefficient
output, reference-velocity convention, and explicit input/geometry bindings.

## Resolution contract

- The schedule supplies topology identity and available duct dimensions.
- A rule must explicitly identify the ASHRAE record and every required input.
  The resolver does not silently use the database's IP defaults.
- Network airflow is taken from the matching canonical segment.
- A rule must explicitly provide construction details not represented by the
  routed geometry, such as radius ratio, turning-vane arrangement, or
  transition length.
- For the currently supported rectangular 90-degree elbow, the resolver requires
  an explicit integer `turning_vane_count` and checks it against the selected
  ASHRAE record's construction description. A record marked "Without Vanes"
  accepts only zero vanes; a record marked "With N Vanes" requires exactly N.
  A generic "With Vanes" label without an exact count is unresolved. Missing
  or ambiguous source construction wording is never guessed.
- `flow_direction` is not an elbow attribute in this resolver. Direction values
  are meaningful only for separately reviewed junction-path rules; the elbow
  resolver rejects them even when they are valid enum strings. The engine's
  allowed values are `CONVERGING`, `DIVERGING`, `STRAIGHT`, and `BRANCH`.
- The topology family, engine `FittingType`, and reference-velocity basis must
  agree. The current rectangular-elbow rule permits only the matching
  `ELBOW_90_RECTANGULAR` engine type and the reviewed inlet/straight-through
  reference basis.
- The rectangular-elbow angle must be exactly 90 degrees within numerical
  tolerance, and the inlet width/height used by the loss engine must match the
  selected reference segment and routed schedule. A rule constant cannot
  override contradictory network geometry.
- A 2-D route bend does not identify a mitered, smooth-radius, pleated, or
  turning-vane elbow. A rule that lacks those details is rejected.
- Tee junctions are currently rejected as `INSUFFICIENT_DATA`: the schedule
  represents one physical tee, while engineering loss modelling needs distinct
  main-path and branch-path loss elements. Main-run and branch flows are never
  inferred from port ordering or largest-flow heuristics. Other junctions
  without a proven reference-flow segment are also rejected.
- ASHRAE coefficients retain source version, source database SHA-256, and
  evaluated inputs/outputs and remain `CATALOG_REFERENCE/PROVISIONAL`.
- When the source provides a pressure-drop output in in.w.g. (`Po`), the resolver
  compares it with the independently calculated fitting-engine loss. A mismatch
  rejects the resolution rather than accepting an inconsistent velocity basis.
- Out-of-range requests, missing equations, unsupported source functions,
  incomplete tables, non-dimensionless outputs, and negative K are rejected.
  No extrapolation or fallback coefficient is permitted.

## Example rule

A reviewed rule may be registered for a rectangular smooth-radius 90-degree
elbow only after the project confirms that the construction matches the exact
ASHRAE record. This example explicitly supplies radius ratio and radius; these
are not universal defaults:

```python
from duct_design.fitting.ashrae_database.auto_resolver import (
    FittingResolutionRule, resolve_fitting_schedule,
)
from duct_design.fitting.models import FittingType, ReferenceVelocity

rules = {
    "ELBOW_90_RECTANGULAR": FittingResolutionRule(
        fitting_type="ELBOW_90_RECTANGULAR",
        ashrae_key="CR3-1",
        coefficient_variable="Co",
        engine_fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        reference_velocity=ReferenceVelocity.INLET,
        input_bindings={
            "W": "inlet_width_in",
            "H": "inlet_height_in",
            "RR": 1.5,  # only when confirmed by the project fitting specification
            "Theta": 90.0,
            "Q": "airflow_cfm",
        },
        geometry_bindings={
            "inlet_width_in": "inlet_width_in",
            "inlet_height_in": "inlet_height_in",
            "angle_deg": 90.0,
            "radius_in": 18.0,  # must agree with actual selected fitting geometry
        },
        geometry_literals={
            "turning_vane_count": 0,  # CR3-1 is the source's "Without Vanes" construction
        },
    )
}
```

The caller must verify that explicit radius and coefficient reference velocity
match the physical fitting. A centerline bend alone cannot establish these.
Use the resulting `RoutedCadPackage.fitting_inputs` tuple as the `fittings=`
argument to `run_integrated_duct_network()` only after the package property
confirms that the entire schedule is calculable.

## Schedule export and incomplete networks

The fitting-schedule CSV includes both topology status and resolver status,
message, ASHRAE key, coefficient, pressure loss, and applicability status.
When automatic resolution was not requested, the resolution status is
`NOT_RUN`. Unresolved tees, transitions, and unsupported families remain
visible as unresolved; the export never labels them as calculated. Partial or
identity-mismatched resolution sets are rejected rather than exported as if
complete.

## Known source limitations

The supplied database snapshot is v4.0.0. The source audit found 33 incomplete
multi-axis blocks and 163 foreign-key violations. These source anomalies are
not repaired in application code. The current dynamic-loss engine rejects
negative K; signed junction pressure-change modelling is outside this scope.
