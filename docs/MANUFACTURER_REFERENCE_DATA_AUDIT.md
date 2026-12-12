# External Manufacturer Reference — Price SCD

## Source and provenance

- Manufacturer: Price Industries
- Product: SCD Square Cone Diffuser
- Source: official Price Industries performance-data PDF, page 2
- URL: https://priceindustries.com/wp-content/uploads/Assets/literature/catalogs/performance-data/section%20c/scd-square-cone-diffuser-performance-data.pdf
- Source notes: tested in accordance with ASHRAE Standard 70-2023; airflow in CFM; pressure in in.w.g.; throw values are reported in the order 150, 100, and 50 fpm; NC assumes 10 dB room absorption and one diffuser.
- Data licensing: publicly accessible manufacturer material; no open-data redistribution license was identified. This compact point is retained as an engineering reference only, not as a copied production catalog.

## One transcribed reference point

| Field | Source value |
|---|---:|
| Face size | 12 × 12 in |
| Listed size | 5 |
| Neck velocity | 900 fpm |
| Airflow | 122 CFM |
| Total pressure | 0.078 in.w.g. |
| NC | 16 |
| Throw at 150 fpm | 4 ft |
| Throw at 100 fpm | 5 ft |
| Throw at 50 fpm | 9 ft |

The listed-size-to-round-neck interpretation is an assumption for the comparison
below and must be confirmed from the manufacturer's dimensional drawing before
using this as a product selection record.

## Generic ASHRAE comparison (illustrative only)

If listed size 5 is treated as a 5 in circular neck, then:

```
Ao = pi * (5/12 ft)^2 / 4 = 0.136354 ft²
```

Using the ASHRAE generic ceiling 360° horizontal reference Kc3 = 1.1 and the
Zone 3 equation, the estimated throws are:

| Terminal velocity | Generic Zone 3 estimate | Price SCD table |
|---:|---:|---:|
| 150 fpm | 2.42 ft | 4 ft |
| 100 fpm | 3.63 ft | 5 ft |
| 50 fpm | 7.27 ft | 9 ft |

Under this area/pattern assumption, the generic estimate is shorter than the
manufacturer table by approximately 39%, 27%, and 19% at the three terminal
velocities. This is not an acceptance failure: ASHRAE explicitly describes
Table 1 coefficients as generic examples and directs designers to use
manufacturer-specific Kc3 when available.

The implied Kc3 inferred separately from each terminal velocity is not
constant (approximately 1.82, 1.51, and 1.36). This reinforces that the
generic equation should not be calibrated from a single product row, and that
the area/pattern interpretation and terminal-zone behavior require confirmation.

## How the project uses this reference

- Kept as a validation reference only; it is not inserted into the production
  diffuser registry and does not affect automatic selection.
- No Price data is copied into the Al-Andalosia catalog.
- The reference demonstrates why the generic ASHRAE estimate and manufacturer
  performance data must remain separate outputs.
- Before production integration, confirm the listed-size dimension, pattern
  mapping, and complete manufacturer operating curve from the current official
  technical documentation.

## References

- Price Industries, SCD Performance Data, page 2:
  https://priceindustries.com/wp-content/uploads/Assets/literature/catalogs/performance-data/section%20c/scd-square-cone-diffuser-performance-data.pdf
- ASHRAE Handbook—Fundamentals 2025, Chapter 20, Table 1 and Equation (4):
  https://handbook.ashrae.org/Handbooks/F25/SI/F25_Ch20/F25_Ch20_si.aspx
