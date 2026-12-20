"""Fail-closed automatic resolution of topology-derived fitting schedules.

Topology identifies the fitting family. A reviewed rule supplies the exact ASHRAE
record and physical construction details that cannot be inferred from a 2-D route.
No database defaults are silently substituted for missing project inputs.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, isclose
from typing import Any, Mapping, Sequence

from duct_design.fitting.ashrae_database.repository import AshraeFittingDatabase
from duct_design.fitting.ashrae_database.models import AshraeDatabaseError
from duct_design.fitting.ashrae_database.bridge import fitting_input_from_evaluation
from duct_design.fitting.engine import calculate_fitting_loss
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
    flow_segment_id: str | None = None
    source_version: str = "4.0.0"
    source_sha256: str | None = None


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
    "outlet_height_in",
}
_SEGMENT_FIELDS = {"airflow_cfm", "width_in", "height_in"}


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise AutomaticFittingResolutionError(f"{label} must be a finite numeric value.")
    return float(value)


def _binding_value(binding: str | float, *, schedule: Any, segment: Any) -> float:
    if isinstance(binding, bool):
        raise AutomaticFittingResolutionError("Boolean values are not valid engineering inputs.")
    if isinstance(binding, (int, float)):
        return _finite(binding, "Explicit rule value")
    if not isinstance(binding, str) or not binding.strip():
        raise AutomaticFittingResolutionError("Input binding must be a field name or finite number.")
    name = binding.strip()
    if name in _SCHEDULE_FIELDS:
        value = getattr(schedule, name, None)
    elif name in _SEGMENT_FIELDS:
        value = getattr(segment, name, None)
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
    air_density_kg_m3: float,
) -> tuple[AutomaticFittingResolution, ...]:
    """Resolve supported schedule entries and calculate their local pressure losses.

    Only entries with a proven segment assignment are calculated automatically.
    Junction fittings without a defensible run/branch flow path fail closed.
    """
    density = _finite(air_density_kg_m3, "Air density")
    if density <= 0:
        raise AutomaticFittingResolutionError("Air density must be positive.")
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
                "The current schedule represents a tee as one junction, not separate main-path and branch loss elements; both paths must be modelled before calculating tee losses.",
            ))
            continue
        rule = rules.get(str(item.fitting_type))
        if rule is None:
            results.append(AutomaticFittingResolution(
                fitting_id, "UNMAPPED",
                "No reviewed ASHRAE mapping exists for this topology fitting family.",
            ))
            continue
        if rule.fitting_type != str(item.fitting_type):
            raise AutomaticFittingResolutionError(f"Rule key/type mismatch for {item.fitting_type!r}.")
        if database.version != rule.source_version:
            results.append(AutomaticFittingResolution(
                fitting_id, "SOURCE_VERSION_MISMATCH",
                f"Rule expects ASHRAE database v{rule.source_version}, but loaded source is v{database.version}.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        if rule.source_sha256 and database.sha256.lower() != rule.source_sha256.lower():
            results.append(AutomaticFittingResolution(
                fitting_id, "SOURCE_CHECKSUM_MISMATCH",
                "Loaded ASHRAE database SHA-256 does not match the resolver rule.",
                ashrae_key=rule.ashrae_key,
            ))
            continue
        segment_id = rule.flow_segment_id or item.segment_id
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
                "Junction reference-flow segment must be one of its connected segments.",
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
                values[spec.variable] = _binding_value(binding, schedule=item, segment=segment)
            geometry_values: dict[str, float] = {}
            for field_name, binding in rule.geometry_bindings.items():
                if field_name not in FittingGeometry.__dataclass_fields__:
                    raise AutomaticFittingResolutionError(f"Unsupported FittingGeometry field {field_name!r}.")
                geometry_values[field_name] = _binding_value(binding, schedule=item, segment=segment)
            evaluation = database.evaluate(rule.ashrae_key, values)
            fitting_input = fitting_input_from_evaluation(
                evaluation,
                fitting_id=fitting_id,
                segment_id=str(segment_id),
                airflow_cfm=_finite(getattr(segment, "airflow_cfm", None), "Segment airflow"),
                air_density_kg_m3=density,
                fitting_type=rule.engine_fitting_type,
                reference_velocity=rule.reference_velocity,
                geometry=FittingGeometry(**geometry_values),
                coefficient_variable=rule.coefficient_variable,
            )
            loss = calculate_fitting_loss(fitting_input)
            if evaluation.pressure_loss_variable == "Po":
                pressure_unit = str(evaluation.units.get("Po") or "").lower().replace(" ", "")
                if "wg" in pressure_unit and evaluation.pressure_loss_value is not None:
                    source_pressure = _finite(evaluation.pressure_loss_value, "ASHRAE pressure-loss output")
                    if not isclose(loss.pressure_loss_inwg, source_pressure, rel_tol=1e-5, abs_tol=1e-6):
                        raise AutomaticFittingResolutionError(
                            "Calculated loss does not reproduce the ASHRAE Po output; reference velocity, geometry, or coefficient mapping is inconsistent."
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
        except (AshraeDatabaseError, AutomaticFittingResolutionError, ValueError, KeyError) as exc:
            results.append(AutomaticFittingResolution(
                fitting_id, "INSUFFICIENT_DATA", str(exc), ashrae_key=rule.ashrae_key,
            ))
    return tuple(results)


__all__ = [
    "AutomaticFittingResolutionError", "FittingResolutionRule",
    "AutomaticFittingResolution", "resolve_fitting_schedule",
]
