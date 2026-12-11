# Throw Coverage — engineering engine implementation boundary

## What this first implementation does

The `air_distribution` package adds a separately testable, SI-unit calculation
for isothermal jet centerline velocity and throw in the ASHRAE Fundamentals
Zone 3 correlation:

```
Vx = Kc3 * Q / (X * sqrt(Ao))
X  = Kc3 * Q / (Vx * sqrt(Ao))
```

- `Q`: supply airflow, m³/s.
- `X`: distance from outlet, m.
- `Ao`: effective outlet area, m².
- `Vx`: isothermal jet centerline velocity, m/s.
- `Kc3`: configuration-specific jet coefficient.

CFM is converted using 1 CFM = 1 / 2118.880003 m³/s. All internal
calculations use SI units.

## Supported generic configurations

| Existing family | Generic configuration | Kc3 | Engine behavior |
|---|---|---:|---|
| CCD | 360° horizontal ceiling diffuser | 1.1 | Generic screening estimate |
| 4SCD | Four-way ceiling diffuser, little deflection | 3.8 | Generic screening estimate |
| 3SCD | Three-way ceiling diffuser | — | Rejected until a defensible coefficient or product data is available |

These generic coefficients are reference values, not manufacturer-specific
performance. The engine does not infer a three-way coefficient from the
four-way value.

## Required input not currently safe to infer

The correlation requires effective outlet area `Ao`. The current normalized
catalog contains face/neck dimensions, nominal geometric area, and some
catalog AK fields, but those fields are not proven equivalent to `Ao`.
Therefore the API requires `effective_outlet_area_m2` explicitly. It does
not silently substitute geometric face area, neck area, or AK. A later
catalog adapter may supply Ao only after source verification.

## Deliberate non-claims

This is not yet a room coverage or comfort solver. It does not calculate
jet spread, entrainment, Coanda attachment, buoyancy trajectory, jet
interaction, occupied-zone velocity/temperature, EDT, ADPI, or ASHRAE 55
compliance. A computed throw is valid only if the evaluated point is in
Zone 3. No automatic Zone 3/Zone 4 transition is assumed.

The result carries `engineering_estimate_not_product_verified` status and
warnings. Missing physics is reported rather than replaced with fabricated
constants. Existing catalog values and the legacy diffuser-selection
algorithm remain unchanged.

## Integration sequence

1. Validate `Ao` source for each diffuser family and operating range.
2. Add a catalog adapter that distinguishes geometric face area, neck area,
   free area, effective area, and catalog AK.
3. Add geometry-aware jet direction and collision handling.
4. Add independently validated jet spread / velocity-profile correlations.
5. Add thermal and occupied-zone analysis only with sufficient inputs.
6. Keep ADPI disabled until velocity and temperature fields are validated
   against an accepted test method or manufacturer/CFD reference.

## Verification

Run:

```bash
pytest -q tests/test_air_distribution_engine.py
ruff check air_distribution tests/test_air_distribution_engine.py
```

The regression suite for legacy diffuser selection must also be run before
integration or merge.
