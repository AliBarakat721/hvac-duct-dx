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

## Reviewed production rule

The packaged UI currently exposes one narrowly reviewed rule:

- Topology: `ELBOW_90_RECTANGULAR`
- ASHRAE source: `CR3-1`, database v4.0.0, pinned SHA-256
- Source construction: `Without Vanes`; the resolver verifies the actual source description
- Coefficient output: `Co`
- Inputs: `W`, `H`, `RR`, `Theta`, and `Q`
- Reference velocity: `INLET`
- Physical radius: entered separately for each fitting from the actual fitting/construction detail
- Radius ratio: calculated as `radius_in / inlet_width_in`; it is not a hard-coded generic value
- Turning-vane count: fixed to zero by this exact no-vane source mapping

Use `reviewed_rectangular_90_elbow_rule(radius_in=...)` to construct the rule.
Resolver rules may be keyed by a unique `fitting_id`, allowing different
measured radii for elbows in the same network. Family-level keys remain
available only for genuinely uniform reviewed configurations.

The packaged-database regression tests verify the CR3-1 source construction,
input-variable set, coefficient output, and source checksum before exercising
the rule against the actual database. If the database source changes, the
source pin or record contract no longer matches and automatic resolution is
blocked until the mapping is re-reviewed.

## Application workflow

From the CAD page:

1. Generate routes from a current P4 snapshot and explicitly classified obstacle layers.
2. Select **Review / resolve ASHRAE fittings**.
3. Enter the air density separately for each P4 network, matching that network's saved Fan Boundary, and the measured centerline radius for each rectangular 90-degree elbow.
   When saved P4 calculation inputs are available, the UI pre-fills and locks the density from the canonical Fan Boundary after unit conversion. A network without saved P4 options/Fan Boundary can be reviewed, but the Apply action remains disabled until that network has a valid saved calculation context.
4. Confirm that the radius was taken from the actual fitting detail, not inferred from a 2D route.
5. Review the source key, resolver status, coefficient, pressure loss, and engineering explanation.
6. Use the results to update the routed preview and CSV schedule.
7. Select one P4 network and apply only when every fitting in that network has a resolved input.

The preview distinguishes topology status from ASHRAE resolver status and
shows the source key, K, local pressure loss, and resolution explanation.
Unsupported tees, transitions, and other fitting families remain visible as
unresolved. Any unresolved item blocks applying the fitting set for its
network; no partial fitting set is sent to P4. If saved typed fitting inputs already exist, the application asks for explicit confirmation before replacing them. A successful application
recalculates the canonical P4 network through the application service and
invalidates the derived route package so it must be regenerated from a fresh
snapshot before further use.

All resulting ASHRAE coefficients remain
`CATALOG_REFERENCE/PROVISIONAL`. Successful calculation is not engineering
approval, physical installation verification, or fabrication release.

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
