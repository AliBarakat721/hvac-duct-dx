"""Authoritative connected-network engineering workflow and result model.

The orchestrator coordinates existing domain engines only; it does not duplicate
engineering formulas. User-provided network inputs are treated as immutable
calculation inputs and the returned result is the single source for UI/export.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, is_dataclass, replace
from enum import Enum
from typing import Any, Mapping

from .engine import DuctDesignOptions
from .air_density import validate_air_density
from .fan.engine import (
    calculate_fan_pressure, pressure_path_from_critical_path,
    pressure_paths_from_terminal_analysis,
)
from .fan.models import (
    BoundaryClassification, FanPressureDiagnostic, FanPressureInput,
    FanPressureResult, FanSystemType, FanCalculationStatus,
)
from .fitting.engine import calculate_fitting_losses
from .fitting.models import (
    FittingApplicabilityStatus, FittingInput, FittingInteractionStatus,
    FittingLossResult,
)
from .network.models import DuctNetwork, DuctNetworkResult, NetworkType
from .network.balancing import PressureBalancingResult, analyze_pressure_balancing
from .network.network_engine import calculate_duct_network
from .network.pressure_analysis import (
    CriticalPathAnalysisResult, PressureAnalysisStatus, analyze_critical_path,
)


class EngineeringWorkflowError(ValueError):
    """Invalid user-authored engineering workflow input."""


INPUT_FINGERPRINT_SCHEMA = "hvac-duct-dx:engineering-input:v1"
RESULT_FINGERPRINT_SCHEMA = "hvac-duct-dx:engineering-result:v2"
_ORDER_INSENSITIVE_COLLECTIONS = {
    "nodes", "segments", "terminals", "fittings", "assignments", "rooms",
    "diffusers", "equipment_allocations", "networks", "related_networks", "entities", "lines",
}
_CONTEXT_KEYS = {
    "cad_assignments", "equipment_diffuser", "related_networks", "units",
    "calculation_assumptions",
}
_EXCLUDED_CONTEXT_KEYS = {
    "timestamp", "timestamps", "created_at", "updated_at", "source_path",
    "file_path", "ui_state", "widget_state", "selection_state", "random_id",
}


@dataclass(frozen=True)
class EngineeringCalculationResult:
    """One immutable snapshot of all results produced from one network input."""

    network: DuctNetwork
    network_result: DuctNetworkResult
    fitting_results: tuple[FittingLossResult, ...]
    critical_path: CriticalPathAnalysisResult | None
    fan_result: FanPressureResult | None
    input_fingerprint: str
    pressure_balancing: PressureBalancingResult | None = None
    input_fingerprint_schema: str = INPUT_FINGERPRINT_SCHEMA
    result_fingerprint: str = ""
    result_fingerprint_schema: str = RESULT_FINGERPRINT_SCHEMA
    dependency_status: str = "CURRENT"
    dependency_reason: str | None = None
    dependency_revisions: Mapping[str, int] | None = None


@dataclass(frozen=True)
class FanBoundaryInput:
    """Explicit fan-plane information; absent velocities remain unknown."""

    fan_id: str = "FAN-1"
    inlet_reference: str | None = None
    outlet_reference: str | None = None
    inlet_velocity_fpm: float | None = None
    outlet_velocity_fpm: float | None = None
    boundaries_defined: bool = False
    known_components_complete: bool = False
    air_density_kg_m3: float = 1.204
    air_density_unit: str = "kg/m3"


def to_primitive(value: Any) -> Any:
    """Convert result/input dataclasses into strict JSON-compatible values."""
    if is_dataclass(value):
        return {key: to_primitive(item) for key, item in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): to_primitive(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_primitive(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        if isinstance(value, float) and not math.isfinite(value):
            raise EngineeringWorkflowError("Engineering snapshots cannot contain non-finite values.")
        return value
    raise EngineeringWorkflowError(f"Unsupported snapshot value: {type(value).__name__}.")


def _stable_fingerprint(value: Mapping[str, Any]) -> str:
    import hashlib

    encoded = json.dumps(to_primitive(value), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _canonical_context_value(value: Any, collection_name: str | None = None) -> Any:
    """Canonicalize only domain context; omit transient/presentation properties."""
    if is_dataclass(value) or isinstance(value, Enum):
        value = to_primitive(value)
    if isinstance(value, Mapping):
        return {
            str(key): _canonical_context_value(item, str(key))
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key).lower() not in _EXCLUDED_CONTEXT_KEYS
        }
    if isinstance(value, (tuple, list)):
        items = [_canonical_context_value(item) for item in value]
        if collection_name in _ORDER_INSENSITIVE_COLLECTIONS:
            items.sort(key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":")))
        return items
    if value is None or isinstance(value, (str, int, float, bool)):
        return to_primitive(value)
    raise EngineeringWorkflowError(f"Unsupported fingerprint context value: {type(value).__name__}.")


def _canonical_context(context: Mapping[str, Any] | None) -> dict[str, Any]:
    if context is None:
        return {}
    if not isinstance(context, Mapping):
        raise EngineeringWorkflowError("Fingerprint context must be an object.")
    unknown = set(context) - _CONTEXT_KEYS
    if unknown:
        raise EngineeringWorkflowError(
            "Fingerprint context has unsupported sections: " + ", ".join(sorted(unknown))
        )
    return {
        str(key): _canonical_context_value(value, str(key))
        for key, value in sorted(context.items())
    }


def _canonical_input(network: DuctNetwork, options: DuctDesignOptions,
                     fittings: tuple[FittingInput, ...],
                     fan_boundary: FanBoundaryInput,
                     fingerprint_context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Normalize collections whose input ordering has no engineering meaning."""
    canonical_network = replace(
        network,
        nodes=tuple(sorted(network.nodes, key=lambda item: item.node_id)),
        segments=tuple(sorted(network.segments, key=lambda item: item.segment_id)),
        terminals=tuple(sorted(network.terminals, key=lambda item: item.terminal_id)),
    )
    return {
        "schema": INPUT_FINGERPRINT_SCHEMA,
        "network": canonical_network,
        "options": options,
        "fittings": tuple(sorted(fittings, key=lambda item: item.fitting_id)),
        "fan_boundary": fan_boundary,
        "context": _canonical_context(fingerprint_context),
    }


def _validate_fitting_air_density(
    fittings: tuple[FittingInput, ...], fan_boundary: FanBoundaryInput,
) -> float:
    """Require one connected air state and return canonical kg/m3 density."""
    try:
        boundary_density = validate_air_density(fan_boundary.air_density_kg_m3, fan_boundary.air_density_unit)
    except ValueError as exc:
        raise EngineeringWorkflowError(
            f"Fan Boundary air density is invalid: {exc}"
        ) from exc

    for fitting in fittings:
        try:
            density = validate_air_density(
                fitting.air_density_kg_m3, fitting.air_density_unit,
            )
        except ValueError as exc:
            raise EngineeringWorkflowError(
                f"Fitting {fitting.fitting_id!r} air density is invalid: {exc}"
            ) from exc
        if not math.isclose(
            density, boundary_density, rel_tol=1e-9, abs_tol=1e-12,
        ):
            raise EngineeringWorkflowError(
                f"Fitting {fitting.fitting_id!r} air density ({density:g} kg/m3) "
                f"does not match Fan Boundary air density ({boundary_density:g} kg/m3). "
                "Use one consistent system air density before recalculating."
            )
    return boundary_density


class EngineeringOrchestrator:
    """Coordinate network, fitting, critical-path and fan engines once."""


    def calculate_complete_fan_pressure(
        self,
        supply_analysis: CriticalPathAnalysisResult,
        return_analysis: CriticalPathAnalysisResult,
        *,
        canonical_supply_room_by_terminal: Mapping[str, str],
        canonical_return_room_by_terminal: Mapping[str, str],
        system_id: str,
        supply_design_airflow_cfm: float,
        return_design_airflow_cfm: float,
        fan_boundary: FanBoundaryInput = FanBoundaryInput(),
    ) -> FanPressureResult:
        """Calculate one complete fan circuit from paired all-terminal analyses.

        The caller must resolve both terminal-to-room maps from the current
        authoritative project relationship registry. This API intentionally
        does not infer canonical rooms from DuctTerminal.room_id.
        """
        if supply_analysis.network_type is not NetworkType.SUPPLY:
            raise EngineeringWorkflowError("The first pressure analysis must be SUPPLY.")
        if return_analysis.network_type is not NetworkType.RETURN:
            raise EngineeringWorkflowError("The second pressure analysis must be RETURN.")
        if supply_analysis.network_id == return_analysis.network_id:
            raise EngineeringWorkflowError("SUPPLY and RETURN must reference distinct network IDs.")
        supply_paths = pressure_paths_from_terminal_analysis(
            supply_analysis,
            canonical_room_by_terminal=canonical_supply_room_by_terminal,
            system_id=system_id,
            fan_id=fan_boundary.fan_id,
            boundary=BoundaryClassification.EXTERNAL,
        )
        return_paths = pressure_paths_from_terminal_analysis(
            return_analysis,
            canonical_room_by_terminal=canonical_return_room_by_terminal,
            system_id=system_id,
            fan_id=fan_boundary.fan_id,
            boundary=BoundaryClassification.EXTERNAL,
        )
        try:
            density = validate_air_density(
                fan_boundary.air_density_kg_m3, fan_boundary.air_density_unit,
            )
        except ValueError as exc:
            raise EngineeringWorkflowError(f"Fan Boundary air density is invalid: {exc}") from exc
        fan_input = FanPressureInput(
            fan_id=fan_boundary.fan_id,
            system_type=FanSystemType.COMPLETE,
            # Retained as the legacy scalar field; the two authoritative side
            # flows are carried and validated independently below.
            design_airflow_cfm=supply_design_airflow_cfm,
            paths=(*supply_paths, *return_paths),
            fan_inlet_reference=fan_boundary.inlet_reference,
            fan_outlet_reference=fan_boundary.outlet_reference,
            air_density_kg_m3=density,
            inlet_velocity_fpm=fan_boundary.inlet_velocity_fpm,
            outlet_velocity_fpm=fan_boundary.outlet_velocity_fpm,
            boundaries_defined=fan_boundary.boundaries_defined,
            known_components_complete=fan_boundary.known_components_complete,
            supply_design_airflow_cfm=supply_design_airflow_cfm,
            return_design_airflow_cfm=return_design_airflow_cfm,
            system_id=system_id,
        )
        return calculate_fan_pressure(fan_input)


    def calculate_complete_fan_pressure_from_project_registry(
        self,
        supply_analysis: CriticalPathAnalysisResult,
        return_analysis: CriticalPathAnalysisResult,
        *,
        project_relationships: Any,
        system_id: str,
        supply_design_airflow_cfm: float,
        return_design_airflow_cfm: float,
        fan_boundary: FanBoundaryInput = FanBoundaryInput(),
    ) -> FanPressureResult:
        """Resolve canonical room identities from the live project registry.

        Every terminal must have exactly one RESOLVED ROOM_TERMINAL and
        TERMINAL_NETWORK relationship, plus a matching RESOLVED ROOM_NETWORK
        relationship. Stale, ambiguous, missing, or cross-system mappings fail
        closed before the pressure engine is called.
        """
        from integration.project_relationships import (
            AirTerminalKind, RelationshipStatus, RelationshipType,
        )

        registry_relationships = getattr(project_relationships, "relationships", None)
        if not isinstance(registry_relationships, tuple):
            raise EngineeringWorkflowError(
                "A ProjectRelationshipRegistry with immutable relationships is required."
            )

        def resolve_network(analysis: CriticalPathAnalysisResult) -> dict[str, str]:
            expected_kind = (
                AirTerminalKind.DIFFUSER
                if analysis.network_type is NetworkType.SUPPLY
                else AirTerminalKind.RETURN_GRILLE
            )
            room_by_terminal: dict[str, str] = {}
            for terminal_path in analysis.terminal_paths:
                terminal_id = terminal_path.terminal_id
                terminal_network = [
                    rel for rel in registry_relationships
                    if rel.relationship_type is RelationshipType.TERMINAL_NETWORK
                    and rel.terminal_id == terminal_id
                ]
                if (
                    len(terminal_network) != 1
                    or terminal_network[0].status is not RelationshipStatus.RESOLVED
                    or terminal_network[0].network_id != analysis.network_id
                    or terminal_network[0].node_id != terminal_path.node_id
                    or (
                        terminal_network[0].system_id is not None
                        and terminal_network[0].system_id != system_id
                    )
                ):
                    raise EngineeringWorkflowError(
                        f"Terminal {terminal_id!r} has missing, stale, ambiguous, or mismatched "
                        "TERMINAL_NETWORK relationship for this network/node/system."
                    )

                room_terminal = [
                    rel for rel in registry_relationships
                    if rel.relationship_type is RelationshipType.ROOM_TERMINAL
                    and rel.terminal_id == terminal_id
                ]
                if (
                    len(room_terminal) != 1
                    or room_terminal[0].status is not RelationshipStatus.RESOLVED
                    or room_terminal[0].system_id != system_id
                    or room_terminal[0].air_terminal_kind is not expected_kind
                    or not room_terminal[0].room_id
                ):
                    raise EngineeringWorkflowError(
                        f"Terminal {terminal_id!r} has missing, stale, ambiguous, or cross-system "
                        "ROOM_TERMINAL relationship."
                    )
                room_id = room_terminal[0].room_id
                room_network = [
                    rel for rel in registry_relationships
                    if rel.relationship_type is RelationshipType.ROOM_NETWORK
                    and rel.room_id == room_id
                    and rel.network_id == analysis.network_id
                    and rel.system_id == system_id
                ]
                if (
                    len(room_network) != 1
                    or room_network[0].status is not RelationshipStatus.RESOLVED
                ):
                    raise EngineeringWorkflowError(
                        f"Room {room_id!r} has no unique current ROOM_NETWORK relationship "
                        f"for network {analysis.network_id!r} and system {system_id!r}."
                    )
                room_by_terminal[terminal_id] = room_id
            return room_by_terminal

        supply_rooms = resolve_network(supply_analysis)
        return_rooms = resolve_network(return_analysis)
        return self.calculate_complete_fan_pressure(
            supply_analysis,
            return_analysis,
            canonical_supply_room_by_terminal=supply_rooms,
            canonical_return_room_by_terminal=return_rooms,
            system_id=system_id,
            supply_design_airflow_cfm=supply_design_airflow_cfm,
            return_design_airflow_cfm=return_design_airflow_cfm,
            fan_boundary=fan_boundary,
        )

    def calculate(
        self,
        network: DuctNetwork,
        options: DuctDesignOptions,
        *,
        fittings: tuple[FittingInput, ...] = (),
        fan_boundary: FanBoundaryInput = FanBoundaryInput(),
        fingerprint_context: Mapping[str, Any] | None = None,
    ) -> EngineeringCalculationResult:
        if not isinstance(network, DuctNetwork):
            raise EngineeringWorkflowError("A typed DuctNetwork is required.")
        fitting_segments = {item.segment_id for item in fittings}
        segment_by_id = {item.segment_id: item for item in network.segments}
        if len(segment_by_id) != len(network.segments):
            raise EngineeringWorkflowError("Network segment IDs must be unique.")
        unknown = fitting_segments - segment_by_id.keys()
        if unknown:
            raise EngineeringWorkflowError(f"Fittings reference unknown segment(s): {', '.join(sorted(unknown))}.")
        for segment_id in fitting_segments:
            if segment_by_id[segment_id].fitting_k != 0:
                raise EngineeringWorkflowError(
                    f"Segment {segment_id} has legacy ΣK and typed fittings; refusing to count both mechanisms."
                )

        # A connected network has one system air state. Never combine fitting
        # losses evaluated at a different density with Fan Boundary pressure.
        system_air_density = _validate_fitting_air_density(fittings, fan_boundary)

        # Network sizing uses only legacy aggregate K for segments that do not
        # carry typed fittings. Typed losses are added to the same result model
        # once, after deriving each fitting's actual network segment airflow.
        base_result = calculate_duct_network(network, options)
        actual_flow = {row.segment_id: row.calculated_airflow_cfm for row in base_result.segments}
        actual_fittings = tuple(
            replace(item, airflow_cfm=actual_flow[item.segment_id])
            for item in fittings
        )
        fitting_results = calculate_fitting_losses(actual_fittings)
        fitting_loss_by_segment: dict[str, float] = {}
        for item in fitting_results:
            fitting_loss_by_segment[item.segment_id] = math.fsum((
                fitting_loss_by_segment.get(item.segment_id, 0.0), item.pressure_loss_inwg,
            ))

        segment_results = []
        for row in base_result.segments:
            sizing = row.sizing_result
            added = fitting_loss_by_segment.get(row.segment_id, 0.0)
            if sizing is not None and added:
                sizing = replace(
                    sizing,
                    fitting_loss_inwg=math.fsum((sizing.fitting_loss_inwg, added)),
                    total_modeled_loss_inwg=math.fsum((sizing.total_modeled_loss_inwg, added)),
                )
            segment_results.append(replace(row, sizing_result=sizing))
        network_result = replace(base_result, segments=tuple(segment_results))

        critical_path = None
        fan_result = None
        pressure_balancing = None
        if NetworkType(network.network_type) in (NetworkType.SUPPLY, NetworkType.RETURN):
            critical_path = analyze_critical_path(network, network_result)
            pressure_balancing = analyze_pressure_balancing(network, network_result)
            if critical_path.status is PressureAnalysisStatus.COMPLETE and critical_path.critical_terminal_id:
                fan_path = pressure_path_from_critical_path(
                    critical_path, airflow_cfm=network_result.calculated_airflow_cfm,
                    boundary=BoundaryClassification.EXTERNAL,
                )
                fan_system_type = (
                    FanSystemType.RETURN
                    if NetworkType(network.network_type) is NetworkType.RETURN
                    else FanSystemType.SUPPLY
                )
                fan_input = FanPressureInput(
                    fan_id=fan_boundary.fan_id,
                    system_type=fan_system_type,
                    design_airflow_cfm=network_result.calculated_airflow_cfm,
                    paths=(fan_path,),
                    fan_inlet_reference=fan_boundary.inlet_reference,
                    fan_outlet_reference=fan_boundary.outlet_reference,
                    air_density_kg_m3=system_air_density,
                    inlet_velocity_fpm=fan_boundary.inlet_velocity_fpm,
                    outlet_velocity_fpm=fan_boundary.outlet_velocity_fpm,
                    boundaries_defined=fan_boundary.boundaries_defined,
                    known_components_complete=(
                        fan_boundary.known_components_complete
                        and critical_path.pressure_budget_complete
                    ),
                )
                fan_result = calculate_fan_pressure(fan_input)
                preliminary_fittings = tuple(
                    item for item in fitting_results
                    if item.applicability_status is not FittingApplicabilityStatus.APPLICABLE
                    or item.close_coupling_status is not FittingInteractionStatus.CLEAR
                )
                evidence_reasons = [
                        f"{item.fitting_id}: "
                        + "; ".join((
                            *item.applicability_reasons,
                            *item.close_coupling_reasons,
                        ))
                        for item in preliminary_fittings
                ]
                legacy_k_segments = tuple(
                    segment.segment_id
                    for segment in network.segments
                    if segment.fitting_k > 0
                )
                if legacy_k_segments:
                    evidence_reasons.append(
                        "legacy aggregate ΣK has no fitting-specific source or "
                        "applicability evidence on segment(s): "
                        + ", ".join(sorted(legacy_k_segments))
                    )
                if (
                    evidence_reasons
                    and fan_result.status in (
                        FanCalculationStatus.COMPLETE_MODELLED,
                        FanCalculationStatus.PRELIMINARY,
                    )
                ):
                    fan_result = replace(
                        fan_result,
                        status=FanCalculationStatus.PRELIMINARY,
                        diagnostics=(
                            *fan_result.diagnostics,
                            FanPressureDiagnostic(
                                code="fitting-evidence-incomplete",
                                message="Fitting coefficient applicability or interaction "
                                "evidence is incomplete: "
                                + " | ".join(evidence_reasons),
                            ),
                        ),
                        assumptions=(
                            *fan_result.assumptions,
                            "Nominal fitting losses include provisional, unverified, "
                            "or interaction-unresolved inputs.",
                        ),
                    )

        input_data = _canonical_input(network, options, fittings, fan_boundary, fingerprint_context)
        input_fingerprint = _stable_fingerprint(input_data)
        output_data = {
            "schema": RESULT_FINGERPRINT_SCHEMA,
            "network_result": network_result,
            "fitting_results": tuple(sorted(fitting_results, key=lambda item: item.fitting_id)),
            "critical_path": critical_path,
            "pressure_balancing": pressure_balancing,
            "fan_result": fan_result,
        }
        result_fingerprint = _stable_fingerprint(_canonical_context_value(output_data))
        return EngineeringCalculationResult(
            network=network,
            network_result=network_result,
            fitting_results=fitting_results,
            critical_path=critical_path,
            fan_result=fan_result,
            input_fingerprint=input_fingerprint,
            pressure_balancing=pressure_balancing,
            result_fingerprint=result_fingerprint,
        )


class EngineeringWorkflowController:
    """Application-facing boundary between the Qt page and engineering core."""

    def __init__(self, orchestrator: EngineeringOrchestrator | None = None) -> None:
        self.orchestrator = orchestrator or EngineeringOrchestrator()

    def calculate_from_json(self, source: str) -> EngineeringCalculationResult:
        network, options, fittings, fan_boundary = workflow_from_json(source)
        raw = json.loads(source)
        context = raw.get("fingerprint_context")
        return self.orchestrator.calculate(
            network, options, fittings=fittings, fan_boundary=fan_boundary,
            fingerprint_context=context,
        )

    def calculate_network(
        self, network: DuctNetwork, options: DuctDesignOptions,
        *, fittings: tuple[FittingInput, ...] = (),
        fan_boundary: FanBoundaryInput = FanBoundaryInput(),
        fingerprint_context: Mapping[str, Any] | None = None,
    ) -> EngineeringCalculationResult:
        return self.orchestrator.calculate(
            network, options, fittings=fittings, fan_boundary=fan_boundary,
            fingerprint_context=fingerprint_context,
        )


def network_from_mapping(raw: Mapping[str, Any]) -> DuctNetwork:
    """Parse a user-authored connected network JSON object strictly."""
    try:
        from .network.models import DuctNetworkSegment, DuctNode, DuctTerminal
        network = DuctNetwork(
            network_id=str(raw["network_id"]),
            network_type=NetworkType(raw["network_type"]),
            nodes=tuple(DuctNode(**item) for item in raw["nodes"]),
            segments=tuple(DuctNetworkSegment(**item) for item in raw["segments"]),
            terminals=tuple(DuctTerminal(**item) for item in raw["terminals"]),
            source_node_id=str(raw["source_node_id"]),
            source_airflow_cfm=raw.get("source_airflow_cfm"),
            sink_node_id=raw.get("sink_node_id"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise EngineeringWorkflowError(f"Invalid network input: {exc}") from exc
    return network


def fitting_from_mapping(raw: Mapping[str, Any]) -> FittingInput:
    """Parse one fully attributed typed fitting JSON object."""
    try:
        from .fitting.models import FittingCoefficient, FittingGeometry
        values = dict(raw)
        values["coefficient"] = FittingCoefficient(**values["coefficient"])
        values["geometry"] = FittingGeometry(**values.get("geometry", {}))
        return FittingInput(**values)
    except (KeyError, TypeError, ValueError) as exc:
        raise EngineeringWorkflowError(f"Invalid fitting input: {exc}") from exc


def workflow_from_json(source: str) -> tuple[DuctNetwork, DuctDesignOptions, tuple[FittingInput, ...], FanBoundaryInput]:
    """Validate and construct domain inputs from the Duct Design JSON editor."""
    try:
        raw = json.loads(source)
        if not isinstance(raw, dict):
            raise TypeError("top level must be an object")
        network = network_from_mapping(raw["network"])
        options = DuctDesignOptions(**raw.get("options", {}))
        fittings = tuple(fitting_from_mapping(item) for item in raw.get("fittings", []))
        fan = FanBoundaryInput(**raw.get("fan_boundary", {}))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise EngineeringWorkflowError(f"Invalid engineering workflow JSON: {exc}") from exc
    return network, options, fittings, fan
