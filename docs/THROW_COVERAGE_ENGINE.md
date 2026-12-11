# Throw Coverage — engineering engine implementation boundary

## Standard-based core

The `air_distribution` package calculates isothermal Zone 3 centerline velocity
and throw using:

```
Vx = Kc3 * Q / (X * sqrt(Ao))
X  = Kc3 * Q / (Vx * sqrt(Ao))
```

All calculations use SI units. Generic coefficients remain screening references:
CCD radial 360° = 1.1; four-way ceiling = 3.8. No generic three-way coefficient
is inferred from four-way data.

## Catalog evidence and area semantics

`catalog_area_evidence()` extracts CCD page 8 `effective_area_m2` as catalog
guide evidence, 4SCD printed AK as catalog AK (preserving the raw page 11
value and its 18-inch anomaly), and 3SCD area as unavailable. These values are
not automatically ASHRAE Ao. The CCD guide definition has not been reconciled
with the exact Ao definition in the ASHRAE correlation. `resolve_ashrae_ao()`
therefore requires an explicit equivalence decision and traceable source.
No face/neck/free-area fallback is applied.

## Jet spread and velocity profile

The Gaussian half-velocity profile is:

```
V(r)=Vcl*exp[-ln(2)*(r/r0.5)^2]
```

The half-velocity radius must be measured or supplied by a validated model.
The spread helper uses `r0.5(x)=r0.5(0)+x*tan(theta/2)`. This is explicitly an
engineering geometry approximation; divergence angle is a required caller
assumption, not a universal diffuser constant. Neither helper produces a
manufacturer-certified jet curve.

## Jet interaction

The momentum helper uses mass-flow-weighted vector velocity at a common plane:

```
Vmix = sum(rho_i*Q_i*Vi) / sum(rho_i*Q_i)
```

This is a screening approximation only. Cross-section overlap does not calculate
jet deflection, entrainment, turbulence, collision losses or merged-jet decay.

## Three-dimensional room geometry

`calculate_3d_geometric_coverage()` samples room voxel centers and checks
whether they lie inside ideal conical jet envelopes. It reports geometric
envelope coverage only—not velocity coverage, occupied-zone comfort, EDT,
ADPI, or Standard 55 compliance. Walls, furniture, buoyancy, Coanda attachment,
entrainment, recirculation and temperature are not modeled.

## Verification boundaries

- Zone 3 equation: standard-based correlation, subject to applicability and
  verified Ao.
- Catalog values: transcribed evidence; vendor confirmation and definition
  reconciliation remain required.
- Gaussian profile: idealized model form; half-width requires validation.
- Cone spread and 3D voxel coverage: engineering geometric approximations.
- Vector momentum: screening approximation, not CFD.

No manufacturer catalog data or legacy selection calculation is modified.
Do not enable automatic ADPI or comfort decisions from geometric coverage.
