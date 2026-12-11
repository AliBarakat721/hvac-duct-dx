"""Application-level bridge from an accepted CAD network into canonical P4.

CAD parsing/mapping remains in the CAD domain. This module owns the application
handoff: canonical relationship import, reconstruction of persisted P4 inputs,
authoritative network calculation, and atomic P4-state result recording.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping

from diffuser_selection import DiffuserSelectionResult, DiffuserSelectionStatus
from duct_design.cad.mapping import build_network_from_cad
from duct_design.cad.models import CadImport, CadNetworkMapping, LayerMapping
from duct_design.engine import DuctDesignOptions
from duct_design.network import DuctNetwork
from duct_design.orchestrator import FanBoundaryInput, network_from_mapping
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
from integration.project_relationships import AirTerminalKind
from integration.equipment_cart_integration import ProjectEquipmentContext


class CadP4ApplicationError(ValueError):
    """A CAD network cannot be promoted into a valid project P4 calculation."""


@dataclass(frozen=True)
class CadP4ApplicationResult:
    network: DuctNetwork
    outcome: Any
    relationships: Any
    p4_state: dict[str, Any]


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
    allocations = tuple(
        AirflowAllocationRecord.from_dict(row)
        for row in next_state.get("airflow_allocations", ())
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
    if previous is not None and previous != network:
        raise CadP4ApplicationError(
            f"CAD network {network.network_id!r} conflicts with a different persisted P4 network."
        )
    by_id[network.network_id] = network
    network_system_ids[network.network_id] = system_id
    all_networks = tuple(by_id.values())

    ctx.project_relationships = imported.registry
    try:
        outcome = run_integrated_duct_network(
            ctx,
            network,
            options or DuctDesignOptions(),
            system_id=system_id,
            fan_boundary=fan_boundary or FanBoundaryInput(),
            allocations=allocations,
            diffuser_results_by_room=diffuser_results,
            return_terminals=return_terminals,
            all_networks=all_networks,
            network_system_ids=network_system_ids,
        )
    except (DuctNetworkIntegrationError, ValueError, TypeError, KeyError) as exc:
        raise CadP4ApplicationError(str(exc)) from exc

    record_p4_network_outcome(next_state, network, outcome)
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
    fan_boundary: FanBoundaryInput | None = None,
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

    allocations = tuple(
        AirflowAllocationRecord.from_dict(row)
        for row in next_state.get("airflow_allocations", ())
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
    try:
        outcome = run_integrated_duct_network(
            ctx,
            network,
            options or DuctDesignOptions(),
            system_id=system_id,
            fan_boundary=fan_boundary or FanBoundaryInput(),
            allocations=allocations,
            diffuser_results_by_room=diffuser_results,
            return_terminals=return_terminals,
            all_networks=networks,
            network_system_ids=network_system_ids,
        )
        record_p4_network_outcome(next_state, network, outcome)
    except (DuctNetworkIntegrationError, ValueError, TypeError, KeyError) as exc:
        ctx.unified_dependencies.clear()
        ctx.unified_dependencies.update(previous_dependencies)
        ctx.project_relationships = previous_relationships
        raise CadP4ApplicationError(str(exc)) from exc

    return CadP4ApplicationResult(
        network=network,
        outcome=outcome,
        relationships=ctx.project_relationships,
        p4_state=next_state,
    )


__all__ = [
    "CadP4ApplicationError",
    "CadP4ApplicationResult",
    "integrate_cad_network_into_p4",
    "recalculate_p4_network",
]
