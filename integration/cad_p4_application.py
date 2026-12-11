"""Application-level bridge from an accepted CAD network into canonical P4.

CAD parsing/mapping remains in the CAD domain. This module owns the application
handoff: canonical relationship import, reconstruction of persisted P4 inputs,
authoritative network calculation, and atomic P4-state result recording.
"""
from __future__ import annotations

import math
from copy import deepcopy
from dataclasses import dataclass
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
from duct_design.orchestrator import (
    EngineeringOrchestrator,
    EngineeringSystemCalculationResult,
    FanBoundaryInput,
    fan_boundary_from_mapping,
    network_from_mapping,
    to_primitive,
)
from duct_design.integration import verify_complete_system_esp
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
class P4SystemApplicationResult:
    system_id: str
    outcome: EngineeringSystemCalculationResult
    network_outcomes: tuple[Any, ...]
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
        if "air_density_kg_m3" not in fan_data:
            raise CadP4ApplicationError(
                "Saved P4 Fan Boundary has no explicit air density; "
                "re-import or repair the calculation inputs instead of using a default."
            )
        saved_density = fan_data.get("air_density_kg_m3")
        if (
            isinstance(saved_density, bool)
            or not isinstance(saved_density, (int, float))
            or not math.isfinite(float(saved_density))
            or float(saved_density) <= 0
        ):
            raise CadP4ApplicationError(
                "Saved P4 Fan Boundary air density must be finite and positive in kg/m3."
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
    effective_fan_boundary = (
        fan_boundary if fan_boundary is not None else saved_fan_boundary
    )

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
    system_id: str,
    options: DuctDesignOptions | None = None,
    fittings_by_network: Mapping[str, tuple[FittingInput, ...]] | None = None,
    fan_boundary: FanBoundaryInput | None = None,
    cad_drawings: tuple[CadDrawingContext, ...] | None = None,
) -> P4SystemApplicationResult:
    """Atomically recalculate every Supply and Return network in one P4 system.

    All saved inputs are reconstructed before calculation. Per-network P4
    validation/enrichment runs on a detached state/context transaction, then
    calculate_system builds the combined fan circuit. Neither network snapshots
    nor the system snapshot are published unless every step succeeds.
    """
    system = str(system_id or "").strip()
    if not system:
        raise CadP4ApplicationError("Select a confirmed project system to recalculate.")

    next_state = deepcopy(dict(p4_state))
    all_networks, network_system_ids = _persisted_networks(next_state)
    system_networks = tuple(
        sorted(
            (network for network in all_networks if network_system_ids[network.network_id] == system),
            key=lambda item: item.network_id,
        )
    )
    if not system_networks:
        raise CadP4ApplicationError(
            f"No canonical P4 networks are registered for system {system!r}."
        )

    def failed_state(reason: str) -> dict[str, Any]:
        staged = deepcopy(dict(p4_state))
        staged_networks = staged.setdefault("networks", {})
        for system_network in system_networks:
            entry = staged_networks.get(system_network.network_id)
            if not isinstance(entry, dict):
                continue
            snapshot = entry.get("result_snapshot")
            if isinstance(snapshot, dict):
                snapshot["dependency_status"] = "STALE"
                snapshot["stale_reason"] = (
                    "Atomic system recalculation failed; all network results in this "
                    f"system require recalculation. Cause: {reason}"
                )
        system_snapshot = staged.setdefault("system_results", {}).get(system)
        if isinstance(system_snapshot, dict):
            system_snapshot["dependency_status"] = "STALE"
            system_snapshot["stale_reason"] = (
                "Atomic system recalculation failed; no combined system result is current. "
                f"Cause: {reason}"
            )
        return staged

    entries = next_state.get("networks") or {}
    saved_by_network: dict[str, tuple[DuctDesignOptions, tuple[FittingInput, ...], FanBoundaryInput]] = {}
    try:
        for network in system_networks:
            saved_by_network[network.network_id] = _saved_calculation_inputs(
                entries[network.network_id]
            )
    except (CadP4ApplicationError, KeyError, TypeError, ValueError) as exc:
        raise CadP4ApplicationError(
            str(exc), staged_p4_state=failed_state(str(exc))
        ) from exc

    option_payloads = {
        repr(to_primitive(saved[0]))
        for saved in saved_by_network.values()
    }
    if options is None and len(option_payloads) != 1:
        raise CadP4ApplicationError(
            "Networks in one fan system have conflicting saved DuctDesignOptions; "
            "provide one explicit system-wide options value before recalculation.",
            staged_p4_state=failed_state("conflicting saved DuctDesignOptions"),
        )
    effective_options = options if options is not None else next(iter(saved_by_network.values()))[0]

    boundary_payloads = {
        repr(to_primitive(saved[2]))
        for saved in saved_by_network.values()
    }
    if fan_boundary is None and len(boundary_payloads) != 1:
        raise CadP4ApplicationError(
            "Networks in one fan system have conflicting saved FanBoundaryInput values; "
            "provide one explicit system-wide fan boundary before recalculation.",
            staged_p4_state=failed_state("conflicting saved FanBoundaryInput values"),
        )
    effective_fan_boundary = (
        fan_boundary if fan_boundary is not None else next(iter(saved_by_network.values()))[2]
    )

    fittings_map = {
        network.network_id: saved_by_network[network.network_id][1]
        for network in system_networks
    }
    if fittings_by_network is not None:
        unknown = set(fittings_by_network) - set(fittings_map)
        if unknown:
            raise CadP4ApplicationError(
                "Fitting inputs reference network(s) outside this system: "
                + ", ".join(sorted(unknown))
                + ".",
                staged_p4_state=failed_state("fitting input references a network outside the system"),
            )
        for network_id, values in fittings_by_network.items():
            fittings_map[network_id] = tuple(values)

    allocations = tuple(
        AirflowAllocationRecord.from_dict(row)
        for row in next_state.get("airflow_allocations", ())
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system
    )
    diffuser_results = {
        str(room_id): _room_diffuser_result_from_dict(row)
        for room_id, row in (next_state.get("diffuser_results") or {}).items()
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system
    }
    return_terminals = tuple(
        ReturnAirTerminalRecord.from_dict(row)
        for row in next_state.get("return_terminals", ())
        if isinstance(row, Mapping) and str(row.get("system_id") or "") == system
    )
    effective_cad_drawings = (
        tuple(cad_drawings)
        if cad_drawings is not None
        else tuple(getattr(ctx, "cad_drawings", ()) or ())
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
        room_layouts_by_system = available_room_layouts or None

        network_outcomes = []
        for network in system_networks:
            outcome = run_integrated_duct_network(
                ctx,
                network,
                effective_options,
                system_id=system,
                fittings=fittings_map[network.network_id],
                fan_boundary=effective_fan_boundary,
                allocations=allocations,
                diffuser_results_by_room=diffuser_results,
                return_terminals=return_terminals,
                all_networks=all_networks,
                network_system_ids=network_system_ids,
                room_layouts_by_system=room_layouts_by_system,
                cad_drawings=effective_cad_drawings,
            )
            network_outcomes.append(outcome)

        calculation_networks = tuple(
            outcome.engineering_result.network for outcome in network_outcomes
        )
        system_outcome = EngineeringOrchestrator().calculate_system(
            calculation_networks,
            effective_options,
            fittings_by_network=fittings_map,
            fan_boundary=effective_fan_boundary,
        )

        # Only a verified catalog operating point at the complete fan airflow
        # may produce PASS/FAIL. Otherwise ESP remains explicitly UNVERIFIED.
        verified_candidates = []
        for selection in ctx.confirmed_selections.values():
            if selection.system_id != system:
                continue
            provenance = getattr(selection, "available_esp_provenance", {}) or {}
            if (
                provenance.get("status") == "VERIFIED_CATALOG_OPERATING_POINT"
                and provenance.get("value_inwg") == selection.available_esp_inwg
                and provenance.get("airflow_cfm") is not None
                and abs(float(provenance["airflow_cfm"]) - system_outcome.supply_airflow_cfm) <= 1.0
                and selection.available_esp_inwg is not None
            ):
                verified_candidates.append(selection)
        limiting_selection = min(
            verified_candidates,
            key=lambda item: item.available_esp_inwg,
            default=None,
        )
        esp_verification = verify_complete_system_esp(
            {
                "available_esp_inwg": (
                    limiting_selection.available_esp_inwg
                    if limiting_selection is not None else None
                ),
                "available_esp_provenance": (
                    limiting_selection.available_esp_provenance
                    if limiting_selection is not None else None
                ),
            },
            system_outcome.fan_result,
        )

        # Publish all network snapshots and the complete-system snapshot only
        # after every network and the combined Supply+Return calculation passed.
        for network, outcome in zip(system_networks, network_outcomes):
            record_p4_network_outcome(next_state, network, outcome)
        system_snapshot = {
            "system_id": system,
            "network_ids": [network.network_id for network in system_networks],
            "network_input_fingerprints": {
                outcome.network_id: outcome.input_fingerprint
                for outcome in network_outcomes
            },
            "network_result_fingerprints": {
                outcome.network_id: outcome.result_fingerprint
                for outcome in network_outcomes
            },
            "dependency_status": "CURRENT",
            "stale_reason": None,
            "input_fingerprint": system_outcome.input_fingerprint,
            "result_fingerprint": system_outcome.result_fingerprint,
            "fan_boundary": to_primitive(effective_fan_boundary),
            "calculation_inputs": {
                "options": to_primitive(effective_options),
                "fittings_by_network": {
                    network_id: to_primitive(values)
                    for network_id, values in sorted(fittings_map.items())
                },
            },
            "supply_airflow_cfm": system_outcome.supply_airflow_cfm,
            "return_airflow_cfm": system_outcome.return_airflow_cfm,
            "calculation_status": system_outcome.fan_result.status.value,
            "calculation_result": to_primitive(system_outcome),
            "esp_verification": to_primitive(esp_verification),
        }
        next_state.setdefault("system_results", {})[system] = system_snapshot
    except Exception as exc:
        ctx.unified_dependencies.clear()
        ctx.unified_dependencies.update(previous_dependencies)
        ctx.project_relationships = previous_relationships
        ctx.project_room_service.restore_snapshot(previous_room_snapshot)
        raise CadP4ApplicationError(
            str(exc), staged_p4_state=failed_state(str(exc))
        ) from exc

    return P4SystemApplicationResult(
        system_id=system,
        outcome=system_outcome,
        network_outcomes=tuple(network_outcomes),
        relationships=ctx.project_relationships,
        p4_state=next_state,
    )


__all__ = [
    "CadP4ApplicationError",
    "CadP4ApplicationResult",
    "P4SystemApplicationResult",
    "integrate_cad_network_into_p4",
    "recalculate_p4_network",
    "recalculate_p4_system",
]
