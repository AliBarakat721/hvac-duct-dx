# Automatic ASHRAE fitting resolution

The spatial router produces a topology-derived fitting schedule. Topology
identifies a fitting family, not its physical construction. Automatic
resolution therefore requires an explicit construction selection and a
source-pinned rule; construction is never inferred from a 2-D route.

## Resolution contract

- The schedule supplies topology identity, reference segment, duct dimensions,
  and the router's orthogonal elbow angle (90 degrees).
- A rule identifies the exact ASHRAE record, coefficient output,
  reference-velocity convention, and every required input/geometry binding.
- The resolver does not silently use database defaults.
- Network airflow and dimensions are checked against the canonical reference
  segment. A rule cannot override contradictory network geometry.
- Construction selections must match both the selected rule and the source
  record description.
- Rectangular elbow mappings require explicit turning-vane evidence. A source
  marked "Without Vanes" accepts only zero vanes; "With N Vanes" requires
  exactly N. Generic "With Vanes" wording without a count is unresolved.
- A 2-D route bend does not identify mitered, smooth-radius, pleated, or
  turning-vane construction. The UI requires the user to confirm the actual
  construction shown on the fitting detail.
- The topology family, engine FittingType, and reference-velocity basis must
  agree. Both reviewed rules below use the inlet velocity basis.
- Tee junctions remain unresolved because one physical tee needs distinct
  main-path and branch-path loss elements. Port ordering and largest-flow
  heuristics are never used.
- Transitions remain unresolved until their length, offsets, and cross-section
  geometry are explicitly represented.
- ASHRAE coefficients retain source version, SHA-256, import revision, and
  evaluated inputs/outputs. They remain CATALOG_REFERENCE/PROVISIONAL.
- If the source supplies Po, the resolver compares it with the independently
  calculated fitting-engine loss. A mismatch rejects the result.
- Out-of-range requests, incomplete tables, unsupported source functions,
  non-dimensionless outputs, and negative K are rejected. No extrapolation or
  fallback coefficient is permitted.

## Reviewed production mappings

### CR3-1 — smooth-radius rectangular 90-degree elbow, without vanes

- Topology: ELBOW_90_RECTANGULAR
- Source: CR3-1, ASHRAE database v4.0.0, pinned SHA-256 and import revision
- Construction: source explicitly identifies smooth radius and no turning vanes
- Coefficient: Co
- Inputs: W, H, RR, Theta, Q
- Reference velocity: INLET
- Physical radius: measured from the actual fitting detail for each elbow
- Radius ratio: calculated as radius_in / inlet_width_in; never hard-coded
- Turning-vane count: fixed to zero by this exact source mapping

Use reviewed_rectangular_90_elbow_rule(radius_in=...).

### CR3-6 — mitered rectangular 90-degree elbow, without vanes

- Topology: ELBOW_90_RECTANGULAR
- Source: CR3-6, ASHRAE database v4.0.0, pinned SHA-256 and import revision
- Construction: source explicitly identifies a mitered elbow without vanes
- Coefficient: Co
- Inputs: W, H, Theta, Q
- Angle: taken from the routed orthogonal corner and checked as 90 degrees
- Reference velocity: INLET
- Radius: not applicable to the mitered construction
- Turning-vane count: fixed to zero by this exact source mapping

Use reviewed_rectangular_90_mitered_elbow_rule().

### Deliberately not mapped

- CR3-2 describes a sharp-throat/radius-heel elbow, but its source category
  does not explicitly establish turning-vane construction. It remains manual;
  the resolver must not infer "without vanes".
- Round elbows, 45-degree elbows, gore elbows, and pleated elbows remain
  unresolved until their exact construction and routed geometry are available.
- Tees/wyes need path-specific coefficients and a signed pressure-change model;
  negative Cb/Cs values must not be coerced into a non-negative local K.
- Transitions need physical length and offset geometry before any table mapping
  can be applied.

Rules may be keyed by a unique fitting_id, allowing different reviewed
constructions within one network. A fitting with no selected construction
remains unresolved.

## Application workflow

From the CAD page:

1. Generate routes from a current P4 snapshot and explicitly classified obstacle layers.
2. Select Review / resolve ASHRAE fittings.
3. Select the actual rectangular elbow construction for each elbow:
   - CR3-1 smooth radius without vanes; enter the measured centerline radius.
   - CR3-6 mitered without vanes; no radius is requested.
4. Enter or confirm the air density separately for each P4 network, matching
   that network's saved Fan Boundary. Saved canonical Fan Boundary values are
   prefilled and locked after unit conversion.
5. Confirm that the selected construction and any measured radius match the
   actual fitting detail, not a 2-D route assumption.
6. Review source key, resolver status, coefficient, pressure loss, evaluated
   inputs, and engineering explanation.
7. Apply only when every fitting in the selected network has a resolved input.

Unsupported tees, transitions, and other fitting families remain visible as
unresolved. Any unresolved item blocks applying the fitting set for its
network; no partial fitting set is sent to P4. If saved typed fitting inputs
already exist, the application asks for explicit confirmation before replacing
them. A successful application recalculates the canonical P4 network through
the application service and invalidates the derived route package so it must be
regenerated from a fresh snapshot.

All resulting ASHRAE coefficients remain
CATALOG_REFERENCE/PROVISIONAL. Successful calculation is not engineering
approval, physical installation verification, or fabrication release.

## Source-data limitations

The source database remains immutable. Multi-axis source text is reparsed only
in memory, with unresolved/ambiguous blocks rejected and no extrapolation.
Declared foreign-key violations remain visible in the audit; case-only key
references are recovered only where a unique case-insensitive Menu match
exists. Missing Menu records and malformed keys remain unavailable.
