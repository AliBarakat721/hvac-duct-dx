# Throw Coverage — engineering engine implementation boundary

## Standard-based Zone 3 core

The `air_distribution` package calculates isothermal Zone 3 centerline
velocity and throw using:

```
Vx = Kc3 * Q / (X * sqrt(Ao))
X  = Kc3 * Q / (Vx * sqrt(Ao))
```

All calculations use SI units. Generic coefficients are screening references:
- Ceiling 360° horizontal pattern: Kc3 = 1.1, Ao basis = neck area.
- Ceiling four-way with little deflection: Kc3 = 3.8, Ao basis = neck area.
- High-sidewall grille, zero deflection: Kc3 = 5.7, Ao basis = free area.
- High-sidewall grille, wide deflection: Kc3 = 4.2, Ao basis = free area.
- High-sidewall linear: Kc3 = 4.4 below 100 mm core height and 5.0 above
  100 mm; Ao basis = free area. Exactly 100 mm has no generic Table 1 value and is rejected.
- Low-sidewall up-and-on-wall/no deflection: Kc3 = 4.5; wide deflection: 3.0;
  Ao basis = free area.
- Baseboard up-and-on-wall/no spread: Kc3 = 4.0; wide spread: 2.0;
  Ao basis = core area.
- Floor grille no deflection: Kc3 = 4.7; wide deflection: 1.6;
  Ao basis = free area.
- Ceiling linear slot along surface: Kc3 = 5.5; horizontal/vertical free jet:
  3.9; Ao basis = free area.
- Free-jet air curtain: Kc3 = 6.0; Ao basis = free area.
- The published high-sidewall example uses 80% of core area and Kc3 = 5.0;
  this is a worked-example configuration, not a universal grille default.

ASHRAE Table 1 defines Ao as free area, core area, or neck area according to
outlet type. ASHRAE also permits an effective area measured according to
Standard 70 in place of Ao when the compatible Kc3 is used. A catalog field
named `effective_area` is not automatically a Standard 70 effective area.
The engine retains the legacy argument name `effective_outlet_area_m2` for
API compatibility, but its value must be the applicable ASHRAE Ao basis or a
verified Standard 70 effective area. It must never be a face-area proxy.

Source: ASHRAE Handbook—Fundamentals 2025, Chapter 20, Eq. (4), Table 1,
and the text immediately following Table 1. Generic coefficients are example
references; manufacturer-specific coefficients take precedence when available:
https://handbook.ashrae.org/Handbooks/F25/SI/F25_Ch20/F25_Ch20_si.aspx
https://handbook.ashrae.org/Handbooks/F25/SI/F25_Ch20/F25_Ch20_si.aspx

## Catalog evidence and area semantics

`catalog_area_evidence()` extracts CCD page 8 `effective_area_m2` as catalog
guide evidence, independent 4SCD and 3SCD AK transcriptions as catalog
evidence, and the anomalous 18-inch AK for both square families as unavailable.
Values 0.977/1.13 in the 4CCD round-neck table are not square 4SCD/3SCD areas;
18x18/21x21 there are fit dimensions. These values are not automatically
ASHRAE Ao. The CCD guide definition has not been reconciled with the exact
Standard 70 test basis. 4SCD/3SCD AK is not Ao. See
`docs/ANDALOSIA_DIFFUSER_CATALOG_VERIFICATION.md` for source reconciliation.

`resolve_ashrae_ao()` records an explicit caller attestation and traceable
source string. It cannot independently inspect or validate the cited document;
the result status therefore says caller-attested, not independently verified.
No face/neck/free-area fallback is applied automatically.

## Units and conversions

- CFM to m³/s: divide by 2118.880003.
- ft² to m²: multiply by 0.09290304.
- fpm to m/s: multiply by 0.00508.
- ft to m: multiply by 0.3048.
- in.w.g. to Pa: use a documented conversion constant and retain source units
  for empirical correlations that specify IP inputs.

The ASHRAE Eq. (13) implementation intentionally accepts its IP-unit input
set (°F temperature difference, °R absolute temperature, CFM, in.w.g.) and
returns feet. Do not pass SI values to it. ASHRAE publishes a separate SI
coefficient; any cross-system conversion must be independently reconciled
before a SI overload is introduced.

## Jet spread, velocity profile and interaction

The ASHRAE Zone 3 velocity profile uses a measured/validated half-velocity
radius. The Gaussian helper is a convenient approximation and is not itself
the exact manufacturer velocity profile. The spread helper uses
`r0.5(x)=r0.5(0)+x*tan(theta/2)`; this is explicitly a geometric
approximation. The 20–24° free-jet and ~18° coalescing-jet angles are typical
observations, not universal product constants.

The momentum helper calculates mass-flow-weighted vector velocity at a common
comparison plane. It assumes ideal mixing and negligible external forces and
pressure effects. It does not model jet collision, entrainment, turbulence,
or merged-jet decay.

## Three-dimensional room geometry

`calculate_3d_geometric_coverage()` samples room voxel centers and checks
whether they lie inside ideal conical jet envelopes. Optional polygon
footprints and interior holes clip the room domain; axis-aligned obstacles are
removed from the room-air volume and block straight geometric line-of-sight.
This is obstacle occlusion only, not airflow deflection around furniture.
Room boundaries clip the jet envelope but do not model wall attachment,
reflection, or separation. It reports geometric envelope coverage only—not
velocity coverage, occupied-zone comfort, EDT, ADPI, or Standard 55 compliance.
Buoyancy, Coanda attachment, entrainment, recirculation and temperature are
not modeled. Room origins and grid dimensions are validated.

## Verification boundaries

- Zone 3 centerline relation: standard-based correlation, subject to correct
  Kc3, Ao, and Zone 3 applicability.
- Zone 4 0.25 m/s correction: conditional approximation only when the point
  is in Zone 4.
- Catalog values: transcribed evidence; vendor confirmation and definition
  reconciliation remain required.
- Gaussian profile: idealized approximation; half-width requires validation.
- Cone spread and 3D voxel coverage: geometric approximations.
- Vector momentum: ideal-mixing screening approximation, not CFD.

No manufacturer catalog data or legacy selection calculation is modified.
Do not enable automatic ADPI or comfort decisions from geometric coverage.


## Diffuser Selection integration

The P4 room-allocation integration now attaches an informational ASHRAE Zone 3
throw screen to the selected catalog result and up to eight ranked catalog
alternatives. Each alternative uses its own airflow per diffuser, quantity,
family, and neck size. The current supported production mappings are:
- `CCD-supply`: circular neck area and generic 360° horizontal ceiling Kc3.
- `4SCD`: square neck area and generic four-way/little-deflection Kc3.
- `3SCD`: explicitly unsupported for generic Kc3; no throw is fabricated.

Canonical room bounding dimensions and ceiling height are included when
available. The 50/100/150 fpm outputs are Zone 3 estimates. A 50 fpm result
is not automatically reduced by 30%; that adjustment remains conditional on
proof that the terminal point is in Zone 4. The ASHRAE screen is informational
and does not alter the existing catalog ranking, quantity, or acceptance
decision. Manufacturer throw data remain separately identified with their
catalog verification status.

This integration does not yet compute aerodynamic vane deflection, actual
wall/obstacle interaction, occupied-zone velocity coverage, or ADPI. Those
remain Phase 4/5 limitations until validated spatial models and source data
are available.


## Geometry status

The room sampler supports rectangular bounds, optional XY polygon footprints,
interior holes, and axis-aligned 3D obstacle boxes. Obstacle boxes block a
straight segment from the diffuser origin to a sampled point. This is a
geometric occlusion model and must not be interpreted as a fluid solver.
Actual jet trajectories around walls/obstacles remain unavailable until a
validated physical or manufacturer-backed spatial model is integrated.
