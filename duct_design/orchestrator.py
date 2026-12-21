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
from .fan.boundary import (
    FanBoundaryInventory,
    FanBoundaryInventoryItem,
    FanEquipmentArrangement,
    InventoryDisposition,
)
from .fan.engine import calculate_fan_pressure, pressure_path_from_critical_path
from .fan.system_budget import calculate_complete_system_pressure_budget
from .fan.models import (
    BoundaryClassification, FanPressureDiagnostic, FanPressureInput,
    FanPressureResult, FanSystemType, FanCalculationStatus,
    PressureComponentType, PressureContribution, PressureDataSource, PressureUnit,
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
class CompleteSystemCalculationResult:
    """One Supply + Return calculation snapshot and its combined fan budget."""

    supply: EngineeringCalculationResult
    return_network: EngineeringCalculationResult
    fan_result: FanPressureResult
    input_fingerprint: str
    result_fingerprint: str


@dataclass(frozen=True)
class FanBoundaryInput:
    """Explicit fan-plane information; absent velocities remain unknown."""

    fan_id: str = "FAN-1"
    inlet_reference: str | None = None
    outlet_reference: str | None = None
    inlet_velocity_fpm: float | None = None
    outlet_velocity_fpm: float | None = None
    boundaries_defined: bool = False
    # Retained only for reading legacy project snapshots. This caller-supplied
    # flag is never treated as verified inventory evidence.
    known_components_complete: bool = False
    air_density_kg_m3: float = 1.204
    air_density_unit: str = "kg/m3"
    inventory: FanBoundaryInventory | None = None
    equipment_contributions: tuple[PressureContribution, ...] = ()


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
                if fan_boundary.equipment_contributions:
                    fan_path = replace(
                        fan_path,
                        contributions=(
                            *fan_path.contributions,
                            *fan_boundary.equipment_contributions,
                        ),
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
                    # The fan engine validates this typed inventory itself.
                    # The legacy caller-supplied Boolean is never trusted.
                    boundary_inventory=fan_boundary.inventory,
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


    def calculate_complete_system(
        self,
        supply_network: DuctNetwork,
        return_network: DuctNetwork,
        options: DuctDesignOptions,
        *,
        design_airflow_cfm: float,
        supply_fittings: tuple[FittingInput, ...] = (),
        return_fittings: tuple[FittingInput, ...] = (),
        fan_boundary: FanBoundaryInput = FanBoundaryInput(),
        fingerprint_context: Mapping[str, Any] | None = None,
        airflow_tolerance_cfm: float = 1.0,
    ) -> CompleteSystemCalculationResult:
        """Calculate both airside networks and compose one fan pressure budget.

        The selected equipment operating-point airflow is the Supply/fan-discharge
        airflow. Return airflow is an independent explicit network input and may
        differ when outdoor-air, relief, or exhaust balance requires it. Equipment
        pressure contributions and the typed boundary inventory are included once
        in the combined fan budget, not duplicated in the independent network runs.
        """
        if (
            not isinstance(supply_network, DuctNetwork)
            or NetworkType(supply_network.network_type) is not NetworkType.SUPPLY
        ):
            raise EngineeringWorkflowError("supply_network must be a SUPPLY DuctNetwork.")
        if (
            not isinstance(return_network, DuctNetwork)
            or NetworkType(return_network.network_type) is not NetworkType.RETURN
        ):
            raise EngineeringWorkflowError("return_network must be a RETURN DuctNetwork.")
        if fan_boundary.inventory is None:
            raise EngineeringWorkflowError(
                "A reviewed FanBoundaryInventory is required for complete-system ESP."
            )
        try:
            density = validate_air_density(
                fan_boundary.air_density_kg_m3, fan_boundary.air_density_unit,
            )
        except ValueError as exc:
            raise EngineeringWorkflowError(f"Fan Boundary air density is invalid: {exc}") from exc

        # Individual runs produce the canonical sized paths. Their local fan
        # snapshots are deliberately provisional: equipment inventory and
        # equipment losses are applied exactly once by the combined budget.
        network_boundary = replace(
            fan_boundary, inventory=None, equipment_contributions=(),
        )
        supply_result = self.calculate(
            supply_network, options, fittings=supply_fittings,
            fan_boundary=network_boundary, fingerprint_context=fingerprint_context,
        )
        return_result = self.calculate(
            return_network, options, fittings=return_fittings,
            fan_boundary=network_boundary, fingerprint_context=fingerprint_context,
        )
        if supply_result.critical_path is None or return_result.critical_path is None:
            raise EngineeringWorkflowError(
                "Both Supply and Return networks must produce a critical-path result."
            )
        try:
            fan_result = calculate_complete_system_pressure_budget(
                supply_result.critical_path,
                return_result.critical_path,
                fan_id=fan_boundary.fan_id,
                design_airflow_cfm=design_airflow_cfm,
                supply_airflow_cfm=supply_result.network_result.calculated_airflow_cfm,
                return_airflow_cfm=return_result.network_result.calculated_airflow_cfm,
                fan_inlet_reference=fan_boundary.inlet_reference,
                fan_outlet_reference=fan_boundary.outlet_reference,
                air_density_kg_m3=density,
                inlet_velocity_fpm=fan_boundary.inlet_velocity_fpm,
                outlet_velocity_fpm=fan_boundary.outlet_velocity_fpm,
                boundaries_defined=fan_boundary.boundaries_defined,
                boundary_inventory=fan_boundary.inventory,
                equipment_contributions=fan_boundary.equipment_contributions,
                airflow_tolerance_cfm=airflow_tolerance_cfm,
            )
        except (TypeError, ValueError) as exc:
            raise EngineeringWorkflowError(
                f"Complete-system fan pressure budget could not be verified: {exc}"
            ) from exc

        input_fingerprint = _stable_fingerprint({
            "schema": "hvac-duct-dx:complete-system-input:v1",
            "supply_input": supply_result.input_fingerprint,
            "return_input": return_result.input_fingerprint,
            "design_airflow_cfm": design_airflow_cfm,
            "fan_boundary": fan_boundary,
            "airflow_tolerance_cfm": airflow_tolerance_cfm,
        })
        result_fingerprint = _stable_fingerprint({
            "schema": "hvac-duct-dx:complete-system-result:v1",
            "supply_result": supply_result.result_fingerprint,
            "return_result": return_result.result_fingerprint,
            "fan_result": fan_result,
        })
        return CompleteSystemCalculationResult(
            supply=supply_result,
            return_network=return_result,
            fan_result=fan_result,
            input_fingerprint=input_fingerprint,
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


def _fan_boundary_inventory_from_mapping(raw: Mapping[str, Any] | None) -> FanBoundaryInventory | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise TypeError("fan_boundary.inventory must be an object")
    items = tuple(
        FanBoundaryInventoryItem(
            component_id=item["component_id"],
            component_type=PressureComponentType(item["component_type"]),
            disposition=InventoryDisposition(item["disposition"]),
            boundary=(
                BoundaryClassification(item["boundary"])
                if item.get("boundary") is not None else None
            ),
        )
        for item in raw.get("components", ())
    )
    return FanBoundaryInventory(
        fan_id=raw.get("fan_id"),
        arrangement=FanEquipmentArrangement(raw["arrangement"]),
        inlet_reference=raw.get("inlet_reference"),
        outlet_reference=raw.get("outlet_reference"),
        reviewed_component_types=tuple(
            PressureComponentType(item) for item in raw.get("reviewed_component_types", ())
        ),
        components=items,
        arrangement_description=raw.get("arrangement_description"),
    )


def _pressure_contribution_from_mapping(raw: Mapping[str, Any]) -> PressureContribution:
    values = dict(raw)
    for key, enum_type in (
        ("component_type", PressureComponentType),
        ("pressure_unit", PressureUnit),
        ("data_source", PressureDataSource),
        ("boundary", BoundaryClassification),
    ):
        values[key] = enum_type(values[key])
    return PressureContribution(**values)


def fan_boundary_from_mapping(raw: Mapping[str, Any]) -> FanBoundaryInput:
    """Reconstruct typed Fan Boundary inputs from project/JSON snapshots."""
    if not isinstance(raw, Mapping):
        raise TypeError("fan_boundary must be an object")
    fan_raw = dict(raw)
    inventory = _fan_boundary_inventory_from_mapping(fan_raw.pop("inventory", None))
    equipment_contributions = tuple(
        _pressure_contribution_from_mapping(item)
        for item in fan_raw.pop("equipment_contributions", ())
    )
    # Never accept the legacy Boolean as proof of inventory completeness.
    fan_raw.pop("known_components_complete", None)
    return FanBoundaryInput(
        **fan_raw,
        inventory=inventory,
        equipment_contributions=equipment_contributions,
    )


def workflow_from_json(source: str) -> tuple[DuctNetwork, DuctDesignOptions, tuple[FittingInput, ...], FanBoundaryInput]:
    """Validate and construct domain inputs from the Duct Design JSON editor."""
    try:
        raw = json.loads(source)
        if not isinstance(raw, dict):
            raise TypeError("top level must be an object")
        network = network_from_mapping(raw["network"])
        options = DuctDesignOptions(**raw.get("options", {}))
        fittings = tuple(fitting_from_mapping(item) for item in raw.get("fittings", []))
        fan = fan_boundary_from_mapping(raw.get("fan_boundary", {}))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise EngineeringWorkflowError(f"Invalid engineering workflow JSON: {exc}") from exc
    return network, options, fittings, fan
