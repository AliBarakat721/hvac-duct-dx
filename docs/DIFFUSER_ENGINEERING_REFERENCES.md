# Diffuser engineering references and pressure-selection policy

This document records the engineering references used by the diffuser-selection
work. It is a source register and implementation boundary, not a reproduction
of copyrighted handbook or manufacturer tables.

## Primary references

| Reference | What it supports in this project | What it does not establish |
|---|---|---|
| ASHRAE Handbook—Fundamentals (2025), Chapter 20, *Space Air Diffusion* — https://handbook.ashrae.org/Handbooks/F25/IP/F25_Ch20/F25_Ch20_ip.aspx | Outlet/jet terminology; throw at a stated terminal velocity; Zone 3 centerline-velocity method; entrainment and jet behavior; temperature/buoyancy and ceiling-jet separation considerations; distinction of diffuser static pressure in the chapter's notation. | A universal maximum diffuser pressure-drop limit; vendor-specific Kc3; approval of catalog areas whose definitions are unknown. |
| ASHRAE Handbook—HVAC Applications (2023), Chapter 58, *Room Air Distribution* — https://handbook.ashrae.org/handbooks/A23/IP/A23_Ch58/A23_Ch58_ip.aspx | Application-level selection considers airflow, sound, pressure drop, room conditions and outlet arrangement. | A single pressure limit suitable for every outlet, room or project. |
| ANSI/ASHRAE Standard 70-2023, *Method of Testing the Performance of Air Outlets and Inlets* — https://webstore.ansi.org/standards/ashrae/ANSIASHRAE702023 | Laboratory test-method context for aerodynamic performance and sound generation of air outlets/inlets. | A product-selection pressure threshold or a guarantee of field performance. |
| Price Industries, *Air Distribution Engineering Guide* — https://priceindustries.com/wp-content/uploads/Assets/literature/engineering-design-guides/air-distribution-engineering-guide.pdf | Pressure loss varies with outlet model, size, geometry and airflow; pressure loss must be included in system/fan pressure calculations. The guide distinguishes total, velocity and static pressure and demonstrates their relationship. | A universal maximum pressure limit for all manufacturers and applications. |
| Titus, *Diffusers Catalog 2025* — https://www.titus-hvac.com/file/13193/Diffusers_Catalog_2025.pdf | Example of manufacturer-specific performance tables and catalog assumptions; product values and acoustic assumptions must be read with their notes and test basis. | Transferable values for another manufacturer's diffuser family. |

## Engineering equations and data rules

1. For pressure components on a consistent measurement/reference plane:

   P_total = P_static + P_velocity

   Therefore P_static = P_total - P_velocity is allowed only when the
   corresponding velocity pressure is available on the same basis and plane.
   A catalog's total_pressure_inwg must not be relabelled as static pressure.

2. For air at standard density, velocity pressure may be calculated from
   P_velocity = rho * V^2 / 2 in SI units, with conversion to the required
   pressure unit. The density, velocity location, effective flow area and
   measurement plane must be known. The application must not infer these from
   face area or an ambiguous AK field.

3. Unit conversion used by an implementation must be explicit:
   1 in.w.g. = 249.08891 Pa (conventional water-column reference near 4 °C).
   Preserve original source units and store converted values separately.

4. ASHRAE Chapter 20 Zone 3 throw/centerline relations require the appropriate
   outlet area basis and a compatible Kc3. The Handbook's generic Kc3
   examples are screening references only; manufacturer-specific coefficients
   should come from the manufacturer or a validated test/model. Do not use a
   generic value as a vendor-certified coefficient.

5. Throw values must retain their terminal-velocity definition (for example
   150/100/50 fpm), outlet pattern, isothermal/non-isothermal condition, and
   test/source provenance. An unlabeled catalog throw range must not silently
   become T50 or T100.

6. Catalog NC, sound power LwA, and calculated room NC are different
   quantities. Preserve the manufacturer test assumptions, room absorption,
   distance and band/rounding information. A colour-coded NC band is not a
   numeric sound-power value.

## Shared pressure policy implemented in Legacy and Phase 4

- hard_limit: an explicit project/engineer limit is mandatory. A candidate
  passes only when a verified pressure value exists in the requested basis
  and is less than or equal to the limit. Missing or incomparable data fail
  closed and are reported as unverified.
- preference: pressure is a soft ranking preference. Exceeding the target
  creates a warning; it does not remove the candidate.
- unspecified: no pressure constraint is invented. Pressure must not act as
  an implicit hard limit.
- Basis is explicit: total and static are not interchangeable. Static
  pressure is usable only when the record carries a static value and explicit
  verified-basis flag. No conversion is guessed.
- There is no universal ASHRAE diffuser pressure cap. The undocumented
  0.20 in.w.g. default has been removed from Legacy supply and return selector
  APIs. New UI projects default to `unspecified`; the pressure target is
  enabled only for hard-limit or preference mode. Existing project files
  without a mode default to `hard_limit` to preserve their previously saved
  explicit 0.20 in.w.g. setting.
- The shared resolver is used by Legacy and Phase 4. Legacy retains a
  non-compliant candidate for diagnosis in non-strict mode, but sets
  `pressure_ok=False` and the engineering-compliance gate fails; Phase 4
  removes hard-limit failures from the selectable candidate set. Both engines
  therefore agree on the pressure pass/fail decision even though their
  diagnostic candidate lists differ.
- The Legacy return-CCD selector uses the same pressure policy and printed-CFM
  interpolation. The UI persists the pressure mode per project and includes
  it in the cached-selection fingerprint.
- A printed circular NC `<20` is treated as a conservative 20.0 upper bound
  (with an explicit provenance flag) in both engines; it is not represented as
  a measured NC of exactly 20.

## Project data status and limits

The current Al-Andalosia normalized records label the catalog pressure field
as total pressure, carry printed page references, source PDF SHA-256, and
explicit NC/throw verification flags. They remain transcribed rather than
supplier-verified. The Legacy and Phase 4 engines now interpolate against the
same manufacturer-printed CFM axis; NC uses the worse adjacent catalog
endpoint. The original geometric-area-derived square airflow remains available
as an audit field, not as the operating-curve x-axis.

The Phase 4 selection service continues to fail closed on unverified operating
points. This is intentional. Test fixtures with verified fields exercise the
selection policy but are not production catalog data.

Legacy and Phase 4 now share the explicit pressure request contract and
cross-engine pressure decision tests. Legacy uses the shared resolver in
supply and return selection, and project UI/cache state carries the selected
mode. Legacy can still retain a hard-limit failure as a diagnostic fallback in
non-strict mode, but it cannot report that candidate as pressure-compliant.
The catalog's printed throw definitions conflict between pp.3 and 10 and
do not establish a verified T50 (50 FPM) basis. Legacy's T50/L result is therefore
a provisional screening proxy only; a 0.25 m/s-to-fpm unit conversion does not
verify the supplier's test velocity. Engineering compliance remains false until
the throw basis, complete operating-point data, NC basis, and actual ADPI evidence
are verified. 3SCD directional evidence is additionally incomplete.

## Sources consulted online

- ASHRAE Fundamentals 2025, Chapter 20 (above): https://handbook.ashrae.org/Handbooks/F25/IP/F25_Ch20/F25_Ch20_ip.aspx
- Price Industries Air Distribution Engineering Guide (above): https://priceindustries.com/wp-content/uploads/Assets/literature/engineering-design-guides/air-distribution-engineering-guide.pdf
- Titus Diffusers Catalog 2025 (above): https://www.titus-hvac.com/file/13193/Diffusers_Catalog_2025.pdf
- ASHRAE Standards titles/purposes/scopes: https://www.ashrae.org/technical-resources/standards-and-guidelines/titles-purposes-and-scopes

## Manufacturer source identity

The Al-Andalosia diffuser source used by the normalized catalog is identified
by SHA-256 `c480f40b21f2ee589adf47dd92a50c1212ec4214b8de3e284df6e978d9f41d09`.
The PDF binary is not committed to the repository pending redistribution-rights
confirmation; `extracted/catalog_diffuser.txt` and the source hash remain in
repo for traceability. No static-pressure measurements are present in this
source table.

## Remaining engineering approval

The source register does not replace the missing supplier evidence. Before
production selection is enabled for a product family, obtain/verify its
manufacturer performance table, pressure basis, acoustic basis, throw terminal
velocity, effective/free/neck area definition, and applicable test standard.
A qualified HVAC engineer must approve the applicability to the actual room,
supply-air temperature, ceiling, obstructions, outlet arrangement and system.


## Throw equation and NC interpretation

For supported ceiling outlets, the application uses the ASHRAE Fundamentals Chapter 20 Zone 3 centerline-velocity correlation:

\[
V_x = K_{c3}\,\frac{Q}{X\sqrt{A_o}}
\qquad\Longleftrightarrow\qquad
X = K_{c3}\,\frac{Q}{V_x\sqrt{A_o}}
\]

where (Q) is airflow per diffuser, (A_o) is the documented outlet/neck area basis, (X) is throw to the selected terminal centerline velocity, and (V_x) is that target velocity. The application evaluates 50, 100, and 150 fpm screening throws. It does not substitute manufacturer AK for neck area and does not label this Zone 3 estimate as ADPI or a manufacturer-certified throw.

Printed `NC <20` remains an upper bound (numeric 20.0 with an explicit flag), not an exact measured NC value. The UI, project data, and reports preserve the bound notation and mark compliance preliminary when the requested limit cannot be established.


ASHRAE's Zone 3 discussion also cautions that the 50 fpm terminal point can fall in Zone 4. When the calculated point is in Zone 4, the cited accepted practice is to reduce the calculated throw by 30%. HVAC Duct DX now surfaces this warning for 50 fpm screening results; it does **not** apply the reduction automatically because the Zone 3/Zone 4 boundary is not inferred from the current room model. The engineer must verify applicability before using the throw for layout.
