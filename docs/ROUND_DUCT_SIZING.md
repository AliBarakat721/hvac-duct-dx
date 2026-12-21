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

This extension does not itself claim network balancing, CAD route convergence,
fabrication readiness, or SMACNA compliance. Network/UI/CAD integration must
consume these typed results in a subsequent integration step.
