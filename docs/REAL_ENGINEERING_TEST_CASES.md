# Real Engineering Test Cases and Jet Physics

## Reference hierarchy

Primary reference: ASHRAE Handbook—Fundamentals 2025, Chapter 20, "Space Air
Diffusion". The equations below are transcribed from the chapter's published
equation numbering. The source is available at:

https://handbook.ashrae.org/Handbooks/F25/IP/F25_Ch20/F25_Ch20_ip.aspx

This chapter is the source for Zone 3 centerline velocity (Eq. 4), the
cross-sectional velocity profile (Eq. 6), circular-jet entrainment (Eq. 7),
continuous-slot entrainment (Eq. 9), Archimedes number (Eq. 11), and the
slot/round diffuser ceiling-jet separation correlation (Eq. 13). The chapter
also states that free jets commonly diverge at 20–24 degrees (about 22 degrees)
and closely spaced coalescing jets at about 18 degrees; these are observed
typical values, not universal product constants.

## Test case A — published ASHRAE worked example

The automated reference case reproduces the Chapter 20 example:

- Outlet: 12 × 18 in high-sidewall grille.
- Core: 11.25 × 17.25 in.
- Free area used in the example: 80% of core.
- Airflow: 600 CFM.
- Zone 3 coefficient: Kc3 = 5.0.
- Terminal velocities: 50, 100, and 150 fpm.

The independent hand calculation is:

```
Ao = 0.80 * 11.25 * 17.25 / 144 = 1.078125 ft²
X  = Kc3 * Q / (Vx * sqrt(Ao))
```

Expected Zone 3 throws are approximately 57.8 ft at 50 fpm, 28.9 ft at
100 fpm, and 19.3 ft at 150 fpm. The source notes that when the 50 fpm point
is in Zone 4, a common approximation is to reduce the Zone 3 throw by 30%;
the corresponding estimate is about 40.5 ft. The correction is conditional,
not a universal multiplier.

## Test case B — illustrative radial ceiling diffuser

- Room: 8 × 6 × 3 m.
- Outlet orientation: horizontal radial discharge.
- Flow and neck area must be supplied from a real selection schedule or a
  clearly marked illustrative input.
- Kc3 reference: 1.1 for a 360-degree horizontal ceiling pattern.
- Area basis: neck area per Table 1, or a Standard 70 effective area when its
  definition and test basis are known.

This is a reproducible software scenario, not manufacturer validation. Do not
substitute the CCD page 8 SI-guide effective-area label without checking its
test definition and measurement basis.

## Test case C — illustrative four-way ceiling diffuser

- Room: 12 × 8 × 3.2 m.
- Outlet orientation: four horizontal discharge directions.
- Kc3 reference: 3.8 only for a four-way ceiling pattern with little deflection.
- Area basis: neck area or a valid Standard 70 effective area.

The coefficient is a generic ASHRAE reference. It is not a product-specific
coefficient and must not be assigned to 3SCD.

## Test case D — corridor / continuous slot

- Room: 18 × 2.4 × 3 m.
- Outlet: continuous slot, horizontal surface-parallel discharge.
- Slot entrainment equation (9) is applicable only to the source's stated
  continuous-slot arrangement (active sections up to 10 ft with 2 ft spacing).
- A generic 22-degree free-jet spread is not substituted for the attached
  surface-jet spread.

## Implemented physics and verification classes

| Model | Basis | Implementation status | Important boundary |
|---|---|---|---|
| Zone 3 centerline velocity / throw | ASHRAE Ch.20 Eq. 4 | Standard-based correlation | Requires correct Kc3, Ao, and Zone 3 applicability |
| Zone 4 50 fpm correction | ASHRAE Ch.20 guidance | Conditional approximation | Apply 0.70 only when 50 fpm point is in Zone 4 |
| Velocity profile | ASHRAE Ch.20 Eq. 6 | Standard-based profile approximation | Requires validated half-velocity radius |
| Circular entrainment | ASHRAE Ch.20 Eq. 7 | Standard-based Zone 3 relation | Circular jet only |
| Continuous-slot entrainment | ASHRAE Ch.20 Eq. 9 | Standard-based Zone 3 relation | Source's stated continuous-slot arrangement only |
| Jet direction | Geometric yaw/pitch vector | Exact geometry transform | Represents vane/orientation setting, not fluid deflection |
| Jet spread | 20–24° free-jet / ~18° coalescing observations | Engineering approximation | Actual spread depends on outlet, confinement, turbulence and interaction |
| Buoyancy | ASHRAE Ch.20 Eq. 11 Archimedes number | Standard-based dimensionless indicator | Does not predict trajectory by itself |
| Coanda separation | ASHRAE Ch.20 Eq. 13 | Empirical source correlation | Slot/round only, original IP units, requires product applicability |
| Multiple jet interaction | ASHRAE Ch.20 discussion of converging/coalescing jets plus momentum screen | Qualitative / screening | No validated collision, merged-jet decay or deflection solver |

## Area terminology and Standard 70

ASHRAE Ch.20 defines effective area as free area multiplied by coefficient of
discharge. It states that an effective area determined according to ASHRAE
Standard 70 may be used instead of Ao in the Zone 3 relation with the
appropriate Kc3. Table 1 lists neck area for 360-degree horizontal and
four-way ceiling outlets.

A catalog field called "effective area" is not sufficient evidence by itself:
the supplier's measurement method, Standard 70 basis, outlet configuration,
and coefficient compatibility must be established. The adapter therefore
retains catalog evidence separately and does not auto-map it to Ao.

## Deflection, Coanda and buoyancy limits

Mechanical deflector yaw/pitch is converted to a direction vector. It does not
calculate aerodynamic turning from vanes. ASHRAE Eq. 11 calculates Ar, a
buoyancy-to-momentum indicator. ASHRAE Eq. 13 estimates ceiling separation
distance for slot and round outlets using the source's IP units; it is not a
general trajectory integrator and is not enabled for square 3SCD/4SCD models.

The actual path of a nonisothermal attached jet depends on the balance between
buoyancy, momentum, and the nearby surface. Reliable general room-flow
prediction needs product-specific performance data or validated experimental
data. A CFD-grade trajectory is not claimed.

## Validation policy

1. Published worked examples are regression tests with hand-calculated values.
2. Synthetic room cases validate geometry, orientation, units and invariants;
   they are not claimed as measured test-room data.
3. Manufacturer catalog operating points remain source evidence, not measured
   jet profiles.
4. Every approximation must retain a status and warnings in its result.
5. Do not infer ADPI, occupied-zone comfort, or Standard 55 compliance from
   throw, entrainment ratio, or geometric coverage alone.


## Additional room airflow and orientation cases

The test suite also contains explicit synthetic design cases with airflow per
diffuser, outlet area basis, Kc3 family, terminal velocity, room dimensions,
and hand-calculated Zone 3 throw:
- Office: 8 × 6 × 3 m, four-way ceiling, 600 CFM total / four outlets,
  12 × 12 in neck area, 0.5 m/s terminal velocity.
- Classroom: 12 × 8 × 3.2 m, four-way ceiling, 1200 CFM total / four outlets,
  12 × 12 in neck area, 0.5 m/s terminal velocity.
- Corridor: 18 × 2.4 × 3 m, continuous ceiling slot, 500 CFM, 0.15 m²
  explicitly assumed free area, 0.5 m/s terminal velocity.
- High-sidewall: 10 × 8 × 3 m, zero-deflection grille, 500 CFM, 0.05 m²
  explicitly assumed free area, 0.5 m/s terminal velocity.

These are synthetic engineering regression cases, not field measurements or
manufacturer performance claims. The area values are declared assumptions
for reproducing the hand calculation. The four-way room geometry case uses
four separate horizontal jet directions; it does not solve diffuser vane
aerodynamics or room air motion.
