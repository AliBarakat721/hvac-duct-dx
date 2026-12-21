# Verified Fan Operating-Point Selection Workflow

## Purpose

Equipment selection must not require a fan ESP copied from HAP or typed manually. HAP remains a source of room/system loads and design airflow. Required system pressure is derived from the engineered airside network; candidate available pressure is read from the selected equipment's published fan-performance data.

This workflow is a design contract. It does not certify a manufacturer selection unless the source performance data and operating conditions are verified.

## Stage 1 — Provisional candidate generation

Inputs:
- Approved room/system cooling and heating loads with source provenance.
- Required supply airflow from the room/system engineering result.
- Design indoor/outdoor conditions, fan-speed constraints, electrical constraints, and application.
- Enabled manufacturer catalogs with verified model identity and catalog revision.

Candidate generation may filter on capacity and published airflow capability. It must not require required_esp_inwg, required_esp_source_reference, or an HAP ESP value.

Every result is explicitly provisional until Stage 3. A provisional candidate cannot be confirmed or exported as an approved equipment selection.

## Stage 2 — Calculate required system pressure

Build the complete airside network using the selected room/system relationships and selected terminal devices:
- Supply duct straight friction and fitting losses.
- Supply diffuser/terminal pressure loss with source provenance.
- Return grille/terminal pressure loss with source provenance.
- Return duct straight friction and fitting losses.
- Equipment internal losses (filter, coil, damper, louver, attenuator, and other installed components) from verified manufacturer or measured evidence.
- Explicit fan inlet/outlet reference planes and reviewed equipment-boundary inventory.

Calculate the governing critical path on each side. Keep these result buckets separate:
- supply_external_pressure_loss
- return_external_pressure_loss
- equipment_internal_pressure_loss
- equipment_external_pressure_loss
- fan_total_pressure_requirement
- required_external_static_pressure

Do not place equipment losses inside the Supply network subtotal. Add each equipment component exactly once. A terminal loss must never be labelled MANUFACTURER unless its source record actually says so; missing source/reference/revision must remain unknown and block verified acceptance.

For a single balanced fan system, reconcile the Supply and Return design airflows against the selected fan design airflow. Exhaust, relief, outdoor-air imbalance, and separate fans require explicit separate circuits; do not silently force balance.

## Stage 3 — Resolve the manufacturer fan curve

For each candidate, fan speed, and applicable design condition:
1. Load the model's published fan-performance points as (airflow, external_static_pressure) pairs.
2. Require stable model identity, catalog ID/version, source document, source revision/hash, and row/page provenance where available.
3. Validate units, finite non-negative values, duplicate points, and physically plausible curve ordering. Do not silently repair malformed source data.
4. Resolve the curve only within its published airflow/pressure domain. Interpolation is permitted only between bracketing points from the same model, fan speed, and curve revision. Never extrapolate.
5. Compare the required system resistance with the available fan curve at the design airflow. Prefer solving the intersection of the fan curve and the system-resistance curve, then verify that the resulting operating airflow satisfies the design requirement. If the data do not support a defensible intersection, return UNKNOWN/PRELIMINARY rather than inventing a point.
6. Resolve cooling capacity at the same fan speed and compatible indoor/outdoor design conditions. Do not combine airflow from one ESP point with cooling capacity from a different, unaligned operating point without an explicit interpolation method and provenance.

max_esp_inwg is a published limit/metadata field, not a fan curve. It may be used as a coarse rejection bound only when its definition and provenance are known; it cannot prove airflow or capacity at the required operating point.

## Stage 4 — Final compatibility and confirmation

A candidate is eligible for final confirmation only when:
- Load/capacity and design airflow requirements are valid.
- The complete Supply + Return pressure budget is complete and traceable.
- The fan curve is verified for the selected model and speed.
- The resolved operating point meets the design airflow and required external static pressure.
- Cooling/heating capacity is verified at the same operating point and design conditions.
- Catalog provenance, terminal provenance, equipment inventory, and calculation fingerprints are current.

Persist both the calculated requirement and the selected catalog operating point, including:
- Required external static pressure and pressure-budget result fingerprint.
- Available fan static pressure at the resolved airflow.
- Resolved operating airflow, fan speed, curve source/revision/hash, and interpolation bracket.
- Capacity at the same operating point and design conditions.
- Explicit warnings/assumptions and stale-dependency fingerprints.

HAP ESP must not be a required field in this workflow. If legacy snapshots contain HAP ESP, preserve it as imported source data only; do not use it as the authoritative system pressure requirement.

## Required acceptance tests

- Candidate generation succeeds with no HAP/user-entered ESP and remains provisional.
- Confirmation is rejected before a complete pressure budget and verified fan operating point exist.
- Required pressure comes from the complete engineered Supply + Return system, not HAP.
- Internal equipment pressure is counted once in fan total pressure and excluded from external static pressure.
- Equipment pressure does not contaminate Supply or Return duct subtotals.
- Manufacturer, measured, and calculated terminal pressure sources retain their actual provenance; unknown provenance is never relabelled.
- Fan-curve interpolation works between two valid bracketing points from the same curve.
- Out-of-range requests fail closed; no extrapolation or fallback to max_esp_inwg.
- Curves from different fan speeds, catalog revisions, or model identities cannot be mixed.
- Cooling capacity and airflow are evaluated at a consistent operating point.
- The solved fan/system curve intersection is tested against independent numerical benchmarks.
- Catalog or network changes invalidate the confirmed operating-point result.
