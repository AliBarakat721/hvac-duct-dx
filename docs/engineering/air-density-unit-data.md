# Air-density unit data provenance

The application ships an offline registry at `duct_design/data/units/density_units.json`.
All runtime conversion factors are loaded from this file; network access is not required.

## NIST conversion factors

The density conversion factors are from NIST SP 811 Appendix B.9. NIST publishes the
factors to a finite number of significant digits; the registry retains the published
precision instead of implying greater accuracy. The canonical calculation unit is kg/m3.

Source: https://www.nist.gov/pml/special-publication-811/nist-guide-si-appendix-b-conversion-factors/nist-guide-si-appendix-b9

## UCUM source snapshot

`data/units/sources/ucum-source.xml` is the upstream UCUM 2.2 source file downloaded
from https://github.com/ucum-org/ucum/blob/main/ucum-source.xml and stored unchanged.
Its source header permits redistribution only if the file is not modified. Do not edit
or reformat this vendored XML. Version 2.2; publication date: 2024-06-17.

## Air properties are not unit conversions

CoolProp Humid Air Properties is a separate source for state-dependent psychrometric
calculations, not a conversion-factor table. Density varies with air state; do not
substitute a fixed default or use a unit conversion factor as a property model.
Documentation: https://coolprop.org/fluid_properties/HumidAir.html
License: MIT, https://github.com/CoolProp/CoolProp/blob/master/LICENSE

## Runtime contract

- Persisted input values and units remain as entered for traceability.
- Fittings and Fan Boundary density values are converted to kg/m3 before comparison
  or pressure-loss calculation.
- Unknown units, booleans, non-finite values, zero, and negative densities are rejected.
- Legacy project files without air_density_unit retain the kg/m3 dataclass default.
