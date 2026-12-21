"""Application-level bridge from an accepted CAD network into canonical P4.

CAD parsing/mapping remains in the CAD domain. This module owns the application
handoff: canonical relationship import, reconstruction of persisted P4 inputs,
authoritative network calculation, and atomic P4-state result recording.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
from typing import Any, Mapping

from diffuser_selection import DiffuserSelectionResult, DiffuserSelectionStatus
from duct_design.cad.mapping import build_network_from_cad
from duct_design.cad.models import CadImport, CadNetworkMapping, LayerMapping
from duct_design.engine import DuctDesignOptions
from duct_design.fitting.models import (
    CoefficientSource,
    CoefficientValidity,
    FittingCoefficient,
    FittingGeometry,
    FittingInput,
    FittingType,
    ReferenceVelocity,
)
from duct_design.network import DuctNetwork
from duct_design.orchestrator import FanBoundaryInput, fan_boundary_from_mapping, network_from_mapping, to_primitive
from duct_design.air_density import validate_air_density
from duct_design.fan.system_budget import calculate_complete_system_pressure_budget
from integration.airflow_allocation import AirflowAllocationRecord
from integration.cad_relationship_adapters import (
    CadDrawingIdentity,
    CadRelationshipImport,
    CadTerminalPlacement,
    import_cad_relationships,
)
from integration.duct_network_integration import (
    DuctNetworkIntegrationError,
    ReturnAirTerminalRecord,
    RoomDiffuserIntegrationResult,
    run_integrated_duct_network,
)
from integration.p4_dependency_coordinator import record_p4_network_outcome
from integration.project_relationships import AirTerminalKind, RelationshipStatus
from integration.equipment_cart_integration import ProjectEquipmentContext
from integration.referential_integrity import CadDrawingContext


class CadP4ApplicationError(ValueError):
    """A CAD network cannot be promoted into a valid project P4 calculation."""

    def __init__(
        self,
        message: str,
        *,
        review_registry: Any = None,
        staged_p4_state: dict[str, Any] | None = None,
        affected_room_ids: tuple[str, ...] = (),
        affected_cad_handles: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.review_registry = review_registry
        self.staged_p4_state = staged_p4_state
        self.affected_room_ids = affected_room_ids
        self.affected_cad_handles = affected_cad_handles


@dataclass(frozen=True)
class CadP4ApplicationResult:
    network: DuctNetwork
    outcome: Any
    relationships: Any
    p4_state: dict[str, Any]


@dataclass(frozen=True)
class CadP4SystemCalculationResult:
    system_id: str
    supply_network_id: str
    return_network_id: str
    supply_outcome: Any
    return_outcome: Any
    fan_result: Any
    relationships: Any
    p4_state: dict[str, Any]


def _fitting_input_from_dict(payload: Mapping[str, Any]) -> FittingInput:
    """Rebuild a typed fitting input from its persisted, enum-normalized snapshot."""
    if not isinstance(payload, Mapping):
        raise CadP4ApplicationError("Persisted fitting input must be an object.")
    values = dict(payload)
    coefficient = values.get("coefficient")
    if not isinstance(coefficient, Mapping):
        raise CadP4ApplicationError("Persisted fitting input has no coefficient record.")
    coefficient_values = dict(coefficient)
    try:
        coefficient_values["fitting_type"] = FittingType(
            coefficient_values["fitting_type"]
        )
        coefficient_values["reference_velocity"] = ReferenceVelocity(
            coefficient_values["reference_velocity"]
        )
        coefficient_values["source"] = CoefficientSource(coefficient_values["source"])
        coefficient_values["validity"] = CoefficientValidity(
            coefficient_values.get("validity", "PROVISIONAL")
        )
        coefficient_values["flow_directions"] = tuple(
            coefficient_values.get("flow_directions") or ()
        )
        for key in (
            "evaluation_inputs",
            "evaluation_input_units",
            "evaluation_outputs",
            "evaluation_output_units",
        ):
            coefficient_values[key] = tuple(
                tuple(item) for item in (coefficient_values.get(key) or ())
            )
        values["fitting_type"] = FittingType(values["fitting_type"])
        values["coefficient"] = FittingCoefficient(**coefficient_values)
        geometry = values.get("geometry")
        values["geometry"] = (
            FittingGeometry(**dict(geometry))
            if isinstance(geometry, Mapping) else FittingGeometry()
        )
        return FittingInput(**values)
    except (KeyError, TypeError, ValueError) as exc:
        raise CadP4ApplicationError(
            f"Persisted fitting input is invalid: {exc}"
        ) from exc


def _saved_calculation_inputs(
    entry: Mapping[str, Any],
) -> tuple[DuctDesignOptions, tuple[FittingInput, ...], FanBoundaryInput]:
    snapshot = entry.get("result_snapshot")
    snapshot = snapshot if isinstance(snapshot, Mapping) else {}
    provenance = snapshot.get("provenance")
    provenance = provenance if isinstance(provenance, Mapping) else {}
    saved = provenance.get("calculation_inputs")
    if not isinstance(saved, Mapping):
        raise CadP4ApplicationError(
            "This saved P4 network predates reproducible calculation-input snapshots. "
            "Re-import/recalculate it with explicit engineering options and fitting inputs; "
            "no default values will be substituted."
        )
    try:
        options_data = saved.get("options")
        fan_data = saved.get("fan_boundary")
        fittings_data = saved.get("fittings")
        if not isinstance(options_data, Mapping) or not isinstance(fan_data, Mapping):
            raise CadP4ApplicationError(
                "Saved P4 calculation options or fan-boundary inputs are incomplete."
            )
        if not isinstance(fittings_data, (list, tuple)):
            raise CadP4ApplicationError("Saved P4 fitting inputs must be an array.")
        options = DuctDesignOptions(**dict(options_data))
        fan_boundary = fan_boundary_from_mapping(fan_data)
        fittings = tuple(_fitting_input_from_dict(item) for item in fittings_data)
    except (TypeError, ValueError) as exc:
        raise CadP4ApplicationError(
            f"Saved P4 calculation inputs cannot be reconstructed: {exc}"
        ) from exc
    return options, fittings, fan_boundary


def _diffuser_result_from_dict(payload: Mapping[str, Any]) -> DiffuserSelectionResult:
    if not isinstance(payload, Mapping):
        raise CadP4ApplicationError("Persisted diffuser_result must be an object.")
    values = dict(payload)
    try:
        values["status"] = DiffuserSelectionStatus(values["status"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CadP4ApplicationError("Persisted diffuser_result has an invalid status.") from exc
    for key in ("warnings", "rejection_reasons"):
        values[key] = tuple(values.get(key) or ())
    for key in ("provenance", "candidate", "dependency_revisions"):
        values[key] = dict(values.get(key) or {})
    allowed = DiffuserSelectionResult.__dataclass_fields__
    return DiffuserSelectionResult(**{key: value for key, value in values.items() if key in allowed})


def _room_diffuser_result_from_dict(payload: Mapping[str, Any]) -> RoomDiffuserIntegrationResult:
    if not isinstance(payload, Mapping):
        raise CadP4ApplicationError("Persisted room diffuser result must be an object.")
    values = dict(payload)
    try:
        selected = _diffuser_result_from_dict(values["diffuser_result"])
        return RoomDiffuserIntegrationResult(
            project_room_id=str(values["project_room_id"]),
            system_id=str(values["system_id"]),
            equipment_id=str(values["equipment_id"]),
            confirmed_selection_id=values.get("confirmed_selection_id"),
            indoor_unit_id=values.get("indoor_unit_id"),
            allocation_revision=int(values["allocation_revision"]),
            room_required_airflow_cfm=values.get("room_required_airflow_cfm"),
            equipment_available_airflow_cfm=float(values["equipment_available_airflow_cfm"]),
            allocated_room_airflow_cfm=float(values["allocated_room_airflow_cfm"]),
            diffuser_design_airflow_cfm=float(values["diffuser_design_airflow_cfm"]),
            selected_diffuser_rated_airflow_cfm=values.get("selected_diffuser_rated_airflow_cfm"),
            airflow_unit=str(values["airflow_unit"]),
            airflow_source=str(values["airflow_source"]),
            airflow_provenance=str(values["airflow_provenance"]),
            placement_ids=tuple(values.get("placement_ids") or ()),
            diffuser_result=selected,
            input_fingerprint=str(values["input_fingerprint"]),
            result_fingerprint=str(values["result_fingerprint"]),
            dependency_status=str(values.get("dependency_status") or "CURRENT"),
            stale_reason=values.get("stale_reason"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise CadP4ApplicationError(
            f"Persisted diffuser result for room {values.get('project_room_id')!r} is invalid: {exc}"
        ) from exc


def _persisted_networks(p4_state: Mapping[str, Any]) -> tuple[tuple[DuctNetwork, ...], dict[str, str]]:
    networks: dict[str, DuctNetwork] = {}
    system_ids: dict[str, str] = {}
    for network_id, entry in (p4_state.get("networks") or {}).items():
        if not isinstance(entry, Mapping):
            raise CadP4ApplicationError(f"Persisted P4 network {network_id!r} is invalid.")
        try:
            network = network_from_mapping(entry["network"])
            system_id = str(entry["system_id"]).strip()
        except (KeyError, TypeError, ValueError) as exc:
            raise CadP4ApplicationError(f"Persisted P4 network {network_id!r} cannot be restored: {exc}") from exc
        if network.network_id != str(network_id) or not system_id:
            raise CadP4ApplicationError(f"Persisted P4 network {network_id!r} has inconsistent identity.")
        networks[network.network_id] = network
        system_ids[network.network_id] = system_id
    return tuple(networks.values()), system_ids


def integrate_cad_network_into_p4(
    ctx: ProjectEquipmentContext,
    p4_state: Mapping[str, Any],
    *,
    cad_import: CadImport,
    mapping: CadNetworkMapping,
    layer_mapping: LayerMapping,
    identity: CadDrawingIdentity,
    system_id: str,
    network: DuctNetwork | None = None,
    options: DuctDesignOptions | None = None,
    fan_boundary: FanBoundaryInput | None = None,
    replace_existing: bool = False,
) -> CadP4ApplicationResult:
    """Promote one explicitly mapped CAD network into canonical relationships and P4.

    The function is fail-closed: every CAD terminal must resolve to a canonical
    project room, and P4 inputs are reconstructed only from persisted records.
    No airflow, diffuser result, return terminal, or equipment allocation is
    synthesized here.
    """
    system_id = str(system_id or "").strip()
    if not system_id:
        raise CadP4ApplicationError("Select a confirmed project system before CAD → P4 integration.")
    if not isinstance(ctx, ProjectEquipmentContext):
        raise TypeError("ctx must be a ProjectEquipmentContext.")
    if not isinstance(p4_state, Mapping):
        raise TypeError("p4_state must be a mapping.")
    if network is None:
        network, diagnostics = build_network_from_cad(cad_import, mapping, layer_mapping)
        if network is None:
            details = "; ".join(item.message for item in diagnostics)
            raise CadP4ApplicationError(f"CAD mapping did not produce a valid DuctNetwork: {details}")
    elif not isinstance(network, DuctNetwork):
        raise CadP4ApplicationError("The accepted CAD result must contain a typed DuctNetwork.")
    elif network.network_id != mapping.network_id:
        raise CadP4ApplicationError("The accepted CAD network identity differs from its mapping.")

    terminal_by_id = {item.terminal_id: item for item in network.terminals}
    placements: list[CadTerminalPlacement] = []
    for row in mapping.terminal_mappings:
        room_id = str(row.room_id or "").strip()
        if not room_id:
            raise CadP4ApplicationError(
                f"CAD terminal {row.terminal_id!r} ({row.handle}) has no canonical room assignment."
            )
        terminal = terminal_by_id.get(row.terminal_id)
        if terminal is None:
            raise CadP4ApplicationError(
                f"CAD terminal {row.terminal_id!r} is absent from the generated network."
            )
        if terminal.room_id != room_id:
            raise CadP4ApplicationError(
                f"CAD terminal {row.terminal_id!r} room identity differs between mapping and network."
            )
        if row.category.value == "diffuser":
            kind = AirTerminalKind.DIFFUSER
        elif row.category.value == "grille":
            kind = AirTerminalKind.RETURN_GRILLE
        else:
            raise CadP4ApplicationError(
                f"CAD terminal {row.terminal_id!r} has unsupported P4 category {row.category.value!r}."
            )
        placements.append(CadTerminalPlacement(
            placement_id=row.terminal_id,
            room_id=room_id,
            terminal_id=row.terminal_id,
            air_terminal_kind=kind,
            entity_handle=row.handle,
            node_id=terminal.node_id,
        ))

    if not placements:
        raise CadP4ApplicationError("The CAD network contains no explicitly mapped air terminals.")
    if options is None:
        raise CadP4ApplicationError(
            "Explicit DuctDesignOptions are required for CAD → P4 integration; "
            "the application must pass the current Duct Design workspace settings."
        )

    imported = import_cad_relationships(
        CadRelationshipImport(
            identity=identity,
            cad_import=cad_import,
            mapping=mapping,
            layer_mapping=layer_mapping,
            placements=tuple(placements),
            system_id=system_id,
            network=network,
        ),
        existing=ctx.project_relationships,
        project_key=ctx.project_key,
    )

    # Work against detached P4 state. The caller publishes it only after P4 succeeds.
    next_state = deepcopy(dict(p4_state))
    from integration.airflow_allocation import resolve_room_allocation_records
    allocations = tuple(
        AirflowAllocationRecord.from_dict(row)
        for row in resolve_room_allocation_records(ctx.cart, next_state, system_id)
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system_id
    )
    diffuser_results = {
        str(room_id): _room_diffuser_result_from_dict(row)
        for room_id, row in (next_state.get("diffuser_results") or {}).items()
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system_id
    }
    return_terminals = tuple(
        ReturnAirTerminalRecord.from_dict(row)
        for row in next_state.get("return_terminals", ())
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system_id
    )

    prior_networks, network_system_ids = _persisted_networks(next_state)
    by_id = {item.network_id: item for item in prior_networks}
    previous = by_id.get(network.network_id)
    previous_system_id = network_system_ids.get(network.network_id)
    if previous is not None and previous_system_id != system_id:
        raise CadP4ApplicationError(
            f"CAD network {network.network_id!r} belongs to a different confirmed system."
        )
    if previous is not None and previous != network:
        if not replace_existing:
            raise CadP4ApplicationError(
                f"CAD network {network.network_id!r} already exists with different topology. "
                "Explicit replacement approval is required."
            )
        if previous.network_type is not network.network_type:
            raise CadP4ApplicationError(
                "A canonical network replacement cannot change SUPPLY/RETURN network type."
            )
    by_id[network.network_id] = network
    network_system_ids[network.network_id] = system_id
    all_networks = tuple(by_id.values())

    previous_cart = deepcopy(ctx.cart)
    previous_confirmed_selections = deepcopy(ctx.confirmed_selections)
    previous_project_components = deepcopy(ctx.project_components)
    previous_dependencies = deepcopy(ctx.unified_dependencies)
    previous_relationships = ctx.project_relationships
    previous_room_snapshot = ctx.project_room_service.create_snapshot()
    ctx.project_relationships = imported.registry
    try:
        outcome = run_integrated_duct_network(
            ctx,
            network,
            options,
            system_id=system_id,
            fan_boundary=(
                fan_boundary
                if fan_boundary is not None
                else FanBoundaryInput(
                    fan_id="UNSPECIFIED",
                    boundaries_defined=False,
                    known_components_complete=False,
                )
            ),
            allocations=allocations,
            diffuser_results_by_room=diffuser_results,
            return_terminals=return_terminals,
            all_networks=all_networks,
            network_system_ids=network_system_ids,
            cad_drawings=(CadDrawingContext(identity.drawing_id, cad_import, identity.session_id),),
        )
        record_p4_network_outcome(next_state, network, outcome)
    except Exception as exc:
        stale_relationships = tuple(
            relationship
            for relationship in imported.registry.relationships
            if relationship.status is RelationshipStatus.STALE
        )
        staged_state = None
        affected_room_ids: set[str] = set()
        affected_cad_handles: set[str] = set()
        if stale_relationships:
            staged_state = deepcopy(next_state)
            staged_networks = dict(staged_state.get("networks") or {})
            previous_entry = staged_networks.get(network.network_id)
            previous_entry = dict(previous_entry) if isinstance(previous_entry, Mapping) else {}
            snapshot = deepcopy(previous_entry.get("result_snapshot") or {})
            snapshot["dependency_status"] = "STALE" if snapshot else "BLOCKED"
            snapshot["stale_reason"] = (
                "CAD mapping or topology changed. Review stale relationships, then recalculate."
            )
            snapshot["mapped_room_ids"] = sorted({
                str(terminal.room_id)
                for terminal in network.terminals
                if terminal.room_id
            })
            staged_networks[network.network_id] = {
                "system_id": system_id,
                "network": to_primitive(network),
                "result_snapshot": snapshot,
            }
            staged_state["networks"] = staged_networks
            affected_room_ids.update(
                str(terminal.room_id)
                for terminal in network.terminals
                if terminal.room_id
            )
            affected_room_ids.update(
                str(relationship.room_id)
                for relationship in stale_relationships
                if relationship.room_id
            )
            affected_cad_handles.update(
                str(relationship.cad_handle)
                for relationship in stale_relationships
                if relationship.cad_handle
            )

        ctx.cart.clear()
        ctx.cart.update(previous_cart)
        ctx.confirmed_selections.clear()
        ctx.confirmed_selections.update(previous_confirmed_selections)
        ctx.project_components.clear()
        ctx.project_components.update(previous_project_components)
        ctx.unified_dependencies.clear()
        ctx.unified_dependencies.update(previous_dependencies)
        ctx.project_relationships = previous_relationships
        ctx.project_room_service.restore_snapshot(previous_room_snapshot)
        if isinstance(exc, (DuctNetworkIntegrationError, ValueError, TypeError, KeyError)):
            raise CadP4ApplicationError(
                str(exc),
                review_registry=imported.registry if stale_relationships else None,
                staged_p4_state=staged_state,
                affected_room_ids=tuple(sorted(affected_room_ids)),
                affected_cad_handles=tuple(sorted(affected_cad_handles)),
            ) from exc
        raise
    return CadP4ApplicationResult(
        network=network,
        outcome=outcome,
        relationships=ctx.project_relationships,
        p4_state=next_state,
    )



def recalculate_p4_network(
    ctx: ProjectEquipmentContext,
    p4_state: Mapping[str, Any],
    *,
    network_id: str,
    options: DuctDesignOptions | None = None,
    fittings: tuple[FittingInput, ...] | None = None,
    routed_cad_package: Any | None = None,
    fan_boundary: FanBoundaryInput | None = None,
    cad_drawings: tuple[CadDrawingContext, ...] | None = None,
) -> CadP4ApplicationResult:
    """Recalculate one saved canonical P4 network from current project inputs.

    The saved typed network and P4 records are the only inputs. The operation
    fails closed on stale/unresolved relationships and publishes a detached P4
    state only after the engineering orchestrator succeeds.
    """
    target_id = str(network_id or "").strip()
    if not target_id:
        raise CadP4ApplicationError("Select a canonical project network to recalculate.")
    next_state = deepcopy(dict(p4_state))
    networks, network_system_ids = _persisted_networks(next_state)
    by_id = {item.network_id: item for item in networks}
    network = by_id.get(target_id)
    if network is None:
        raise CadP4ApplicationError(f"Canonical P4 network {target_id!r} is unavailable.")
    system_id = network_system_ids[target_id]
    effective_cad_drawings = (
        tuple(cad_drawings)
        if cad_drawings is not None
        else tuple(getattr(ctx, "cad_drawings", ()) or ())
    )
    saved_options, saved_fittings, saved_fan_boundary = _saved_calculation_inputs(
        next_state["networks"][target_id]
    )
    effective_options = options if options is not None else saved_options
    effective_fittings = tuple(fittings) if fittings is not None else saved_fittings
    if routed_cad_package is not None:
        if fittings:
            raise CadP4ApplicationError(
                "Pass either explicit fittings or routed_cad_package, not both."
            )
        if fittings is None and saved_fittings:
            raise CadP4ApplicationError(
                "Saved explicit fitting inputs exist. Pass fittings=() explicitly to replace them with the routed CAD fitting schedule."
            )
        effective_fittings = ()
    effective_fan_boundary = (
        fan_boundary if fan_boundary is not None else saved_fan_boundary
    )

    from integration.airflow_allocation import resolve_room_allocation_records
    allocations = tuple(
        AirflowAllocationRecord.from_dict(row)
        for row in resolve_room_allocation_records(ctx.cart, next_state, system_id)
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system_id
    )
    diffuser_results = {
        str(room_id): _room_diffuser_result_from_dict(row)
        for room_id, row in (next_state.get("diffuser_results") or {}).items()
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system_id
    }
    return_terminals = tuple(
        ReturnAirTerminalRecord.from_dict(row)
        for row in next_state.get("return_terminals", ())
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system_id
    )

    previous_dependencies = deepcopy(ctx.unified_dependencies)
    previous_relationships = ctx.project_relationships
    previous_room_snapshot = ctx.project_room_service.create_snapshot()
    try:
        available_room_layouts = {}
        for layout_system_id, cart_item in (ctx.cart or {}).items():
            if not isinstance(cart_item, Mapping):
                continue
            room_data = cart_item.get("cad_room_data")
            if isinstance(room_data, Mapping):
                available_room_layouts[str(layout_system_id)] = (room_data,)
        # None means no Room Designer snapshot was supplied by the project.
        # An empty mapping means an authoritative snapshot exists and contains
        # zero layouts; passing {} here incorrectly invalidated every linked
        # terminal and indoor unit during recalculation.
        room_layouts_by_system = available_room_layouts or None

        outcome = run_integrated_duct_network(
            ctx,
            network,
            effective_options,
            system_id=system_id,
            fittings=effective_fittings,
            routed_cad_package=routed_cad_package,
            fan_boundary=effective_fan_boundary,
            allocations=allocations,
            diffuser_results_by_room=diffuser_results,
            return_terminals=return_terminals,
            all_networks=networks,
            network_system_ids=network_system_ids,
            room_layouts_by_system=room_layouts_by_system,
            cad_drawings=effective_cad_drawings,
        )
        record_p4_network_outcome(next_state, network, outcome)
    except (DuctNetworkIntegrationError, ValueError, TypeError, KeyError) as exc:
        ctx.unified_dependencies.clear()
        ctx.unified_dependencies.update(previous_dependencies)
        ctx.project_relationships = previous_relationships
        ctx.project_room_service.restore_snapshot(previous_room_snapshot)
        raise CadP4ApplicationError(str(exc)) from exc
    except RuntimeError:
        # Preserve unexpected runtime failures, but never leak partial mutations.
        ctx.unified_dependencies.clear()
        ctx.unified_dependencies.update(previous_dependencies)
        ctx.project_relationships = previous_relationships
        ctx.project_room_service.restore_snapshot(previous_room_snapshot)
        raise

    return CadP4ApplicationResult(
        network=network,
        outcome=outcome,
        relationships=ctx.project_relationships,
        p4_state=next_state,
    )


def recalculate_p4_system(
    ctx: ProjectEquipmentContext,
    p4_state: Mapping[str, Any],
    *,
    network_id: str,
    options: DuctDesignOptions | None = None,
    fan_boundary: FanBoundaryInput | None = None,
    cad_drawings: tuple[CadDrawingContext, ...] | None = None,
) -> CadP4SystemCalculationResult | None:
    """Recalculate both airside networks and persist one composed fan budget.

    Returns None when the selected system does not yet have exactly one Supply
    and one Return network, allowing the UI to keep the single-network workflow
    during staged project setup. Once both exist, missing provenance or fan
    boundary evidence is a hard block rather than a partial system-level pass.
    """
    target_id = str(network_id or "").strip()
    if not target_id:
        raise CadP4ApplicationError("Select a canonical P4 network to recalculate.")
    networks, system_ids = _persisted_networks(p4_state)
    by_id = {item.network_id: item for item in networks}
    selected = by_id.get(target_id)
    if selected is None:
        raise CadP4ApplicationError(f"Canonical P4 network {target_id!r} is unavailable.")
    system_id = system_ids[target_id]
    system_networks = [
        item for item in networks if system_ids.get(item.network_id) == system_id
    ]
    supply_networks = [item for item in system_networks if item.network_type.value == "SUPPLY"]
    return_networks = [item for item in system_networks if item.network_type.value == "RETURN"]
    if not supply_networks or not return_networks:
        return None
    if len(supply_networks) != 1 or len(return_networks) != 1:
        raise CadP4ApplicationError(
            f"System {system_id!r} has {len(supply_networks)} Supply and "
            f"{len(return_networks)} Return networks. Complete fan composition "
            "requires one explicitly grouped Supply/Return pair per fan."
        )
    supply_network = supply_networks[0]
    return_network = return_networks[0]
    entries = p4_state.get("networks") or {}
    supply_entry = entries.get(supply_network.network_id)
    return_entry = entries.get(return_network.network_id)
    if not isinstance(supply_entry, Mapping) or not isinstance(return_entry, Mapping):
        raise CadP4ApplicationError("Both Supply and Return networks require saved calculation inputs.")
    supply_options, supply_fittings, supply_boundary = _saved_calculation_inputs(supply_entry)
    return_options, return_fittings, return_boundary = _saved_calculation_inputs(return_entry)
    selected_boundary = fan_boundary or supply_boundary
    if to_primitive(selected_boundary) != to_primitive(fan_boundary or return_boundary):
        raise CadP4ApplicationError(
            "Supply and Return networks do not share the same explicit fan-boundary inventory."
        )
    if selected_boundary.inventory is None:
        raise CadP4ApplicationError(
            "A reviewed FanBoundaryInventory is required before composing complete-system ESP."
        )
    effective_options = options
    previous_dependencies = deepcopy(ctx.unified_dependencies)
    previous_relationships = ctx.project_relationships
    previous_room_snapshot = ctx.project_room_service.create_snapshot()
    try:
        supply_result = recalculate_p4_network(
            ctx,
            p4_state,
            network_id=supply_network.network_id,
            options=effective_options or supply_options,
            fittings=supply_fittings,
            fan_boundary=selected_boundary,
            cad_drawings=cad_drawings,
        )
        return_result = recalculate_p4_network(
            ctx,
            supply_result.p4_state,
            network_id=return_network.network_id,
            options=effective_options or return_options,
            fittings=return_fittings,
            fan_boundary=selected_boundary,
            cad_drawings=cad_drawings,
        )
        supply_calc = supply_result.outcome.engineering_result
        return_calc = return_result.outcome.engineering_result
        if supply_result.outcome.dependency_status != "CURRENT" or return_result.outcome.dependency_status != "CURRENT":
            raise CadP4ApplicationError("Supply or Return network dependencies are stale.")
        selections = tuple(
            item for item in ctx.confirmed_selections.values()
            if str(getattr(item, "system_id", "")) == system_id
        )
        if not selections:
            raise CadP4ApplicationError(
                f"System {system_id!r} has no confirmed equipment operating point."
            )
        equipment_flows = []
        for selection in selections:
            evidence = getattr(selection, "available_esp_provenance", {}) or {}
            flow = evidence.get("airflow_cfm") if isinstance(evidence, Mapping) else None
            if (
                not isinstance(evidence, Mapping)
                or evidence.get("status") != "VERIFIED_CATALOG_OPERATING_POINT"
                or isinstance(flow, bool)
                or not isinstance(flow, (int, float))
                or not math.isfinite(float(flow))
                or float(flow) <= 0
            ):
                raise CadP4ApplicationError(
                    f"Equipment {getattr(selection, 'equipment_id', 'unknown')!r} "
                    "has no verified fan operating-point airflow."
                )
            equipment_flows.append(float(flow))
        design_airflow_cfm = math.fsum(equipment_flows)
        supply_airflow_cfm = float(supply_calc.network_result.calculated_airflow_cfm)
        return_airflow_cfm = float(return_calc.network_result.calculated_airflow_cfm)
        if not math.isclose(supply_airflow_cfm, design_airflow_cfm, rel_tol=1e-3, abs_tol=1.0):
            raise CadP4ApplicationError(
                f"Supply network airflow {supply_airflow_cfm:g} CFM does not match "
                f"the confirmed equipment operating point {design_airflow_cfm:g} CFM."
            )
        density_kg_m3 = validate_air_density(
            selected_boundary.air_density_kg_m3,
            selected_boundary.air_density_unit,
        )
        fan_result = calculate_complete_system_pressure_budget(
            supply_calc.critical_path,
            return_calc.critical_path,
            fan_id=selected_boundary.fan_id,
            design_airflow_cfm=design_airflow_cfm,
            supply_airflow_cfm=supply_airflow_cfm,
            return_airflow_cfm=return_airflow_cfm,
            fan_inlet_reference=selected_boundary.inlet_reference,
            fan_outlet_reference=selected_boundary.outlet_reference,
            air_density_kg_m3=density_kg_m3,
            inlet_velocity_fpm=selected_boundary.inlet_velocity_fpm,
            outlet_velocity_fpm=selected_boundary.outlet_velocity_fpm,
            boundaries_defined=selected_boundary.boundaries_defined,
            boundary_inventory=selected_boundary.inventory,
            equipment_contributions=selected_boundary.equipment_contributions,
        )
        fan_status = getattr(fan_result.status, "value", str(fan_result.status))
        fan_budget_dependency_status = (
            "BLOCKED" if fan_status == "INCOMPLETE" else "CURRENT"
        )
        fan_budget_block_reason = (
            (
                "; ".join(item.message for item in fan_result.diagnostics)
                or "Required fan pressure evidence is incomplete"
            )
            if fan_status == "INCOMPLETE" else None
        )
        next_state = return_result.p4_state
        next_state.setdefault("system_fan_budgets", {})[system_id] = {
            "system_id": system_id,
            "fan_id": selected_boundary.fan_id,
            "supply_network_id": supply_network.network_id,
            "return_network_id": return_network.network_id,
            "supply_input_fingerprint": supply_result.outcome.input_fingerprint,
            "return_input_fingerprint": return_result.outcome.input_fingerprint,
            "dependency_status": fan_budget_dependency_status,
            "stale_reason": fan_budget_block_reason,
            "fan_result": to_primitive(fan_result),
        }
    except Exception:
        ctx.unified_dependencies.clear()
        ctx.unified_dependencies.update(previous_dependencies)
        ctx.project_relationships = previous_relationships
        ctx.project_room_service.restore_snapshot(previous_room_snapshot)
        raise
    return CadP4SystemCalculationResult(
        system_id=system_id,
        supply_network_id=supply_network.network_id,
        return_network_id=return_network.network_id,
        supply_outcome=supply_result.outcome,
        return_outcome=return_result.outcome,
        fan_result=fan_result,
        relationships=ctx.project_relationships,
        p4_state=next_state,
    )


__all__ = [
    "CadP4ApplicationError",
    "CadP4ApplicationResult",
    "CadP4SystemCalculationResult",
    "integrate_cad_network_into_p4",
    "recalculate_p4_network",
    "recalculate_p4_system",
]


__all__ = [
    "CadP4ApplicationError",
    "CadP4ApplicationResult",
    "CadP4SystemCalculationResult",
    "integrate_cad_network_into_p4",
    "recalculate_p4_network",
    "recalculate_p4_system",
]
