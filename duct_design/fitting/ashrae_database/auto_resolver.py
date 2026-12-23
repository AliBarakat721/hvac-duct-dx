"""Fail-closed automatic resolution of topology-derived fitting schedules.

Topology identifies the fitting family. A reviewed rule supplies the exact ASHRAE
record and physical construction details that cannot be inferred from a 2-D route.
No database defaults are silently substituted for missing project inputs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from math import isfinite, isclose
from typing import Any, Mapping, Sequence

from duct_design.fitting.ashrae_database.repository import AshraeFittingDatabase
from duct_design.fitting.ashrae_database.multiaxis_rebuild import MULTI_AXIS_IMPORT_REVISION
from duct_design.fitting.ashrae_database.models import AshraeDatabaseError
from duct_design.fitting.ashrae_database.bridge import fitting_input_from_evaluation
from duct_design.fitting.engine import calculate_fitting_loss
from duct_design.fitting.geometry_consistency import GeometryBinding
from duct_design.fitting.models import FittingGeometry, FittingInput, FittingType, ReferenceVelocity


class AutomaticFittingResolutionError(ValueError):
    """Invalid resolver configuration or inconsistent network evidence."""


@dataclass(frozen=True)
class FittingResolutionRule:
    """Reviewed mapping for one topology fitting family.

    input_bindings maps ASHRAE variables to schedule/segment field names or
    explicit finite numeric values. geometry_bindings uses FittingGeometry
    field names and the same binding syntax. No implicit ASHRAE defaults.
    """
    fitting_type: str
    ashrae_key: str
    coefficient_variable: str
    engine_fitting_type: FittingType
    reference_velocity: ReferenceVelocity
    input_bindings: Mapping[str, str | float]
    geometry_bindings: Mapping[str, str | float]
    geometry_literals: Mapping[str, int | str | float] = field(default_factory=dict)
    flow_segment_id: str | None = None
    source_version: str = "4.0.0"
    source_sha256: str | None = None
    source_import_revision: str | None = None
    construction_type: str | None = None


@dataclass(frozen=True)
class AutomaticFittingResolution:
    fitting_id: str
    status: str
    message: str
    ashrae_key: str | None = None
    input_values: tuple[tuple[str, float], ...] = ()
    input_units: tuple[tuple[str, str | None], ...] = ()
    coefficient_id: str | None = None
    coefficient_k: float | None = None
    pressure_loss_pa: float | None = None
    pressure_loss_inwg: float | None = None
    applicability_status: str | None = None
    fitting_input: FittingInput | None = None


_SCHEDULE_FIELDS = {
    "inlet_width_in", "inlet_height_in", "outlet_width_in",
    "outlet_height_in", "angle_deg",
}
_SEGMENT_FIELDS = {"airflow_cfm", "width_in", "height_in"}
_NUMERIC_GEOMETRY_FIELDS = {
    "inlet_width_in", "inlet_height_in", "outlet_width_in", "outlet_height_in",
    "inlet_diameter_in", "outlet_diameter_in", "branch_width_in",
    "branch_height_in", "branch_diameter_in", "angle_deg", "radius_in",
    "transition_length_in",
}
_GEOMETRY_LITERAL_TYPES = {"turning_vane_count": int, "flow_direction": str, "construction_type": str}
_REQUIRED_GEOMETRY_BY_FAMILY = {
    "ELBOW_90_RECTANGULAR": ("inlet_width_in", "inlet_height_in", "radius_in", "angle_deg"),
}
_REQUIRED_GEOMETRY_BY_CONSTRUCTION = {
    "SMOOTH_RADIUS_NO_VANES": ("inlet_width_in", "inlet_height_in", "radius_in", "angle_deg"),
    "MITERED_NO_VANES": ("inlet_width_in", "inlet_height_in", "angle_deg"),
}

_ALLOWED_FLOW_DIRECTIONS = {"CONVERGING", "DIVERGING", "STRAIGHT", "BRANCH"}

# The ASHRAE IP database's Po output is on its standard-air basis (0.075 lb/ft³).
# Convert that published reference basis to SI once, then scale Po linearly to
# the project's explicitly supplied density before comparing with the engine.
ASHRAE_IP_STANDARD_AIR_DENSITY_KG_M3 = 1.2013


def _validate_construction_compatibility(
    evaluation: Any, geometry: FittingGeometry, fitting_family: str,
    construction_type: str | None = None,
) -> None:
    """Reject construction literals that contradict the selected source record."""
    description = " ".join(
        str(value or "")
        for value in (
            getattr(evaluation.fitting, "label", None),
            getattr(evaluation.fitting, "title", None),
            getattr(evaluation.fitting, "description", None),
        )
    ).casefold()
    vane_count = geometry.turning_vane_count
    without_vanes = bool(re.search(r"\bwithout\s+(?:turning\s+)?vanes\b", description))
    with_vanes_match = re.search(
        r"\bwith\s+(?:(\d+)\s+)?(?:turning\s+)?vanes\b", description,
    )
    if construction_type == "SMOOTH_RADIUS_NO_VANES":
        if "smooth radius" not in description or not without_vanes:
            raise AutomaticFittingResolutionError(
                "CR3-1 requires the source construction 'smooth radius without vanes'."
            )
        if vane_count != 0:
            raise AutomaticFittingResolutionError("CR3-1 requires turning_vane_count=0.")
    elif construction_type == "MITERED_NO_VANES":
        if "mitered" not in description or not without_vanes:
            raise AutomaticFittingResolutionError(
                "CR3-6 requires the source construction 'mitered without vanes'."
            )
        if vane_count != 0:
            raise AutomaticFittingResolutionError("CR3-6 requires turning_vane_count=0.")
    elif construction_type is not None:
        raise AutomaticFittingResolutionError(
            f"Unsupported reviewed rectangular elbow construction {construction_type!r}."
        )
    if fitting_family == "ELBOW_90_RECTANGULAR":
        if vane_count is None:
            raise AutomaticFittingResolutionError(
                "Construction evidence is incomplete: an explicit turning_vane_count "
                "is required for the reviewed rectangular elbow rule."
            )
        if not (without_vanes or with_vanes_match):
            raise AutomaticFittingResolutionError(
                "Construction evidence is incomplete: the selected ASHRAE record does "
                "not explicitly identify its turning-vane construction."
            )
    if without_vanes and vane_count != 0:
        raise AutomaticFittingResolutionError(
            "Construction mismatch: the selected ASHRAE record is 'Without Vanes', "
            "but turning_vane_count is greater than zero."
        )
    if with_vanes_match:
        source_vane_count = with_vanes_match.group(1)
        if source_vane_count is None:
            raise AutomaticFittingResolutionError(
                "Construction evidence is incomplete: the ASHRAE 'With Vanes' record "
                "does not specify an exact vane count."
            )
        if vane_count != int(source_vane_count):
            raise AutomaticFittingResolutionError(
                f"Construction mismatch: ASHRAE specifies {source_vane_count} vanes, "
                f"but turning_vane_count is {vane_count}."
            )

    if geometry.flow_direction is not None:
        direction = geometry.flow_direction.strip().upper()
        if direction not in _ALLOWED_FLOW_DIRECTIONS:
            raise AutomaticFittingResolutionError(
                "flow_direction must be CONVERGING, DIVERGING, STRAIGHT, or BRANCH."
            )
        # The only currently reviewed automatic family is a single-path elbow.
        # Direction labels describe junction flow paths and must not be attached
        # to an elbow merely because the string passes the generic type check.
        if fitting_family == "ELBOW_90_RECTANGULAR":
            raise AutomaticFittingResolutionError(
                "flow_direction is not applicable to ELBOW_90_RECTANGULAR; "
                "directional values are reserved for reviewed junction-path rules."
            )


def _semantic_input_value(variable: str, prompt: str, geometry: FittingGeometry, segment: Any) -> tuple[str, float] | None:
    """Identify common ASHRAE physical inputs and their required project values."""
    variable_token = re.sub(r"[^a-z0-9]+", "", variable.lower())
    prompt_token = re.sub(r"[^a-z0-9]+", "", prompt.lower())
    if variable_token in {"q", "flow", "airflow", "cfm"} or any(x in prompt_token for x in ("flowrate", "airflow")):
        return ("airflow_cfm", _finite(getattr(segment, "airflow_cfm", None), "Segment airflow"))
    if variable_token == "w" or "width" in prompt_token:
        return ("inlet_width_in", _finite(geometry.inlet_width_in, "Inlet width"))
    if variable_token == "h" or "height" in prompt_token:
        return ("inlet_height_in", _finite(geometry.inlet_height_in, "Inlet height"))
    if variable_token in {"rr", "radiusratio"} or "radiusratio" in prompt_token:
        if geometry.radius_in is None or geometry.inlet_width_in is None:
            raise AutomaticFittingResolutionError("Radius-ratio input requires explicit radius_in and inlet_width_in geometry.")
        return ("radius_in / inlet_width_in", float(geometry.radius_in) / float(geometry.inlet_width_in))
    if variable_token in {"theta", "angle"} or "angle" in prompt_token:
        return ("angle_deg", _finite(geometry.angle_deg, "Fitting angle"))
    return None



def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise AutomaticFittingResolutionError(f"{label} must be a finite numeric value.")
    return float(value)


def _binding_value(binding: str | float, *, schedule: Any, segment: Any, geometry_bindings: Mapping[str, str | float] | None = None) -> float:
    if isinstance(binding, bool):
        raise AutomaticFittingResolutionError("Boolean values are not valid engineering inputs.")
    if isinstance(binding, (int, float)):
        return _finite(binding, "Explicit rule value")
    if not isinstance(binding, str) or not binding.strip():
        raise AutomaticFittingResolutionError("An explicit numeric input or supported field binding is required.")
    name = binding.strip()
    if name == "radius_ratio":
        bindings = geometry_bindings or {}
        radius_binding = bindings.get("radius_in")
        width_binding = bindings.get("inlet_width_in")
        if radius_binding is None or width_binding is None:
            raise AutomaticFittingResolutionError("radius_ratio requires explicit radius_in and inlet_width_in geometry bindings.")
        radius = _binding_value(radius_binding, schedule=schedule, segment=segment)
        width = _binding_value(width_binding, schedule=schedule, segment=segment)
        if radius <= 0 or width <= 0:
            raise AutomaticFittingResolutionError("Radius and inlet width must be positive to calculate radius_ratio.")
        return radius / width
    if name in _SCHEDULE_FIELDS:
        value = getattr(schedule, name, None)
    elif name in _SEGMENT_FIELDS:
        value = getattr(segment, name, None)
    elif name in _NUMERIC_GEOMETRY_FIELDS and geometry_bindings is not None and name in geometry_bindings:
        return _binding_value(geometry_bindings[name], schedule=schedule, segment=segment)
    else:
        raise AutomaticFittingResolutionError(f"Unsupported resolver binding {name!r}.")
    if value is None:
        raise AutomaticFittingResolutionError(f"Required geometry/network input {name!r} is missing.")
    return _finite(value, name)


def resolve_fitting_schedule(
    schedule: Sequence[Any],
    networks: Sequence[Any],
    database: AshraeFittingDatabase,
    rules: Mapping[str, FittingResolutionRule],
    *,
    air_density_kg_m3: float | Mapping[str, float],
) -> tuple[AutomaticFittingResolution, ...]:
    """Resolve supported schedule entries and calculate their local pressure losses.

    Only entries with a proven segment assignment are calculated automatically.
    Junction fittings without a defensible run/branch flow path fail closed.
    """
    if isinstance(air_density_kg_m3, Mapping):
        density_by_network: dict[str, float] = {}
        for network_id, raw_density in air_density_kg_m3.items():
            key = str(network_id).strip()
            if not key or key in density_by_network:
                raise AutomaticFittingResolutionError("Air-density network identities must be unique and non-empty.")
            density = _finite(raw_density, f"Air density for network {key}")
            if density <= 0:
                raise AutomaticFittingResolutionError(f"Air density for network {key} must be positive.")
            density_by_network[key] = density
        default_density = None
    else:
        default_density = _finite(air_density_kg_m3, "Air density")
        if default_density <= 0:
            raise AutomaticFittingResolutionError("Air density must be positive.")
        density_by_network = {}
    if not isinstance(database, AshraeFittingDatabase):
        raise TypeError("database must be an AshraeFittingDatabase.")
    if not isinstance(rules, Mapping):
        raise TypeError("rules must be a mapping keyed by topology fitting_type.")

    segment_index: dict[tuple[str, str], Any] = {}
    for network in networks:
        for segment in network.segments:
            key = (str(network.network_id), str(segment.segment_id))
            if key in segment_index:
                raise AutomaticFittingResolutionError(f"Duplicate network segment identity {key!r}.")
            segment_index[key] = segment

    results: list[AutomaticFittingResolution] = []
    seen: set[str] = set()
    for item in schedule:
        fitting_id = str(item.fitting_id)
        if fitting_id in seen:
            raise AutomaticFittingResolutionError(f"Duplicate fitting schedule ID {fitting_id!r}.")
        seen.add(fitting_id)
        if "TEE" in str(item.fitting_type).upper():
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA",
                "The current schedule represents a tee as one junction; separate main-path and branch-path loss elements are required before calculating tee losses.",
            ))
            continue
        rule = rules.get(fitting_id, rules.get(str(item.fitting_type)))
        if rule is None:
            results.append(AutomaticFittingResolution(
                fitting_id, "UNMAPPED",
                "No reviewed ASHRAE mapping exists for this topology fitting family.",
            ))
            continue
        if not isinstance(rule, FittingResolutionRule):
            results.append(AutomaticFittingResolution(
                fitting_id, "RULE_INVALID",
                "Resolver entry must be a validated FittingResolutionRule.",
            ))
            continue
        density = density_by_network.get(str(item.network_id)) if default_density is None else default_density
        if density is None:
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA",
                f"No explicit air density was supplied for P4 network {item.network_id!r}.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if rule.fitting_type != str(item.fitting_type):
            raise AutomaticFittingResolutionError(f"Rule key/type mismatch for {item.fitting_type!r}.")
        # The reviewed rule is itself an explicit construction choice. When the
        # schedule also carries a choice, it must agree; None preserves legacy API callers.
        if (
            rule.construction_type is not None
            and item.construction_type is not None
            and item.construction_type != rule.construction_type
        ):
            results.append(AutomaticFittingResolution(
                fitting_id, "CONSTRUCTION_TYPE_MISMATCH",
                f"Selected construction {item.construction_type!r} does not match reviewed rule {rule.construction_type!r}.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if database.version != rule.source_version:
            results.append(AutomaticFittingResolution(
                fitting_id, "SOURCE_VERSION_MISMATCH",
                f"Rule expects ASHRAE database v{rule.source_version}, but loaded source is v{database.version}.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if not isinstance(rule.source_sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", rule.source_sha256):
            results.append(AutomaticFittingResolution(
                fitting_id, "RULE_SOURCE_CHECKSUM_REQUIRED",
                "Reviewed resolver rules must pin the exact 64-character ASHRAE database SHA-256.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if database.sha256.lower() != rule.source_sha256.lower():
            results.append(AutomaticFittingResolution(
                fitting_id, "SOURCE_CHECKSUM_MISMATCH",
                "Loaded ASHRAE database SHA-256 does not match the resolver rule.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if rule.source_import_revision is not None and database.import_revision != rule.source_import_revision:
            results.append(AutomaticFittingResolution(
                fitting_id, "SOURCE_IMPORT_REVISION_MISMATCH",
                "Loaded ASHRAE source import revision does not match the resolver rule.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        reference_basis = ReferenceVelocity(rule.reference_velocity)
        if item.segment_id:
            expected_reference_segment = item.segment_id
        elif reference_basis in (ReferenceVelocity.INLET, ReferenceVelocity.STRAIGHT_THROUGH):
            expected_reference_segment = getattr(item, "inlet_segment_id", None)
        elif reference_basis is ReferenceVelocity.OUTLET:
            expected_reference_segment = getattr(item, "outlet_segment_id", None)
        elif reference_basis is ReferenceVelocity.BRANCH:
            expected_reference_segment = getattr(item, "branch_segment_id", None)
        else:
            expected_reference_segment = None
        segment_id = rule.flow_segment_id or expected_reference_segment
        if expected_reference_segment and rule.flow_segment_id and (
            rule.flow_segment_id != expected_reference_segment
        ):
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA",
                f"Resolver flow segment {rule.flow_segment_id!r} conflicts with the "
                f"scheduled {reference_basis.value} segment {expected_reference_segment!r}.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if item.segment_id and segment_id != item.segment_id:
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA",
                "Resolver rule cannot redirect a segment fitting to another airflow path.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if not item.segment_id and segment_id not in tuple(item.connected_segment_ids):
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA",
                "Junction reference-flow segment must be explicitly identified by the "
                "scheduled reference-velocity basis or a reviewed resolver rule.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if not segment_id:
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA",
                "Junction fitting has no proven reference-flow segment; run/branch selection is not guessed.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        segment = segment_index.get((str(item.network_id), str(segment_id)))
        if segment is None:
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA",
                f"Reference-flow segment {segment_id!r} is not present in the matching network.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        try:
            legacy_k = _finite(getattr(segment, "fitting_k", 0.0), "Legacy segment fitting_k")
            if legacy_k != 0.0:
                raise AutomaticFittingResolutionError(
                    f"Reference segment {segment_id!r} has legacy aggregate fitting_k={legacy_k:g}; "
                    "clear or reconcile legacy ΣK before applying typed fitting losses to avoid double counting."
                )
            if not isinstance(rule.input_bindings, Mapping):
                raise AutomaticFittingResolutionError("input_bindings must be a mapping.")
            if not isinstance(rule.geometry_bindings, Mapping):
                raise AutomaticFittingResolutionError("geometry_bindings must be a mapping.")
            if not isinstance(rule.geometry_literals, Mapping):
                raise AutomaticFittingResolutionError("geometry_literals must be a mapping.")
            specs = database.fitting_inputs(rule.ashrae_key)
            values: dict[str, float] = {}
            unknown_bindings = set(rule.input_bindings) - {spec.variable for spec in specs}
            if unknown_bindings:
                raise AutomaticFittingResolutionError(
                    "Resolver contains unknown ASHRAE input binding(s): " + ", ".join(sorted(unknown_bindings))
                )
            for spec in specs:
                binding = rule.input_bindings.get(spec.variable)
                if binding is None:
                    raise AutomaticFittingResolutionError(
                        f"ASHRAE input {spec.variable!r} ({spec.prompt}) has no explicit resolver binding."
                    )
                values[spec.variable] = _binding_value(binding, schedule=item, segment=segment, geometry_bindings=rule.geometry_bindings)
            geometry_values: dict[str, Any] = {}
            unsupported_numeric = set(rule.geometry_bindings) - _NUMERIC_GEOMETRY_FIELDS
            if unsupported_numeric:
                raise AutomaticFittingResolutionError(
                    "Numeric geometry bindings are only supported for numeric geometry fields; use geometry_literals for: "
                    + ", ".join(sorted(unsupported_numeric))
                )
            for field_name, binding in rule.geometry_bindings.items():
                geometry_values[field_name] = _binding_value(binding, schedule=item, segment=segment)
            for field_name, literal in rule.geometry_literals.items():
                expected_type = _GEOMETRY_LITERAL_TYPES.get(field_name)
                if expected_type is None:
                    raise AutomaticFittingResolutionError(f"Unsupported typed geometry literal field {field_name!r}.")
                if expected_type is int:
                    if isinstance(literal, bool) or not isinstance(literal, int) or literal < 0:
                        raise AutomaticFittingResolutionError(f"{field_name} must be a non-negative integer literal.")
                elif not isinstance(literal, str) or not literal.strip():
                    raise AutomaticFittingResolutionError(f"{field_name} must be a non-empty string literal.")
                geometry_values[field_name] = literal
            geometry = FittingGeometry(**geometry_values)
            required = _REQUIRED_GEOMETRY_BY_CONSTRUCTION.get(
                rule.construction_type, _REQUIRED_GEOMETRY_BY_FAMILY.get(str(item.fitting_type))
            )
            if str(item.fitting_type) == "ELBOW_90_RECTANGULAR":
                if rule.engine_fitting_type is not FittingType.ELBOW_90_RECTANGULAR:
                    raise AutomaticFittingResolutionError(
                        "ELBOW_90_RECTANGULAR topology must map to the matching engine fitting type."
                    )
                if rule.reference_velocity not in (ReferenceVelocity.INLET, ReferenceVelocity.STRAIGHT_THROUGH):
                    raise AutomaticFittingResolutionError(
                        "Rectangular 90-degree elbow rules must use the reviewed inlet/straight-through reference-velocity basis."
                    )
            if required is None:
                raise AutomaticFittingResolutionError(
                    f"No reviewed minimum-geometry contract exists for {item.fitting_type}; automatic resolution is disabled."
                )
            missing_geometry = [name for name in required if getattr(geometry, name) is None]
            if missing_geometry:
                raise AutomaticFittingResolutionError(
                    f"{item.fitting_type} requires explicit geometry: " + ", ".join(missing_geometry) + "."
                )
            if str(item.fitting_type) == "ELBOW_90_RECTANGULAR":
                if not isclose(_finite(geometry.angle_deg, "Elbow angle"), 90.0, rel_tol=0.0, abs_tol=1e-6):
                    raise AutomaticFittingResolutionError(
                        "ELBOW_90_RECTANGULAR requires an actual 90-degree fitting angle."
                    )
                # Geometry used by the loss engine must describe the same
                # inlet that supplies the reference airflow, not a rule-only
                # dimension that silently overrides the routed network.
                for geometry_field, segment_field in (
                    ("inlet_width_in", "width_in"),
                    ("inlet_height_in", "height_in"),
                ):
                    physical_value = _finite(
                        getattr(segment, segment_field, None),
                        f"Reference segment {segment_field}",
                    )
                    geometry_value = _finite(
                        getattr(geometry, geometry_field, None),
                        f"Fitting {geometry_field}",
                    )
                    if not isclose(geometry_value, physical_value, rel_tol=1e-6, abs_tol=1e-6):
                        raise AutomaticFittingResolutionError(
                            f"Fitting {geometry_field}={geometry_value:g} does not match "
                            f"reference segment {segment_field}={physical_value:g}."
                        )
                for dimension_field in (
                    "inlet_width_in", "inlet_height_in",
                    "outlet_width_in", "outlet_height_in",
                ):
                    scheduled_value = getattr(item, dimension_field, None)
                    geometry_value = getattr(geometry, dimension_field, None)
                    if scheduled_value is not None and geometry_value is not None and not isclose(
                        _finite(geometry_value, f"Fitting {dimension_field}"),
                        _finite(scheduled_value, f"Schedule {dimension_field}"),
                        rel_tol=1e-6, abs_tol=1e-6,
                    ):
                        raise AutomaticFittingResolutionError(
                            f"Fitting {dimension_field} does not match the routed fitting schedule."
                        )
            for spec in specs:
                semantic = _semantic_input_value(spec.variable, spec.prompt, geometry, segment)
                if semantic is not None:
                    semantic_name, expected_value = semantic
                    actual_value = values[spec.variable]
                    if not isclose(actual_value, expected_value, rel_tol=1e-6, abs_tol=1e-6):
                        raise AutomaticFittingResolutionError(
                            f"ASHRAE input {spec.variable} ({semantic_name})={actual_value:g} does not match physical value {expected_value:g}."
                        )
            evaluation = database.evaluate(rule.ashrae_key, values)
            _validate_construction_compatibility(
                evaluation, geometry, str(item.fitting_type), rule.construction_type,
            )
            fitting_input = fitting_input_from_evaluation(
                evaluation,
                fitting_id=fitting_id,
                segment_id=str(segment_id),
                airflow_cfm=_finite(getattr(segment, "airflow_cfm", None), "Segment airflow"),
                air_density_kg_m3=density,
                fitting_type=rule.engine_fitting_type,
                reference_velocity=rule.reference_velocity,
                geometry=geometry,
                coefficient_variable=rule.coefficient_variable,
                geometry_bindings=tuple(
                    GeometryBinding(
                        spec.variable,
                        (
                            str(rule.input_bindings[spec.variable])
                            if isinstance(rule.input_bindings.get(spec.variable), str)
                            and rule.input_bindings[spec.variable] in _NUMERIC_GEOMETRY_FIELDS
                            else "__non_geometry__"
                        ),
                        str((evaluation.input_units or {}).get(spec.variable) or ""),
                    )
                    for spec in specs
                ),
            )
            loss = calculate_fitting_loss(fitting_input)
            if evaluation.pressure_loss_variable == "Po":
                pressure_unit = str(evaluation.units.get("Po") or "").lower().replace(" ", "")
                if "wg" in pressure_unit and evaluation.pressure_loss_value is not None:
                    source_pressure = _finite(evaluation.pressure_loss_value, "ASHRAE pressure-loss output")
                    # ASHRAE's IP Po is tabulated on its standard-air density
                    # basis, whereas the engine uses the project's actual density.
                    # Pressure loss scales linearly with density at fixed K and Vref.
                    project_basis_po = source_pressure * (
                        density / ASHRAE_IP_STANDARD_AIR_DENSITY_KG_M3
                    )
                    if not isclose(
                        loss.pressure_loss_inwg, project_basis_po,
                        rel_tol=1e-5, abs_tol=1e-6,
                    ):
                        raise AutomaticFittingResolutionError(
                            "Calculated loss does not reproduce the density-normalized ASHRAE Po output: "
                            f"source Po={source_pressure:g} {evaluation.units.get('Po') or 'unknown unit'} "
                            f"at rho={ASHRAE_IP_STANDARD_AIR_DENSITY_KG_M3:g} kg/m3, "
                            f"project-basis Po={project_basis_po:g} in.w.g., "
                            f"engine ΔP={loss.pressure_loss_inwg:g} in.w.g., K={loss.k:g}, "
                            f"reference velocity={loss.reference_velocity_fpm:g} fpm. "
                            "Reference velocity, geometry, or coefficient mapping is inconsistent."
                        )
            results.append(AutomaticFittingResolution(
                fitting_id=fitting_id,
                status=(
                    "RESOLVED_PROVISIONAL"
                    if loss.applicability_status.value == "PROVISIONAL"
                    else "RESOLVED_REVIEW_REQUIRED"
                ),
                message=(
                    "ASHRAE coefficient evaluated and local loss calculated; coefficient remains provisional."
                    if loss.applicability_status.value == "PROVISIONAL"
                    else "ASHRAE coefficient evaluated; engineering review is required before design approval."
                ),
                ashrae_key=rule.ashrae_key,
                input_values=tuple(sorted(values.items())),
                input_units=tuple(sorted((spec.variable, spec.ip_unit) for spec in specs)),
                coefficient_id=loss.coefficient_id,
                coefficient_k=loss.k,
                pressure_loss_pa=loss.pressure_loss_pa,
                pressure_loss_inwg=loss.pressure_loss_inwg,
                applicability_status=loss.applicability_status.value,
                fitting_input=fitting_input,
            ))
        except (AshraeDatabaseError, AutomaticFittingResolutionError, ValueError, TypeError, KeyError) as exc:
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA", str(exc), ashrae_key=rule.ashrae_key,
            ))
    return tuple(results)



_REVIEWED_ASHRAE_V4_SHA256 = "b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d"


def reviewed_rectangular_90_elbow_rule(*, radius_in: float | None) -> FittingResolutionRule:
    """Build the source-pinned CR3-1 mapping for a measured no-vane 90° elbow.

    Radius is supplied per fitting; RR is calculated from measured radius and
    routed inlet width. The resolver rechecks source construction and geometry.
    """
    if radius_in is None:
        radius_binding: str | float = ""
    else:
        radius_binding = _finite(radius_in, "Measured elbow centerline radius")
        if radius_binding <= 0:
            raise AutomaticFittingResolutionError("Measured elbow centerline radius must be greater than zero.")
    return FittingResolutionRule(
        fitting_type="ELBOW_90_RECTANGULAR",
        ashrae_key="CR3-1",
        coefficient_variable="Co",
        engine_fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        reference_velocity=ReferenceVelocity.INLET,
        input_bindings={
            "W": "inlet_width_in", "H": "inlet_height_in",
            "RR": "radius_ratio", "Theta": "angle_deg", "Q": "airflow_cfm",
        },
        geometry_bindings={
            "inlet_width_in": "inlet_width_in",
            "inlet_height_in": "inlet_height_in",
            "angle_deg": 90.0,
            "radius_in": radius_binding,
        },
        geometry_literals={
            "turning_vane_count": 0,
            "construction_type": "SMOOTH_RADIUS_NO_VANES",
        },
        source_version="4.0.0",
        source_sha256=_REVIEWED_ASHRAE_V4_SHA256,
        source_import_revision=MULTI_AXIS_IMPORT_REVISION,
        construction_type="SMOOTH_RADIUS_NO_VANES",
    )


def reviewed_rectangular_90_mitered_elbow_rule() -> FittingResolutionRule:
    """Build the source-pinned CR3-6 mapping for a 90° mitered elbow without vanes."""
    return FittingResolutionRule(
        fitting_type="ELBOW_90_RECTANGULAR",
        ashrae_key="CR3-6",
        coefficient_variable="Co",
        engine_fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        reference_velocity=ReferenceVelocity.INLET,
        input_bindings={
            "W": "inlet_width_in", "H": "inlet_height_in",
            "Theta": "angle_deg", "Q": "airflow_cfm",
        },
        geometry_bindings={
            "inlet_width_in": "inlet_width_in",
            "inlet_height_in": "inlet_height_in",
            "angle_deg": "angle_deg",
        },
        geometry_literals={
            "turning_vane_count": 0,
            "construction_type": "MITERED_NO_VANES",
        },
        source_version="4.0.0",
        source_sha256=_REVIEWED_ASHRAE_V4_SHA256,
        source_import_revision=MULTI_AXIS_IMPORT_REVISION,
        construction_type="MITERED_NO_VANES",
    )


__all__ = [
    "AutomaticFittingResolutionError", "FittingResolutionRule",
    "AutomaticFittingResolution", "resolve_fitting_schedule", "reviewed_rectangular_90_elbow_rule",
    "reviewed_rectangular_90_mitered_elbow_rule",
]
