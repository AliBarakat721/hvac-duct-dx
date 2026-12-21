# Round duct sizing extension

The round-duct service is implemented in `duct_design/round.py` and reuses
`air_properties()`, the Darcy friction-factor implementation, and the unit
constants from `duct_design.engine`. It does not fork the air-property or
Colebrook calculations.

Inputs are CFM, ft, inches, °C and kPa absolute. Outputs include diameter,
area, actual velocity, Reynolds number, Darcy friction factor, straight-duct
friction rate/loss, separately modeled aggregate fitting-K loss, and total
modeled segment loss.

For round duct:

```
A = pi D^2 / 4
V = Q / A
Re = rho V D / mu
DeltaP_straight = f_D (L/D) (rho V^2/2)
DeltaP_fittings = SigmaK (rho V^2/2)
```

`size_round_duct()` searches the configured diameter grid and returns the
smallest feasible diameter meeting both maximum velocity and maximum straight
friction rate. If no candidate is feasible it raises
`DuctDesignCalculationError`; it never silently returns a failing size.

`rectangular_equivalent_diameter_in()` applies the existing Huebscher
correlation. `equivalent_rectangular_dimensions()` searches a bounded,
discrete rectangular grid for a candidate within a caller-specified equivalent
diameter tolerance. The conversion is a geometric/equal-friction approximation,
not proof of equal acoustic behavior, fitting losses, construction, or
commercial availability.

## Network, UI, and CAD integration

`DuctNetworkSegment` now carries an explicit `duct_shape` (`ROUND` or
`RECTANGULAR`) and a shape-specific dimension. The network engine uses
calculated downstream terminal demand for either shape and returns the
matching typed sizing result. Mixed round/rectangular branches share the same
airflow-conservation and network-validation path.

The connected-network JSON editor exposes the shape contract:
- Round: `duct_shape: "ROUND"` and optional `diameter_in` (auto-size when omitted).
- Rectangular: `duct_shape: "RECTANGULAR"` and optional `width_in` / `height_in`.

The P6 route-dependent sizing assessment also accepts round segments. A round
segment needs an initial `diameter_in` in the project CAD snapshot to seed
the first clearance route; each iteration then recalculates the required
diameter from actual routed length, reroutes using the selected diameter as
the plan envelope, and checks clearance again. The DXF plan envelope uses the
outside diameter, while the preliminary fitting schedule labels round elbows,
round transitions, and round tees separately from rectangular fittings.

These remain preliminary plan-view outputs. A route envelope is not a
fabrication-grade 3D duct, fitting geometry, or proof of SMACNA compliance.
Verified fitting losses, terminal losses, fan ESP, elevations, insulation,
access clearances, and manufacturer-specific construction details remain
separate engineering acceptance requirements.
