# ASHRAE Engineering Basis — Diffuser Selection

## Purpose and compliance statement

This document records the engineering rules used by `hvac-duct-dx`, the source basis for each rule, and the limits of what the software verifies.

The diffuser workflow is **ASHRAE-aligned screening**, not a declaration of full ASHRAE compliance. In particular, the implemented `T50/L` or `T0.25/L` check is a cooling-air-distribution screening method. It is **not a measured or simulated ADPI calculation**, and it does not by itself verify occupied-zone comfort, jet interaction, thermal stratification, or Standard 55 compliance.

The current result status is intentionally explicit:

```text
ASHRAE-aligned screening; ADPI not verified
```

## Source hierarchy

| Source | Use in the project |
|---|---|
| ASHRAE HVAC Applications 2015, Chapter 57, Room Air Distribution, printed pp. 57.5–57.6 | Selection procedure, occupied-zone review, T0.25/L method, characteristic length, heating/VAV limitations, jet-interaction warning |
| ASHRAE HVAC Applications 2015, Chapter 48, printed p. 48.3 | Room background-sound NC/RC goals and the distinction between room criteria and component catalog ratings |
| ASHRAE Fundamentals 2017, Chapter 20, Space Air Diffusion | Fundamentals for room air diffusion and comfort interpretation |
| Al-Andalosia diffuser catalog, supplied `diffuser.pdf` | Product airflow, neck velocity, catalog throw, catalog total-pressure loss, catalog NC and Table 4 operating limits |
| SMACNA Duct Design, Chapter 3 | Characteristic-length interpretations, occupied-zone/drop guidance and opposite-wall throw guidance |
| Carrier source cited by the project | Caution that rated diffuser pressure loss may exclude collar and approach losses |

## Implemented rules

### Airflow and sensible temperature difference

The room supply airflow is taken from the explicit design airflow field. When a sensible load is available, the cooling temperature difference follows:

\[
Q_s = 1.08 \times CFM \times \Delta T
\]

Total cooling load is not substituted for sensible load in this calculation. When the sensible load is unavailable, the software reports the temperature-difference check as unverified rather than inventing a value.

### Catalog selection

Candidate diffusers are screened against the manufacturer catalog for:

- airflow per diffuser and catalog operating range;
- neck velocity validity range;
- catalog throw data;
- catalog total-pressure loss against the configured maximum;
- catalog NC against the configured application limit; and
- catalog Table 4 airflow and ceiling-height limits.

Catalog pressure is labelled **catalog total-pressure loss**. It must not be interpreted as the complete branch static pressure or system external static pressure.

### Geometry-aware placement

The primary selection path uses `select_layout_for_geometry()`. It places candidate outlets inside the room geometry, checks diffuser face clearance and minimum spacing, then evaluates the selected positions. The same geometry-aware path is used by the GUI, fresh report calculations, and the CLI for rectangular rooms.

A saved CAD layout is reused only when its input signature and positions still match the current selection inputs. Otherwise it is re-evaluated or marked for review.

### Characteristic length `L`

The implementation follows the available Table 3 interpretations rather than imposing a generic room-dimension rule:

- nearest wall for a wall-limited jet;
- half the distance to a neighbouring outlet when an intersecting jet is the limiting condition;
- occupied-zone drop only for a diffuser type whose Table 3 rule explicitly requires it;
  the currently supported CCD, 3SCD, and 4SCD paths do not add drop; and
- opposite-wall guidance where the SMACNA rule applies.

The old rule `T50 >= max(room width, room length) / 2` is removed because it is not a general ASHRAE/SMACNA requirement.

### T50/L screening

ASHRAE Chapter 57 describes the cooling comfort method using cataloged isothermal `T0.25/L`. The supplied catalog exposes `T50`, which the project uses as an approximately 50 fpm terminal-velocity proxy. The output therefore says `T50/L screening` and records the basis; it does not claim that ADPI has been calculated.

The ASHRAE Table 4 bands are stored for the circular ceiling diffuser rows:

| Cooling load | Screening band used by the project | Maximum ADPI shown in the source table |
|---:|---:|---:|
| 60 W/m² | 0.7–1.3 | 93 |
| 125 W/m² | 0.5–1.5 | 88 |
| 190 W/m² | 0.7–1.2 | 83 |
| 250 W/m² | 0.7–1.3 | 76 |

Between the supported 60, 125, 190, and 250 W/m² reference points, lower and upper limits are linearly interpolated. Missing, invalid, or out-of-range loads use the documented conservative `0.7–1.2` fallback and the result metadata identifies it as fallback rather than a direct table value.

**Important limitation:** the ASHRAE table does not provide a direct row for the project’s square 4-way and square 3-way products. The circular-ceiling row is currently used as a documented proxy and is marked as an engineering decision, not as direct product-specific ASHRAE verification.

### Pressure acceptance

`pressure_ok` is a hard criterion for a fully compliant layout. A candidate whose catalog total-pressure loss exceeds `max_dp_inwg` cannot be returned as fully compliant. It may appear as a fallback only with an explicit review status and warning.

The check does not include duct, collar, plenum, damper, approach, or branch losses unless they are separately modelled and reported.

## Air-distribution calculation provenance

- The production Zone 3 Kc3 screening metadata refers to **2025 ASHRAE Handbook—Fundamentals, Chapter 20, Equations (4)–(5) and Table 1**. The official online SI chapter publishes the Zone 3 equation, the generic Kc3 table, the manufacturer-data caveat, and the conditional Zone 4 reduction. The online HTML does not expose printed-page pagination, so the code does not claim a printed page number for the 2025 edition. The locally supplied 2017 Chapter 20 extract independently confirms the same relevant 1.1 and 3.8 generic ceiling-outlet coefficients on printed page 20.5; it is corroborating evidence, not a claim that the production code used the 2017 edition. These coefficients are not manufacturer-certified performance.
- ADPI criteria use **2023 ASHRAE Handbook—HVAC Applications, Chapter 58, Air Distribution Performance Index** (official online SI chapter: https://handbook.ashrae.org/Handbooks/A23/SI/A23_Ch58/a23_ch58_si.aspx). The official online chapter does not expose printed-page pagination, so no printed page is asserted. For cooling, the current criteria are (-1.7 < t_ed < +1.1 K), (Vx < 0.36 m/s), and a vertical temperature gradient below 3 K/m; the handbook recommends a minimum ADPI of 80% for a well-mixed space. The locally available 2015 Chapter 57 extract supplies the cooling effective-draft-temperature relationship from Equation (2), t_ed = (tx - tc) - 7.73(Vx - 0.15), with temperatures in °C and velocity in m/s. The 2015 edition's earlier comfort limits (-1.5 to +1.0°C and 0.35 m/s) are not used by the current implementation. Room Designer does not yet calculate vertical temperature gradient, so it reports that check separately as not evaluated.
- The software ADPI calculation accepts only explicit occupied-zone samples (OccupiedZonePoint) from measurement or a validated model, and requires explicit confirmation that the case is mixed-air cooling. It does not synthesize local temperatures or velocities from T50, Kc3, diffuser count, or idealized throw cones.
- Room Designer imports these samples from CSV with columns `point_id,x_m,y_m,z_m,local_temperature_c,local_velocity_m_s,occupied_zone`. The occupied-zone flag is an engineer-supplied classification; coordinates are checked against the room footprint and height. The source file and sample records are retained in the result, but DUCT_DX does not independently validate the measurement instrument or CFD solver. Changes to room geometry, diffuser layout, selected operating point, or system airflow mark the imported ADPI result stale.
- For imported field samples, Room Designer also reports the fraction of occupied-zone points below 0.25 m/s as a descriptive velocity statistic. This is not a pass/fail ADPI substitute. DUCT_DX does not currently solve Navier–Stokes/CFD internally; it consumes an external validated field or measurements.
- Room Designer currently reports geometric coverage, occupied-zone velocity, ADPI, and jet interaction as not calculated/not verified until the corresponding defensible inputs and model are integrated. This is intentional; no pass status is inferred from diffuser placement. The production Zone 3 source URL is https://handbook.ashrae.org/handbooks/F25/SI/F25_Ch20/F25_Ch20_si.aspx.

## Rules deliberately not represented as full verification

| Rule / topic | Current status | Reason |
|---|---|---|
| Actual ADPI | Not verified | Requires effective draft temperature and velocity at occupied-zone points; T50/L alone is insufficient |
| Jet-to-jet collision | Warning-only geometric screen | The code flags overlapping radial T50 proxy envelopes; direction, actual jet collision, and occupied-zone velocity are not verified |
| Jet-to-wall mapping at all directions | Partial / engineering review | Product-specific directional throw and drop data are incomplete |
| Overhead heating | Not implemented | Requires separate buoyancy and occupied-zone checks; cooling T0.25/L bands must not be reused |
| VAV minimum and maximum flow | Not implemented | Chapter 57 requires both operating points; product data and operating-case inputs are not yet complete |
| NC accumulation by outlet spacing | Pending verification | Chapter 57 notes up to 3 dB addition for identical outlets closer than 3 m, but the product NC basis must be resolved first |
| NC basis | Unresolved | The supplied catalog has conflicting room-attenuation and sound-power descriptions |
| Terminal-velocity labels | Unresolved | Catalog definitions conflict; the code keeps `(T100, T50)` as an explicit assumption pending supplier confirmation |
| Preferred neck velocity band | Engineering decision | The current preferred range is a design-screening preference, not a universal ASHRAE acceptance limit |
| Area per diffuser | Engineering decision | The 60–400 ft² rule is a project rule of thumb, not a direct ASHRAE diffuser-compliance criterion |

## Reporting requirements

Every generated selection should preserve the following distinctions:

1. `Catalog selection` — whether the product can carry the required airflow within catalog limits.
2. `Geometry-aware screening` — whether the candidate can be placed and its T50/L screen evaluated for the room geometry.
3. `Design verification` — whether occupied-zone comfort, acoustic room performance, heating/VAV cases, and manufacturer installation conditions have been verified.

The current software can report the first two levels for the implemented inputs. It must not label them as complete design verification.

## Change-control rule for future additions

Before adding a new engineering formula or acceptance limit:

1. record the exact source and printed page/table;
2. state whether the rule is product-specific or general;
3. add a status: `supported`, `engineer_decision`, `pending_verification`, `unresolved`, or `not_implemented`;
4. add a regression case for the intended call path; and
5. ensure the GUI, report, Excel, and CLI expose the same result and verification status.

Do not add an ADPI equation from T50/L alone, convert catalog total pressure to static pressure by assumption, apply cooling bands to heating, or create a generic jet-collision equation without validated data.

## Phase 1 corrections

- Characteristic length follows the diffuser-type applicability map in `R-CHAR-L`; the Table 3 nearest-wall/intersecting-jet rule is used for supported CCD, 3SCD, and 4SCD without an unsupported occupied-zone drop.
- T/L bands preserve direct table points, linearly interpolate between adjacent points, and identify fallback results explicitly. Square products remain an engineer-decision proxy because Table 4 has no direct square row.
- Geometry uses separate closure, duplicate-point, collinearity, and dimension-comparison tolerances. Near-closed polygon input is normalized only within the closure tolerance; genuinely open, degenerate, and self-intersecting boundaries remain validation errors.
- NC remains on the catalog-NC basis. No additional correction is applied when listener distance is unknown or unsupported; explicit 20 ft and 30 ft inputs apply exactly -3 dB and -7 dB. The catalog 10 dB attenuation is not subtracted again, and page 10 sound-power data remain excluded pending supplier confirmation.
