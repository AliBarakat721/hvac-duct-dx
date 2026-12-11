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
from .fan.engine import calculate_fan_pressure, pressure_path_from_critical_path
from .fan.models import (
    BoundaryClassification, FanPressureDiagnostic, FanPressureInput,
    FanPressureResult, FanSystemType, FanCalculationStatus,
    FanBoundaryComponent, PressureContribution,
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
class EngineeringSystemCalculationResult:
    """One fan-circuit result assembled from independent Supply and Return networks."""

    network_results: tuple[EngineeringCalculationResult, ...]
    supply_airflow_cfm: float
    return_airflow_cfm: float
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
    known_components_complete: bool = False
    air_density_kg_m3: float = 1.204
    boundary_components: tuple[FanBoundaryComponent, ...] = ()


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


def fan_boundary_from_mapping(raw: Mapping[str, Any]) -> FanBoundaryInput:
    """Rebuild explicit fan boundary inputs, including typed component losses."""
    if isinstance(raw, FanBoundaryInput):
        return raw
    if not isinstance(raw, Mapping):
        raise EngineeringWorkflowError("Fan boundary input must be an object.")
    values = dict(raw)
    raw_components = values.get("boundary_components", ())
    if not isinstance(raw_components, (tuple, list)):
        raise EngineeringWorkflowError("Fan boundary components must be an array.")
    components: list[FanBoundaryComponent] = []
    for index, item in enumerate(raw_components):
        if not isinstance(item, Mapping):
            raise EngineeringWorkflowError(
                f"Fan boundary component {index + 1} must be an object."
            )
        contribution_data = item.get("contribution")
        if not isinstance(contribution_data, Mapping):
            raise EngineeringWorkflowError(
                f"Fan boundary component {index + 1} has no contribution record."
            )
        try:
            components.append(FanBoundaryComponent(
                system_type=FanSystemType(item["system_type"]),
                contribution=PressureContribution(**dict(contribution_data)),
            ))
        except (KeyError, TypeError, ValueError) as exc:
            raise EngineeringWorkflowError(
                f"Fan boundary component {index + 1} is invalid: {exc}"
            ) from exc
    values["boundary_components"] = tuple(components)
    try:
        return FanBoundaryInput(**values)
    except (TypeError, ValueError) as exc:
        raise EngineeringWorkflowError(f"Fan boundary input is invalid: {exc}") from exc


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


def _validate_fitting_fan_density(
    fittings: tuple[FittingInput, ...],
    fan_boundary: FanBoundaryInput,
) -> None:
    """Require every connected fitting and fan-boundary calculation to use one air density."""
    if not isinstance(fan_boundary, FanBoundaryInput):
        raise EngineeringWorkflowError("A typed FanBoundaryInput is required for connected calculations.")
    boundary_density = fan_boundary.air_density_kg_m3
    if (
        isinstance(boundary_density, bool)
        or not isinstance(boundary_density, (int, float))
        or not math.isfinite(float(boundary_density))
        or float(boundary_density) <= 0
    ):
        raise EngineeringWorkflowError(
            "Fan-boundary air density must be finite and positive in kg/m3."
        )
    for fitting in fittings:
        if not isinstance(fitting, FittingInput):
            raise EngineeringWorkflowError("Every connected fitting must be a typed FittingInput.")
        fitting_density = fitting.air_density_kg_m3
        if (
            isinstance(fitting_density, bool)
            or not isinstance(fitting_density, (int, float))
            or not math.isfinite(float(fitting_density))
            or float(fitting_density) <= 0
        ):
            raise EngineeringWorkflowError(
                f"Fitting {fitting.fitting_id!r} air density must be finite and positive in kg/m3."
            )
        unit = str(fitting.air_density_unit).strip().lower().replace(" ", "")
        if unit not in {"kg/m3", "kg/m^3", "kg/m³", "kg·m-3", "kgm-3"}:
            raise EngineeringWorkflowError(
                f"Fitting {fitting.fitting_id!r} air density unit must be kg/m3; "
                f"received {fitting.air_density_unit!r}."
            )
        if not math.isclose(
            float(fitting_density),
            float(boundary_density),
            rel_tol=1e-9,
            abs_tol=1e-12,
        ):
            raise EngineeringWorkflowError(
                f"Fitting {fitting.fitting_id!r} air density "
                f"({float(fitting_density):g} kg/m3) does not match Fan Boundary air density "
                f"({float(boundary_density):g} kg/m3). "
                "Update the fitting input or the system fan boundary before recalculation."
            )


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
        fittings = tuple(fittings)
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
        _validate_fitting_fan_density(fittings, fan_boundary)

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
                    air_density_kg_m3=fan_boundary.air_density_kg_m3,
                    inlet_velocity_fpm=fan_boundary.inlet_velocity_fpm,
                    outlet_velocity_fpm=fan_boundary.outlet_velocity_fpm,
                    boundaries_defined=fan_boundary.boundaries_defined,
                    known_components_complete=fan_boundary.known_components_complete,
                    boundary_components=tuple(
                        item for item in fan_boundary.boundary_components
                        if FanSystemType(item.system_type) is fan_system_type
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


    def calculate_system(
        self,
        networks: tuple[DuctNetwork, ...],
        options: DuctDesignOptions,
        *,
        fittings_by_network: Mapping[str, tuple[FittingInput, ...]] | None = None,
        fan_boundary: FanBoundaryInput = FanBoundaryInput(),
    ) -> EngineeringSystemCalculationResult:
        """Calculate a complete fan circuit from its explicit Supply and Return networks.

        Each network is sized and pressure-analysed by the existing single-network
        workflow. The complete fan budget then combines the governing critical path
        from every supplied network. Parallel network airflows are summed per side;
        Supply and Return totals must reconcile to the same fan design airflow.
        Missing/invalid network paths are omitted from the budget, which causes the
        fan engine to report an incomplete circuit rather than a fabricated zero.
        """
        if not isinstance(networks, tuple) or not networks:
            raise EngineeringWorkflowError("A non-empty tuple of typed Supply/Return networks is required.")
        network_ids = [item.network_id for item in networks if isinstance(item, DuctNetwork)]
        if len(network_ids) != len(networks):
            raise EngineeringWorkflowError("Every system network must be a typed DuctNetwork.")
        if len(set(network_ids)) != len(network_ids):
            raise EngineeringWorkflowError("System network IDs must be unique.")
        network_types = {NetworkType(item.network_type) for item in networks}
        if network_types != {NetworkType.SUPPLY, NetworkType.RETURN}:
            raise EngineeringWorkflowError("A complete fan circuit requires at least one SUPPLY and one RETURN network.")
        fitting_map = dict(fittings_by_network or {})
        unknown_fitting_networks = set(fitting_map) - set(network_ids)
        if unknown_fitting_networks:
            raise EngineeringWorkflowError(
                "Fittings reference unknown system network(s): "
                + ", ".join(sorted(unknown_fitting_networks))
                + "."
            )

        network_results = tuple(
            self.calculate(
                network,
                options,
                fittings=tuple(fitting_map.get(network.network_id, ())),
                fan_boundary=fan_boundary,
            )
            for network in sorted(networks, key=lambda item: item.network_id)
        )
        paths = []
        side_airflows = {
            FanSystemType.SUPPLY: 0.0,
            FanSystemType.RETURN: 0.0,
        }
        for result in network_results:
            side = (
                FanSystemType.SUPPLY
                if NetworkType(result.network.network_type) is NetworkType.SUPPLY
                else FanSystemType.RETURN
            )
            airflow = result.network_result.calculated_airflow_cfm
            side_airflows[side] = math.fsum((side_airflows[side], airflow))
            analysis = result.critical_path
            if (
                analysis is None
                or analysis.status is not PressureAnalysisStatus.COMPLETE
                or not analysis.critical_terminal_id
            ):
                continue
            fan_path = pressure_path_from_critical_path(
                analysis,
                airflow_cfm=airflow,
                boundary=BoundaryClassification.EXTERNAL,
                path_id=f"{result.network.network_id}:{analysis.critical_terminal_id}",
            )
            # Segment/terminal IDs are scoped to a network in P4. Prefix component
            # IDs before combining parallel networks into one fan budget.
            fan_path = replace(
                fan_path,
                contributions=tuple(
                    replace(
                        contribution,
                        component_id=f"{result.network.network_id}:{contribution.component_id}",
                    )
                    for contribution in fan_path.contributions
                ),
            )
            paths.append(fan_path)

        supply_airflow = side_airflows[FanSystemType.SUPPLY]
        return_airflow = side_airflows[FanSystemType.RETURN]
        if not math.isfinite(supply_airflow) or supply_airflow <= 0:
            raise EngineeringWorkflowError("Calculated Supply fan airflow must be finite and positive.")
        if not math.isfinite(return_airflow) or return_airflow <= 0:
            raise EngineeringWorkflowError("Calculated Return fan airflow must be finite and positive.")

        fan_input = FanPressureInput(
            fan_id=fan_boundary.fan_id,
            system_type=FanSystemType.COMPLETE,
            design_airflow_cfm=supply_airflow,
            paths=tuple(paths),
            fan_inlet_reference=fan_boundary.inlet_reference,
            fan_outlet_reference=fan_boundary.outlet_reference,
            air_density_kg_m3=fan_boundary.air_density_kg_m3,
            inlet_velocity_fpm=fan_boundary.inlet_velocity_fpm,
            outlet_velocity_fpm=fan_boundary.outlet_velocity_fpm,
            boundaries_defined=fan_boundary.boundaries_defined,
            known_components_complete=fan_boundary.known_components_complete,
            boundary_components=fan_boundary.boundary_components,
        )
        fan_result = calculate_fan_pressure(fan_input)
        incomplete_fittings = tuple(
            fitting
            for result in network_results
            for fitting in result.fitting_results
            if fitting.applicability_status is not FittingApplicabilityStatus.APPLICABLE
            or fitting.close_coupling_status is not FittingInteractionStatus.CLEAR
        )
        evidence_reasons = [
            f"{item.fitting_id}: "
            + "; ".join((*item.applicability_reasons, *item.close_coupling_reasons))
            for item in incomplete_fittings
        ]
        for result in network_results:
            legacy_segments = tuple(
                segment.segment_id
                for segment in result.network.segments
                if segment.fitting_k > 0
            )
            if legacy_segments:
                evidence_reasons.append(
                    f"{result.network.network_id}: legacy aggregate ΣK has no "
                    "fitting-specific source or applicability evidence on segment(s): "
                    + ", ".join(sorted(legacy_segments))
                )
        if evidence_reasons and fan_result.status in (
            FanCalculationStatus.COMPLETE_MODELLED,
            FanCalculationStatus.PRELIMINARY,
        ):
            reasons = tuple(evidence_reasons)
            fan_result = replace(
                fan_result,
                status=FanCalculationStatus.PRELIMINARY,
                diagnostics=(
                    *fan_result.diagnostics,
                    FanPressureDiagnostic(
                        code="fitting-evidence-incomplete",
                        message="Fitting coefficient applicability or interaction evidence is incomplete: "
                        + " | ".join(reasons),
                    ),
                ),
                assumptions=(
                    *fan_result.assumptions,
                    "At least one fitting input remains provisional, unverified, or interaction-unresolved.",
                ),
            )

        canonical_networks = tuple(
            result.network for result in network_results
        )
        canonical_fittings = {
            key: tuple(sorted(value, key=lambda item: item.fitting_id))
            for key, value in sorted(fitting_map.items())
        }
        input_fingerprint = _stable_fingerprint({
            "schema": INPUT_FINGERPRINT_SCHEMA,
            "networks": canonical_networks,
            "options": options,
            "fittings_by_network": canonical_fittings,
            "fan_boundary": fan_boundary,
        })
        result_fingerprint = _stable_fingerprint({
            "schema": RESULT_FINGERPRINT_SCHEMA,
            "input_fingerprint": input_fingerprint,
            "network_results": network_results,
            "fan_result": fan_result,
        })
        return EngineeringSystemCalculationResult(
            network_results=network_results,
            supply_airflow_cfm=supply_airflow,
            return_airflow_cfm=return_airflow,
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
