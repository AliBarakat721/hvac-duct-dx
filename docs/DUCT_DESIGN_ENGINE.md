# Preliminary Duct Design Engine

## Implemented calculation scope

The engine sizes each entered rectangular duct section independently for one constant airflow. The user provides the flow, straight length, an aggregate fitting-loss coefficient ΣK, a maximum velocity, a maximum straight-duct friction rate, allowable width and height ranges, and a discrete size step. The engine searches the permitted grid and returns the feasible section with the smallest cross-sectional area. Ties prefer a more nearly square aspect ratio, then the lower modeled section loss.

The engine does not infer a topology from the list. Results for two rows are not added together and are not a system or fan pressure requirement. Users must not interpret the output as a balanced network design.

## Equations and units

The UI accepts CFM, feet, inches, inches water gauge, °C, kPa absolute, and millimetres of absolute roughness. The calculation converts these inputs to SI internally.

For a rectangular section of width `W` and height `H`, the engine calculates the Huebscher circular-equivalent diameter:

```text
De = 1.30 (W H)^0.625 / (W + H)^0.25
```

The same length unit must be used for both dimensions. This correlation represents the round duct diameter associated with equal airflow and approximate equal friction for a rectangular section; it is not the hydraulic diameter. The hydraulic diameter `Dh = 2 W H / (W + H)` is also returned as a geometry diagnostic but is not substituted for `De` in the equal-friction sizing calculation. The local SMACNA extract says to select rectangular sizes through circular-equivalent tables rather than by matching cross-sectional area alone.

Air density uses the ideal-gas equation `ρ = p/(R T)` for dry air. Dynamic viscosity uses Sutherland's relation. Reynolds number and the Darcy friction factor are calculated for the equivalent round section. Laminar flow uses `fD = 64/Re`; turbulent flow solves Colebrook–White by bracketed bisection:

```text
1 / √fD = −2 log10( ε/(3.7 De) + 2.51/(Re √fD) )
Δpstraight = fD (L/De) (ρ Veq²/2)
```

The 2300–4000 Reynolds transition is bridged linearly between the laminar value at 2300 and the Colebrook value at 4000. This is an explicit numerical engineering decision, not a SMACNA acceptance rule; it is flagged as `REVIEW` in the UI. Typical HVAC duct flows are expected to be turbulent.

The actual rectangular-section mean velocity is `Vrect = Q/(W H)`. Fitting loss is calculated separately as `Δpfittings = ΣK (ρ Vrect²/2)`, with ΣK supplied by the user and referenced to that segment's actual rectangular velocity. Total modeled section loss is the sum of straight friction and these entered K losses. The UI does not select fitting K values or convert equivalent lengths.

The default galvanized-steel roughness is 0.09 mm, matching the standard clean galvanized duct basis described in the SMACNA text excerpt already stored in `extracted/smacna_duct_design.txt` (Chapter 5, printed pp. 5.9–5.12). The same excerpt gives standard-air density as about 1.204 kg/m³ and expresses dynamic fitting loss as a coefficient multiplied by velocity pressure. Roughness, temperature, and absolute pressure remain editable; changes require an engineering basis.

## Selection and validation

A size is feasible only if both of these user-selected screening constraints are met:

- actual rectangular-section velocity does not exceed the configured maximum;
- equivalent-round straight-duct friction does not exceed the configured maximum friction rate.

All flows, lengths and size criteria must be finite and positive; ΣK and roughness may be zero but not negative. Width and height ranges must be ordered. Tags must be unique. If no grid size meets both criteria, the engine returns a clear input/sizing error instead of silently using an invalid size.

## Target straight-friction search

`duct_design.target_friction.search_target_friction()` provides a separate
sizing strategy for a user-specified straight-duct target friction rate. It is
not a variant of `size_rect()`'s maximum-friction filter. The target is an
optimization objective, while `DuctDesignOptions.max_friction_inwg_100ft` is
not applied by this service. If a project needs both a target and a safety
ceiling, that ceiling must be represented as an explicit, separately documented
constraint.

The service generates the configured rectangular width/height grid, rejects
values outside the configured ranges or maximum aspect ratio, and evaluates
every remaining candidate through `evaluate_rectangular_duct()`. Candidates
whose actual rectangular velocity exceeds `max_velocity_fpm` are rejected.
Fitting losses remain separate from the target: ranking uses only
`friction_rate_inwg_100ft`, which is the calculated straight-duct rate.

Candidates are ranked deterministically by:

1. absolute friction deviation, `abs(actual - target)`;
2. cross-sectional area;
3. distance from a square aspect ratio;
4. width, then height.

The result exposes the selected `DuctSizingResult`, target friction, actual
friction, and absolute deviation, so the target is never reported as though it
were the calculated result. It also retains velocity, equivalent diameter,
Reynolds number, Darcy factor, straight loss, fitting loss, total modeled loss,
and warnings from the shared evaluator.

Example:

```python
from duct_design import (
    DuctDesignOptions,
    DuctSegmentInput,
    TargetFrictionSearchRequest,
    search_target_friction,
)

request = TargetFrictionSearchRequest(
    segment=DuctSegmentInput("MAIN", airflow_cfm=1000, length_ft=50, fitting_k=0.5),
    options=DuctDesignOptions(
        max_velocity_fpm=1500,
        min_width_in=8,
        max_width_in=48,
        min_height_in=8,
        max_height_in=24,
        size_step_in=1,
        max_aspect_ratio=4,
    ),
    target_friction_inwg_100ft=0.08,
)
selected = search_target_friction(request)
print(selected.width_in, selected.height_in, selected.actual_friction_inwg_100ft)
```

This is still a preliminary rectangular segment-sizing service. It does not
provide round-duct sizing, target-velocity sizing, network balancing, fitting
coefficient selection, construction approval, or SMACNA compliance.

## Phase 3 engineering audit and transparency

The Phase 3 audit checked the implementation against the ASHRAE duct-design
methodology and the published gas-property relations cited below. No equation
replacement was justified: the current model uses the same engineering chain
through both sizing modes—rectangular area and velocity, circular-equivalent
diameter, air properties, Reynolds number, Darcy friction factor, straight
loss, and separately modeled fitting loss. The target-friction service calls
the shared evaluator rather than maintaining a second set of equations.

ASHRAE describes rectangular equivalent sizes as round equivalents selected for
equal airflow, length, and resistance, and its duct-design material presents
friction charts based on Darcy and Colebrook relations. Its Duct Fitting
Database separately reports fitting loss coefficients and pressure loss. This
supports the engine's distinction between straight-duct friction and aggregate
`ΣK` fitting loss. The repository's Huebscher correlation and Darcy/Colebrook
implementation therefore remain intentionally unchanged in this phase.

The dry-air density implementation is the ideal-gas relation `ρ = p/(R T)`
with absolute temperature in kelvin. NASA documents this form and the use of
absolute temperature. Dynamic viscosity uses Sutherland's temperature
relation, which NASA documents as a practical air-viscosity model. NIST's more
accurate transport-property reference uses temperature and density and is
therefore recorded as a limitation: the current Sutherland model is suitable
for preliminary HVAC screening, not high-accuracy property certification at
unusual states.

The result models already expose selected dimensions, actual velocity, actual
friction, target and deviation when target mode is used, straight loss, fitting
loss, total modeled loss, and transitional-flow warnings. Phase 3 tests add
regression coverage for both sizing paths, maximum-friction independence of
target selection, pressure/temperature sensitivity, invalid limits, and grid
boundary behavior. The supported verification command is:

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q
ruff check .
python -m compileall -q .
python -m build
```

## Engineering limitations

This is a preliminary segment-sizing tool, not a complete HVAC system designer and not a statement of SMACNA compliance. It does not model connected paths, branching flow conservation, critical-path pressure, fan/system effects, pressure regain, damper sizing or settings, changed-flow balancing, field balancing, fitting geometry or fitting-specific K selection, leakage, duct gauge, reinforcement, transverse joints, sealing class, hangers, insulation, service clearances, round/oval/flexible ducts, acoustic performance, or terminal pressure spread. It also does not round to a project-approved commercial schedule beyond the user-selected grid. The reported `PASS — screening only` means only that the entered segment met the two selected numerical constraints.

Before using results for construction or equipment selection, an HVAC engineer must verify the project criteria, segment network, duct construction class, fitting coefficients, pressure reference and locally adopted standards. Compare sizing against the project's licensed SMACNA/ASHRAE tables and design procedures.

## Connected duct-network foundation

The pure-Python `duct_design.network` package adds a directed network model while
keeping the independent-section engine above unchanged. Supply and return are
separate `DuctNetwork` instances. A network contains uniquely identified
`DuctNode` objects, directed `DuctNetworkSegment` edges, `DuctTerminal` demands,
and one configured source node. Node types are `SOURCE`, `JUNCTION`, `TERMINAL`,
and `END`; terminal demands are attached to a `TERMINAL` node. A network-level
`source_airflow_cfm` is optional and, when provided, is checked against the
calculated demand.

Segment airflow and lengths use CFM and feet. Optional rectangular dimensions
use inches, `fitting_k` is unitless, and pressure-loss outputs from the existing
sizer remain inches water gauge. The network layer does not alter or duplicate
the existing sizing equations.

### Supported topology and validation

The initial supported structure is one directed, rooted tree: flow travels from
the source through each segment to terminal or end nodes. Multiple levels of
branching are supported; nodes cannot have multiple upstream segments, loops
are rejected, and every node, segment, and terminal must be connected to the
configured source. Duplicate IDs, unknown references, invalid node roles,
isolated or unreachable elements, invalid dimensions, and non-finite or
negative flow/K values are reported with element IDs. Zero terminal demand is
valid. A segment with zero calculated demand is not sized, so invalid zero-flow
velocity or pressure results are never produced.

The supply solver propagates flow from the source, so junctions split flow; it
does not model general multi-inlet merging. An explicit `NetworkType.RETURN`
graph is physically directed from grilles to the equipment sink. For
calculation, the return-flow adapter reverses that graph for the existing
rooted-tree solver and maps the results back to physical grille-to-fan order.
Return analysis is unsupported unless the sink is explicit. This remains a
tree model, not a general loop-flow or nonlinear flow-distribution solver.

`validate_network()` returns structured diagnostics. Calculation entry points
raise `DuctNetworkValidationError` for invalid topology rather than silently
ignoring disconnected portions. Airflow mismatch severity is configurable
through `NetworkValidationPolicy` (absolute tolerance in CFM, relative
tolerance, and WARNING or ERROR severity). A mismatch is never labeled PASS.
An explicitly entered segment flow is retained and validated; downstream
terminal demand remains the airflow used for segment sizing.

### Airflow algorithm and sizing integration

`solve_network_airflow()` constructs a deterministic topological ordering and
processes it in reverse. For each node it sums its local terminal demand and
all downstream demands; each incoming segment therefore carries the total
demand below it:

```text
Q(segment to node) = terminal demand at node + sum(Q of downstream segments)
Q(source) = sum(Q of source's downstream segments)
```

The solver verifies conservation at every node. Its results do not depend on
the order in which input nodes, segments, or terminals were supplied.

`calculate_duct_network(network, options, validation_policy=...)` connects
these airflow results to the existing `DuctSegmentInput` and sizing functions.
Unspecified dimensions use `run_design()`; explicitly supplied width and height
use the existing `evaluate_rectangular_duct()` evaluation and are checked
against the configured size range, aspect ratio, velocity, and friction
criteria, including alignment with the configured size increment. Dimensions
outside the configured range/aspect criteria are rejected before sizing. Each
section keeps its original segment ID, calculated and specified airflow,
sizing output, validation state, and terminal path association. A section-level
sizing error or non-finite result is included as an actionable diagnostic; it
does not erase the other segment results.

The result reports the existing sizer's per-segment straight friction, entered
aggregate-K loss, and total modeled section loss. It explicitly marks network
pressure as `NOT_CALCULATED`; it does not sum parallel section losses or label
any single-segment loss as network critical-path pressure.

### Example

```python
from duct_design import (
    DuctDesignOptions, DuctNetwork, DuctNetworkSegment, DuctNode,
    DuctTerminal, NetworkType, NodeType, calculate_duct_network,
)

network = DuctNetwork(
    network_id="SUPPLY-1",
    network_type=NetworkType.SUPPLY,
    nodes=(
        DuctNode("SRC", NodeType.SOURCE),
        DuctNode("T1", NodeType.TERMINAL),
    ),
    segments=(DuctNetworkSegment("S1", "SRC", "T1", length_ft=30),),
    terminals=(DuctTerminal("DIFFUSER-1", "T1", required_airflow_cfm=1000),),
    source_node_id="SRC",
)
result = calculate_duct_network(network, DuctDesignOptions())
assert result.calculated_airflow_cfm == 1000
assert result.segments[0].calculated_airflow_cfm == 1000
```

For example, the same source with an added segment ending at an unreferenced
node is invalid: the segment's endpoint must be declared, and the node/segment
must be reachable from the source. A directed loop likewise fails validation;
the implementation does not attempt loop-flow balancing.

### Implemented scope and remaining engineering work

Implemented: network data models, deterministic rooted-tree validation, terminal
demand aggregation, source and explicit-segment airflow checks, segment sizing
integration, segment loss preservation, diagnostics, and terminal upstream
paths. The Qt page remains the existing preliminary independent-segment
workflow; no network editor has been added.

Not implemented in this connected-network foundation: branch balancing,
automatic fitting geometry selection, fitting-specific K calculation (unless
validated K data is actually supplied), Static Regain sizing, or complete
SMACNA construction compliance. Critical-path analysis is documented above.
The separate `duct_design.fan` package provides a traceable preliminary fan
pressure budget when explicit system paths and component losses are supplied;
it does not claim complete Fan External Static Pressure selection or complete
HVAC system design.

Automated coverage for simple paths, two- and multi-level branching, flow
conservation, input ordering, source and segment airflow mismatches, invalid
references, duplicates, disconnections, cycles, zero flow, section sizing
integration, and independent supply/return networks is in
`tests/test_duct_network.py`.

## References

- Rectangular equivalent diameter, Darcy/Colebrook friction, and equal-friction duct design: [1] [2].
- Ideal-gas air density and absolute-temperature requirement: [3].
- Sutherland dynamic-viscosity relation for air: [4].
- Higher-accuracy temperature/density transport-property correlations and their scope: [5].
- Separate fitting loss-coefficient and pressure-loss data: [6].
- SMACNA Duct Design, Chapters 5 and 14, source excerpt in this repository at `extracted/smacna_duct_design.txt`; printed pages 5.9–5.12 discuss straight friction, standard-air basis, galvanized-steel roughness, fitting loss coefficients, and circular equivalents.

[1]: https://hvacsimplified.in/wp-content/uploads/2021/09/ASHRAEs-Duct-System-Design-Guide.pdf "ASHRAE Duct System Design Guide"
[2]: https://www.ashrae.org/file%20library/technical%20resources/publication%20errata%20and%20updates/errata_airsystdessdl2008.pdf "ASHRAE Air System Design Errata"
[3]: https://www1.grc.nasa.gov/beginners-guide-to-aeronautics/equation-of-state-ideal-gas-2/ "NASA Glenn Ideal Gas Equation of State"
[4]: https://www.grc.nasa.gov/www/k-12/airplane/viscosity.html "NASA Glenn Air Viscosity and Sutherland Relation"
[5]: https://trc.nist.gov/refprop/FAQ/NAO.PDF "NIST Viscosity and Thermal Conductivity Equations for Air"
[6]: https://www.ashrae.org/technical-resources/bookstore/duct-fitting-database "ASHRAE Duct Fitting Database"

## Critical Path Pressure Analysis

`analyze_critical_path(network, network_result)` consumes an existing sizing
result for a validated directed **SUPPLY** network or an explicit **RETURN**
network. It does not recalculate friction, fitting K, airflow, or duct
dimensions. Supply paths are reported source-to-terminal; return paths are
reported grille-to-fan.

For terminal `i`, the engine traces the ordered source-to-terminal segment IDs
from the validated topology and calculates:

```text
ΔP_path,i = Σ ΔP_segment,j
ΔP_critical = max(ΔP_path,i)
```

Each segment contributes its existing `total_modeled_loss_inwg` exactly once.
The result also reports the component sums from
`straight_friction_loss_inwg` and `fitting_loss_inwg`. The engine validates
`total ≈ straight + fittings` with a relative and absolute tolerance of `1e-9`;
it never adds the component fields to the total a second time. Pressure units
are explicitly `in.w.g.` and other unit labels are rejected.

Shared upstream segments appear once in every downstream terminal path, but are
never duplicated within one path. Parallel branches are analyzed as separate
paths and are never summed together. Results are deterministic for any input
ordering. If terminal paths tie, the lexicographically smallest terminal ID is
selected as the critical terminal. For every terminal,
`difference_from_critical_inwg` is the critical path loss minus that terminal's
path loss.

A missing sizing result, missing/non-finite/negative pressure value, inconsistent
component total, or path accumulation overflow produces an invalid analysis
diagnostic; no missing value is silently treated as zero. Return paths are unsupported when physical terminal-to-fan direction or the
equipment sink is not explicit. A recognized return graph is normalized for
sizing and its path segment order is restored before reporting.

### Worked example

If a shared main has `0.04 in.w.g.`, terminal A's branch has `0.03`, and
terminal B's branch has `0.08`, then:

- A path = `0.04 + 0.03 = 0.07 in.w.g.`
- B path = `0.04 + 0.08 = 0.12 in.w.g.`
- B is critical and the difference for A is `0.05 in.w.g.`

This is modeled duct-segment path loss, not fan external static pressure (FESP).
FESP may additionally require filters, coils, equipment internals, dampers,
louvers, attenuators, terminal losses, and defined fan/system boundaries. Those
components are outside this phase.

## Phase 4 — Fixed-design-flow pressure-balancing requirements

`duct_design.network.analyze_pressure_balancing()` consumes the existing
critical-path analysis for a SUPPLY network or an explicit RETURN network and
reports an additional path-loss requirement for each terminal. The reference
is the highest modeled path loss at the already-calculated design flows:

```text
ΔPadditional,i = ΔPcritical − ΔPpath,i
ΔPequalized,i = ΔPpath,i + ΔPadditional,i
```

The critical path therefore requires zero additional loss; each lower-loss path
receives the non-negative difference needed to equalize the modeled path-loss
budget. **Status:** preliminary engineering decision for a fixed-design-flow
pressure budget, with regression coverage in `tests/test_pressure_balancing.py`.
It is not an authoritative damper sizing or setting rule. Installing a damper
changes resistance and can change airflow; this service does not solve that
coupled response, redistribute flow, size/select dampers, or replace iterative
field measurement and balancing. Unsupported or incomplete return networks
remain explicitly unavailable.

## Fitting & Dynamic Pressure Loss Engine

`duct_design.fitting` provides an opt-in, coefficient-driven fitting API. It
is intentionally separate from the legacy aggregate `DuctSegmentInput.fitting_k`
path so existing sizing and critical-path results remain backward compatible.
The audit and data-source policy are documented in
[`FITTING_DYNAMIC_LOSS_AUDIT.md`](FITTING_DYNAMIC_LOSS_AUDIT.md).

The API supports typed metadata for elbows, tees, wyes, laterals, takeoffs,
transitions, expansions, contractions, entrances, exits, dampers, louvers,
screens, flexible connections, and other fittings. These categories do not
provide built-in coefficients. Callers must provide a matching `FittingCoefficient` with a source reference,
source classification, validity state, and an explicit reference-velocity
convention. Traceable document/page, coefficient definition, test standard,
airflow/velocity/Reynolds/aspect-ratio and geometry bounds are retained where
provided. Explicit limits are checked; missing required inputs are reported as
`INSUFFICIENT_DATA`, and missing provenance is `UNVERIFIED` or `PROVISIONAL`.
Out-of-range coefficients are rejected. No zero or arbitrary K fallback is
used.

The calculation is `ΔP = K × ρ × Vref² / 2`. Airflow is CFM, geometry is in
inches, air density is kg/m³, and results include Pa and in.w.g. A reference
velocity is either derived from inlet, outlet, branch, or straight-through
area, or supplied explicitly with `ReferenceVelocity.USER_DEFINED`. Every
result records the convention and actual FPM value.

`calculate_fitting_losses()` handles multiple fittings, rejects duplicate IDs,
and flags same-segment fitting pairs closer than six hydraulic diameters. It
does not apply an interaction correction, and cross-segment adjacency remains
unassessed without route-level geometry. Explicit independent uncertainties in
K, density, and reference velocity can be propagated by first-order RSS; no
uncertainty is reported when inputs or the independence declaration are
missing. The orchestrator includes typed fitting loss once in network paths
and fan budgets, but downgrades the fan result to `PRELIMINARY` when coefficient
or interaction evidence is incomplete. Fixed-flow balancing remains a
requirement estimate, not a damper setting or airflow redistribution solver.
