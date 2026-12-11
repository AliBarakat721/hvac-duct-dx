"""P4.4 Dependency-aware invalidation, provenance, and P4 project state coordinator.

Reuses the existing P3 dependency graph (``integration/dependency_invalidation.py``)
and ``ProjectRoomService`` room graphs without creating a parallel invalidation engine.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import math
from typing import Any

from duct_design.network import DuctNetwork, NetworkType, validate_network
from duct_design.orchestrator import FanBoundaryInput, to_primitive
from integration.airflow_allocation import AirflowAllocationRecord
from integration.dependency_invalidation import (
    DEPENDENCY_STATUSES,
    graph_for_persistence,
    invalidate_downstream,
    mark_current,
)
from integration.duct_network_integration import (
    P4NetworkCalculationOutcome,
    ReturnAirTerminalRecord,
    RoomDiffuserIntegrationResult,
)
from integration.equipment_cart_integration import ProjectEquipmentContext
from integration.project_relationships import (
    AirTerminalKind,
    RelationshipStatus,
    RelationshipType,
)


def empty_p4_state() -> dict[str, Any]:
    return {
        "airflow_allocations": [],
        "return_terminals": [],
        "diffuser_results": {},
        "networks": {},
        "system_results": {},
    }


def _affected_networks_for_rooms(
    ctx: ProjectEquipmentContext,
    p4_state: Mapping[str, Any],
    room_ids: Iterable[str],
    *,
    network_types: set[str] | None = None,
) -> set[str]:
    rooms = {str(r) for r in room_ids if r}
    affected: set[str] = set()
    for rel in ctx.project_relationships.relationships:
        if rel.relationship_type is RelationshipType.ROOM_NETWORK and rel.room_id in rooms and rel.network_id:
            affected.add(rel.network_id)
    terminal_ids = {
        rel.terminal_id
        for rel in ctx.project_relationships.relationships
        if rel.relationship_type is RelationshipType.ROOM_TERMINAL
        and rel.room_id in rooms
        and rel.terminal_id
    }
    for rel in ctx.project_relationships.relationships:
        if (
            rel.relationship_type is RelationshipType.TERMINAL_NETWORK
            and rel.terminal_id in terminal_ids
            and rel.network_id
        ):
            affected.add(rel.network_id)

    for net_id, entry in (p4_state.get("networks") or {}).items():
        if not isinstance(entry, Mapping):
            continue
        snap = entry.get("result_snapshot") or {}
        mapped = set(snap.get("mapped_room_ids") or ())
        if mapped.intersection(rooms):
            affected.add(net_id)

    if network_types is not None:
        filtered: set[str] = set()
        for net_id in affected:
            entry = (p4_state.get("networks") or {}).get(net_id) or {}
            net = entry.get("network") or {}
            ntype = str(net.get("network_type") or "")
            if not ntype or ntype in network_types:
                filtered.add(net_id)
        return filtered
    return affected


def _stale_p4_results(
    p4_state: dict[str, Any],
    *,
    room_ids: Iterable[str],
    network_ids: Iterable[str],
    stale_diffuser: bool,
    stale_duct: bool,
    reason: str,
) -> None:
    if stale_diffuser:
        diff_results = p4_state.setdefault("diffuser_results", {})
        for room_id in room_ids:
            rec = diff_results.get(room_id)
            if isinstance(rec, dict):
                rec["dependency_status"] = "STALE"
                rec["stale_reason"] = reason
                if isinstance(rec.get("diffuser_result"), dict):
                    rec["diffuser_result"]["dependency_status"] = "STALE"
                    rec["diffuser_result"]["dependency_reason"] = reason
    if stale_duct:
        network_ids = tuple(network_ids)
        networks = p4_state.setdefault("networks", {})
        for net_id in network_ids:
            entry = networks.get(net_id)
            if isinstance(entry, dict) and isinstance(entry.get("result_snapshot"), dict):
                entry["result_snapshot"]["dependency_status"] = "STALE"
                entry["result_snapshot"]["stale_reason"] = reason
        affected_systems = {
            str((networks.get(net_id) or {}).get("system_id") or "")
            for net_id in network_ids
            if isinstance(networks.get(net_id), Mapping)
            and str((networks.get(net_id) or {}).get("system_id") or "").strip()
        }
        system_results = p4_state.setdefault("system_results", {})
        for system_id in affected_systems:
            snapshot = system_results.get(system_id)
            if isinstance(snapshot, dict):
                snapshot["dependency_status"] = "STALE"
                snapshot["stale_reason"] = reason


def _invalidate_room_nodes(
    ctx: ProjectEquipmentContext,
    room_ids: Iterable[str],
    *,
    source: str,
    reason: str,
    source_status: str | None = None,
) -> None:
    for room_id in sorted({str(r) for r in room_ids if r}):
        if ctx.project_room_service.find_room(room_id) is None:
            continue
        state = ctx.project_room_service.dependency_state(room_id)
        rev = int(state[source].get("revision", 0)) + 1
        ctx.project_room_service.invalidate_dependencies(
            room_id,
            source=source,
            source_revision=rev,
            reason=reason,
            source_status=source_status,
        )


def _invalidate_project_node(
    ctx: ProjectEquipmentContext,
    *,
    source: str,
    reason: str,
    source_value: Any = None,
    source_status: str | None = None,
) -> None:
    graph = graph_for_persistence(ctx.unified_dependencies)
    rev = int(graph[source].get("revision", 0)) + 1
    graph = mark_current(
        graph, source, revision=rev, input_value=source_value, result_value=source_value,
    )
    graph = invalidate_downstream(graph, source, source_revision=rev, reason=reason)
    if source_status is not None:
        if source_status not in DEPENDENCY_STATUSES:
            raise ValueError(f"Unsupported dependency status: {source_status!r}")
        graph[source]["status"] = source_status
        graph[source]["reason"] = reason
    ctx.unified_dependencies.clear()
    ctx.unified_dependencies.update(graph)


def record_p4_diffuser_result(
    p4_state: dict[str, Any],
    result: RoomDiffuserIntegrationResult,
) -> None:
    p4_state.setdefault("diffuser_results", {})[result.project_room_id] = result.to_dict()


def record_p4_network_outcome(
    p4_state: dict[str, Any],
    network: DuctNetwork,
    outcome: P4NetworkCalculationOutcome,
) -> None:
    calc = outcome.engineering_result
    snapshot = {
        "network_id": outcome.network_id,
        "network_type": outcome.network_type,
        "system_id": outcome.system_id,
        "input_fingerprint": outcome.input_fingerprint,
        "input_fingerprint_schema": calc.input_fingerprint_schema,
        "result_fingerprint": outcome.result_fingerprint,
        "result_fingerprint_schema": calc.result_fingerprint_schema,
        "dependency_status": outcome.dependency_status,
        "stale_reason": outcome.stale_reason,
        "mapped_room_ids": list(outcome.mapped_room_ids),
        "terminal_mappings": deepcopy(list(outcome.terminal_mappings)),
        "provenance": deepcopy(dict(outcome.provenance)),
        "esp_verification": to_primitive(outcome.esp_verification) if outcome.esp_verification else None,
        # Preserve the exact enriched network consumed by the engineering engine.
        # The canonical `network` stored beside this snapshot remains the editable source.
        "calculation_network": to_primitive(calc.network),
        "network_result": to_primitive(calc.network_result),
        "critical_path": to_primitive(calc.critical_path) if calc.critical_path else None,
        "pressure_balancing": to_primitive(calc.pressure_balancing) if calc.pressure_balancing else None,
        "fitting_results": to_primitive(calc.fitting_results),
        "fan_result": to_primitive(calc.fan_result) if calc.fan_result else None,
    }
    p4_state.setdefault("networks", {})[network.network_id] = {
        "system_id": outcome.system_id,
        "network": to_primitive(network),
        "result_snapshot": snapshot,
    }
    # A single-network result cannot refresh the complete Supply + Return
    # calculation. Keep any previously saved system result visibly stale.
    system_snapshot = p4_state.setdefault("system_results", {}).get(outcome.system_id)
    if isinstance(system_snapshot, dict):
        system_snapshot["dependency_status"] = "STALE"
        system_snapshot["stale_reason"] = (
            f"Network {network.network_id} was recalculated independently; "
            "recalculate the complete Supply + Return system."
        )


def set_p4_allocations(
    p4_state: dict[str, Any],
    allocations: Sequence[AirflowAllocationRecord],
) -> None:
    p4_state["airflow_allocations"] = [rec.to_dict() for rec in allocations]


def update_p4_return_terminal_airflow(
    p4_state: dict[str, Any],
    *,
    system_id: str,
    return_grille_id: str,
    airflow_cfm: float,
) -> str:
    """Update one explicitly mapped return grille and its typed network input.

    Multi-terminal networks are supported only when every DuctTerminal has one
    explicit matching P4 return record. This function edits one grille at a time;
    it never divides a system-level airflow among multiple rooms. The stored
    result snapshot is marked STALE and is never recalculated here.
    """
    if isinstance(airflow_cfm, bool):
        raise ValueError("Return airflow must be a positive finite CFM value.")
    try:
        flow = float(airflow_cfm)
    except (TypeError, ValueError) as exc:
        raise ValueError("Return airflow must be a positive finite CFM value.") from exc
    if not math.isfinite(flow) or flow <= 0:
        raise ValueError("Return airflow must be a positive finite CFM value.")
    system = str(system_id or "").strip()
    grille = str(return_grille_id or "").strip()
    if not system or not grille:
        raise ValueError("System ID and return grille ID are required.")

    records = p4_state.get("return_terminals")
    if not isinstance(records, list):
        raise ValueError("P4 return terminal records are unavailable.")
    matches = [
        (index, raw)
        for index, raw in enumerate(records)
        if isinstance(raw, Mapping)
        and str(raw.get("system_id") or "") == system
        and str(raw.get("return_grille_id") or "") == grille
    ]
    if len(matches) != 1:
        raise ValueError(
            f"Expected exactly one P4 return record for {system!r}/{grille!r}; "
            f"found {len(matches)}."
        )

    index, raw_record = matches[0]
    from integration.duct_network_integration import ReturnAirTerminalRecord
    from duct_design.orchestrator import network_from_mapping

    record = ReturnAirTerminalRecord.from_dict(raw_record)
    if not record.network_id or not record.terminal_id:
        raise ValueError(
            "Return airflow cannot be edited until the grille has explicit network "
            "and DuctTerminal mappings."
        )
    networks = p4_state.get("networks")
    if not isinstance(networks, dict):
        raise ValueError("Canonical P4 network records are unavailable.")
    entry = networks.get(record.network_id)
    if not isinstance(entry, dict) or not isinstance(entry.get("network"), Mapping):
        raise ValueError(f"Canonical return network {record.network_id!r} is unavailable.")

    network = network_from_mapping(entry["network"])
    if network.network_type is not NetworkType.RETURN:
        raise ValueError(f"Network {record.network_id!r} is not a RETURN network.")
    network_return_records = [
        ReturnAirTerminalRecord.from_dict(item)
        for item in records
        if isinstance(item, Mapping)
        and str(item.get("network_id") or "") == record.network_id
    ]
    if str(entry.get("system_id") or "") != system or any(
        item.system_id != system for item in network_return_records
    ):
        raise ValueError(
            f"Return network {record.network_id!r} is not owned by system {system!r}."
        )
    if (
        len(network_return_records) != len(network.terminals)
        or {item.terminal_id for item in network_return_records}
        != {item.terminal_id for item in network.terminals}
    ):
        raise ValueError(
            "Every return DuctTerminal must have exactly one explicit P4 return-air record "
            "before editing a grille airflow."
        )
    terminals = list(network.terminals)
    terminal_index = next(
        (i for i, terminal in enumerate(terminals)
         if terminal.terminal_id == record.terminal_id),
        None,
    )
    if terminal_index is None:
        raise ValueError(
            f"Return terminal {record.terminal_id!r} is not present in "
            f"network {record.network_id!r}."
        )
    terminal = terminals[terminal_index]
    if terminal.room_id is not None and terminal.room_id != record.project_room_id:
        raise ValueError(
            f"Return terminal room {terminal.room_id!r} does not match "
            f"return record room {record.project_room_id!r}."
        )

    previous_flow = float(terminal.required_airflow_cfm)
    previous_total = math.fsum(item.required_airflow_cfm for item in terminals)
    terminals[terminal_index] = replace(terminal, required_airflow_cfm=flow)
    updated_total = math.fsum(item.required_airflow_cfm for item in terminals)
    updated_source_flow = network.source_airflow_cfm
    if network.source_airflow_cfm is not None:
        if not math.isclose(
            float(network.source_airflow_cfm), previous_total, rel_tol=0.01, abs_tol=1.0
        ):
            raise ValueError(
                "The return network's explicit source airflow does not match its "
                "current terminal total. Resolve that inconsistency before editing a grille."
            )
        updated_source_flow = updated_total
    updated_network = replace(
        network,
        terminals=tuple(terminals),
        source_airflow_cfm=updated_source_flow,
    )
    validation = validate_network(updated_network)
    if not validation.is_valid:
        raise ValueError(
            "Updated return network is invalid: "
            + "; ".join(item.message for item in validation.diagnostics)
        )

    updated_record = replace(
        record,
        return_airflow=flow,
        return_airflow_unit="CFM",
        revision=record.revision + 1,
        source="user_explicit_return_airflow",
        provenance={
            **dict(record.provenance),
            "source_field": "Diffusers.return_cfm",
            "previous_return_airflow_cfm": previous_flow,
            "updated_by": "user",
        },
    )
    records[index] = updated_record.to_dict()
    entry["network"] = to_primitive(updated_network)
    snapshot = entry.get("result_snapshot")
    if isinstance(snapshot, dict):
        snapshot["dependency_status"] = "STALE"
        snapshot["stale_reason"] = (
            f"Return airflow for grille {grille!r} changed from "
            f"{previous_flow:g} to {flow:g} CFM; recalculate the network."
        )
    return record.network_id


def set_p4_return_terminals(
    p4_state: dict[str, Any],
    return_terminals: Sequence[ReturnAirTerminalRecord],
) -> None:
    p4_state["return_terminals"] = [rec.to_dict() for rec in return_terminals]


# ---------------------------------------------------------------------------
# Dependency-aware invalidation handlers covering all 15 P4.4 events
# ---------------------------------------------------------------------------

def invalidate_for_equipment_change(
    ctx: ProjectEquipmentContext,
    p4_state: dict[str, Any],
    *,
    affected_room_ids: Sequence[str],
    reason: str,
    source_value: Any = None,
    source_status: str | None = None,
) -> set[str]:
    """Events 1-5: Indoor/Outdoor replacement, airflow change, confirmation/removal, allocation change."""
    rooms = {str(r) for r in affected_room_ids if r}
    nets = _affected_networks_for_rooms(ctx, p4_state, rooms, network_types={NetworkType.SUPPLY.value})
    _invalidate_project_node(ctx, source="equipment", reason=reason, source_value=source_value, source_status=source_status)
    _invalidate_room_nodes(ctx, rooms, source="equipment", reason=reason, source_status=source_status)
    _stale_p4_results(
        p4_state, room_ids=rooms, network_ids=nets,
        stale_diffuser=True, stale_duct=True, reason=reason,
    )
    return nets


def invalidate_for_indoor_unit_placement_change(
    ctx: ProjectEquipmentContext,
    p4_state: dict[str, Any],
    *,
    room_id: str,
    reason: str,
    source_value: Any = None,
) -> set[str]:
    """Invalidate room-dependent selections and both air circuits after an Indoor Unit move."""
    room = str(room_id or "").strip()
    if not room:
        raise ValueError("A canonical room ID is required for Indoor Unit placement invalidation.")
    if ctx.project_room_service.find_room(room) is None:
        raise ValueError(f"Unknown canonical room {room!r}.")
    rooms = {room}
    # Indoor Unit position/orientation affects both supply and return routing.
    networks = _affected_networks_for_rooms(ctx, p4_state, rooms)
    _invalidate_project_node(
        ctx, source="equipment", reason=reason, source_value=source_value,
    )
    _invalidate_room_nodes(
        ctx, rooms, source="equipment", reason=reason,
    )
    _stale_p4_results(
        p4_state, room_ids=rooms, network_ids=networks,
        stale_diffuser=True, stale_duct=True, reason=reason,
    )
    return networks


def invalidate_for_room_change(
    ctx: ProjectEquipmentContext,
    p4_state: dict[str, Any],
    *,
    room_id: str,
    source: str,
    reason: str,
) -> set[str]:
    """Events 6-7: Room geometry change or canonical room/HAP mapping change."""
    assert source in {"geometry", "hap", "approval"}
    nets = _affected_networks_for_rooms(ctx, p4_state, (room_id,))
    _invalidate_project_node(ctx, source=source, reason=reason, source_value={"room_id": room_id})
    _stale_p4_results(
        p4_state, room_ids=(room_id,), network_ids=nets,
        stale_diffuser=True, stale_duct=True, reason=reason,
    )
    return nets


def invalidate_for_diffuser_change(
    ctx: ProjectEquipmentContext,
    p4_state: dict[str, Any],
    *,
    room_id: str,
    reason: str,
    source_value: Any = None,
) -> set[str]:
    """Events 8-9: Diffuser placement change or diffuser selection change."""
    nets = _affected_networks_for_rooms(ctx, p4_state, (room_id,), network_types={NetworkType.SUPPLY.value})
    _invalidate_project_node(ctx, source="diffuser", reason=reason, source_value=source_value)
    _invalidate_room_nodes(ctx, (room_id,), source="diffuser", reason=reason)
    _stale_p4_results(
        p4_state, room_ids=(room_id,), network_ids=nets,
        stale_diffuser=True, stale_duct=True, reason=reason,
    )
    return nets


def invalidate_for_return_change(
    ctx: ProjectEquipmentContext,
    p4_state: dict[str, Any],
    *,
    room_id: str,
    reason: str,
    network_ids: Sequence[str] = (),
    source_value: Any = None,
) -> set[str]:
    """Events 10-11: Return grille placement change or return airflow change (supply diffusers stay current!)."""
    nets = set(network_ids) or _affected_networks_for_rooms(
        ctx, p4_state, (room_id,), network_types={NetworkType.RETURN.value},
    )
    _invalidate_project_node(ctx, source="duct", reason=reason, source_value=source_value, source_status="STALE")
    _invalidate_room_nodes(ctx, (room_id,), source="duct", reason=reason, source_status="STALE")
    _stale_p4_results(
        p4_state, room_ids=(room_id,), network_ids=nets,
        stale_diffuser=False, stale_duct=True, reason=reason,
    )
    return nets


def invalidate_for_network_change(
    ctx: ProjectEquipmentContext,
    p4_state: dict[str, Any],
    *,
    network_id: str,
    affected_room_ids: Sequence[str] = (),
    reason: str,
    source_value: Any = None,
) -> set[str]:
    """Events 12-13: Terminal-to-network mapping change or network topology change."""
    rooms = set(affected_room_ids)
    entry = (p4_state.get("networks") or {}).get(network_id) or {}
    snap = entry.get("result_snapshot") or {}
    rooms.update(str(r) for r in (snap.get("mapped_room_ids") or ()) if r)
    for rel in ctx.project_relationships.for_network(network_id):
        if rel.room_id:
            rooms.add(rel.room_id)
    _invalidate_project_node(ctx, source="duct", reason=reason, source_value=source_value, source_status="STALE")
    _invalidate_room_nodes(ctx, rooms, source="duct", reason=reason, source_status="STALE")
    _stale_p4_results(
        p4_state, room_ids=rooms, network_ids=(network_id,),
        stale_diffuser=False, stale_duct=True, reason=reason,
    )
    return {network_id}


def invalidate_for_cad_change(
    ctx: ProjectEquipmentContext,
    p4_state: dict[str, Any],
    *,
    affected_cad_handles: Sequence[str] = (),
    affected_room_ids: Sequence[str] = (),
    reason: str,
    actor: str = "cad-sync",
) -> dict[str, set[str]]:
    """Events 14-15: CAD source mapping change or CAD geometry/revision change."""
    handles = {str(h) for h in affected_cad_handles if h}
    rooms = {str(r) for r in affected_room_ids if r}
    nets: set[str] = set()
    stale_diffuser_rooms: set[str] = set()
    stale_return_rooms: set[str] = set()

    for rel in ctx.project_relationships.relationships:
        touches = (
            (rel.cad_handle is not None and rel.cad_handle in handles)
            or (rel.room_id is not None and rel.room_id in rooms)
        )
        if not touches:
            continue
        if rel.status is not RelationshipStatus.STALE:
            ctx.project_relationships = ctx.project_relationships.with_status(
                rel.relationship_id,
                RelationshipStatus.STALE,
                stale_reasons=(reason,),
                actor=actor,
                reason=reason,
            )
        if rel.room_id:
            rooms.add(rel.room_id)
            if rel.air_terminal_kind is AirTerminalKind.DIFFUSER:
                stale_diffuser_rooms.add(rel.room_id)
            elif rel.air_terminal_kind is AirTerminalKind.RETURN_GRILLE:
                stale_return_rooms.add(rel.room_id)
        if rel.network_id:
            nets.add(rel.network_id)
        if rel.terminal_id:
            for net_rel in ctx.project_relationships.for_terminal(rel.terminal_id):
                if net_rel.network_id:
                    nets.add(net_rel.network_id)
                    if net_rel.status is not RelationshipStatus.STALE:
                        ctx.project_relationships = ctx.project_relationships.with_status(
                            net_rel.relationship_id,
                            RelationshipStatus.STALE,
                            stale_reasons=(reason,),
                            actor=actor,
                            reason=reason,
                        )

    nets.update(_affected_networks_for_rooms(ctx, p4_state, rooms))
    if stale_diffuser_rooms or (rooms and not stale_return_rooms):
        target_rooms = stale_diffuser_rooms or rooms
        _invalidate_project_node(ctx, source="diffuser", reason=reason, source_status="STALE")
        _invalidate_room_nodes(ctx, target_rooms, source="diffuser", reason=reason, source_status="STALE")
        _stale_p4_results(
            p4_state, room_ids=target_rooms, network_ids=nets,
            stale_diffuser=True, stale_duct=True, reason=reason,
        )
    if stale_return_rooms:
        _invalidate_project_node(ctx, source="duct", reason=reason, source_status="STALE")
        _invalidate_room_nodes(ctx, stale_return_rooms, source="duct", reason=reason, source_status="STALE")
        _stale_p4_results(
            p4_state, room_ids=stale_return_rooms, network_ids=nets,
            stale_diffuser=False, stale_duct=True, reason=reason,
        )
    return {"rooms": rooms, "networks": nets}


def update_p4_system_fan_boundary(
    p4_state: dict[str, Any],
    *,
    system_id: str,
    fan_boundary: FanBoundaryInput,
) -> tuple[str, ...]:
    """Replace one system's fan boundary and stale every dependent network result.

    The operation is fail-closed: every network in the system must have a
    reproducible calculation-input snapshot before any state is mutated.
    """
    system = str(system_id or "").strip()
    if not system:
        raise ValueError("System ID is required to update the fan boundary.")
    if not isinstance(fan_boundary, FanBoundaryInput):
        raise TypeError("fan_boundary must be a typed FanBoundaryInput.")
    networks = p4_state.get("networks")
    if not isinstance(networks, dict):
        raise ValueError("Canonical P4 network records are unavailable.")
    system_results = p4_state.get("system_results")
    if system_results is not None and not isinstance(system_results, dict):
        raise ValueError("Canonical P4 system result records are invalid.")
    affected = [
        (str(network_id), entry)
        for network_id, entry in networks.items()
        if isinstance(entry, dict) and str(entry.get("system_id") or "") == system
    ]
    if not affected:
        raise ValueError(f"No canonical P4 networks are registered for system {system!r}.")

    boundary_density = fan_boundary.air_density_kg_m3
    if (
        isinstance(boundary_density, bool)
        or not isinstance(boundary_density, (int, float))
        or not math.isfinite(float(boundary_density))
        or float(boundary_density) <= 0
    ):
        raise ValueError("Fan-boundary air density must be finite and positive in kg/m3.")

    updates: list[tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]] = []
    for network_id, entry in affected:
        snapshot = entry.get("result_snapshot")
        provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
        calculation_inputs = (
            provenance.get("calculation_inputs")
            if isinstance(provenance, dict) else None
        )
        if not isinstance(calculation_inputs, dict):
            raise ValueError(
                f"Network {network_id!r} has no reproducible calculation-input snapshot; "
                "re-import/recalculate it before changing the system fan boundary."
            )
        saved_boundary = calculation_inputs.get("fan_boundary")
        if not isinstance(saved_boundary, Mapping):
            raise ValueError(
                f"Network {network_id!r} has no saved fan-boundary input; "
                "repair or re-import its calculation snapshot before changing the fan boundary."
            )
        saved_density = saved_boundary.get("air_density_kg_m3")
        if (
            isinstance(saved_density, bool)
            or not isinstance(saved_density, (int, float))
            or not math.isfinite(float(saved_density))
            or float(saved_density) <= 0
        ):
            raise ValueError(
                f"Network {network_id!r} has an invalid saved fan-boundary air density."
            )
        saved_fittings = calculation_inputs.get("fittings")
        if not isinstance(saved_fittings, (list, tuple)):
            raise ValueError(
                f"Network {network_id!r} has no valid fitting-input array; "
                "repair or re-import its calculation snapshot before changing the fan boundary."
            )
        synchronized_fittings: list[dict[str, Any]] = []
        for index, fitting in enumerate(saved_fittings):
            if not isinstance(fitting, Mapping):
                raise ValueError(
                    f"Network {network_id!r} fitting input {index + 1} is not an object."
                )
            saved_fitting_density = fitting.get("air_density_kg_m3")
            if (
                isinstance(saved_fitting_density, bool)
                or not isinstance(saved_fitting_density, (int, float))
                or not math.isfinite(float(saved_fitting_density))
                or float(saved_fitting_density) <= 0
            ):
                raise ValueError(
                    f"Network {network_id!r} fitting input {index + 1} has invalid air density."
                )
            fitting_payload = deepcopy(dict(fitting))
            fitting_payload["air_density_kg_m3"] = float(boundary_density)
            synchronized_fittings.append(fitting_payload)
        updates.append((snapshot, calculation_inputs, synchronized_fittings))

    system_snapshot = (system_results or {}).get(system)
    synchronized_system_fittings = None
    if isinstance(system_snapshot, dict):
        system_inputs = system_snapshot.get("calculation_inputs")
        if isinstance(system_inputs, dict):
            synchronized_system_fittings = {
                network_id: deepcopy(synchronized_fittings)
                for (network_id, _entry), (_snapshot, _calculation_inputs, synchronized_fittings)
                in zip(affected, updates)
            }

    boundary_payload = to_primitive(fan_boundary)
    reason = "System fan boundary changed; recalculate every network in this system."
    for snapshot, calculation_inputs, synchronized_fittings in updates:
        calculation_inputs["fan_boundary"] = deepcopy(boundary_payload)
        calculation_inputs["fittings"] = synchronized_fittings
        snapshot["dependency_status"] = "STALE"
        snapshot["stale_reason"] = reason
        snapshot["system_fan_boundary_fingerprint"] = hashlib.sha256(
            json.dumps(
                boundary_payload, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
        ).hexdigest()
    if system_results is None:
        p4_state["system_results"] = {}
        system_results = p4_state["system_results"]
    system_snapshot = system_results.get(system)
    if isinstance(system_snapshot, dict):
        system_snapshot["dependency_status"] = "STALE"
        system_snapshot["stale_reason"] = reason
        system_snapshot["fan_boundary"] = deepcopy(boundary_payload)
        if synchronized_system_fittings is not None:
            system_snapshot["calculation_inputs"]["fittings_by_network"] = (
                synchronized_system_fittings
            )
    return tuple(sorted(network_id for network_id, _ in affected))


__all__ = [
    "empty_p4_state",
    "invalidate_for_cad_change",
    "invalidate_for_diffuser_change",
    "invalidate_for_equipment_change",
    "invalidate_for_indoor_unit_placement_change",
    "invalidate_for_network_change",
    "invalidate_for_return_change",
    "invalidate_for_room_change",
    "record_p4_diffuser_result",
    "record_p4_network_outcome",
    "set_p4_allocations",
    "set_p4_return_terminals",
    "update_p4_return_terminal_airflow",
    "update_p4_system_fan_boundary",
]
