# Air Distribution Engineering Audit — PR #106

## Scope and status

This audit covers the isolated `air_distribution` calculation core in
`feature/ashrae-air-distribution-engine`. It does not approve the complete
application or replace a qualified HVAC engineer's review.

Primary public reference:
ASHRAE Handbook—Fundamentals 2025, Chapter 20, Space Air Diffusion:
https://handbook.ashrae.org/Handbooks/F25/SI/F25_Ch20/F25_Ch20_si.aspx

## Findings confirmed against the published source

1. **Zone 3 centerline relation.** The implementation uses
   `Vx = Kc3 Q / (X sqrt(Ao))` and its rearrangement for throw. The published
   worked example (600 CFM, Kc3 5.0, Ao 80% of a 11.25 × 17.25 in core)
   independently gives approximately 57.785 ft at 50 fpm. This agrees with
   the published value of about 57.8 ft.
2. **Ao definition.** ASHRAE Table 1 assigns free, core, or neck area according
   to outlet type. For ceiling 360° horizontal and four-way/little-deflection
   patterns, Table 1 specifies neck area. For high-sidewall grilles, it
   specifies free area. ASHRAE also permits an effective area measured under
   Standard 70 in place of Ao when the compatible Kc3 is used. A vendor field
   named `effective_area` is not proof of Standard 70 equivalence.
3. **Generic Kc3 table.** The supported generic values and their area bases
   have been transcribed from the 2025 Table 1. They are reference examples,
   not manufacturer-certified coefficients. Three-way ceiling remains
   unsupported by a generic Kc3.
4. **Catalog fields.** CCD page 8 `effective_area_m2` remains catalog evidence
   until its Standard 70 measurement basis is reconciled. Printed 4SCD AK is
   retained as AK, not Ao; the anomalous 18-inch value is preserved. 3SCD
   does not borrow 4SCD AK or geometric area.
5. **Conversions.** CFM to m³/s uses division by 2118.880003; ft² to m² uses
   multiplication by 0.09290304; fpm to m/s uses 0.00508; ft to m uses
   0.3048. The published worked example is a regression check in both IP
   source values and SI engine inputs.
6. **Vector momentum.** The combination is a mass-flow-weighted vector
   velocity: `Vmix = sum(rho Q V) / sum(rho Q)`. This is only an ideal-mixing
   screening result at a common comparison plane with negligible external
   forces/pressure effects; it is not a collision or merged-jet solver.
7. **3D envelope.** Voxel-center coverage is a geometric cone intersection
   calculation only. It does not account for walls, obstacles, Coanda,
   buoyancy, entrainment, velocity distribution, or comfort. Room origins
   and grid dimensions now receive strict input validation.

## Engineering limitations retained deliberately

- Zone 3 relation is valid only where its assumptions and applicability are
  met; it must not be extrapolated into an unverified jet zone.
- The Zone 4 0.25 m/s (50 fpm) reduction is conditional, not a universal 0.70
  multiplier for every throw target.
- The Gaussian velocity helper and conical spread helper are model
  approximations; measured/validated half-width and spread data are required.
- Archimedes number is a buoyancy-to-momentum indicator, not a trajectory
  solution.
- Coanda Eq. (13) is retained in its explicit IP input set and ft output.
  Do not mix it with SI inputs or silently convert its empirical coefficient.
  An independently reconciled SI implementation is required before adding one.
- Manufacturer performance points in the current catalog are transcribed
  records with verification limitations. They are not newly certified data.
- A compact Price Industries SCD performance point (tested per ASHRAE
  Standard 70-2023) is documented in
  `docs/MANUFACTURER_REFERENCE_DATA_AUDIT.md` as an external comparison only.
  It is not loaded into the production registry because the neck mapping and
  redistribution license are not independently established.

## Remaining work before merge

- Finish Phase 2 with independently calculated room/diffuser cases and
  orientation/throw tests.
- Finish Phase 3 model applicability tests and avoid treating approximations
  as standard-based solvers.
- Phase 4 now supports polygon footprints, interior holes, and axis-aligned
  obstacle occlusion. Actual wall attachment, aerodynamic deflection, and
  curved nonisothermal trajectories remain unimplemented; velocity coverage
  stays disabled until a spatial velocity model is validated.
- Phase 5 now attaches Zone 3 throw screening to selected P4 catalog results
  and up to eight catalog alternatives, displaying the top three. It uses
  each candidate's airflow per diffuser, quantity, known neck geometry,
  room bounding dimensions, and mounting height when available. The existing
  page-5 ceiling-height airflow table is shown as an unverified advisory only;
  it does not change catalog ranking or make a compliance decision. It uses
  only known neck geometry for CCD/4SCD; 3SCD remains unsupported.
- Final review still requires the full CI run on the latest PR head, visual UI
  review, and an integration diff review before merge.

## Review status

Engineering audit is in progress. Phase 4/5 now have bounded geometric and
selection-screening integrations, but actual fluid-dynamic trajectory and
velocity coverage remain unavailable. This document records source
interpretations and limitations; it is not final engineering approval.
